"""Heuristic fault hypothesis (tarefa 4.4, spec §8, issue #26).

The decision tree itself is unit tested here against windows built by hand;
what its thresholds are worth against the real plant is `test_diagnosis_4_4.py`.
Between the two sits what neither covers alone: that `POST /twin/step` builds
those windows out of SQLite correctly, persists the hypothesis it reported and
repeats it on a replay.
"""

import logging
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import twin.api
from test_alarm import SAMPLE, _activate_fit, _settle
from twin import model
from twin.alarm import AlarmConfig
from twin.diagnose import (
    DEFAULT_CONFIG,
    LONG_SPAN_S,
    SHORT_SPAN_S,
    DiagnosisConfig,
    FaultHypothesis,
    ResidualWindow,
    classify,
    episode_origin,
    window_bounds,
)
from twin.storage import TwinStore

client = TestClient(twin.api.app)

QUIET = ResidualWindow(60, 0.0, 0.0)

# 2 K on one channel is F-004's bias, and at the band's sigma = 0.3 K it is
# 6.7 sigma: two samples of it cross the alarm threshold.
OIL_BIAS_K = 2.0
BIASED_SAMPLES = 2 + int(twin.api.alarm_config.h / (OIL_BIAS_K / 0.3))


def _window(n: int, bias_oil: float, bias_hs: float) -> ResidualWindow:
    return ResidualWindow(n, n * bias_oil, n * bias_hs)


def test_window_means_come_from_the_sums() -> None:
    window = _window(10, 0.5, -1.5)
    assert window.bias_oil == pytest.approx(0.5)
    assert window.bias_hs == pytest.approx(-1.5)
    # Loud and quiet are magnitudes: which channel is which is not fixed, and
    # a cold plant is as much a deviation as a hot one.
    assert (window.loud, window.quiet) == (pytest.approx(1.5), pytest.approx(0.5))


def test_an_empty_window_reads_as_zero_not_as_a_division() -> None:
    # A window can be empty: every step in it predates the current revision,
    # or none of them has a band. It must not raise, and it must not claim a
    # bias it has no samples for.
    empty = ResidualWindow(0, 0.0, 0.0)
    assert (empty.bias_oil, empty.bias_hs, empty.loud) == (0.0, 0.0, 0.0)
    assert empty.with_sample(3.0, -3.0).bias_oil == pytest.approx(3.0)


def test_the_asymmetry_is_weighed_against_the_noise_of_the_window() -> None:
    # The mean of one sample carries a whole sigma of noise on each channel,
    # so the gap between them is read against its own standard error,
    # sqrt(2/n): one sample needs 4.2 sigma of gap to pass, ten need 1.3.
    assert classify(_window(1, 0.0, 2.5), QUIET, 0.5, alarmed=True) is (
        FaultHypothesis.cooling_loss
    )
    assert classify(_window(10, 0.0, 2.5), QUIET, 0.5, alarmed=True) is (
        FaultHypothesis.sensor_bias
    )
    # A gap that large does pass on its own, which is F-004's 6.7 sigma: a
    # step the detector crosses h on in two samples is still named.
    assert classify(_window(1, 0.0, 6.7), QUIET, 0.5, alarmed=True) is (FaultHypothesis.sensor_bias)


def test_a_symmetric_rise_is_not_a_sensor_however_the_bands_differ() -> None:
    """The asymmetry is read in kelvin, not only in sigma (review of #96).

    With sigma = 0.3 K on the oil and 1.0 K on the hotspot, the *same* +1.5 K
    on both channels normalizes to 5 sigma and 1.5 sigma — a ratio of 3.3,
    which the sigma test alone would call a drifting sensor. In kelvin the two
    are equal, which is what the plant actually did.
    """
    n = 60
    both = ResidualWindow(n, n * 5.0, n * 1.5, n * 1.5, n * 1.5)
    assert both.loud / both.quiet > DEFAULT_CONFIG.sensor_ratio
    assert classify(both, QUIET, 0.5, alarmed=True) is FaultHypothesis.cooling_loss


def test_both_ratios_are_read_on_the_same_channel() -> None:
    """The channel loud in sigma has to be the one loud in kelvin too (review of #96).

    6 sigma and 0.6 K on the oil (a 0.1 K band) against 1 sigma and 2.4 K on
    the hotspot (a 2.4 K band): the largest magnitude on each scale is a
    different channel, and neither channel is three times the other on both.
    """
    n = 60
    crossed = ResidualWindow(n, n * 6.0, n * 1.0, n * 0.6, n * 2.4)
    assert classify(crossed, QUIET, 0.5, alarmed=True) is FaultHypothesis.cooling_loss
    # The same sigma with the kelvin agreeing is a sensor.
    agreeing = ResidualWindow(n, n * 6.0, n * 1.0, n * 1.8, n * 0.3)
    assert classify(agreeing, QUIET, 0.5, alarmed=True) is FaultHypothesis.sensor_bias


def test_a_short_rise_keeps_the_hypothesis_the_episode_already_has() -> None:
    """A dip of the score restarts the rise; a window that short cannot overturn.

    Measured on a 0.7 K sensor bias, 2.3 sigma: without the hold, the samples
    right after each dip read `cooling_loss`, 16.5 % of the episode (review
    of #96).
    """
    hold = DEFAULT_CONFIG.hold_samples
    short_and_symmetric = _window(hold - 1, 1.0, 1.0)
    held = FaultHypothesis.sensor_bias
    assert classify(short_and_symmetric, QUIET, 0.5, alarmed=True, held=held) is held
    # Held whatever it is: a short one-sided window does not overturn a
    # thermal answer either.
    short_and_one_sided = _window(hold - 1, 0.0, 6.7)
    assert classify(
        short_and_one_sided, QUIET, 0.5, alarmed=True, held=FaultHypothesis.cooling_loss
    ) is (FaultHypothesis.cooling_loss)
    # A window long enough decides afresh.
    long_and_symmetric = _window(hold, 1.0, 1.0)
    assert classify(long_and_symmetric, QUIET, 0.5, alarmed=True, held=held) is (
        FaultHypothesis.cooling_loss
    )
    # Nothing held without an alarm, and the load still comes first.
    assert classify(short_and_symmetric, QUIET, 0.5, alarmed=False, held=held) is None
    assert classify(short_and_symmetric, QUIET, 1.3, alarmed=True, held=held) is (
        FaultHypothesis.overload
    )


def test_a_quiet_step_without_an_alarm_has_no_hypothesis() -> None:
    assert classify(QUIET, QUIET, 0.5, alarmed=False) is None


def test_one_biased_channel_is_a_sensor() -> None:
    # F-004: +2 K on the hotspot sensor at sigma = 0.3 K is 6.7 sigma on one
    # channel and nothing on the other. No thermal fault can do that: the
    # hotspot is the oil plus a gradient, so the plant moves both.
    short = _window(10, -0.2, 6.7)
    assert classify(short, short, 0.5, alarmed=True) is FaultHypothesis.sensor_bias
    oil_side = _window(10, 6.7, -0.2)
    assert classify(oil_side, oil_side, 0.5, alarmed=True) is FaultHypothesis.sensor_bias
    # A negative drift is as much a sensor bias as a positive one.
    assert classify(_window(10, 0.1, -6.7), QUIET, 0.5, alarmed=True) is (
        FaultHypothesis.sensor_bias
    )


def test_both_channels_drifting_together_is_not_a_sensor() -> None:
    # A settled F-002 is ~12 sigma on both channels: loud, but symmetric.
    both = _window(60, 12.0, 11.5)
    assert classify(both, both, 0.5, alarmed=True) is FaultHypothesis.cooling_loss


def test_the_quiet_channel_decides_by_ratio_not_by_level() -> None:
    config = DEFAULT_CONFIG
    loud = config.sensor_loud * config.sensor_ratio
    # Exactly at the ratio: still a sensor.
    at_ratio = _window(10, config.sensor_loud, loud)
    assert classify(at_ratio, at_ratio, 0.5, alarmed=True) is FaultHypothesis.sensor_bias
    # The same loud channel with the quiet one just above the ratio is a
    # symmetric drift, not a sensor.
    inside = _window(10, config.sensor_loud * 1.01, loud)
    assert classify(inside, inside, 0.5, alarmed=True) is FaultHypothesis.cooling_loss


def test_a_day_old_bias_is_aging_and_a_new_one_is_cooling_loss() -> None:
    # Both have the same short window: what separates them is whether the same
    # bias was already in the previous day's residual.
    short = _window(60, 0.6, 0.4)
    fresh = _window(1440, 0.02, 0.01)
    assert classify(short, fresh, 0.5, alarmed=True) is FaultHypothesis.cooling_loss
    old = _window(1440, 0.2, 0.15)
    assert classify(short, old, 0.5, alarmed=True) is FaultHypothesis.aging


def test_aging_needs_half_a_day_of_history_to_be_claimed() -> None:
    short = _window(60, 0.6, 0.4)
    old = DEFAULT_CONFIG.aging_min_samples
    assert classify(short, _window(old, 0.2, 0.15), 0.5, alarmed=True) is FaultHypothesis.aging
    # One sample short of it the window is absent, not quiet, so the step
    # cannot be blamed on a drift nobody measured.
    assert classify(short, _window(old - 1, 0.2, 0.15), 0.5, alarmed=True) is (
        FaultHypothesis.cooling_loss
    )


def test_a_bias_already_in_the_day_before_reads_as_aging_at_any_size() -> None:
    """The size of the old bias is deliberately not a second test.

    A ceiling on the current episode's residual used to sit next to the aging
    branch, so that a settled F-002 (12 sigma on both channels) could not be
    blamed on the oil's age. It was measured and removed in the review of #96:
    at the first alarmed sample the episode is one sample wide, so the ceiling
    rejected whichever seeds alarmed on a loud sample and separated nothing —
    it cost F-003 8 of its 20 seeds.

    What keeps a settled fault out of `aging` is the window instead: the prior
    window ends where the alarm episode begins, so a fault that arrived with
    the episode is not in it. The one case this does not cover — an episode
    that has been alarmed for more than a day, which is where the prior window
    does hold the fault — is the limitation written down in
    `docs/validation/diagnosis-4-4.md`, not something this branch can read its
    way out of.
    """
    settled = _window(1440, 12.0, 11.0)
    assert classify(settled, settled, 0.5, alarmed=True) is FaultHypothesis.aging


def test_load_above_nameplate_is_an_overload_whatever_the_residual() -> None:
    assert classify(QUIET, QUIET, 1.3, alarmed=True) is FaultHypothesis.overload
    assert classify(QUIET, QUIET, DEFAULT_CONFIG.overload_on, alarmed=True) is (
        FaultHypothesis.overload
    )
    # The committed daily profile peaks at 1.007, just over rated, which is
    # why the margin is over the peak and not over the nameplate.
    assert classify(QUIET, QUIET, 1.007, alarmed=True) is FaultHypothesis.cooling_loss
    # And nothing is named without an alarm: the DoD of #26 asks for null
    # while the state machine is at `none`, overload included.
    assert classify(QUIET, QUIET, 1.3, alarmed=False) is None


def test_overload_outranks_the_residual_branches() -> None:
    # Above rated load the twin extrapolates a model fitted at K <= 1, so a
    # residual pattern there is about that extrapolation.
    sensor_shaped = _window(10, -0.2, 6.7)
    assert classify(sensor_shaped, QUIET, 1.3, alarmed=True) is FaultHypothesis.overload
    drifting = _window(60, 3.0, 2.8)
    assert classify(drifting, drifting, 1.3, alarmed=True) is FaultHypothesis.overload


@pytest.mark.parametrize(
    "bad",
    [
        {"sensor_loud": float("nan")},
        {"sensor_gap": -1.0},
        {"sensor_ratio": 0.5},
        {"aging_long_min": float("inf")},
        {"aging_min_samples": 0},
        {"hold_samples": -1},
        {"overload_margin": -0.1},
    ],
)
def test_unusable_thresholds_are_refused(bad: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        DiagnosisConfig(**bad)  # type: ignore[arg-type]


def test_window_bounds_follow_the_two_origins_the_detector_carries() -> None:
    t = 100_000.0
    rise_since = t - 4000.0
    episode_since = t - 10_000.0
    bounds = window_bounds(t, rise_since, episode_since)
    assert bounds.rise_after == pytest.approx(rise_since)
    # The prior window is the day *before* the episode, and ends where it begins.
    assert bounds.prior_until == pytest.approx(episode_since)
    assert bounds.prior_after == pytest.approx(episode_since - LONG_SPAN_S)
    assert bounds.load_after < t
    # A run older than the span cannot widen it past what was calibrated: a
    # bias the detector never recovers from would otherwise make one
    # classification a scan of the whole log.
    assert window_bounds(t, t - 10 * SHORT_SPAN_S, episode_since).rise_after == (
        pytest.approx(t - SHORT_SPAN_S)
    )
    # This step is the one that broke the run: its window is empty, not a
    # window of itself.
    assert window_bounds(t, t, episode_since).rise_after == pytest.approx(t)
    # No step on record outside the episode: the aging branch has no past to
    # stand on and the window is reported as absent.
    assert window_bounds(t, rise_since, None).prior_until is None


def test_the_prior_window_never_reaches_the_step_it_is_read_for() -> None:
    # An episode anchored on its own first step (no origin carried) still
    # reads the day before that step, not the step itself.
    t = 100_000.0
    bounds = window_bounds(t, t, t)
    assert bounds.prior_until is not None and bounds.prior_until < t
    assert bounds.prior_after == pytest.approx(t - LONG_SPAN_S)


def test_a_quiet_step_dates_the_episode_only_after_a_day_of_quiet() -> None:
    """Alarms closer than a day are one episode (review of #96).

    A weak cooling loss closes overnight and reopens on the next ramp; dating
    the reopened alarm by the quiet night would put the first one in the day
    the aging branch reads.
    """
    origin, alarmed_at = 10_000.0, 50_000.0
    # Never alarmed: every quiet step is the newest origin.
    assert episode_origin(60_000.0, False, origin, None) == 60_000.0
    # Quiet, but less than a day after the last alarm: still the same episode.
    night = alarmed_at + LONG_SPAN_S - 60.0
    assert episode_origin(night, False, origin, alarmed_at) == origin
    # A full day of quiet closes it, and the next quiet step dates the next one.
    day_later = alarmed_at + LONG_SPAN_S
    assert episode_origin(day_later, False, origin, alarmed_at) == day_later
    # An alarmed step keeps the origin it was given.
    assert episode_origin(night, True, origin, alarmed_at) == origin


def test_an_alarm_with_no_known_start_does_not_claim_aging() -> None:
    """No origin while alarmed leaves the aging branch off, instead of a guess.

    Anchoring the episode on the step itself was tried (review of #96, round
    3) and puts the episode's own hours of alarm in the day before it (round
    4). With dates carried across resets and backfilled on migration, this is
    only reachable when the revision's log has no quiet step at all.
    """
    assert episode_origin(70_000.0, True, None, None) is None
    assert episode_origin(70_000.0, True, None, 69_940.0) is None
    # Nor is it dated by its first quiet step: it stays undated for a day
    # after its last alarm, and only then does a quiet step start a new one.
    assert episode_origin(70_060.0, False, None, 70_000.0) is None
    assert episode_origin(70_000.0 + LONG_SPAN_S - 60.0, False, None, 70_000.0) is None
    assert episode_origin(70_000.0 + LONG_SPAN_S, False, None, 70_000.0) == (70_000.0 + LONG_SPAN_S)


# ---- the route: windows out of SQLite, persistence and replay ---------------


def _sample_at(t: float, *, oil_bias_k: float = 0.0, load: float | None = None) -> dict[str, Any]:
    """A sample the nominal twin predicts exactly, biased on the oil channel only."""
    k_load = SAMPLE["I_load"] if load is None else load
    oil, gradient = model.steady_state(model.NOMINAL, k_load, 298.15)
    return {
        **SAMPLE,
        "t": t,
        "I_load": k_load,
        "theta_oil_meas": float(oil) - 273.15 + oil_bias_k,
        "theta_hs_meas": float(oil + gradient) - 273.15,
    }


def _revision(store: TwinStore) -> int:
    """The active model revision: what the windows are restricted to."""
    return store.load_model("default").revision


def _post_biased(t: float, **kwargs: float) -> dict[str, Any]:
    response = client.post("/twin/step", json=_sample_at(t, **kwargs))
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


def _post_both(t: float, *, bias_k: float, load: float) -> dict[str, Any]:
    """A sample biased on both channels: a drift of the plant, not of a sensor."""
    sample = _sample_at(t, load=load)
    sample["theta_oil_meas"] += bias_k
    sample["theta_hs_meas"] += bias_k
    response = client.post("/twin/step", json=sample)
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


def test_a_step_before_the_detector_is_ready_has_no_hypothesis(
    fresh_twin_store: TwinStore,
) -> None:
    _activate_fit(fresh_twin_store)
    body = client.post("/twin/step", json=_sample_at(float(SAMPLE["t"]))).json()
    assert not body["detection_eligible"]
    assert body["fault_hypothesis"] is None


def test_a_bias_on_the_oil_channel_alone_is_diagnosed_as_a_sensor(
    fresh_twin_store: TwinStore,
) -> None:
    ready_t = _settle(fresh_twin_store)
    seen = []
    for i in range(1, BIASED_SAMPLES):
        seen.append(_post_biased(ready_t + 60 * i, oil_bias_k=OIL_BIAS_K))
    alarmed = [body for body in seen if body["alarm"] != "none"]
    assert alarmed, "the bias has to raise the alarm for a hypothesis to exist"
    # 2 K on one channel at sigma = 0.3 K: the route reads the asymmetry out
    # of the window it rebuilt from SQLite, not out of this step alone.
    assert all(body["fault_hypothesis"] == "sensor_bias" for body in alarmed)
    # And a quiet step before the alarm carries no hypothesis at all.
    assert seen[0]["alarm"] == "none" and seen[0]["fault_hypothesis"] is None


def test_the_hypothesis_is_the_one_the_log_line_blames(
    fresh_twin_store: TwinStore, caplog: pytest.LogCaptureFixture
) -> None:
    ready_t = _settle(fresh_twin_store)
    with caplog.at_level(logging.WARNING, logger="twin.alarm"):
        for i in range(1, BIASED_SAMPLES):
            _post_biased(ready_t + 60 * i, oil_bias_k=OIL_BIAS_K)
    records = [r for r in caplog.records if r.message == "alarm_transition"]
    assert [r.__dict__["fault_hypothesis"] for r in records] == ["sensor_bias"]


def test_a_replayed_step_repeats_the_hypothesis_it_recorded(
    fresh_twin_store: TwinStore,
) -> None:
    ready_t = _settle(fresh_twin_store)
    last_t = ready_t
    for i in range(1, BIASED_SAMPLES):
        last_t = ready_t + 60 * i
        body = _post_biased(last_t, oil_bias_k=OIL_BIAS_K)
    assert body["fault_hypothesis"] == "sensor_bias"
    # Byte-identical replay: the stored hypothesis, not a fresh classification
    # of a window that has since moved on.
    assert _post_biased(last_t, oil_bias_k=OIL_BIAS_K) == body
    saved = fresh_twin_store.load_cusum("default", last_t, _revision(fresh_twin_store))
    assert saved is not None and saved.hypothesis is FaultHypothesis.sensor_bias


def test_an_overload_with_evidence_is_reported_as_one(fresh_twin_store: TwinStore) -> None:
    overload = DEFAULT_CONFIG.overload_on + 0.05
    # Settled *at* the overload, so the load alone is off-nominal; then a
    # symmetric drift on both channels, which on its own would read as
    # `cooling_loss`. Above rated load the overload is the better answer: the
    # twin is extrapolating a model fitted at K <= 1.
    ready_t = _settle(fresh_twin_store, load=overload)
    quiet = _post_biased(ready_t + 60, load=overload)
    assert quiet["detection_eligible"]
    # No evidence yet, so no hypothesis — the DoD of #26, overload included.
    assert (quiet["alarm"], quiet["fault_hypothesis"]) == ("none", None)
    for i in range(2, BIASED_SAMPLES + 1):
        body = _post_both(ready_t + 60 * i, bias_k=OIL_BIAS_K, load=overload)
    assert body["alarm"] != "none"
    assert body["fault_hypothesis"] == "overload"
    # The peak is held for the load window, so the hypothesis survives the
    # load coming back down — a cyclic overload is one fault, not one per peak.
    back_down = _post_both(ready_t + 60 * (BIASED_SAMPLES + 1), bias_k=OIL_BIAS_K, load=1.0)
    assert back_down["fault_hypothesis"] == "overload"


def test_the_window_stops_at_a_gap_that_reset_the_detector(
    fresh_twin_store: TwinStore,
) -> None:
    """A gap discards the evidence, and with it the episode the window describes."""
    ready_t = _settle(fresh_twin_store)
    for i in range(1, BIASED_SAMPLES):
        last_t = ready_t + 60 * i
        body = _post_biased(last_t, oil_bias_k=OIL_BIAS_K)
    assert body["fault_hypothesis"] == "sensor_bias"
    # Past the settling gap the detector restarts: no scores, so no hypothesis.
    after_gap = _post_biased(last_t + 31 * 60.0, oil_bias_k=OIL_BIAS_K)
    assert not after_gap["detection_eligible"]
    assert after_gap["fault_hypothesis"] is None


def test_a_step_sees_only_its_own_session(fresh_twin_store: TwinStore) -> None:
    """The windows are per session: a neighbour's residuals are not evidence."""
    ready_t = _settle(fresh_twin_store)
    other = {**_sample_at(ready_t + 60, oil_bias_k=OIL_BIAS_K), "session_id": "neighbour"}
    assert client.post("/twin/step", json=other).status_code == 200
    body = _post_biased(ready_t + 60)
    assert body["alarm"] == "none" and body["fault_hypothesis"] is None
    window = fresh_twin_store.residual_window(
        "default", _revision(fresh_twin_store), ready_t - LONG_SPAN_S, ready_t + 60
    )
    assert window.n > 0
    assert abs(window.bias_oil) < 1.0


def test_peak_load_and_residual_window_ignore_the_other_revision(
    fresh_twin_store: TwinStore,
) -> None:
    ready_t = _settle(fresh_twin_store)
    _post_biased(ready_t + 60, oil_bias_k=OIL_BIAS_K)
    assert fresh_twin_store.peak_load("default", ready_t - LONG_SPAN_S, ready_t + 60) == (
        pytest.approx(SAMPLE["I_load"])
    )
    # The next revision has no steps with a band yet, so its window is empty
    # rather than borrowing the active model's residuals.
    empty = fresh_twin_store.residual_window(
        "default", _revision(fresh_twin_store) + 1, ready_t - LONG_SPAN_S, ready_t + 60
    )
    assert empty == ResidualWindow(0, 0.0, 0.0)
    assert fresh_twin_store.peak_load("default", ready_t + 120, ready_t + 180) is None


def test_the_origins_are_carried_forward_on_every_step(
    fresh_twin_store: TwinStore,
) -> None:
    """The two window origins are kept per step, not searched for after the fact."""
    ready_t = _settle(fresh_twin_store)
    revision = _revision(fresh_twin_store)
    settled = fresh_twin_store.load_cusum("default", ready_t, revision)
    # The settled step scored zero and was not alarmed, so it dates both.
    assert settled is not None
    assert settled.rise_since == pytest.approx(ready_t)
    assert settled.episode_since == pytest.approx(ready_t)
    for i in range(1, BIASED_SAMPLES):
        last_t = ready_t + 60 * i
        body = _post_biased(last_t, oil_bias_k=OIL_BIAS_K)
    assert body["alarm"] != "none"
    alarmed = fresh_twin_store.load_cusum("default", last_t, revision)
    assert alarmed is not None
    # The bias is 6.7 sigma, so the score has climbed on every step since the
    # settled one: one unbroken run, and an episode dated by the last quiet step.
    assert alarmed.rise_since == pytest.approx(ready_t)
    assert alarmed.episode_since is not None
    assert alarmed.episode_since < last_t


def test_a_gap_that_reset_the_detector_also_resets_the_window(
    fresh_twin_store: TwinStore,
) -> None:
    """Residuals the detector threw away must not come back as a diagnosis.

    A gap wider than the reset gap discards the accumulators, so the run of
    evidence they were accumulated over is over too. Without that, the window
    reached back across the gap and read a one-sided bias from before it —
    diagnosing `sensor_bias` out of samples the detector had already
    discarded (found in review of #96). Here the oil channel is biased before
    the gap and both channels drift together after it, which is the plant.
    """
    ready_t = _settle(fresh_twin_store)
    for i in range(1, BIASED_SAMPLES):
        last_t = ready_t + 60 * i
        body = _post_biased(last_t, oil_bias_k=OIL_BIAS_K)
    assert body["fault_hypothesis"] == "sensor_bias"
    # 180 s is past the reset gap (120 s) and well inside the settling gap, so
    # the detector keeps scoring but starts its evidence over.
    gap_t = last_t + 180.0
    after = _post_both(gap_t, bias_k=0.3, load=float(SAMPLE["I_load"]))
    assert after["detection_eligible"]
    restarted = fresh_twin_store.load_cusum("default", gap_t, _revision(fresh_twin_store))
    # The run restarts at the gap: dated by the step right before it, so its
    # window holds the first step after the gap and nothing from before.
    assert restarted is not None and restarted.rise_since == pytest.approx(last_t)
    for i in range(1, 28):
        body = _post_both(gap_t + 60 * i, bias_k=0.3, load=float(SAMPLE["I_load"]))
    assert body["fault_hypothesis"] != "sensor_bias"


def test_the_windows_read_only_what_the_detector_scored(fresh_twin_store: TwinStore) -> None:
    """The settling grace has a band but no score, and stays out of every window.

    A band is recorded from activation on; the detector scores only after the
    grace. An F-002 injected inside the grace put its own residual into the
    day before its episode and read `aging` in 20 of 20 seeds (review of #96).
    """
    ready_t = _settle(fresh_twin_store)
    revision = _revision(fresh_twin_store)
    start = float(SAMPLE["t"]) - 1.0
    with_band = fresh_twin_store._conn.execute(
        "SELECT count(*) FROM step_sigmas WHERE session_id = ? AND revision = ? AND t > ?",
        ("default", revision, start),
    ).fetchone()[0]
    assert with_band > 1, "the grace has to record a band for this to test anything"
    # Only the step that ended the grace was scored.
    window = fresh_twin_store.residual_window("default", revision, start, ready_t)
    assert window.n == 1


def test_a_quiet_night_inside_an_episode_keeps_its_origin(
    fresh_twin_store: TwinStore,
) -> None:
    """The alarm closes, and the quiet steps after it still date the episode."""
    ready_t = _settle(fresh_twin_store)
    revision = _revision(fresh_twin_store)
    for i in range(1, BIASED_SAMPLES):
        last_t = ready_t + 60 * i
        body = _post_biased(last_t, oil_bias_k=OIL_BIAS_K)
    assert body["alarm"] != "none"
    alarmed = fresh_twin_store.load_cusum("default", last_t, revision)
    assert alarmed is not None and alarmed.episode_since is not None
    assert alarmed.last_alarmed == pytest.approx(last_t)
    t = last_t
    for _ in range(200):
        t += 60.0
        if _post_biased(t)["alarm"] == "none":
            break
    else:
        pytest.fail("the alarm never released on an unbiased plant")
    quiet = fresh_twin_store.load_cusum("default", t, revision)
    assert quiet is not None
    # Closed minutes ago, so a reopening would be the same fault: the origin
    # stays before the first alarm, and the last alarmed step is remembered.
    assert quiet.episode_since == pytest.approx(alarmed.episode_since)
    assert quiet.last_alarmed is not None and quiet.last_alarmed < t
    assert quiet.hypothesis is None


def test_a_replay_that_turns_into_an_alarm_is_classified(
    fresh_twin_store: TwinStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recorded `none` replayed under a lower h does not come back unexplained.

    One biased sample scores about 6.2, below h = 12: recorded as `none` with no
    hypothesis. Restarted with h = 5, a retry of that step derives `warning`
    from the same score, and repeating the recorded `None` next to it would be
    an answer the live route never gives (review of #96).
    """
    ready_t = _settle(fresh_twin_store)
    t = ready_t + 60.0
    body = _post_biased(t, oil_bias_k=OIL_BIAS_K)
    assert (body["alarm"], body["fault_hypothesis"]) == ("none", None)
    monkeypatch.setattr(twin.api, "alarm_config", AlarmConfig(h=5.0))
    replayed = _post_biased(t, oil_bias_k=OIL_BIAS_K)
    assert replayed["alarm"] != "none"
    assert replayed["cusum_pos"] == body["cusum_pos"]
    # The same answer the live route gives to the next step under h = 5.
    assert replayed["fault_hypothesis"] == "sensor_bias"
    live = _post_biased(t + 60.0, oil_bias_k=OIL_BIAS_K)
    assert live["fault_hypothesis"] == replayed["fault_hypothesis"]


LOAD = float(SAMPLE["I_load"])


def _episode(store: TwinStore, t: float) -> float | None:
    saved = store.load_cusum("default", t, _revision(store))
    assert saved is not None
    return saved.episode_since


def test_an_alarm_that_closes_and_reopens_is_not_read_as_aging(
    fresh_twin_store: TwinStore,
) -> None:
    """Through the route, not the offline battery: the defect an operator sees.

    A day of scored steps, an episode on both channels that closes on its
    own, and the fault back minutes later. The reopened alarm is the same
    episode, so the day before it is the quiet one before the first alarm; read
    from the quiet steps between the two, it held the first episode and was
    named `aging` (review of #96).
    """
    t = _settle(fresh_twin_store)
    for _ in range(400):
        t += 60.0
        _post_biased(t)
    for _ in range(200):
        t += 60.0
        body = _post_both(t, bias_k=0.3, load=LOAD)
    assert body["alarm"] != "none"
    origin = _episode(fresh_twin_store, t)
    for _ in range(600):
        t += 60.0
        if _post_biased(t)["alarm"] == "none":
            break
    else:
        pytest.fail("the first episode never closed")
    for _ in range(5):
        t += 60.0
        _post_biased(t)
    assert _episode(fresh_twin_store, t) == pytest.approx(origin)
    for _ in range(10):
        t += 60.0
        body = _post_both(t, bias_k=OIL_BIAS_K, load=LOAD)
        if body["alarm"] != "none":
            break
    assert body["alarm"] != "none"
    assert body["fault_hypothesis"] == "cooling_loss"
    assert _episode(fresh_twin_store, t) == pytest.approx(origin)


def test_a_gap_inside_an_episode_keeps_its_start(fresh_twin_store: TwinStore) -> None:
    """A reset discards the scores, not the date of the episode they were in.

    Before, the first quiet step after the gap dated a new episode, and a fault
    that reopened minutes later read its own hours of alarm as the day before:
    `aging` (review of #96).
    """
    t = _settle(fresh_twin_store)
    for _ in range(760):
        t += 60.0
        body = _post_both(t, bias_k=0.3, load=LOAD)
    assert body["alarm"] != "none"
    origin = _episode(fresh_twin_store, t)
    # Past the reset gap: the accumulators restart and the alarm drops.
    t += 180.0
    after = _post_biased(t)
    assert after["detection_eligible"] and after["alarm"] == "none"
    for _ in range(10):
        t += 60.0
        _post_biased(t)
    assert _episode(fresh_twin_store, t) == pytest.approx(origin)
    for _ in range(10):
        t += 60.0
        body = _post_both(t, bias_k=OIL_BIAS_K, load=LOAD)
        if body["alarm"] != "none":
            break
    assert body["alarm"] != "none"
    assert body["fault_hypothesis"] == "cooling_loss"


def test_a_day_of_quiet_closes_the_episode(fresh_twin_store: TwinStore) -> None:
    """After `LONG_SPAN_S` with no alarm, the next quiet step dates a new one."""
    t = _settle(fresh_twin_store)
    for _ in range(BIASED_SAMPLES):
        t += 60.0
        body = _post_biased(t, oil_bias_k=OIL_BIAS_K)
    assert body["alarm"] != "none"
    alarmed_at = t
    origin = _episode(fresh_twin_store, t)
    # Less than a day later, across a gap that restarts the detector: the same
    # episode still.
    t = alarmed_at + LONG_SPAN_S - 3600.0
    _post_biased(t)
    assert _episode(fresh_twin_store, t) == pytest.approx(origin)
    # A full day after the last alarm: closed, and this step is the new start.
    t = alarmed_at + LONG_SPAN_S + 60.0
    _post_biased(t)
    assert _episode(fresh_twin_store, t) == pytest.approx(t)


def test_migration_dates_the_open_episode_from_the_alarm_history(tmp_path: Path) -> None:
    """A database from before `alarmed_t` does not read "never alarmed".

    Upgraded between two alarms of one fault, a NULL `alarmed_t` let the next
    quiet step start a new episode (review of #96). The migration fills the
    latest row of each session from the `alarm` column, which 0.13 already
    wrote, and an `episode_t` that was never carried as well.
    """
    path = tmp_path / "twin.sqlite"
    store = TwinStore(path)
    twin.api.store = store
    try:
        t = _settle(store)
        for _ in range(BIASED_SAMPLES):
            t += 60.0
            _post_biased(t, oil_bias_k=OIL_BIAS_K)
        for _ in range(600):
            alarmed_at = t
            t += 60.0
            if _post_biased(t)["alarm"] == "none":
                break
        t += 60.0
        _post_biased(t)
        expected = store.load_cusum("default", t, _revision(store))
    finally:
        store.close()
    assert expected is not None and expected.episode_since is not None
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("ALTER TABLE step_cusum DROP COLUMN alarmed_t")
        conn.execute("UPDATE step_cusum SET episode_t = NULL")
    reopened = TwinStore(path)
    try:
        migrated = reopened.load_cusum("default", t, _revision(reopened))
    finally:
        reopened.close()
    assert migrated is not None
    assert migrated.last_alarmed == pytest.approx(alarmed_at)
    assert migrated.episode_since == pytest.approx(expected.episode_since)


def test_a_held_overload_does_not_outlive_the_load() -> None:
    """The hold keeps answers read from the residual, not one read from the load."""
    short = ResidualWindow(3, 3.0, 3.0)
    assert classify(short, QUIET, 0.80, True, held=FaultHypothesis.overload) is (
        FaultHypothesis.cooling_loss
    )
    # Every other held answer is still kept over a short window.
    assert classify(short, QUIET, 0.80, True, held=FaultHypothesis.sensor_bias) is (
        FaultHypothesis.sensor_bias
    )


def test_the_first_step_after_a_gap_is_in_its_own_rise_window(
    fresh_twin_store: TwinStore,
) -> None:
    """One loud sample right after a reset is read, not skipped (review of #96).

    4 K on the oil channel is 13 sigma: one sample crosses h on fresh
    accumulators. Its own rise window was empty, the tree fell through to
    `cooling_loss`, and the hold kept that for ten steps.
    """
    t = _settle(fresh_twin_store)
    for _ in range(5):
        t += 60.0
        _post_biased(t)
    t += 180.0
    body = _post_biased(t, oil_bias_k=4.0)
    assert body["alarm"] != "none"
    assert body["fault_hypothesis"] == "sensor_bias"


def test_a_changed_threshold_drops_the_hypothesis_with_the_alarm(
    fresh_twin_store: TwinStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hypothesis explained an alarm; under an `h` that dropped it, it is not held."""
    monkeypatch.setattr(twin.api, "alarm_config", AlarmConfig(h=5.0))
    t = _settle(fresh_twin_store)
    # 3 sigma on both channels: a two-step rise to h = 5, read as the plant.
    for _ in range(5):
        t += 60.0
        body = _post_both(t, bias_k=0.9, load=LOAD)
        if body["alarm"] != "none":
            break
    assert body["fault_hypothesis"] == "cooling_loss"
    # Under h = 12 the alarm is dropped, the scores are not: the next steps
    # continue the same short rise, where the hold would have kept the old
    # answer over a window that now reads one channel alone.
    monkeypatch.setattr(twin.api, "alarm_config", AlarmConfig(h=12.0))
    for _ in range(5):
        t += 60.0
        body = _post_biased(t, oil_bias_k=4.0)
        if body["alarm"] != "none":
            break
    assert body["alarm"] != "none"
    assert body["fault_hypothesis"] == "sensor_bias"
