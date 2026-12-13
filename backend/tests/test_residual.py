"""POST /twin/step with the nominal model behind it (tarefa 2.3)."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

import twin.api
import twin.model
from twin.model import NOMINAL, derivative, steady_state, step, theta_hotspot_k
from twin.storage import StaleState, TwinStore

client = TestClient(twin.api.app)
ZERO_C = 273.15
AMB_C = 25.0


def _post(body: dict[str, Any]) -> Any:
    response = client.post("/twin/step", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _sample(t: float, k: float, oil_c: float, hs_c: float, **extra: Any) -> dict[str, Any]:
    return {
        "t": t,
        "I_load": k,
        "theta_amb": AMB_C,
        "theta_oil_meas": oil_c,
        "theta_hs_meas": hs_c,
        **extra,
    }


def test_first_sample_is_predicted_at_steady_state() -> None:
    # The plant starts at steady state (plant_reset), so the twin does too.
    body = _post(_sample(60.0, 0.82, 68.4, 84.2))
    y = steady_state(NOMINAL, 0.82, AMB_C + ZERO_C)
    assert body["theta_oil_pred"] == pytest.approx(y[0] - ZERO_C)
    assert body["theta_hs_pred"] == pytest.approx(float(theta_hotspot_k(y)) - ZERO_C)
    assert body["residual_oil"] == pytest.approx(68.4 - body["theta_oil_pred"])
    assert body["residual_hs"] == pytest.approx(84.2 - body["theta_hs_pred"])


def test_next_sample_integrates_from_the_previous_state_at_the_midpoint_load() -> None:
    _post(_sample(60.0, 0.6, 68.4, 84.2))
    body = _post(_sample(120.0, 0.8, 70.0, 90.0))
    amb = AMB_C + ZERO_C
    y = step(steady_state(NOMINAL, 0.6, amb), NOMINAL, 0.7, amb, 60.0)
    assert body["theta_oil_pred"] == pytest.approx(y[0] - ZERO_C)
    assert body["theta_hs_pred"] == pytest.approx(float(theta_hotspot_k(y)) - ZERO_C)


def _plant(k_at: Any, t_end: float) -> list[tuple[float, float, np.ndarray]]:
    # The firmware's plant: RK4 at 1 s with K resampled every step, sampled
    # every 60 s with the K at the sample instant (firmware/src/main.cpp).
    amb = AMB_C + ZERO_C
    y = steady_state(NOMINAL, k_at(0.0), amb)
    out = []
    t = 0.0
    while t < t_end:
        for _ in range(60):
            k = k_at(t)

            def f(v: np.ndarray, k: float = k) -> np.ndarray:
                return derivative(v, NOMINAL, k, amb)

            a = f(y)
            b = f(y + 0.5 * a)
            c = f(y + 0.5 * b)
            d = f(y + c)
            y = y + (a + 2.0 * b + 2.0 * c + d) / 6.0
            t += 1.0
        out.append((t, k_at(t), y.copy()))
    return out


def test_noiseless_plant_on_a_load_ramp_leaves_no_residual() -> None:
    # Same parameters on both sides, so the residual is pure discretization
    # error. A ramp is where holding the interval's first K would show: it lags
    # the hot-spot by half an interval, ~0.08 K on the daily profile, most of
    # Gate 2 -> 3's 0.1 K. The midpoint load keeps it under 1e-3 K.
    #
    # The ramp starts after the first sample: the twin initializes at steady
    # state for the first K it sees, while the plant settled on K(0) at t = 0,
    # so load moving inside that first interval reads as a start-up residual.
    # It is not small: on the daily profile K moves only 1.4e-3 p.u. there, but
    # dθ_hs/dK is ~73 K/p.u., so sample 1 of a real run shows ~+0.10 K on the
    # hot-spot, the whole Gate 2 -> 3 |μ| budget. It decays with τ_o and does
    # not survive the mean (+0.061 K over 60 samples, +0.003 K over 3600), so
    # it is acceptable, but a CUSUM tuned on sample 1 will see it.
    def ramp(t: float) -> float:
        return 0.4 + 0.8 * min(max(t - 600.0, 0.0) / 7200.0, 1.0)

    worst = 0.0
    for t, k, y in _plant(ramp, 3 * 3600.0):
        body = _post(_sample(t, k, y[0] - ZERO_C, float(theta_hotspot_k(y)) - ZERO_C))
        worst = max(worst, abs(body["residual_oil"]), abs(body["residual_hs"]))
    assert worst < 0.01


def test_gap_of_lost_samples_is_integrated_in_profile_steps() -> None:
    # A long outage overflows the firmware's ring and the twin sees t jump.
    # On a linear ramp the straight line between the gap's ends is exact, so
    # substeps of 60 s leave only discretization error; one midpoint step over
    # the whole hour would not (the forcing is K², not K).
    def ramp(t: float) -> float:
        return 0.4 + 0.8 * min(max(t - 600.0, 0.0) / 7200.0, 1.0)

    after_gap = []
    for t, k, y in _plant(ramp, 3 * 3600.0):
        if 1800.0 < t < 5400.0:
            continue
        body = _post(_sample(t, k, y[0] - ZERO_C, float(theta_hotspot_k(y)) - ZERO_C))
        if t >= 5400.0:
            after_gap.append(max(abs(body["residual_oil"]), abs(body["residual_hs"])))
    assert after_gap[0] < 0.01
    assert max(after_gap) < 0.01


def test_long_gap_is_integrated_in_a_bounded_number_of_steps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A 100 h gap must not cost one solve_ivp per 60 s: the request would
    # outlast twin_client's 500 ms timeout for no gain in accuracy.
    _post(_sample(60.0, 0.8, 68.4, 84.2))
    calls = 0
    real_step = twin.model.step

    def counting_step(*args: Any) -> Any:
        nonlocal calls
        calls += 1
        return real_step(*args)

    # api calls model.step through the module, so patching it there counts them.
    monkeypatch.setattr(twin.model, "step", counting_step)
    _post(_sample(60.0 + 100 * 3600.0, 0.8, 68.4, 84.2))
    assert calls == twin.api.MAX_SUBSTEPS


def test_state_without_its_step_is_an_error_not_a_restart(fresh_twin_store: TwinStore) -> None:
    # commit writes both and reset deletes both, so this is corruption: the
    # twin must fail loudly rather than restart at steady state with zero life.
    _post(_sample(60.0, 0.8, 68.4, 84.2))
    fresh_twin_store._conn.execute("DELETE FROM steps")
    # Committed, so a regression fails on the missing RuntimeError rather than
    # on commit's BEGIN IMMEDIATE meeting this transaction still open.
    fresh_twin_store._conn.commit()
    with pytest.raises(RuntimeError, match="no step"):
        client.post("/twin/step", json=_sample(120.0, 0.8, 68.5, 84.4))


def test_retry_of_a_committed_sample_replays_its_response(fresh_twin_store: TwinStore) -> None:
    # A firmware retry whose first response was lost must not integrate twice.
    first = _post(_sample(60.0, 0.8, 68.4, 84.2))
    second = _post(_sample(120.0, 0.8, 68.5, 84.4))
    assert _post(_sample(120.0, 0.8, 68.5, 84.4)) == second
    assert _post(_sample(60.0, 0.8, 68.4, 84.2)) == first
    assert fresh_twin_store.step_count("default") == 2


@pytest.mark.parametrize(
    "late",
    [
        _sample(120.0, 0.8, 99.0, 84.4),  # same t as a committed sample, other reading
        _sample(90.0, 0.8, 68.4, 84.2),  # t never seen, but behind the session
    ],
)
def test_sample_that_cannot_be_replayed_or_integrated_conflicts(late: dict[str, Any]) -> None:
    _post(_sample(60.0, 0.8, 68.4, 84.2))
    _post(_sample(120.0, 0.8, 68.5, 84.4))
    response = client.post("/twin/step", json=late)
    assert response.status_code == 409
    assert "start a new session_id" in twin.api.StepErrorBody.model_validate(response.json()).detail
    assert "session" in response.json()["detail"]


def test_sessions_do_not_share_state() -> None:
    _post(_sample(60.0, 0.5, 60.0, 70.0, session_id="plant-a"))
    a = _post(_sample(120.0, 0.5, 60.0, 70.0, session_id="plant-a"))
    # plant-b starts at t = 120 on its own: steady state, not plant-a's history.
    b = _post(_sample(120.0, 1.2, 60.0, 70.0, session_id="plant-b"))
    assert b["theta_oil_pred"] != pytest.approx(a["theta_oil_pred"])
    y = steady_state(NOMINAL, 1.2, AMB_C + ZERO_C)
    assert b["theta_oil_pred"] == pytest.approx(y[0] - ZERO_C)


@pytest.mark.parametrize("bad", ["", "x" * 65, 7])
def test_bad_session_id_is_rejected(bad: object) -> None:
    response = client.post("/twin/step", json=_sample(60.0, 0.8, 68.4, 84.2, session_id=bad))
    assert response.status_code == 422
    twin.api.ValidationErrorBody.model_validate(response.json())


def test_restart_resumes_the_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    samples = [_sample(60.0 * k, 0.5 + 0.1 * k, 68.0, 84.0) for k in range(1, 5)]
    uninterrupted = [_post(s) for s in samples]

    path = tmp_path / "twin.db"
    monkeypatch.setattr(twin.api, "store", TwinStore(path))
    resumed = [_post(s) for s in samples[:2]]
    twin.api.store.close()
    # A new store on the same file is what a restarted backend opens.
    monkeypatch.setattr(twin.api, "store", TwinStore(path))
    resumed += [_post(s) for s in samples[2:]]
    twin.api.store.close()
    assert resumed == uninterrupted


def test_retry_racing_the_original_replays_the_winner(
    fresh_twin_store: TwinStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Both copies of a sample passed the "not logged yet" check; the other one
    # commits first, so this commit is refused and must answer with its step.
    real_commit = fresh_twin_store.commit

    def lose_the_race(
        session_id: str, sample: Any, state: Any, prev_t: float | None, **kwargs: Any
    ) -> None:
        real_commit(session_id, sample, state, prev_t, **kwargs)
        raise StaleState("lost the race")

    expected = _post(_sample(60.0, 0.8, 68.4, 84.2, session_id="twin"))
    monkeypatch.setattr(fresh_twin_store, "commit", lose_the_race)
    assert _post(_sample(60.0, 0.8, 68.4, 84.2)) == expected
    assert fresh_twin_store.step_count("default") == 1


def test_commit_overtaken_by_another_sample_asks_for_a_retry(
    fresh_twin_store: TwinStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _post(_sample(60.0, 0.8, 68.4, 84.2))
    real_commit = fresh_twin_store.commit

    def overtaken(
        session_id: str, sample: Any, state: Any, prev_t: float | None, **kwargs: Any
    ) -> None:
        # Another sample (t=90) commits between this request's load and commit.
        real_commit(session_id, replace(sample, t=90.0), replace(state, t=90.0), prev_t)
        real_commit(session_id, sample, state, prev_t, **kwargs)

    monkeypatch.setattr(fresh_twin_store, "commit", overtaken)
    response = client.post("/twin/step", json=_sample(120.0, 0.8, 68.5, 84.4))
    assert response.status_code == 503
    twin.api.StepErrorBody.model_validate(response.json())
    # The firmware's retry integrates from t=90, where the session now is.
    monkeypatch.setattr(fresh_twin_store, "commit", real_commit)
    _post(_sample(120.0, 0.8, 68.5, 84.4))
    assert fresh_twin_store.step_count("default") == 3


def test_openapi_declares_every_step_refusal() -> None:
    # The firmware retries a 5xx and drops a 4xx, so losing 409 or 503 from the
    # schema in a refactor would hide the one distinction a client must act on.
    responses = twin.api.app.openapi()["paths"]["/twin/step"]["post"]["responses"]
    assert {"200", "409", "422", "503"} <= set(responses)
    for code, model in (("409", "StepErrorBody"), ("503", "StepErrorBody")):
        schema = responses[code]["content"]["application/json"]["schema"]
        assert schema == {"$ref": f"#/components/schemas/{model}"}
    schema_422 = responses["422"]["content"]["application/json"]["schema"]
    assert schema_422 == {"$ref": "#/components/schemas/ValidationErrorBody"}
