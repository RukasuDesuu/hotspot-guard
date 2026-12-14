"""GET /twin/state (tarefa 2.5)."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

import twin.api
from twin import life, model
from twin.detect import CusumConfig, CusumState
from twin.storage import TwinStore

client = TestClient(twin.api.app)

SAMPLE = {
    "t": 60.0,
    "I_load": 0.8,
    "theta_amb": 25.0,
    "theta_oil_meas": 68.4,
    "theta_hs_meas": 84.2,
}


def _state(**query: str) -> Any:
    return client.get("/twin/state", params=query)


def test_state_reports_nameplate_params_and_placeholder_intervals() -> None:
    client.post("/twin/step", json=SAMPLE)
    body = _state().json()
    # The exact key set is the contract: a new or renamed key needs a bump.
    assert set(body) == {
        "session_id",
        "t",
        "params",
        "confidence_95",
        "life_consumed_h",
        "qualification",
        "candidate",
        "detection_eligible",
        "sigma_residual_oil_k",
        "sigma_residual_hs_k",
    }
    assert body["qualification"] == {
        "status": "unidentified",
        "revision": 0,
        "trial_id": None,
        "rejected_parameters": [],
    }
    assert body["candidate"] is None and not body["detection_eligible"]
    assert body["session_id"] == "default"
    assert body["t"] == 60.0
    assert body["params"] == {
        "tau_o_s": 9000.0,
        "tau_w_s": 420.0,
        "dtheta_or_k": 55.0,
        "dtheta_hr_k": 23.0,
        "r_ratio": 6.0,
        "x_exp": 0.8,
        "y_exp": 1.3,
    }
    # Only the four parameters Fase 3 identifies get an interval (spec §7);
    # until then they are null rather than absent, so the shape is final now.
    assert body["confidence_95"] == {
        "tau_o_s": None,
        "tau_w_s": None,
        "dtheta_or_k": None,
        "dtheta_hr_k": None,
    }


def test_state_reports_accumulated_life_in_hours(fresh_twin_store: TwinStore) -> None:
    client.post("/twin/step", json=SAMPLE)
    # Tarefa 2.4 is what accumulates life; seed it so the conversion shows.
    sample, state = fresh_twin_store.load_step("default", 60.0) or pytest.fail("no step")
    fresh_twin_store.commit(
        "default", replace(sample, t=120.0), replace(state, t=120.0, life_consumed_s=5400.0), 60.0
    )
    body = _state().json()
    assert (body["t"], body["life_consumed_h"]) == (120.0, 1.5)


def test_state_is_per_session() -> None:
    client.post("/twin/step", json={**SAMPLE, "session_id": "plant-a"})
    client.post("/twin/step", json={**SAMPLE, "t": 300.0, "session_id": "plant-b"})
    assert _state(session_id="plant-a").json()["t"] == 60.0
    assert _state(session_id="plant-b").json()["t"] == 300.0


def test_session_without_samples_still_reports_params() -> None:
    # Fase 3 compares fits against nameplate before the plant runs; only t
    # depends on there being a sample.
    response = _state(session_id="never-posted")
    assert response.status_code == 200
    body = response.json()
    assert (body["session_id"], body["t"], body["life_consumed_h"]) == ("never-posted", None, 0.0)
    assert body["params"]["tau_o_s"] == 9000.0
    assert body["confidence_95"]["tau_o_s"] is None


def test_openapi_marks_every_key_required() -> None:
    # The schema is what a consumer reads; the key set must not rest on the
    # test above alone. TwinParams has nameplate defaults on every field.
    schemas = twin.api.app.openapi()["components"]["schemas"]
    assert set(schemas["StateResponse"]["required"]) == {
        "session_id",
        "t",
        "params",
        "confidence_95",
        "life_consumed_h",
        "qualification",
        "candidate",
        "detection_eligible",
        "sigma_residual_oil_k",
        "sigma_residual_hs_k",
    }
    assert set(schemas["TwinParams"]["required"]) == {
        "tau_o_s",
        "tau_w_s",
        "dtheta_or_k",
        "dtheta_hr_k",
        "r_ratio",
        "x_exp",
        "y_exp",
    }
    assert len(schemas["Confidence95"]["required"]) == 4


@pytest.mark.parametrize("bad", ["", "x" * 65])
def test_bad_session_id_is_rejected(bad: str) -> None:
    assert _state(session_id=bad).status_code == 422


def complete_fit(store: TwinStore, tau_o_s: float, *, covariance: str | None = None) -> int:
    trial, _ = store.begin_trial("default", 7, 1000, 100)
    values: dict[str, float | str] = {
        "status": "succeeded",
        "rms_k": 0.3,
        "condition_jtj": 1e6,
    }
    for name in ("tau_o_s", "tau_w_s", "dtheta_or_k", "dtheta_hr_k"):
        values[name] = tau_o_s if name == "tau_o_s" else getattr(model.NOMINAL, name)
        values[f"ci95_{name}"] = 1.0
    if covariance is not None:
        values["covariance_json"] = covariance
    store.update_trial(trial, **values)
    return trial


def test_steps_use_the_active_fit_and_preserve_life(fresh_twin_store: TwinStore) -> None:
    client.post("/twin/step", json=SAMPLE)
    client.post("/twin/step", json={**SAMPLE, "t": 120.0})
    before = fresh_twin_store.load("default")
    assert before is not None and before.life_consumed_s > 0
    complete_fit(fresh_twin_store, 9500.0)
    assert fresh_twin_store.load("default") == before
    response = client.post("/twin/step", json={**SAMPLE, "t": 180.0, "I_load": 1.2}).json()
    params = replace(model.NOMINAL, tau_o_s=9500.0)
    y0 = np.array([before.theta_oil, before.delta_theta_hs])
    y = model.step(y0, params, 1.0, 298.15, 60.0)
    nominal = model.step(y0, model.NOMINAL, 1.0, 298.15, 60.0)
    assert abs(y[0] - nominal[0]) > 0.001
    assert response["theta_oil_pred"] == pytest.approx(y[0] - 273.15, abs=1e-8)
    assert not response["detection_eligible"]
    assert _state().json()["params"]["tau_o_s"] == 9500.0
    after = fresh_twin_store.load("default")
    increment = life.life_increment_s(float(y0.sum()), float(y.sum()), 60.0)
    assert after is not None
    assert after.life_consumed_s == pytest.approx(before.life_consumed_s + increment)


def test_activation_racing_a_step_is_refused_and_retry_uses_the_fit(
    fresh_twin_store: TwinStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.post("/twin/step", json=SAMPLE)
    advance = twin.api._advance

    def activate_during_step(*args: Any, **kwargs: Any) -> Any:
        result = advance(*args, **kwargs)
        complete_fit(fresh_twin_store, 9500.0)
        return result

    monkeypatch.setattr(twin.api, "_advance", activate_during_step)
    assert client.post("/twin/step", json={**SAMPLE, "t": 120.0}).status_code == 503
    assert fresh_twin_store.step_count("default") == 1
    monkeypatch.setattr(twin.api, "_advance", advance)
    retried = client.post("/twin/step", json={**SAMPLE, "t": 120.0})
    assert retried.status_code == 200 and not retried.json()["detection_eligible"]


def test_rejected_candidate_and_active_model_remain_distinct_after_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "state.db"
    with TwinStore(path) as store:
        monkeypatch.setattr(twin.api, "store", store)
        client.post("/twin/step", json=SAMPLE)
        complete_fit(store, 9500.0)
        rejected = complete_fit(store, 11000.0)
    with TwinStore(path) as reopened:
        monkeypatch.setattr(twin.api, "store", reopened)
        state = _state().json()
        assert state["params"]["tau_o_s"] == 9500.0
        assert state["candidate"]["trial_id"] == rejected
        assert state["candidate"]["params"]["tau_o_s"] == 11000.0
        assert state["qualification"]["status"] == "rejected"
        assert not state["detection_eligible"]


def test_openapi_exposes_qualification_and_eligibility() -> None:
    schema = twin.api.app.openapi()
    assert schema["info"]["version"] == "0.15.1"
    for name, required in {
        "StepResponse": {
            "detection_eligible",
            "fault_hypothesis",
            "sigma_residual_oil_k",
            "sigma_residual_hs_k",
        },
        "IdentifyResponse": {"qualification", "activated", "confidence_simultaneous_95"},
        "QualificationResponse": {"status", "revision", "trial_id", "rejected_parameters"},
    }.items():
        assert required <= set(schema["components"]["schemas"][name]["required"])


SIGMAS = ("sigma_residual_oil_k", "sigma_residual_hs_k")


def _sigmas(body: dict[str, Any]) -> tuple[float | None, ...]:
    return tuple(body[key] for key in SIGMAS)


def test_uncertainty_survives_restart_and_replays_its_original_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "state.db"
    covariance = json.dumps(np.diag([200.0**2, 20.0**2, 1.0, 2.0]).tolist())
    sample = {**SAMPLE, "I_load": 1.0}
    with TwinStore(path) as store:
        monkeypatch.setattr(twin.api, "store", store)
        complete_fit(store, 9500.0, covariance=covariance)
        assert _sigmas(_state().json()) == (None, None)
        first = client.post("/twin/step", json=sample)
        assert first.status_code == 200
        # twin_client reserves one byte of its 512-byte buffer for the terminator.
        assert len(first.content) < 512
        oil, hs = _sigmas(first.json())
        assert oil is not None and hs is not None and 0.3 < oil < hs
        assert _sigmas(_state().json()) == (oil, hs)
        other = client.post("/twin/step", json={**sample, "session_id": "other"})
        assert _sigmas(other.json()) == (None, None)
    with TwinStore(path) as reopened:
        monkeypatch.setattr(twin.api, "store", reopened)
        second = client.post("/twin/step", json={**sample, "t": 120.0, "I_load": 0.4})
        assert second.status_code == 200
        oil_next, hs_next = _sigmas(second.json())
        assert oil_next is not None and hs_next is not None
        assert 0.9 * oil < oil_next < oil
        assert 0.9 * hs < hs_next < hs
        assert _sigmas(_state().json()) == _sigmas(second.json())
        assert client.post("/twin/step", json=sample).json() == first.json()

        trial, _ = reopened.begin_trial("default", 9, 1000, 100)
        assert _sigmas(_state().json()) == (None, None)
        held = client.post("/twin/step", json={**sample, "t": 150.0, "I_load": 0.4})
        assert _sigmas(held.json()) == (None, None)
        reopened.update_trial(trial, status="failed")
        complete_fit(reopened, 11000.0, covariance=covariance)
        assert _sigmas(_state().json()) == (None, None)
        replay = client.post("/twin/step", json=sample).json()
        assert _sigmas(replay) == (oil, hs) and not replay["detection_eligible"]

        complete_fit(reopened, 9200.0, covariance=covariance)
        assert _sigmas(_state().json()) == (None, None)
        # The new ensemble starts from the common activation state. Holding
        # the old input before the jump produces only one interval of spread.
        third = client.post(
            "/twin/step", json={**sample, "t": 180.0, "I_load": 1.5, "I_load_before": 0.4}
        )
        oil_new, hs_new = _sigmas(third.json())
        assert oil_new is not None and hs_new is not None
        assert 0.3 < oil_new < 0.5 and 0.3 < hs_new < 0.6


def test_legacy_database_keeps_the_qualified_model_without_assuming_covariance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "legacy.db"
    with TwinStore(path) as store:
        complete_fit(store, 9500.0)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("ALTER TABLE trials DROP COLUMN covariance_json")
    with TwinStore(path) as store:
        monkeypatch.setattr(twin.api, "store", store)
        response = client.post("/twin/step", json=SAMPLE).json()
        assert not response["detection_eligible"]
        assert _sigmas(response) == (None, None)
        assert _state().json()["params"]["tau_o_s"] == 9500.0


def test_exhausted_draw_budget_remains_unavailable_for_the_revision(
    fresh_twin_store: TwinStore,
) -> None:
    complete_fit(fresh_twin_store, 9500.0, covariance=json.dumps((np.eye(4) * 1e20).tolist()))
    for t in (60.0, 120.0):
        response = client.post("/twin/step", json={**SAMPLE, "t": t})
        assert response.status_code == 200
        assert _sigmas(response.json()) == (None, None)
        assert not response.json()["detection_eligible"]
    assert _sigmas(_state().json()) == (None, None)


def test_state_has_one_revision_even_if_a_trial_starts_mid_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "snapshot.db"
    with TwinStore(path) as store, TwinStore(path) as other:
        monkeypatch.setattr(twin.api, "store", store)
        complete_fit(store, 9500.0, covariance=json.dumps(np.eye(4).tolist()))
        _post_contiguous(SAMPLE["t"], 48_000.0, SAMPLE)
        before = client.post("/twin/step", json={**SAMPLE, "t": 48_000.0}).json()
        load_model = store.load_model

        def start_trial_after_model_read(session_id: str) -> twin.api.SessionModel:
            result = load_model(session_id)
            other.begin_trial(session_id, 17, 1000, 100)
            return result

        with monkeypatch.context() as patch:
            patch.setattr(store, "load_model", start_trial_after_model_read)
            snapshot = _state().json()
        assert snapshot["detection_eligible"]
        assert _sigmas(snapshot) == _sigmas(before)
        assert not _state().json()["detection_eligible"]


READY_T = SAMPLE["t"] + 5 * model.NOMINAL.tau_o_s
ZERO_COVARIANCE = json.dumps(np.zeros((4, 4)).tolist())


def _nominal_sample(t: float, *, biased: bool = False) -> dict[str, float]:
    oil, gradient = model.steady_state(model.NOMINAL, SAMPLE["I_load"], 298.15)
    return {
        **SAMPLE,
        "t": t,
        "theta_oil_meas": float(oil) - 273.15 + (0.6 if biased else 0.0),
        "theta_hs_meas": float(oil + gradient) - 273.15 - (0.6 if biased else 0.0),
    }


def _post_sample(t: float, *, biased: bool = False) -> dict[str, Any]:
    response = client.post("/twin/step", json=_nominal_sample(t, biased=biased))
    assert response.status_code == 200
    return response.json()


def _counts(body: dict[str, Any]) -> tuple[float, float]:
    return body["cusum_pos"], body["cusum_neg"]


def _post_contiguous(start: float, stop: float, sample: dict[str, float] | None = None) -> None:
    payload = _nominal_sample(start) if sample is None else sample
    for t in range(int(start), int(stop), 120):
        twin.api.twin_step(twin.api.StepRequest(**{**payload, "t": t}))


def test_hidden_load_peak_suspends_cusum_until_the_twin_settles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "gap.db"
    gap_end = READY_T + 7 * 3600
    recovered_t = gap_end + 5 * model.NOMINAL.tau_o_s
    params = model.NOMINAL
    ambient = 298.15
    load = SAMPLE["I_load"]
    initial = model.steady_state(params, load, ambient)
    peak = model.step(initial, params, 1.2, ambient, 6 * 3600)
    after_peak = model.step(peak, params, load, ambient, 3600)

    def post(t: float, temperatures: model.FloatArray) -> dict[str, Any]:
        response = client.post(
            "/twin/step",
            json={
                **SAMPLE,
                "t": t,
                "theta_oil_meas": float(temperatures[0]) - 273.15,
                "theta_hs_meas": float(temperatures.sum()) - 273.15,
            },
        )
        assert response.status_code == 200
        return response.json()

    with TwinStore(path) as store:
        monkeypatch.setattr(twin.api, "store", store)
        complete_fit(store, params.tau_o_s, covariance=ZERO_COVARIANCE)
        _post_contiguous(SAMPLE["t"], READY_T)
        before = _post_sample(READY_T)
        assert before["detection_eligible"] and _counts(before) == (0.0, 0.0)

        missed_peak = post(gap_end, after_peak)
        assert missed_peak["residual_oil"] > 5.0
        assert missed_peak["life_consumed_h"] > before["life_consumed_h"]
        assert (missed_peak["detection_eligible"], _counts(missed_peak)) == (False, (0.0, 0.0))

    with TwinStore(path) as reopened:
        monkeypatch.setattr(twin.api, "store", reopened)
        assert not _state().json()["detection_eligible"]
        plant = after_peak
        prev_t = gap_end
        for t in (*range(int(gap_end + 120), int(recovered_t), 120), recovered_t - 60):
            plant = model.step(plant, params, load, ambient, t - prev_t)
            held = post(t, plant)
            assert (held["detection_eligible"], _counts(held)) == (False, (0.0, 0.0))
            prev_t = t

        recovered = post(recovered_t, model.step(plant, params, load, ambient, 60))
        assert abs(recovered["residual_oil"]) < 0.15
        assert recovered["detection_eligible"] and _counts(recovered) == (0.0, 0.0)
        assert _state().json()["detection_eligible"]
        assert post(gap_end, after_peak) == missed_peak


def test_changing_k_on_restart_discards_persisted_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "changed-k.db"
    with TwinStore(path) as store:
        monkeypatch.setattr(twin.api, "store", store)
        monkeypatch.setattr(twin.api, "cusum_config", CusumConfig(k=0.5))
        complete_fit(store, model.NOMINAL.tau_o_s, covariance=ZERO_COVARIANCE)
        _post_contiguous(SAMPLE["t"], READY_T)
        _post_sample(READY_T, biased=True)
        old = _post_sample(READY_T + 60, biased=True)
        assert _counts(old) == pytest.approx((3.0, 3.0))

    with TwinStore(path) as reopened:
        monkeypatch.setattr(twin.api, "store", reopened)
        monkeypatch.setattr(twin.api, "cusum_config", CusumConfig(k=2.5))
        assert not _state().json()["detection_eligible"]
        current = _post_sample(READY_T + 120, biased=True)
        assert current["detection_eligible"] and _counts(current) == (0.0, 0.0)
        assert current["life_consumed_h"] > old["life_consumed_h"]
        assert _state().json()["detection_eligible"]
        assert _post_sample(READY_T + 60, biased=True) == {
            **old,
            "detection_eligible": False,
            "cusum_pos": 0.0,
            "cusum_neg": 0.0,
        }


def test_cusum_admits_the_first_sample_at_five_time_constants(
    fresh_twin_store: TwinStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(twin.api, "observation_sigmas", (0.3, 0.6))
    complete_fit(fresh_twin_store, model.NOMINAL.tau_o_s, covariance=ZERO_COVARIANCE)
    assert not _state().json()["detection_eligible"]
    for t in range(int(SAMPLE["t"]), int(READY_T), 60):
        held = _post_sample(t, biased=t == READY_T - 60)
        assert not held["detection_eligible"] and _counts(held) == (0.0, 0.0)
    assert not _state().json()["detection_eligible"]
    eligible = _post_sample(READY_T)
    assert eligible["detection_eligible"] and _counts(eligible) == (0.0, 0.0)
    assert _state().json()["detection_eligible"]
    first = _post_sample(READY_T + 60, biased=True)
    assert _counts(first) == pytest.approx((1.5, 0.5))
    assert first["alarm"] == "none" and first["fault_hypothesis"] is None
    # Catching up at simulated cadence keeps the two accumulators advancing.
    assert _counts(_post_sample(READY_T + 120, biased=True)) == pytest.approx((3.0, 1.0))
    held_replay = _post_sample(READY_T - 60, biased=True)
    assert held_replay == held


def test_cusum_restart_retry_gap_and_inactive_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "cusum.db"
    with TwinStore(path) as store:
        monkeypatch.setattr(twin.api, "store", store)
        complete_fit(store, model.NOMINAL.tau_o_s, covariance=ZERO_COVARIANCE)
        _post_contiguous(SAMPLE["t"], READY_T)
        first = _post_sample(READY_T, biased=True)
        assert _counts(first) == pytest.approx((1.5, 1.5))
    with TwinStore(path) as store:
        monkeypatch.setattr(twin.api, "store", store)
        assert _state().json()["detection_eligible"]
        assert _post_sample(READY_T, biased=True) == first
        assert client.post("/twin/step", json=_nominal_sample(READY_T)).status_code == 409
        assert _counts(_post_sample(READY_T + 120, biased=True)) == pytest.approx((3.0, 3.0))
        after_gap = _post_sample(READY_T + 241, biased=True)
        assert after_gap["detection_eligible"] and _counts(after_gap) == pytest.approx((1.5, 1.5))
        trial, _ = store.begin_trial("default", 17, 1000, 100)
        assert not _state().json()["detection_eligible"]
        assert _post_sample(READY_T, biased=True) == {
            **first,
            "detection_eligible": False,
            "cusum_pos": 0.0,
            "cusum_neg": 0.0,
        }
        held = _post_sample(READY_T + 301, biased=True)
        assert not held["detection_eligible"] and _counts(held) == (0.0, 0.0)
        store.update_trial(trial, status="failed")
        complete_fit(store, model.NOMINAL.tau_o_s, covariance=ZERO_COVARIANCE)
        new_revision = _post_sample(READY_T + 361, biased=True)
        assert not new_revision["detection_eligible"] and _counts(new_revision) == (0.0, 0.0)


@pytest.mark.parametrize(("gap_s", "eligible"), [(1800, True), (1801, False)])
def test_only_gaps_over_thirty_minutes_restart_settling(
    fresh_twin_store: TwinStore, gap_s: int, eligible: bool
) -> None:
    complete_fit(fresh_twin_store, model.NOMINAL.tau_o_s, covariance=ZERO_COVARIANCE)
    _post_contiguous(SAMPLE["t"], READY_T)
    assert _counts(_post_sample(READY_T, biased=True)) == pytest.approx((1.5, 1.5))
    resumed = _post_sample(READY_T + gap_s, biased=True)
    assert resumed["detection_eligible"] is eligible
    assert _state().json()["detection_eligible"] is eligible
    assert _counts(resumed) == pytest.approx((1.5, 1.5) if eligible else (0.0, 0.0))


def test_overlapping_retry_advances_cusum_once(
    fresh_twin_store: TwinStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    complete_fit(fresh_twin_store, model.NOMINAL.tau_o_s, covariance=ZERO_COVARIANCE)
    _post_contiguous(SAMPLE["t"], READY_T)
    before = fresh_twin_store.step_count("default")
    barrier = Barrier(2, timeout=10)
    advance = twin.api._advance

    def overlap(*args: Any, **kwargs: Any) -> Any:
        barrier.wait()
        return advance(*args, **kwargs)

    with monkeypatch.context() as patch, ThreadPoolExecutor(2) as pool:
        patch.setattr(twin.api, "_advance", overlap)
        original = pool.submit(_post_sample, READY_T, biased=True)
        retry = pool.submit(_post_sample, READY_T, biased=True)
        assert original.result() == retry.result()
        assert _counts(original.result()) == pytest.approx((1.5, 1.5))
    assert fresh_twin_store.step_count("default") == before + 1
    assert _counts(_post_sample(READY_T + 60, biased=True)) == pytest.approx((3.0, 3.0))


def test_old_band_rows_supply_warmup_origin_and_replay_with_zero_scores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "legacy-band.db"
    with TwinStore(path) as store:
        monkeypatch.setattr(twin.api, "store", store)
        complete_fit(store, model.NOMINAL.tau_o_s, covariance=ZERO_COVARIANCE)
        first = _post_sample(SAMPLE["t"], biased=True)
        _post_contiguous(SAMPLE["t"] + 120, READY_T)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DROP TABLE IF EXISTS step_cusum")
    with TwinStore(path) as store:
        monkeypatch.setattr(twin.api, "store", store)
        assert _post_sample(SAMPLE["t"], biased=True) == first
        assert not _state().json()["detection_eligible"]
        ready = _post_sample(READY_T, biased=True)
        assert ready["detection_eligible"] and _counts(ready) == pytest.approx((1.5, 1.5))


@pytest.mark.parametrize(("gap_s", "eligible"), [(180, True), (1801, False)])
def test_old_cusum_rows_without_k_recover_the_last_long_gap_from_telemetry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gap_s: int, eligible: bool
) -> None:
    path = tmp_path / "untagged-cusum.db"
    gap_end = READY_T + gap_s
    with TwinStore(path) as store:
        monkeypatch.setattr(twin.api, "store", store)
        complete_fit(store, model.NOMINAL.tau_o_s, covariance=ZERO_COVARIANCE)
        _post_contiguous(SAMPLE["t"], READY_T)
        _post_sample(READY_T, biased=True)
        after_gap = _post_sample(gap_end, biased=True)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("ALTER TABLE step_cusum DROP COLUMN k")
        conn.execute(
            "UPDATE step_cusum SET first_t = ?, oil_pos = 4, oil_neg = 0, hs_pos = 0, hs_neg = 4"
            " WHERE t = ?",
            (SAMPLE["t"], gap_end),
        )
    with TwinStore(path) as store:
        monkeypatch.setattr(twin.api, "store", store)
        assert not _state().json()["detection_eligible"]
        assert _post_sample(gap_end, biased=True) == {
            **after_gap,
            "detection_eligible": False,
            "cusum_pos": 0.0,
            "cusum_neg": 0.0,
        }
        continued = _post_sample(gap_end + 60, biased=True)
        assert continued["detection_eligible"] is eligible
        assert _counts(continued) == pytest.approx((1.5, 1.5) if eligible else (0.0, 0.0))


def test_nonfinite_hotspot_score_cannot_hide_behind_finite_oil_score(
    fresh_twin_store: TwinStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    complete_fit(fresh_twin_store, model.NOMINAL.tau_o_s, covariance=ZERO_COVARIANCE)
    _post_contiguous(SAMPLE["t"], READY_T)
    with monkeypatch.context() as patch:
        patch.setattr(
            CusumState, "advance", lambda *_: CusumState(oil_pos=1.0, hs_pos=float("nan"))
        )
        rejected = _post_sample(READY_T, biased=True)
    assert not rejected["detection_eligible"] and _counts(rejected) == (0.0, 0.0)
    assert _post_sample(READY_T, biased=True) == rejected
    assert _counts(_post_sample(READY_T + 60, biased=True)) == pytest.approx((1.5, 1.5))


def test_cusum_overflow_keeps_the_thermal_step_and_clears_evidence(
    fresh_twin_store: TwinStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(twin.api, "cusum_config", CusumConfig(k=1.0, h=1.0))
    complete_fit(fresh_twin_store, model.NOMINAL.tau_o_s, covariance=ZERO_COVARIANCE)
    _post_contiguous(SAMPLE["t"], READY_T)
    assert _counts(_post_sample(READY_T, biased=True)) == pytest.approx((1.0, 1.0))
    extreme = {**_nominal_sample(READY_T + 60), "theta_oil_meas": 1e308}
    response = client.post("/twin/step", json=extreme)
    assert response.status_code == 200
    body = response.json()
    assert body["residual_oil"] == 1e308
    assert not body["detection_eligible"] and _counts(body) == (0.0, 0.0)
    assert not _state().json()["detection_eligible"]
    assert client.post("/twin/step", json=extreme).json() == body
    assert _counts(_post_sample(READY_T + 120, biased=True)) == pytest.approx((1.0, 1.0))
