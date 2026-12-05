"""Alarm state machine over the CUSUM (tarefa 4.3, spec §8, issue #25)."""

import json
import logging
import sqlite3
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

import twin.api
from twin import model
from twin.alarm import (
    Alarm,
    AlarmConfig,
    alarm_config_from_env,
    default_release,
    next_alarm,
)
from twin.detect import CusumConfig, CusumState
from twin.storage import TwinStore

client = TestClient(twin.api.app)

CONFIG = AlarmConfig(h=12.0)


def test_bands_follow_the_spec_thresholds() -> None:
    # spec §8: none (< h), warning (h <= score < 2h), critical (>= 2h). The
    # boundaries belong to the higher state, as the inequalities are written.
    assert next_alarm(Alarm.none, 11.999, CONFIG) is Alarm.none
    assert next_alarm(Alarm.none, 12.0, CONFIG) is Alarm.warning
    assert next_alarm(Alarm.none, 23.999, CONFIG) is Alarm.warning
    assert next_alarm(Alarm.none, 24.0, CONFIG) is Alarm.critical


def test_release_band_holds_each_state_below_its_entry_threshold() -> None:
    # Hysteresis: a state is left only once the score falls a whole release
    # band below the threshold that entered it.
    assert next_alarm(Alarm.warning, 11.5, CONFIG) is Alarm.warning
    # Release is exclusive, entry inclusive: the band is exactly `release / k`
    # quiet samples, so a score sitting *on* the release threshold clears.
    assert next_alarm(Alarm.warning, 11.0, CONFIG) is Alarm.none
    assert next_alarm(Alarm.critical, 23.5, CONFIG) is Alarm.critical
    assert next_alarm(Alarm.critical, 23.0, CONFIG) is Alarm.warning
    # Falling straight through both bands skips no state machine step: the
    # score decides, not the distance travelled.
    assert next_alarm(Alarm.critical, 5.0, CONFIG) is Alarm.none


def test_release_band_is_what_stops_the_chattering() -> None:
    """The DoD of #25: no chattering at the boundary.

    A score oscillating across h by less than the release band is one alarm
    with hysteresis and one per crossing without it — which is what a panel
    and a log reader see as a storm of alarms from a single event.
    """
    oscillation = [12.0, 11.5, 12.1, 11.6, 12.2, 11.7] * 4
    without = AlarmConfig(h=12.0, release=0.0)
    for config, expected in ((CONFIG, 1), (without, len(oscillation) // 2)):
        state = Alarm.none
        entries = 0
        for score in oscillation:
            nxt = next_alarm(state, score, config)
            entries += nxt is Alarm.warning and state is not Alarm.warning
            state = nxt
        assert entries == expected


@pytest.mark.parametrize("previous", list(Alarm))
def test_a_step_without_evidence_clears_the_alarm(previous: Alarm) -> None:
    # Trial, settling grace, missing band or an out-of-range accumulator: the
    # detector scores nothing, so there is nothing to alarm on.
    assert next_alarm(previous, None, CONFIG) is Alarm.none


def test_default_h_is_the_calibrated_threshold() -> None:
    # Guards the calibration of docs/validation/alarm-4-3.md against a silent
    # revert to the plan's original 5.0, which is ~247 false alarm episodes per
    # 30 simulated days against the one spec §12 allows.
    assert CusumConfig().h == 12.0
    assert AlarmConfig(h=CusumConfig().h).critical_on == 24.0


def test_release_defaults_to_two_quiet_samples_of_decay() -> None:
    config = AlarmConfig(h=CusumConfig().h)
    k = CusumConfig().k
    assert config.release == 2 * k
    assert (config.warning_off, config.critical_off) == (11.0, 23.0)
    # The documented count, walked out on a quiet plant: `warning` entered at
    # exactly h, then one quiet sample per step of decay. Two clear it, which is
    # what `release / k` says and what the module docstring promises.
    state, score, quiet = Alarm.warning, config.h, 0
    while state is Alarm.warning:
        score -= k
        quiet += 1
        state = next_alarm(state, score, config)
    assert (quiet, state) == (2, Alarm.none)


@pytest.mark.parametrize(
    ("h", "k", "release", "quiet"),
    [
        (12.0, 0.5, 1.0, 2.0),
        # 2k is wider than h itself for a small h, and AlarmConfig refuses that:
        # without the cap, `TWIN_CUSUM_H=0.5` would make importing the API exit 1.
        (1.0, 0.5, 0.5, 1.0),
        (0.5, 0.5, 0.25, 0.5),
        # The band follows the configured k, so the two samples hold for any of
        # them — until the cap takes over, and then it says so.
        (12.0, 0.25, 0.5, 2.0),
        (12.0, 2.0, 4.0, 2.0),
        (3.0, 2.0, 1.5, 0.75),
        # `h / 2 <= 2k < h`: the band is wider than half of h and still a band,
        # so the two samples are kept. A cap at h / 2 here would buy 1.5 samples
        # at k = 4 and 1.2 at k = 5 while the band says two.
        (12.0, 4.0, 8.0, 2.0),
        (12.0, 5.0, 10.0, 2.0),
        # And exactly at h the cap takes over, because a release of h puts the
        # exit threshold at zero, where no score can fall.
        (12.0, 6.0, 6.0, 1.0),
        # k = 0 leaves no decay at all: no number of quiet samples releases
        # anything, and only the cap is left to go on.
        (12.0, 0.0, 6.0, float("inf")),
    ],
)
def test_implicit_band_follows_k_and_stays_below_h(
    monkeypatch: pytest.MonkeyPatch, h: float, k: float, release: float, quiet: float
) -> None:
    monkeypatch.delenv("TWIN_ALARM_RELEASE", raising=False)
    config = alarm_config_from_env(h, k)
    assert config == AlarmConfig(h=h, release=release)
    assert default_release(h, k) == release
    assert config.quiet_samples(k) == quiet


def test_a_band_wider_than_half_of_h_still_holds_the_alarm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`h / 2 <= 2k < h` is where a cap at h / 2 would release the alarm early.

    At h = 12 and k = 4 the band is 8, so the exit threshold is 4: a score that
    falls to 5.75 is still one quiet sample away from clearing. Under a band of
    6 the same drop would clear it, one sample before the two the band promises.
    """
    monkeypatch.delenv("TWIN_ALARM_RELEASE", raising=False)
    h, k = 12.0, 4.0
    config = alarm_config_from_env(h, k)
    assert config.release == 8.0 and config.warning_off == 4.0
    assert next_alarm(Alarm.warning, 5.75, config) is Alarm.warning
    state, score, quiet = Alarm.warning, h, 0
    while state is Alarm.warning:
        score -= k
        quiet += 1
        state = next_alarm(state, score, config)
    assert (quiet, state) == (2, Alarm.none)


def test_an_explicit_band_is_still_validated_against_h(monkeypatch: pytest.MonkeyPatch) -> None:
    # Only the implicit band bends to h: a value the operator typed is reported
    # as wrong rather than quietly shrunk.
    monkeypatch.setenv("TWIN_ALARM_RELEASE", "1.0")
    with pytest.raises(ValueError, match="TWIN_ALARM_RELEASE"):
        alarm_config_from_env(0.5, 0.5)


def test_env_overrides_the_release_band(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TWIN_ALARM_RELEASE", raising=False)
    assert alarm_config_from_env(12.0, 0.5) == AlarmConfig(h=12.0, release=1.0)
    monkeypatch.setenv("TWIN_ALARM_RELEASE", "0")
    assert alarm_config_from_env(12.0, 0.5) == AlarmConfig(h=12.0, release=0.0)


@pytest.mark.parametrize("bad", ["-1", "nan", "text", "12", "13"])
def test_env_rejects_an_unusable_release_band(monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    # A release at or above h puts the exit threshold at or below zero, where
    # the alarm can never clear again.
    monkeypatch.setenv("TWIN_ALARM_RELEASE", bad)
    with pytest.raises(ValueError, match="TWIN_ALARM_RELEASE"):
        alarm_config_from_env(12.0, 0.5)


def test_scores_report_the_largest_of_the_four_accumulators() -> None:
    assert CusumState(1.0, 7.0, 3.0, 2.0).score == 7.0
    assert CusumState().score == 0.0


# --- Through POST /twin/step -------------------------------------------------

SAMPLE: dict[str, Any] = {
    "t": 60.0,
    "I_load": 0.8,
    "theta_amb": 25.0,
    "theta_oil_meas": 68.4,
    "theta_hs_meas": 84.2,
}
ZERO_COVARIANCE = json.dumps(np.zeros((4, 4)).tolist())
# The band is sensor noise alone under a zero covariance, so one sample of a
# 0.6 K bias is z = 2 and advances both positive accumulators by 1.5.
BIAS_K = 0.6
PER_SAMPLE = 1.5


def _activate_fit(store: TwinStore, **params: float) -> int:
    """Qualify and activate a fit, defaulting every parameter to nameplate."""
    trial, _ = store.begin_trial("default", 7, 1000, 100)
    values: dict[str, float | str] = {
        "status": "succeeded",
        "rms_k": 0.3,
        "condition_jtj": 1e6,
        "covariance_json": ZERO_COVARIANCE,
    }
    for name in ("tau_o_s", "tau_w_s", "dtheta_or_k", "dtheta_hr_k"):
        values[name] = params.get(name, getattr(model.NOMINAL, name))
        values[f"ci95_{name}"] = 1.0
    store.update_trial(trial, **values)
    return trial


def _sample(t: float, *, bias_k: float = 0.0, load: float | None = None) -> dict[str, Any]:
    """A sample the nominal twin predicts exactly, plus an optional bias."""
    k_load = SAMPLE["I_load"] if load is None else load
    oil, gradient = model.steady_state(model.NOMINAL, k_load, 298.15)
    return {
        **SAMPLE,
        "t": t,
        "I_load": k_load,
        "theta_oil_meas": float(oil) - 273.15 + bias_k,
        "theta_hs_meas": float(oil + gradient) - 273.15 + bias_k,
    }


def _post(t: float, *, bias_k: float = 0.0, load: float | None = None) -> dict[str, Any]:
    response = client.post("/twin/step", json=_sample(t, bias_k=bias_k, load=load))
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


def _settle(store: TwinStore, *, load: float | None = None) -> float:
    """Post from the first sample until the detector's grace is over; returns that t."""
    _activate_fit(store)
    ready_t = float(SAMPLE["t"]) + 5 * model.NOMINAL.tau_o_s
    for t in range(int(SAMPLE["t"]), int(ready_t), 120):
        twin.api.twin_step(twin.api.StepRequest(**_sample(t, load=load)))
    first = _post(ready_t, load=load)
    assert first["detection_eligible"] and first["alarm"] == "none"
    return ready_t


def test_sustained_bias_walks_none_warning_critical(fresh_twin_store: TwinStore) -> None:
    ready_t = _settle(fresh_twin_store)
    h = twin.api.alarm_config.h
    seen: list[tuple[float, str]] = []
    for i in range(1, 2 + int(2 * h / PER_SAMPLE)):
        body = _post(ready_t + 60 * i, bias_k=BIAS_K)
        seen.append((body["cusum_pos"], body["alarm"]))
    assert seen[0][0] == pytest.approx(PER_SAMPLE) and seen[0][1] == "none"
    # The alarm changes exactly where the score crosses h and 2h, and the
    # accumulator keeps its own value on both sides of the boundary.
    assert [alarm for _, alarm in seen if alarm == "warning"]
    for score, alarm in seen:
        assert alarm == ("critical" if score >= 2 * h else "warning" if score >= h else "none")
    assert seen[-1][1] == "critical"


def test_alarm_transitions_reach_the_structured_log(
    fresh_twin_store: TwinStore, caplog: pytest.LogCaptureFixture
) -> None:
    ready_t = _settle(fresh_twin_store)
    with caplog.at_level(logging.WARNING, logger="twin.alarm"):
        for i in range(1, 2 + int(twin.api.alarm_config.h / PER_SAMPLE)):
            _post(ready_t + 60 * i, bias_k=BIAS_K)
    records = [r for r in caplog.records if r.message == "alarm_transition"]
    assert len(records) == 1
    # The structured context rides on the record's __dict__ (instrumentation's
    # JsonFormatter reads it the same way), not on typed LogRecord attributes.
    logged = records[0].__dict__
    assert (logged["alarm_from"], logged["alarm_to"]) == ("none", "warning")
    assert logged["score"] >= twin.api.alarm_config.h
    assert logged["session_id"] == "default"


def test_replayed_step_reports_the_alarm_it_recorded(fresh_twin_store: TwinStore) -> None:
    ready_t = _settle(fresh_twin_store)
    last_t = ready_t
    for i in range(1, 11):
        last_t = ready_t + 60 * i
        body = _post(last_t, bias_k=BIAS_K)
    assert body["alarm"] == "warning"
    # A retry of the same sample must not answer `none` to a client that is
    # resending because it never saw the first response.
    assert _post(last_t, bias_k=BIAS_K) == body


def test_a_gap_that_discards_the_evidence_clears_the_alarm(
    fresh_twin_store: TwinStore,
) -> None:
    ready_t = _settle(fresh_twin_store)
    last_t = ready_t
    for i in range(1, 2 + int(twin.api.alarm_config.h / PER_SAMPLE)):
        last_t = ready_t + 60 * i
        assert _post(last_t, bias_k=BIAS_K)["alarm"] in {"none", "warning"}
    # Three missed readings: the accumulators restart from zero (4.2), so the
    # warning they justified goes with them instead of latching.
    after_gap = _post(last_t + 180, bias_k=BIAS_K)
    assert after_gap["cusum_pos"] == pytest.approx(PER_SAMPLE)
    assert after_gap["alarm"] == "none"


def test_a_gap_closes_the_alarm_in_the_log(
    fresh_twin_store: TwinStore, caplog: pytest.LogCaptureFixture
) -> None:
    """The log has to record the closure the gap caused, not only the openings.

    The gap clears the accumulators, so the state machine carries `none` into
    the next step. Comparing against that would leave the `warning` the API had
    been answering unrecorded, and the history would read as two openings in a
    row with no end in between (review of #95).
    """
    ready_t = _settle(fresh_twin_store)
    with caplog.at_level(logging.WARNING, logger="twin.alarm"):
        last_t = ready_t
        for i in range(1, 11):
            last_t = ready_t + 60 * i
            _post(last_t, bias_k=BIAS_K)
        assert _post(last_t + 180, bias_k=BIAS_K)["alarm"] == "none"
        for i in range(1, 11):
            _post(last_t + 180 + 60 * i, bias_k=BIAS_K)
    transitions = [
        (r.__dict__["alarm_from"], r.__dict__["alarm_to"])
        for r in caplog.records
        if r.message == "alarm_transition"
    ]
    assert transitions == [("none", "warning"), ("warning", "none"), ("none", "warning")]


def test_changing_k_restarts_the_hysteresis_with_the_accumulators(
    fresh_twin_store: TwinStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `warning` must never outlive the evidence that justified it.

    Changing `k` invalidates the persisted accumulators (4.2), so the next step
    scores from zero. Carrying the alarm across that would report a `warning`
    whose own score is below `h` and is only held up by hysteresis measured
    against scores the server just threw away (review of #95).
    """
    ready_t = _settle(fresh_twin_store)
    last_t = ready_t
    for i in range(1, 11):
        last_t = ready_t + 60 * i
        body = _post(last_t, bias_k=BIAS_K)
    assert body["alarm"] == "warning"

    monkeypatch.setattr(twin.api, "cusum_config", CusumConfig(k=0.25))
    config = twin.api.alarm_config
    # One large bias lands the fresh accumulator inside the release band, which
    # is the only place the discarded hysteresis would still be visible.
    restarted = _post(last_t + 60, bias_k=(11.75 * 0.3))
    assert config.warning_off <= restarted["cusum_pos"] < config.warning_on
    assert restarted["alarm"] == "none"


def test_reidentification_closes_the_alarm_in_the_log(
    fresh_twin_store: TwinStore, caplog: pytest.LogCaptureFixture
) -> None:
    """Activating a new fit drops the alarm to `none`, and that has to be logged.

    The previous step's evidence belongs to the revision before the activation,
    so looking it up under the current one finds nothing and the closure went
    unrecorded: a consumer of the log was left with an episode still open
    (review of #95).
    """
    ready_t = _settle(fresh_twin_store)
    with caplog.at_level(logging.WARNING, logger="twin.alarm"):
        last_t = ready_t
        for i in range(1, 11):
            last_t = ready_t + 60 * i
            body = _post(last_t, bias_k=BIAS_K)
        assert body["alarm"] == "warning"
        # A new qualified fit: the settling grace restarts, so the next sample
        # is not scored at all.
        _activate_fit(fresh_twin_store, tau_o_s=model.NOMINAL.tau_o_s * 11 / 10)
        after = _post(last_t + 60, bias_k=BIAS_K)
        assert not after["detection_eligible"] and after["alarm"] == "none"
    transitions = [
        (r.__dict__["alarm_from"], r.__dict__["alarm_to"])
        for r in caplog.records
        if r.message == "alarm_transition"
    ]
    assert transitions == [("none", "warning"), ("warning", "none")]


def test_replay_keeps_alarm_and_score_consistent_after_the_band_changes(
    fresh_twin_store: TwinStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A replay never pairs `none` with a score above `h`.

    The recorded state is not reusable under a band it was not measured
    against, but the score it is reported next to still is: so the alarm is
    derived from that score again, with no hysteresis memory (review of #95).
    """
    ready_t = _settle(fresh_twin_store)
    last_t = ready_t
    for i in range(1, 11):
        last_t = ready_t + 60 * i
        body = _post(last_t, bias_k=BIAS_K)
    assert body["alarm"] == "warning"

    monkeypatch.setattr(twin.api, "alarm_config", AlarmConfig(h=12.0, release=0.0))
    replayed = _post(last_t, bias_k=BIAS_K)
    assert replayed["cusum_pos"] == body["cusum_pos"] >= twin.api.alarm_config.h
    assert replayed["detection_eligible"] and replayed["alarm"] == "warning"


def test_changing_the_sensor_sigma_restarts_the_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """New sensor sigmas invalidate the accumulators, across a restart.

    `z = residual / sigma_r`, and `sigma_r` is built from the configured sensor
    sigmas, so every stored accumulator counted in units the new configuration
    no longer uses. Carrying it over let a `warning` built on sigma = 0.3 K
    survive a restart at 0.6 K and keep answering `warning` on a residual of
    zero (review of #95).
    """
    path = tmp_path / "sigma.db"
    with TwinStore(path) as store:
        monkeypatch.setattr(twin.api, "store", store)
        ready_t = _settle(store)
        last_t = ready_t
        for i in range(1, 11):
            last_t = ready_t + 60 * i
            body = _post(last_t, bias_k=BIAS_K)
        assert body["cusum_pos"] == pytest.approx(10 * PER_SAMPLE) and body["alarm"] == "warning"

    with TwinStore(path) as reopened:
        monkeypatch.setattr(twin.api, "store", reopened)
        monkeypatch.setattr(twin.api, "observation_sigmas", (0.6, 0.6))
        assert not _state_eligible()
        quiet = _post(last_t + 60)
        assert (quiet["alarm"], quiet["cusum_pos"], quiet["cusum_neg"]) == ("none", 0.0, 0.0)
        assert quiet["detection_eligible"]
        # The band itself follows the new sigma, so the evidence is re-earned at
        # the new scale rather than resumed at the old one.
        assert quiet["sigma_residual_oil_k"] == pytest.approx(0.6)
        assert _post(last_t + 120, bias_k=BIAS_K)["cusum_pos"] == pytest.approx(0.5)


def _downgrade_step_cusum_to_0_12(path: Path) -> None:
    """Rebuild `step_cusum` without the 0.13 columns, as a 0.12 database has it.

    Not a hand-written database: the rows are the ones the current code wrote,
    with the five columns of 4.3 removed, so reopening the store runs the real
    `ALTER TABLE` migration over real evidence.
    """
    legacy = (
        "CREATE TABLE step_cusum_0_12 ("
        "session_id TEXT NOT NULL, t REAL NOT NULL, revision INTEGER NOT NULL,"
        "first_t REAL NOT NULL,"
        "oil_pos REAL, oil_neg REAL, hs_pos REAL, hs_neg REAL, k REAL,"
        "PRIMARY KEY (session_id, t))"
    )
    with sqlite3.connect(path) as conn:
        conn.execute(legacy)
        conn.execute(
            "INSERT INTO step_cusum_0_12 SELECT session_id, t, revision, first_t,"
            " oil_pos, oil_neg, hs_pos, hs_neg, k FROM step_cusum"
        )
        conn.execute("DROP TABLE step_cusum")
        conn.execute("ALTER TABLE step_cusum_0_12 RENAME TO step_cusum")
    conn.close()


def test_a_migrated_0_12_database_re_earns_the_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A row with no sigmas recorded is not evidence, even at the same `k` (review of #95).

    Spec §6 states it for 0.13: the score is valid only under the sensor sigmas
    that produced it, and a row from before the column has none, so it matches
    no configuration. A replay of such a sample answers zeros and
    `detection_eligible=false` rather than resuming a `z` that may have been
    normalized by another sigma.
    """
    path = tmp_path / "legacy.db"
    with TwinStore(path) as store:
        monkeypatch.setattr(twin.api, "store", store)
        ready_t = _settle(store)
        last_t = ready_t
        for i in range(1, 7):
            last_t = ready_t + 60 * i
            body = _post(last_t, bias_k=BIAS_K)
        assert body["cusum_pos"] == pytest.approx(6 * PER_SAMPLE) == 9.0
    _downgrade_step_cusum_to_0_12(path)

    with TwinStore(path) as migrated:
        monkeypatch.setattr(twin.api, "store", migrated)
        columns = {
            row[1]
            for row in migrated._conn.execute("PRAGMA table_info(step_cusum)")  # noqa: SLF001
        }
        assert {"alarm", "alarm_h", "alarm_release", "sigma_oil", "sigma_hs"} <= columns
        # Same k, same revision, a score of 9.0 on disk — and still no evidence,
        # because the sigmas that produced it were not recorded.
        assert not _state_eligible()
        replayed = _post(last_t, bias_k=BIAS_K)
        assert (replayed["cusum_pos"], replayed["cusum_neg"]) == (0.0, 0.0)
        assert replayed["alarm"] == "none" and not replayed["detection_eligible"]
        # The prediction, residuals, sigmas and life still come from the stored
        # step: only the detector's evidence is discarded.
        assert replayed["theta_oil_pred"] == pytest.approx(body["theta_oil_pred"])
        assert replayed["sigma_residual_oil_k"] == pytest.approx(body["sigma_residual_oil_k"])
        # And the next sample starts the accumulation again from zero, under the
        # sigmas it does record.
        assert _post(last_t + 60, bias_k=BIAS_K)["cusum_pos"] == pytest.approx(PER_SAMPLE)


def _state_eligible() -> bool:
    response = client.get("/twin/state")
    assert response.status_code == 200
    eligible: bool = response.json()["detection_eligible"]
    return eligible


def test_changing_the_threshold_rederives_the_alarm_from_the_recorded_score(
    fresh_twin_store: TwinStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready_t = _settle(fresh_twin_store)
    # Ten biased samples: the score reaches 15.0, which is `warning` at h = 12.
    last_t = ready_t + 600
    for i in range(1, 11):
        body = _post(ready_t + 60 * i, bias_k=BIAS_K)
    assert body["cusum_pos"] == pytest.approx(10 * PER_SAMPLE) and body["alarm"] == "warning"
    # The next scores, 16.5 and 18.0, land inside the release band of h = 19:
    # they would hold a `warning` the state machine still believed in, and do
    # not enter one. Reading them as `none` is what says the recorded state was
    # discarded, because the hysteresis it carried was measured against h = 12.
    config = AlarmConfig(h=19.0, release=3.0)
    monkeypatch.setattr(twin.api, "alarm_config", config)
    for i in (1, 2):
        body = _post(last_t + 60 * i, bias_k=BIAS_K)
        assert config.warning_off < body["cusum_pos"] < config.warning_on
        assert body["alarm"] == "none"
    # The evidence itself survived the change, so the next crossing still works.
    assert _post(last_t + 180, bias_k=BIAS_K)["alarm"] == "warning"
    # A replay answers what the current thresholds justify, not the state that
    # was stored, and that has to hold for a sample recorded *before* the
    # change too — the only kind whose stored alarm disagrees. `last_t` was
    # written as `warning` under h = 12 with a score of 15.0, which is no alarm
    # at h = 19, and the score itself comes back untouched.
    for t, score in ((last_t, 10 * PER_SAMPLE), (last_t + 60, 11 * PER_SAMPLE)):
        replayed = _post(t, bias_k=BIAS_K)
        assert replayed["cusum_pos"] == pytest.approx(score)
        assert replayed["detection_eligible"] and replayed["alarm"] == "none"
    # And under the thresholds that wrote it, the recorded state comes back as
    # it was: the replay the firmware can actually cause is unaffected.
    monkeypatch.setattr(twin.api, "alarm_config", alarm_config_from_env(12.0, 0.5))
    assert _post(last_t, bias_k=BIAS_K)["alarm"] == "warning"


def test_activation_step_is_not_an_alarm(fresh_twin_store: TwinStore) -> None:
    """Issue #90: the thermal step of an activation must not alarm.

    Activation swaps the parameters and preserves the instantaneous thermal
    state, so the twin leaves the old model's steady state and relaxes to the
    new one over tau_o. The plant here is the unit the new fit describes — the
    identification corrected the twin, the transformer did not change — so the
    residual is the whole distance between the two steady states at the
    activation, up to 5.5 K in oil and 7.8 K in the hotspot with every
    parameter at the +10 % edge of what the qualification accepts and K = 1.0,
    and it decays to nothing. With the detector's thresholds that bias is a
    critical alarm in a handful of samples; what prevents it is the settling
    grace of 4.2.

    The grace is only half the claim, so the test does not stop at its edge: it
    goes on to the first sample the detector *does* score, which has to come
    back quiet. A grace that merely postponed the alarm would fail there.
    """
    load = 1.0
    ambient = 298.15
    ready_t = _settle(fresh_twin_store, load=load)
    # The integer ratio is the inclusive edge `qualify` accepts; 1.1 * x is the
    # first float above it for tau_o_s and would be rejected.
    edge = {
        name: getattr(model.NOMINAL, name) * 11 / 10
        for name in ("tau_o_s", "tau_w_s", "dtheta_or_k", "dtheta_hr_k")
    }
    _activate_fit(fresh_twin_store, **edge)
    activated = twin.api.store.load_model("default")
    assert activated.status == "qualified"
    assert activated.params.dtheta_or_k == pytest.approx(60.5)

    # From here the plant reports the steady state of the activated model: the
    # twin is now right about the unit and wrong about its own state.
    oil, gradient = model.steady_state(activated.params, load, ambient)
    settled_oil_c = float(oil) - 273.15
    step_k = settled_oil_c - _sample(0.0, load=load)["theta_oil_meas"]
    assert step_k > 5.0

    def post_settled(t: float) -> dict[str, Any]:
        response = client.post(
            "/twin/step",
            json={
                **SAMPLE,
                "t": t,
                "I_load": load,
                "theta_oil_meas": settled_oil_c,
                "theta_hs_meas": float(oil + gradient) - 273.15,
            },
        )
        assert response.status_code == 200
        body: dict[str, Any] = response.json()
        return body

    settling_s = 5 * max(activated.params.tau_o_s, activated.params.tau_w_s)
    worst_oil = worst_hs = 0.0
    # The first sample at the nominal cadence: the hotspot gradient relaxes with
    # tau_w = 7 min, so by the ten-minute steps below its share of the step is
    # already gone and only the oil's is still visible.
    t = ready_t + 60
    first = post_settled(t)
    assert abs(first["residual_oil"]) > 5.0 and abs(first["residual_hs"]) > 7.0
    assert not first["detection_eligible"] and first["alarm"] == "none"
    # The grace counts from that first sample of the new revision, so this is
    # the exact plant time at which the detector comes back.
    grace_end = t + settling_s
    while t + 600 < grace_end:
        t += 600
        body = post_settled(t)
        worst_oil = max(worst_oil, abs(body["residual_oil"]))
        worst_hs = max(worst_hs, abs(body["residual_hs"]))
        assert not body["detection_eligible"]
        assert (body["alarm"], body["cusum_pos"], body["cusum_neg"]) == ("none", 0.0, 0.0)
    # Issue #90's measurement, reproduced: the bias the grace covered would
    # have been a critical alarm within a handful of samples at sigma = 0.3 K,
    # and it is still above 5 K ten minutes in.
    assert worst_oil > 5.0 and worst_hs > 5.0

    # The first scored sample after the grace: the twin has reconverged, so the
    # detector comes back to a quiet plant and stays at `none`.
    scored = post_settled(grace_end)
    t = grace_end
    assert scored["detection_eligible"]
    assert abs(scored["residual_oil"]) < 0.1 and abs(scored["residual_hs"]) < 0.1
    assert (scored["alarm"], scored["cusum_pos"], scored["cusum_neg"]) == ("none", 0.0, 0.0)
    for i in range(1, 4):
        following = post_settled(t + 60 * i)
        assert following["alarm"] == "none" and following["cusum_pos"] == 0.0


def test_false_alarm_rate_at_the_calibrated_threshold() -> None:
    """spec §12 / N-001: fewer than one false alarm per simulated month.

    The input of the detector was measured on the real plant and is N(0,1) and
    independent (`docs/validation/cusum-4-2.md`), which is the hypothesis
    Page's ARL is defined under, so the rate can be measured on synthetic z
    instead of 30 simulated days of plant per threshold. 4 million samples at
    60 s is 2,778 simulated days, and the loop runs in about ten seconds.

    It walks `CusumState.advance` and `next_alarm` — the functions `/twin/step`
    itself calls — so a regression in either is a failure here, and what it
    counts is an alarm episode: an entry into `warning` under the release band,
    not a bare upcrossing of `h`. Those differ, and the upcrossings are the
    larger of the two, because the band can only merge neighbouring episodes.

    This is the measurement that chose h = 12 over the plan's 5.0
    (`docs/validation/alarm-4-3.md`); it fails if either moves back.
    """
    config = CusumConfig()
    alarm_config = AlarmConfig(h=config.h, release=default_release(config.h, config.k))
    rng = np.random.default_rng(11)
    samples = 4_000_000
    state, alarm, episodes, upcrossings = CusumState(), Alarm.none, 0, 0
    previous_score = 0.0
    for chunk in range(samples // 500_000):
        z = rng.standard_normal((500_000, 2))
        del chunk
        for i in range(z.shape[0]):
            state = state.advance(z[i, 0], z[i, 1], config.k)
            # The raw upcrossing is a property of the score alone — the step
            # where it reaches h from below. Reading it off the alarm instead
            # would count the entries into `warning`, which is what `episodes`
            # already counts, and the comparison below would be vacuous.
            upcrossings += previous_score < config.h <= state.score
            previous_score = state.score
            nxt = next_alarm(alarm, state.score, alarm_config)
            episodes += nxt is not Alarm.none and alarm is Alarm.none
            alarm = nxt
    samples_per_30d = 30 * 24 * 60
    per_30d = episodes / samples * samples_per_30d
    assert per_30d < 1.0
    # And not zero: a measurement that never crosses h would pass the line
    # above while measuring nothing. The expectation over 2,778 simulated days
    # at 0.27 per 30 days is ~25 episodes.
    assert episodes > 0
    # The band merges episodes, never splits them, so the table in the
    # validation doc — which counts upcrossings — bounds this from above. On
    # this seed it merges two of them: 19 raw crossings of h, 17 alarms. The
    # inequality is only worth asserting because the two are now counted
    # independently — the crossings from the score, the alarms from the state
    # machine (review of #95).
    assert episodes < upcrossings
    assert (episodes, upcrossings) == (17, 19)
    # The plan's original h = 5.0 is what this threshold replaced: ~247 per
    # 30 days on the same streams. Guards the direction of the calibration.
    assert CusumConfig(h=5.0).h < config.h
