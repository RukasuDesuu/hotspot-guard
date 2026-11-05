"""GET /twin/state (tarefa 2.5)."""

from dataclasses import replace
from typing import Any

import pytest
from fastapi.testclient import TestClient

import twin.api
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
    assert set(body) == {"session_id", "t", "params", "confidence_95", "life_consumed_h"}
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
