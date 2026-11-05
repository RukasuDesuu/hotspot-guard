"""The trial's binary load must not become a ramp in the online twin."""

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import twin.api
from twin.model import NOMINAL, steady_state, step, theta_hotspot_k
from twin.storage import TwinStore

client = TestClient(twin.api.app)


def _post(t: float, k: float, oil: float, hs: float, **extra: Any) -> dict[str, Any]:
    response = client.post(
        "/twin/step",
        json={
            "t": t,
            "I_load": k,
            "theta_amb": 25.0,
            "theta_oil_meas": oil - 273.15,
            "theta_hs_meas": hs - 273.15,
            **extra,
        },
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def test_held_interval_does_not_anticipate_a_load_step() -> None:
    low = steady_state(NOMINAL, 0.3, 298.15)
    _post(0.0, 0.3, float(low[0]), float(theta_hotspot_k(low)))
    # The new K becomes active at t=60, after the reported state was reached.
    at_step = _post(60.0, 1.0, float(low[0]), float(theta_hotspot_k(low)), I_load_before=0.3)
    assert at_step["residual_oil"] == pytest.approx(0.0, abs=1e-9)
    assert at_step["residual_hs"] == pytest.approx(0.0, abs=1e-9)
    after = step(low, NOMINAL, 1.0, 298.15, 60.0)
    body = _post(120.0, 1.0, float(after[0]), float(theta_hotspot_k(after)), I_load_before=1.0)
    assert body["residual_oil"] == pytest.approx(0.0, abs=1e-6)
    assert body["residual_hs"] == pytest.approx(0.0, abs=1e-6)


def test_last_held_interval_is_preserved_on_return_to_the_daily_profile() -> None:
    hot = steady_state(NOMINAL, 1.15, 298.15)
    _post(0.0, 1.15, float(hot[0]), float(theta_hotspot_k(hot)))
    body = _post(60.0, 0.72, float(hot[0]), float(theta_hotspot_k(hot)), I_load_before=1.15)
    assert body["residual_hs"] == pytest.approx(0.0, abs=1e-9)
    # The following normal interval keeps the daily profile's interpolation.
    expected = step(hot, NOMINAL, 0.73, 298.15, 60.0)
    body = _post(120.0, 0.74, float(expected[0]), float(theta_hotspot_k(expected)))
    assert body["residual_hs"] == pytest.approx(0.0, abs=1e-6)


def test_hold_metadata_survives_store_reopen_and_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "twin.db"
    with TwinStore(path) as store:
        monkeypatch.setattr(twin.api, "store", store)
        low = steady_state(NOMINAL, 0.3, 298.15)
        _post(0.0, 0.3, float(low[0]), float(theta_hotspot_k(low)))
        original = _post(60.0, 1.0, float(low[0]), float(theta_hotspot_k(low)), I_load_before=0.3)
    with TwinStore(path) as store:
        monkeypatch.setattr(twin.api, "store", store)
        logged = store.load_step("default", 60.0)
        assert logged is not None and logged[0].I_load_before == 0.3
        assert (
            _post(60.0, 1.0, float(low[0]), float(theta_hotspot_k(low)), I_load_before=0.3)
            == original
        )


def test_opening_a_pre_hold_database_preserves_old_rows(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE twin_state (
                session_id TEXT PRIMARY KEY, t REAL NOT NULL, theta_oil REAL NOT NULL,
                delta_theta_hs REAL NOT NULL, life_consumed_s REAL NOT NULL);
            CREATE TABLE steps (
                session_id TEXT NOT NULL, t REAL NOT NULL, I_load REAL NOT NULL,
                theta_amb REAL NOT NULL, theta_oil_meas REAL NOT NULL,
                theta_hs_meas REAL NOT NULL, theta_oil REAL NOT NULL,
                delta_theta_hs REAL NOT NULL, life_consumed_s REAL NOT NULL,
                PRIMARY KEY (session_id,t));
            INSERT INTO twin_state VALUES ('old',60,320,10,123);
            INSERT INTO steps VALUES ('old',60,0.3,298.15,320,330,320,10,123);
        """)
    with TwinStore(path) as store:
        logged = store.load_step("old", 60.0)
        assert logged is not None
        assert logged[0].I_load_before == -1.0
        assert logged[1].life_consumed_s == 123.0
        assert store.step_count("old") == 1


def test_trial_start_keeps_the_previous_daily_interval() -> None:
    initial = steady_state(NOMINAL, 0.55, 298.15)
    _post(0.0, 0.55, float(initial[0]), float(theta_hotspot_k(initial)))
    expected = step(initial, NOMINAL, 0.56, 298.15, 60.0)
    body = _post(
        60.0, 0.3, float(expected[0]), float(theta_hotspot_k(expected)), I_load_before=0.57
    )
    assert body["residual_hs"] == pytest.approx(0.0, abs=1e-6)
