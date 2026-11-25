"""GET /twin/state (tarefa 2.5)."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

import twin.api
from twin import life, model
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


def complete_fit(store: TwinStore, tau_o_s: float) -> int:
    trial, _ = store.begin_trial("default", 7, 1000, 100)
    values: dict[str, float | str] = {
        "status": "succeeded",
        "rms_k": 0.3,
        "condition_jtj": 1e6,
    }
    for name in ("tau_o_s", "tau_w_s", "dtheta_or_k", "dtheta_hr_k"):
        values[name] = tau_o_s if name == "tau_o_s" else getattr(model.NOMINAL, name)
        values[f"ci95_{name}"] = 1.0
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
    assert response["detection_eligible"]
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
    assert client.post("/twin/step", json={**SAMPLE, "t": 120.0}).json()["detection_eligible"]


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
    assert schema["info"]["version"] == "0.10.0"
    for name, required in {
        "StepResponse": {"detection_eligible"},
        "IdentifyResponse": {"qualification", "activated", "confidence_simultaneous_95"},
        "QualificationResponse": {"status", "revision", "trial_id", "rejected_parameters"},
    }.items():
        assert required <= set(schema["components"]["schemas"][name]["required"])
