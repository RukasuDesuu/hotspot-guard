"""POST /twin/identify end to end against a simulated plant (tarefa 3.5).

FakePlant mirrors the firmware's trial_control state machine and posts its
samples through the real /twin/step code, so the orchestrator is exercised
with the store, the window collection and the fit it uses in production. Its
temperatures come from the exact ZOH recurrence, never from the twin.
"""

import asyncio
import itertools
import json
import logging
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import twin.api
from twin import identification_trial
from twin.identification_trial import (
    HttpPlantLink,
    IdentifyError,
    IncompleteWindow,
    PlantConflict,
    PlantError,
    PlantProtocolError,
    PlantStatus,
    Settings,
    run_identification,
    window_from_samples,
)
from twin.identify import FitResult, IdentificationWindow, InvalidFit, fit
from twin.model import TwinParams
from twin.storage import Sample, StoreBusy, TrialConflict, TwinStore

client = TestClient(twin.api.app)

TRUTH = TwinParams(tau_o_s=9720.0, tau_w_s=394.8, dtheta_or_k=57.2, dtheta_hr_k=21.85)
AMB_K = 298.15
DAILY_K = 0.5
# A 6 h window like test_identify's: enough to identify all four parameters
# in a couple of seconds, where the firmware's 41 h trial would take ~25 s.
DURATION_S = 21600.0
FAST = Settings(deadline_s=60.0, poll_s=0.001, lease_s=60.0)


def trial_k(elapsed_s: float, seed: int) -> float:
    if elapsed_s < 600.0:
        return 0.3
    if elapsed_s < 3600.0:
        return 1.0
    bit = int((elapsed_s - 3600.0) // 300.0)
    rng = np.random.default_rng([seed, bit])
    return 1.15 if rng.random() < 0.5 else 0.85


def exact_step(y: np.ndarray, k: float, dt: float) -> np.ndarray:
    p = TRUTH
    oil_ss = AMB_K + p.dtheta_or_k * ((1 + p.r_ratio * k**2) / (1 + p.r_ratio)) ** p.x_exp
    gradient_ss = p.dtheta_hr_k * k**p.y_exp
    return np.array(
        [
            oil_ss + (y[0] - oil_ss) * np.exp(-dt / p.tau_o_s),
            gradient_ss + (y[1] - gradient_ss) * np.exp(-dt / p.tau_w_s),
        ]
    )


class FakePlant:
    """The ESP32 side: plant clock, trial_control state machine and the sample feed."""

    def __init__(
        self,
        *,
        session_id: str = "default",
        duration_s: float = DURATION_S,
        ticks_per_status: int = 40,
        noise_k: float = 0.05,
        load: Callable[[float, int], float] = trial_k,
        drop: frozenset[float] = frozenset(),
        post: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.session_id = session_id
        self.duration_s = duration_s
        self.ticks_per_status = ticks_per_status
        self.load = load
        self.drop = drop
        self.post = post if post is not None else _post_step
        self.rng = np.random.default_rng(1701)
        self.noise_k = noise_k
        self.t = 0.0
        self.y = exact_step(np.array([AMB_K, 0.0]), DAILY_K, 1e9)  # steady state
        self.trial_id: int | None = None
        self.seed: int | None = None
        self.state = "idle"
        self.t_start: float | None = None
        self.t_end: float | None = None
        self.calls: list[tuple[str, int | None]] = []
        self.frozen = False
        self._lock = threading.Lock()
        self._emit(DAILY_K, None)

    def k_at(self, t: float) -> float:
        if self.t_start is not None and self.t_end is not None and self.t_start <= t < self.t_end:
            assert self.seed is not None
            return self.load(t - self.t_start, self.seed)
        return DAILY_K

    def tick(self) -> None:
        k = self.k_at(self.t)
        self.y = exact_step(self.y, k, 60.0)
        self.t += 60.0
        if self.state == "pending":
            self.state, self.t_start, self.t_end = "running", self.t, self.t + self.duration_s
        elif self.state == "running" and self.t_end is not None and self.t >= self.t_end:
            self.state = "done"
        elif self.state == "cancel_pending":
            self.state, self.t_end = "cancelled", self.t
        if self.state == "running" and self.t_end is not None and self.t >= self.t_end:
            self.state = "done"
        self._emit(self.k_at(self.t), k)

    def _emit(self, k: float, before: float | None) -> None:
        if self.t in self.drop:
            return
        oil = self.y[0] + self.rng.normal(0.0, self.noise_k)
        hs = self.y[0] + self.y[1] + self.rng.normal(0.0, self.noise_k)
        body: dict[str, Any] = {
            "t": self.t,
            "I_load": k,
            "theta_amb": AMB_K - 273.15,
            "theta_oil_meas": oil - 273.15,
            "theta_hs_meas": hs - 273.15,
            "session_id": self.session_id,
        }
        if before is not None:
            body["I_load_before"] = before
        self.post(body)

    def _status(self) -> PlantStatus:
        return PlantStatus(
            session_id=self.session_id,
            trial_id=self.trial_id,
            seed=self.seed,
            state=self.state,  # type: ignore[arg-type]
            t_s=self.t,
            t_start_s=self.t_start,
            t_end_s=self.t_end,
        )

    def status(self) -> PlantStatus:
        with self._lock:
            self.calls.append(("status", self.trial_id))
            if not self.frozen:
                for _ in range(self.ticks_per_status):
                    self.tick()
            return self._status()

    def start(self, trial_id: int, seed: int) -> PlantStatus:
        with self._lock:
            self.calls.append(("start", trial_id))
            active = self.state in ("pending", "running", "cancel_pending")
            if trial_id == self.trial_id:
                if seed != self.seed or self.state not in ("pending", "running"):
                    raise PlantConflict(self._status())
            elif active:
                raise PlantConflict(self._status())
            else:
                self.trial_id, self.seed, self.state = trial_id, seed, "pending"
                self.t_start = self.t_end = None
            return self._status()

    def cancel(self, trial_id: int) -> PlantStatus:
        with self._lock:
            self.calls.append(("cancel", trial_id))
            if trial_id != self.trial_id:
                raise PlantConflict(self._status())
            if self.state == "pending":
                self.state = "cancelled"
            elif self.state == "running":
                self.state = "cancel_pending"
            return self._status()


def _post_step(body: dict[str, Any]) -> None:
    twin.api.twin_step(twin.api.StepRequest(**body))


async def inline_fit(window: IdentificationWindow) -> FitResult:
    return fit(window)


@pytest.fixture
def plant(monkeypatch: pytest.MonkeyPatch) -> FakePlant:
    fake = FakePlant()
    monkeypatch.setattr(twin.api, "plant_link", fake)
    monkeypatch.setattr(twin.api, "identify_settings", FAST)
    monkeypatch.setattr(twin.api, "fit_runner", inline_fit)
    return fake


def identify(**body: Any) -> httpx.Response:
    response: httpx.Response = client.post("/twin/identify", json=body)
    return response


def test_one_call_runs_the_trial_and_returns_the_fit(
    plant: FakePlant, fresh_twin_store: TwinStore
) -> None:
    response = identify(session_id="default", seed=44257)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["session_id"] == "default"
    assert body["seed"] == 44257
    assert plant.t_start is not None
    # The window is the plant's own clock, not the server's.
    assert (body["t_start_s"], body["t_end_s"]) == (plant.t_start, plant.t_start + DURATION_S)
    assert body["n_samples"] == int(DURATION_S / 60.0) + 1
    for name in ("tau_o_s", "tau_w_s", "dtheta_or_k", "dtheta_hr_k"):
        low, high = body["confidence_95"][name]
        simultaneous_low, simultaneous_high = body["confidence_simultaneous_95"][name]
        assert low < body["params"][name] < high
        assert low < getattr(TRUTH, name) < high, name
        assert simultaneous_low < low < high < simultaneous_high
        assert (simultaneous_high - simultaneous_low) / (high - low) == pytest.approx(
            2.5040333483584654 / 1.9632827251228897
        )
    assert (body["params"]["r_ratio"], body["params"]["x_exp"]) == (6.0, 0.8)
    assert 0.03 < body["rms_k"] < 0.07
    assert body["condition_jtj"] < 1e8
    record = fresh_twin_store.load_trial(body["trial_id"])
    assert record is not None
    assert record.status == "succeeded"
    assert record.tau_o_s == body["params"]["tau_o_s"]
    assert record.n_samples == body["n_samples"]
    active = fresh_twin_store.load_model("default")
    assert active.covariance is not None and active.uncertainty_seed == 44257
    assert active == fresh_twin_store.load_model("default")
    covariance = np.asarray(active.covariance)
    assert covariance.shape == (4, 4)
    assert np.any(np.triu(covariance, k=1) != 0.0)
    diagonal = [
        ((high - low) / (2.0 * 1.9632827251228897)) ** 2
        for low, high in body["confidence_95"].values()
    ]
    np.testing.assert_allclose(np.diag(covariance), diagonal, rtol=1e-8)
    # The trial was started once; the plant never got a cancel.
    assert [c for c in plant.calls if c[0] != "status"] == [("start", body["trial_id"])]


def test_identify_activates_only_a_qualified_fit(plant: FakePlant) -> None:
    fitted = identify().json()
    state = client.get("/twin/state").json()
    assert state["params"] == fitted["params"]
    assert state["confidence_95"] == fitted["confidence_95"]
    assert state["qualification"]["status"] == fitted["qualification"]["status"] == "qualified"
    assert fitted["activated"] and not state["detection_eligible"]
    assert state["candidate"]["trial_id"] == fitted["trial_id"]


def test_rejected_fit_is_observable_without_changing_active_params(
    plant: FakePlant, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def out_of_range(window: IdentificationWindow) -> FitResult:
        result = fit(window)
        return replace(result, params=replace(result.params, tau_o_s=11000.0))

    monkeypatch.setattr(twin.api, "fit_runner", out_of_range)
    fitted = identify().json()
    state = client.get("/twin/state").json()
    assert fitted["qualification"]["status"] == "rejected" and not fitted["activated"]
    assert state["qualification"]["status"] == "rejected" and not state["detection_eligible"]
    assert state["params"]["tau_o_s"] == 9000.0
    assert state["candidate"]["params"]["tau_o_s"] == 11000.0
    assert state["qualification"]["rejected_parameters"][0]["name"] == "tau_o_s"
    assert "twin qualification rejected" in caplog.text
    posted = client.post(
        "/twin/step",
        json={
            "t": plant.t + 60.0,
            "I_load": 0.5,
            "theta_amb": 25.0,
            "theta_oil_meas": 60.0,
            "theta_hs_meas": 70.0,
        },
    ).json()
    assert not posted["detection_eligible"] and posted["cusum_pos"] == posted["cusum_neg"] == 0


@pytest.mark.parametrize(
    ("field", "values"),
    [
        ("ci95_half_width", np.array([np.nan] * 4)),
        ("ci95_half_width", np.array([-1.0] * 4)),
        ("ci95_half_width", np.ones(3)),
        ("covariance", np.full((4, 4), np.nan)),
        ("covariance", np.eye(3)),
    ],
)
def test_fit_without_valid_confidence_is_not_qualified(
    plant: FakePlant, monkeypatch: pytest.MonkeyPatch, field: str, values: np.ndarray
) -> None:
    async def invalid(window: IdentificationWindow) -> FitResult:
        return replace(fit(window), **{field: values})

    monkeypatch.setattr(twin.api, "fit_runner", invalid)
    response = identify()
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_fit"
    state = client.get("/twin/state").json()
    assert state["qualification"]["status"] == "unidentified" and not state["detection_eligible"]


def test_request_is_strict_and_bounded() -> None:
    for bad in ({"seed": 0}, {"seed": 65536}, {"seed": "7"}, {"session_id": ""}, {"url": "x"}):
        assert identify(**bad).status_code == 422, bad


def test_plant_not_configured_is_503(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(twin.api, "plant_link", None)
    response = identify()
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "plant_not_configured"


def test_session_mismatch_is_refused_before_starting(plant: FakePlant) -> None:
    response = identify(session_id="bench-2")
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "session_mismatch"
    assert "'default'" in detail["message"]
    assert not [c for c in plant.calls if c[0] == "start"]


def test_a_second_request_while_one_is_active_is_409(
    plant: FakePlant, fresh_twin_store: TwinStore
) -> None:
    live, _ = fresh_twin_store.begin_trial("default", 7, _now_ns(), int(60e9))
    response = identify()
    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "trial_in_progress",
        "message": f"session 'default' already has trial {live} running; wait for it",
        "trial_id": live,
    }
    assert plant.calls == []


def test_a_trial_left_by_a_dead_orchestrator_is_cancelled_and_replaced(
    plant: FakePlant, fresh_twin_store: TwinStore
) -> None:
    stale, _ = fresh_twin_store.begin_trial("default", 7, 0, int(60e9))
    response = identify()
    assert response.status_code == 200, response.text
    record = fresh_twin_store.load_trial(stale)
    assert record is not None and record.status == "interrupted"
    assert plant.calls[0] == ("cancel", stale)


def test_plant_running_another_trial_is_409_and_recorded(
    plant: FakePlant, fresh_twin_store: TwinStore
) -> None:
    plant.trial_id, plant.seed, plant.state = 999, 1, "running"
    plant.t_start, plant.t_end = 0.0, 1e9
    response = identify()
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "plant_busy"
    assert "999" in detail["message"]
    record = fresh_twin_store.load_trial(detail["trial_id"])
    assert record is not None and (record.status, record.reason) == ("failed", "plant_busy")
    # Not ours to cancel.
    assert ("cancel", detail["trial_id"]) not in plant.calls
    assert ("cancel", 999) not in plant.calls


def test_deadline_cancels_the_trial_on_the_plant(
    plant: FakePlant, monkeypatch: pytest.MonkeyPatch, fresh_twin_store: TwinStore
) -> None:
    plant.ticks_per_status = 1
    monkeypatch.setattr(twin.api, "identify_settings", Settings(deadline_s=0.05, poll_s=0.01))
    response = identify()
    assert response.status_code == 504
    detail = response.json()["detail"]
    assert detail["code"] == "deadline_exceeded"
    assert plant.calls[-1] == ("cancel", detail["trial_id"])
    assert plant.state in ("cancelled", "cancel_pending")
    record = fresh_twin_store.load_trial(detail["trial_id"])
    assert record is not None and record.reason == "deadline_exceeded"


def test_trial_cancelled_on_the_plant_is_409(plant: FakePlant) -> None:
    original = plant.status

    def cancel_midway() -> PlantStatus:
        status = original()
        if status.state == "running" and plant.t - (plant.t_start or 0.0) > 3000.0:
            plant.state = "cancel_pending"
        return status

    plant.status = cancel_midway  # type: ignore[method-assign]
    response = identify()
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "trial_cancelled"


def test_plant_reboot_loses_the_trial(plant: FakePlant) -> None:
    original = plant.status

    def reboot_after_start() -> PlantStatus:
        status = original()
        if status.state == "running":
            plant.trial_id, plant.seed, plant.state = None, None, "idle"
            plant.t_start = plant.t_end = None
            return plant._status()
        return status

    plant.status = reboot_after_start  # type: ignore[method-assign]
    response = identify()
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "trial_lost"


def test_a_lost_sample_inside_the_window_is_refused_not_interpolated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The trial starts at the first tick, t=60; drop a PRBS sample.
    lost = 60.0 + 3600.0 + 600.0
    fake = FakePlant(drop=frozenset({lost}))
    monkeypatch.setattr(twin.api, "plant_link", fake)
    monkeypatch.setattr(twin.api, "identify_settings", FAST)
    monkeypatch.setattr(twin.api, "fit_runner", inline_fit)
    response = identify()
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "incomplete_window"
    assert f"first missing t={lost:g} s" in detail["message"]


def test_flat_load_has_insufficient_excitation(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakePlant(load=lambda _elapsed, _seed: DAILY_K, noise_k=0.0)
    monkeypatch.setattr(twin.api, "plant_link", fake)
    monkeypatch.setattr(twin.api, "identify_settings", FAST)
    monkeypatch.setattr(twin.api, "fit_runner", inline_fit)
    response = identify()
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "insufficient_excitation"
    assert "cond(J^T J)" in detail["message"]


def test_fit_failure_is_422_invalid_fit(plant: FakePlant, monkeypatch: pytest.MonkeyPatch) -> None:
    async def bounded(_: IdentificationWindow) -> FitResult:
        raise InvalidFit("identification reached search bounds: upper tau_o_s=21600")

    monkeypatch.setattr(twin.api, "fit_runner", bounded)
    response = identify()
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_fit"


def test_unreachable_plant_is_502(plant: FakePlant, fresh_twin_store: TwinStore) -> None:
    def down() -> PlantStatus:
        raise PlantError("GET /trial: connection refused")

    plant.status = down  # type: ignore[method-assign]
    response = identify()
    assert response.status_code == 502
    detail = response.json()["detail"]
    assert detail["code"] == "plant_unreachable"
    record = fresh_twin_store.load_trial(detail["trial_id"])
    assert record is not None and record.status == "failed"


def test_twin_step_is_served_while_identify_waits(plant: FakePlant) -> None:
    async def scenario() -> tuple[int, int]:
        transport = httpx.ASGITransport(app=twin.api.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            # Slow the plant to a crawl so the identify call is still waiting.
            plant.ticks_per_status = 1
            task = asyncio.create_task(ac.post("/twin/identify", json={}))
            await asyncio.sleep(0.05)
            assert not task.done()
            step = await ac.post(
                "/twin/step",
                json={
                    "t": 0.0,
                    "I_load": 0.5,
                    "theta_amb": 25.0,
                    "theta_oil_meas": 60.0,
                    "theta_hs_meas": 70.0,
                    "session_id": "other-plant",
                },
            )
            plant.ticks_per_status = 400
            identified = await task
            return step.status_code, identified.status_code

    assert asyncio.run(scenario()) == (200, 200)


def test_shutdown_mid_trial_marks_the_trial_interrupted_and_cancels_it(
    fresh_twin_store: TwinStore,
) -> None:
    fake = FakePlant(ticks_per_status=1)

    async def scenario() -> None:
        task = asyncio.create_task(
            run_identification(
                fresh_twin_store, fake, "default", 7, settings=FAST, fit_runner=inline_fit
            )
        )
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    trial_id = next(i for kind, i in fake.calls if kind == "start")
    assert trial_id is not None
    record = fresh_twin_store.load_trial(trial_id)
    assert record is not None and (record.status, record.reason) == ("interrupted", "cancelled")
    assert fake.calls[-1] == ("cancel", trial_id)


def test_fit_that_outlives_the_deadline_is_504(fresh_twin_store: TwinStore) -> None:
    fake = FakePlant(ticks_per_status=400)
    ticks = itertools.count()

    async def never(_: IdentificationWindow) -> FitResult:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    async def scenario() -> None:
        await run_identification(
            fresh_twin_store,
            fake,
            "default",
            7,
            settings=Settings(deadline_s=50.0, poll_s=0.001),
            fit_runner=never,
            # Each reading of the clock is one second later.
            monotonic=lambda: float(next(ticks)),
        )

    with pytest.raises(IdentifyError) as excinfo:
        asyncio.run(scenario())
    assert (excinfo.value.status_code, excinfo.value.code) == (504, "deadline_exceeded")
    # The plant had finished: nothing to cancel.
    assert not [c for c in fake.calls if c[0] == "cancel"]


def test_fit_in_a_worker_process_matches_inline(fresh_twin_store: TwinStore) -> None:
    fake = FakePlant(ticks_per_status=400)
    try:
        outcome = asyncio.run(
            run_identification(fresh_twin_store, fake, "default", 7, settings=FAST)
        )
    finally:
        identification_trial.shutdown_executor()
    samples = fresh_twin_store.steps_between("default", outcome.t_start_s, outcome.t_end_s)
    inline = fit(window_from_samples(samples, outcome.t_start_s, outcome.t_end_s))
    assert outcome.result.params == inline.params
    assert outcome.result.rms_k == inline.rms_k


def test_trial_ids_survive_a_restart_on_the_same_file(tmp_path: Path) -> None:
    path = tmp_path / "twin.db"
    with TwinStore(path) as store:
        fake = FakePlant(post=lambda body: _commit_via(store, body), ticks_per_status=400)
        first = asyncio.run(
            run_identification(store, fake, "default", 7, settings=FAST, fit_runner=inline_fit)
        )
    with TwinStore(path) as store:
        record = store.load_trial(first.trial_id)
        assert record is not None and record.status == "succeeded"
        assert record.t_start_s == first.t_start_s
        # A new id, never the finished one: the plant must not mistake the
        # next request for a retry of the trial it already ran.
        second, stale = store.begin_trial("default", 7, _now_ns(), int(60e9))
        assert second > first.trial_id and stale is None
        with pytest.raises(TrialConflict):
            store.begin_trial("default", 7, _now_ns(), int(60e9))


def _commit_via(store: TwinStore, body: dict[str, Any]) -> None:
    # The same path /twin/step takes, against a store the test owns.
    original = twin.api.store
    twin.api.store = store
    try:
        _post_step(body)
    finally:
        twin.api.store = original


def _now_ns() -> int:
    return time.time_ns()


# --- window_from_samples ------------------------------------------------------


def _samples(n: int, t0: float = 600.0) -> list[Sample]:
    ks = [0.3, 1.0, 1.15, 0.85, 1.15][:n] + [1.0] * max(0, n - 5)
    out = []
    for i in range(n):
        out.append(
            Sample(
                t=t0 + 60.0 * i,
                I_load=ks[i],
                theta_amb=AMB_K,
                theta_oil_meas=330.0 + i,
                theta_hs_meas=340.0 + i,
                I_load_before=0.5 if i == 0 else ks[i - 1],
            )
        )
    return out


def test_window_keeps_order_units_and_the_zero_order_hold() -> None:
    samples = _samples(5)
    window = window_from_samples(samples, 600.0, 840.0)
    np.testing.assert_array_equal(window.t_s, [600.0, 660.0, 720.0, 780.0, 840.0])
    np.testing.assert_array_equal(window.k_load, [0.3, 1.0, 1.15, 0.85, 1.15])
    np.testing.assert_array_equal(window.theta_oil_k, [330.0, 331.0, 332.0, 333.0, 334.0])


def _with_before(before: float | None) -> list[Sample]:
    samples = _samples(5)
    samples[2] = replace(samples[2], I_load_before=before)
    return samples


@pytest.mark.parametrize(
    ("samples", "match"),
    [
        (_samples(5)[:2] + _samples(5)[3:], "first missing t=720 s"),
        (_samples(4), "first missing t=840 s"),
        (_with_before(None), "interval ending at t=720 s has I_load_before=None"),
        (_with_before(0.85), "expected the held K=1.0"),
    ],
)
def test_window_refuses_gaps_and_transitions_without_hold_metadata(
    samples: list[Sample], match: str
) -> None:
    with pytest.raises(IncompleteWindow, match=match):
        window_from_samples(samples, 600.0, 840.0)


@pytest.mark.parametrize(("t_start", "t_end"), [(600.0, 600.0), (600.0, 630.0), (600.0, 500.0)])
def test_window_bounds_must_span_whole_sample_periods(t_start: float, t_end: float) -> None:
    with pytest.raises(IncompleteWindow, match="whole number"):
        window_from_samples(_samples(5), t_start, t_end)


# --- HttpPlantLink --------------------------------------------------------------


@dataclass
class Exchange:
    code: int
    body: bytes


class PlantServer:
    """A stand-in ESP32 WebServer answering a scripted sequence of replies."""

    def __init__(self, replies: list[Exchange]) -> None:
        self.replies = replies
        self.requests: list[tuple[str, str, bytes]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _reply(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                outer.requests.append((self.command, self.path, self.rfile.read(length)))
                exchange = outer.replies.pop(0)
                self.send_response(exchange.code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(exchange.body)))
                self.end_headers()
                self.wfile.write(exchange.body)

            do_GET = _reply  # noqa: N815 - http.server's naming
            do_POST = _reply  # noqa: N815

            def log_message(self, *_: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host!s}:{port}"


@pytest.fixture
def plant_server() -> Iterator[Callable[[list[Exchange]], PlantServer]]:
    servers: list[PlantServer] = []

    def make(replies: list[Exchange]) -> PlantServer:
        server = PlantServer(replies)
        server.thread.start()
        servers.append(server)
        return server

    yield make
    for server in servers:
        server.server.shutdown()
        server.server.server_close()


STATUS = {
    "session_id": "default",
    "trial_id": 3,
    "seed": 7,
    "state": "running",
    "t_s": 1200,
    "t_start_s": 660,
    "t_end_s": 148260,
}


def test_http_link_speaks_the_firmware_routes(
    plant_server: Callable[[list[Exchange]], PlantServer],
) -> None:
    body = json.dumps(STATUS).encode()
    server = plant_server([Exchange(200, body), Exchange(202, body), Exchange(202, body)])
    link = HttpPlantLink(server.url + "/")
    assert link.status().t_start_s == 660.0
    assert link.start(3, 7).state == "running"
    assert link.cancel(3).trial_id == 3
    assert [(m, p) for m, p, _ in server.requests] == [
        ("GET", "/trial"),
        ("POST", "/trial/start"),
        ("POST", "/trial/cancel"),
    ]
    assert json.loads(server.requests[1][2]) == {"trial_id": 3, "seed": 7}
    assert json.loads(server.requests[2][2]) == {"trial_id": 3}


def test_http_link_retries_5xx_and_reports_conflicts(
    plant_server: Callable[[list[Exchange]], PlantServer],
) -> None:
    body = json.dumps(STATUS).encode()
    server = plant_server([Exchange(503, b""), Exchange(200, body), Exchange(409, body)])
    link = HttpPlantLink(server.url, timeout_s=2.0)
    assert link.status().trial_id == 3
    with pytest.raises(PlantConflict) as excinfo:
        link.start(4, 7)
    assert excinfo.value.status is not None and excinfo.value.status.trial_id == 3


def test_http_link_gives_up_on_garbage_4xx_and_dead_hosts(
    plant_server: Callable[[list[Exchange]], PlantServer],
) -> None:
    server = plant_server([Exchange(200, b"<html>panel</html>"), Exchange(400, b"bad")])
    link = HttpPlantLink(server.url, timeout_s=2.0)
    with pytest.raises(PlantError, match="unusable trial status"):
        link.status()
    with pytest.raises(PlantProtocolError, match="HTTP 400"):
        link.start(1, 1)
    # Nothing listens on the port the closed server had.
    url = server.url
    server.server.shutdown()
    server.server.server_close()
    with pytest.raises(PlantError):
        HttpPlantLink(url, timeout_s=0.5, attempts=2).status()


@pytest.mark.parametrize("url", ["ftp://esp32", "localhost:8180", "http://"])
def test_http_link_refuses_non_http_urls(url: str) -> None:
    with pytest.raises(ValueError, match="TWIN_PLANT_URL"):
        HttpPlantLink(url)


def test_settings_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TWIN_PLANT_URL", raising=False)
    monkeypatch.delenv("TWIN_IDENTIFY_DEADLINE_S", raising=False)
    assert identification_trial.plant_link_from_env() is None
    assert identification_trial.settings_from_env().deadline_s == 3000.0
    monkeypatch.setenv("TWIN_PLANT_URL", "http://localhost:8180")
    monkeypatch.setenv("TWIN_IDENTIFY_DEADLINE_S", "120")
    link = identification_trial.plant_link_from_env()
    assert link is not None and link.base_url == "http://localhost:8180"
    assert identification_trial.settings_from_env().deadline_s == 120.0
    with pytest.raises(ValueError):
        Settings(poll_s=10.0, lease_s=5.0)


def test_seed_out_of_range_is_a_caller_bug(fresh_twin_store: TwinStore) -> None:
    with pytest.raises(ValueError, match="seed"):
        asyncio.run(run_identification(fresh_twin_store, FakePlant(), "default", 0, settings=FAST))


def test_openapi_declares_every_refusal() -> None:
    responses = twin.api.app.openapi()["paths"]["/twin/identify"]["post"]["responses"]
    assert {"200", "409", "422", "502", "503", "504"} <= set(responses)


def test_waits_for_the_backlog_to_drain_the_last_samples(fresh_twin_store: TwinStore) -> None:
    # twin_client delivers from a queue: the plant can report done while the
    # samples at the end of the window are still in its ring buffer.
    backlog: list[dict[str, Any]] = []
    fake = FakePlant(post=backlog.append, ticks_per_status=400)
    sleeps: list[float] = []

    def flush(keep: int) -> None:
        while len(backlog) > keep:
            _post_step(backlog.pop(0))

    original = fake.status

    def status_with_lag() -> PlantStatus:
        result = original()
        flush(keep=5)  # the last five samples lag behind the plant's clock
        return result

    fake.status = status_with_lag  # type: ignore[method-assign]

    async def draining_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if fake.state == "done":
            flush(keep=len(backlog) - 1)  # one sample per poll
        await asyncio.sleep(0)

    outcome = asyncio.run(
        run_identification(
            fresh_twin_store,
            fake,
            "default",
            7,
            settings=FAST,
            fit_runner=inline_fit,
            sleep=draining_sleep,
        )
    )
    assert outcome.n_samples == int(DURATION_S / 60.0) + 1
    state = fresh_twin_store.load("default")
    assert state is not None and state.t >= outcome.t_end_s
    record = fresh_twin_store.load_trial(outcome.trial_id)
    assert record is not None and record.status == "succeeded"


def test_done_without_window_bounds_is_a_plant_fault(fresh_twin_store: TwinStore) -> None:
    fake = FakePlant(ticks_per_status=400)
    original = fake.status

    def unbounded() -> PlantStatus:
        result = original()
        return result.model_copy(update={"t_start_s": None}) if result.state == "done" else result

    fake.status = unbounded  # type: ignore[method-assign]
    with pytest.raises(IdentifyError) as excinfo:
        asyncio.run(
            run_identification(
                fresh_twin_store, fake, "default", 7, settings=FAST, fit_runner=inline_fit
            )
        )
    assert (excinfo.value.status_code, excinfo.value.code) == (502, "plant_protocol")


def test_an_unexpected_error_is_recorded_before_it_propagates(
    fresh_twin_store: TwinStore,
) -> None:
    fake = FakePlant(ticks_per_status=400)

    async def broken(_: IdentificationWindow) -> FitResult:
        raise KeyError("bug")

    with pytest.raises(KeyError):
        asyncio.run(
            run_identification(
                fresh_twin_store, fake, "default", 7, settings=FAST, fit_runner=broken
            )
        )
    trial_id = next(i for kind, i in fake.calls if kind == "start")
    assert trial_id is not None
    record = fresh_twin_store.load_trial(trial_id)
    assert record is not None and (record.status, record.reason) == ("failed", "internal_error")


# --- review follow-ups --------------------------------------------------------


def _run(store: TwinStore, plant: FakePlant, **kwargs: Any) -> Any:
    kwargs.setdefault("settings", FAST)
    kwargs.setdefault("fit_runner", inline_fit)
    return asyncio.run(run_identification(store, plant, "default", 7, **kwargs))


def test_a_stale_trial_still_running_on_the_plant_is_cancelled_before_the_start(
    fresh_twin_store: TwinStore,
) -> None:
    fake = FakePlant(ticks_per_status=400)
    stale, _ = fresh_twin_store.begin_trial("default", 7, 0, int(60e9))
    # The plant still runs the stale trial when the new request arrives.
    fake.trial_id, fake.seed, fake.state = stale, 7, "running"
    fake.t_start, fake.t_end = 0.0, 1e9
    outcome = _run(fresh_twin_store, fake)
    assert outcome.trial_id != stale
    kinds = [c for c in fake.calls if c[0] != "status"]
    assert kinds[:2] == [("cancel", stale), ("start", outcome.trial_id)]


def test_an_orphan_of_a_failed_run_is_reclaimed(fresh_twin_store: TwinStore) -> None:
    # A run that failed while the plant was unreachable left its trial running.
    fake = FakePlant(ticks_per_status=400)
    orphan, _ = fresh_twin_store.begin_trial("default", 7, _now_ns(), int(60e9))
    fresh_twin_store.update_trial(orphan, status="failed", reason="plant_unreachable")
    fake.trial_id, fake.seed, fake.state = orphan, 7, "running"
    fake.t_start, fake.t_end = 0.0, 1e9
    outcome = _run(fresh_twin_store, fake)
    assert ("cancel", orphan) in fake.calls
    assert outcome.trial_id != orphan


def test_another_sessions_trial_is_not_reclaimed(fresh_twin_store: TwinStore) -> None:
    fake = FakePlant(ticks_per_status=400)
    other, _ = fresh_twin_store.begin_trial("bench-2", 7, _now_ns(), int(60e9))
    fresh_twin_store.update_trial(other, status="failed")
    fake.trial_id, fake.seed, fake.state = other, 7, "running"
    fake.t_start, fake.t_end = 0.0, 1e9
    with pytest.raises(IdentifyError) as excinfo:
        _run(fresh_twin_store, fake)
    assert excinfo.value.code == "plant_busy"
    assert ("cancel", other) not in fake.calls


def test_a_short_outage_of_status_polls_does_not_abort_the_trial(
    fresh_twin_store: TwinStore,
) -> None:
    fake = FakePlant(ticks_per_status=200)
    original = fake.status
    failures = iter([False, True, True, True])

    def flaky() -> PlantStatus:
        if next(failures, False):
            raise PlantError("GET /trial: timed out")
        return original()

    fake.status = flaky  # type: ignore[method-assign]
    outcome = _run(fresh_twin_store, fake)
    assert outcome.n_samples == int(DURATION_S / 60.0) + 1


def test_a_long_outage_of_status_polls_is_502_and_cancels(fresh_twin_store: TwinStore) -> None:
    fake = FakePlant(ticks_per_status=1)
    original = fake.status
    clock = itertools.count(step=7.0)
    polls = itertools.count()

    def gone() -> PlantStatus:
        if next(polls) >= 3:
            raise PlantError("GET /trial: connection refused")
        return original()

    fake.status = gone  # type: ignore[method-assign]
    with pytest.raises(IdentifyError) as excinfo:
        _run(
            fresh_twin_store,
            fake,
            settings=Settings(deadline_s=1e6, poll_s=0.001),
            monotonic=lambda: float(next(clock)),
        )
    assert (excinfo.value.status_code, excinfo.value.code) == (502, "plant_unreachable")
    assert fake.calls[-1][0] == "cancel"


def test_a_plant_too_slow_for_the_deadline_fails_early(fresh_twin_store: TwinStore) -> None:
    # One 60 s sample per poll while the clock reads ~30 s per poll: the plant
    # runs at 2x instead of 60x and the 6 h window would need ~3 h of wall.
    fake = FakePlant(ticks_per_status=1)
    clock = itertools.count(step=10.0)
    with pytest.raises(IdentifyError) as excinfo:
        _run(
            fresh_twin_store,
            fake,
            settings=Settings(deadline_s=3000.0, poll_s=0.001),
            monotonic=lambda: float(next(clock)),
        )
    assert (excinfo.value.status_code, excinfo.value.code) == (504, "deadline_exceeded")
    assert "simulated s per s" in excinfo.value.message
    # Well before the trial or the budget ran out.
    assert fake.t < DURATION_S / 10


def test_a_dead_fit_worker_is_503_not_a_bad_window(fresh_twin_store: TwinStore) -> None:
    from concurrent.futures.process import BrokenProcessPool

    async def crashed(_: IdentificationWindow) -> FitResult:
        raise BrokenProcessPool("worker killed")

    with pytest.raises(IdentifyError) as excinfo:
        _run(fresh_twin_store, FakePlant(ticks_per_status=400), fit_runner=crashed)
    assert (excinfo.value.status_code, excinfo.value.code) == (503, "fit_worker_failed")


def test_a_busy_store_skips_heartbeats_but_not_transitions(
    fresh_twin_store: TwinStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = fresh_twin_store.update_trial
    skipped: list[int] = []

    def busy_on_bare_beats(trial_id: int, **values: Any) -> None:
        if set(values) == {"heartbeat_ns"}:
            skipped.append(trial_id)
            raise StoreBusy("another process writes")
        original(trial_id, **values)

    monkeypatch.setattr(fresh_twin_store, "update_trial", busy_on_bare_beats)
    backlog: list[dict[str, Any]] = []
    fake = FakePlant(post=backlog.append, ticks_per_status=1)
    original_status = fake.status

    def lagging() -> PlantStatus:
        result = original_status()
        while len(backlog) > 2:
            _post_step(backlog.pop(0))
        return result

    async def drain(_: float) -> None:
        if backlog and fake.state == "done":
            _post_step(backlog.pop(0))
        await asyncio.sleep(0)

    fake.status = lagging  # type: ignore[method-assign]
    outcome = _run(fresh_twin_store, fake, sleep=drain)
    assert skipped  # the drain wait beat while the store was busy
    record = original.__self__.load_trial(outcome.trial_id)  # type: ignore[attr-defined]
    assert record is not None and record.status == "succeeded"


def test_trial_ids_start_from_the_wall_clock(fresh_twin_store: TwinStore) -> None:
    # An in-memory store after a restart must not reuse id 1, 2, ... which the
    # plant may still be running.
    first, _ = fresh_twin_store.begin_trial("default", 7, 1_800_000_000 * 10**9, int(60e9))
    assert first == 1_800_000_000
    fresh_twin_store.update_trial(first, status="failed")
    second, _ = fresh_twin_store.begin_trial("default", 7, 1_800_000_000 * 10**9, int(60e9))
    assert second == first + 1


def test_a_window_too_short_to_fit_is_incomplete() -> None:
    with pytest.raises(IncompleteWindow, match="too short"):
        window_from_samples(_samples(3), 600.0, 720.0)


# --- PR #81 review ------------------------------------------------------------


def test_a_plant_restarted_under_the_session_cannot_fit_the_old_runs_window(
    fresh_twin_store: TwinStore,
) -> None:
    # The previous run left the twin's history at t=200 000 s; the rebooted
    # plant starts over at t=0 and every sample it posts is refused (#71).
    _post_step(
        {
            "t": 200_000.0,
            "I_load": DAILY_K,
            "theta_amb": 25.0,
            "theta_oil_meas": 60.0,
            "theta_hs_meas": 70.0,
        }
    )

    def refused(body: dict[str, Any]) -> None:
        with pytest.raises(HTTPException):
            _post_step(body)

    fake = FakePlant(post=refused, ticks_per_status=400)
    with pytest.raises(IdentifyError) as excinfo:
        _run(fresh_twin_store, fake)
    assert (excinfo.value.status_code, excinfo.value.code) == (409, "window_in_the_past")
    assert fake.calls[-1] == ("cancel", excinfo.value.trial_id)


def test_a_busy_store_at_the_end_still_returns_the_fit(
    fresh_twin_store: TwinStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = fresh_twin_store.update_trial

    def busy_on_success(trial_id: int, **values: Any) -> None:
        if values.get("status") == "succeeded":
            raise StoreBusy("another process writes")
        original(trial_id, **values)

    monkeypatch.setattr(fresh_twin_store, "update_trial", busy_on_success)
    outcome = _run(fresh_twin_store, FakePlant(ticks_per_status=400))
    assert outcome.result.condition_number < 1e8
    assert outcome.model_revision is None
    session_model = fresh_twin_store.load_model("default")
    assert session_model.status == "unidentified" and not session_model.detection_eligible
    record = fresh_twin_store.load_trial(outcome.trial_id)
    assert record is not None and record.status == "fitting"


@pytest.mark.parametrize("write", ["running", "bounds", "collecting", "fitting"])
def test_a_busy_store_during_the_trial_is_503(
    plant: FakePlant,
    fresh_twin_store: TwinStore,
    monkeypatch: pytest.MonkeyPatch,
    write: str,
) -> None:
    original = fresh_twin_store.update_trial

    def busy_on_transition(trial_id: int, **values: Any) -> None:
        if values.get("status") == write or (
            write == "bounds" and "t_start_s" in values and "status" not in values
        ):
            raise StoreBusy("another process writes")
        original(trial_id, **values)

    monkeypatch.setattr(fresh_twin_store, "update_trial", busy_on_transition)
    response = identify()
    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail["code"] == "store_busy"
    record = fresh_twin_store.load_trial(detail["trial_id"])
    assert record is not None and record.status == "failed" and record.reason == "store_busy"
    if write in ("running", "bounds"):
        assert plant.calls[-1] == ("cancel", detail["trial_id"])


def test_trial_bounds_are_written_once_not_every_poll(
    fresh_twin_store: TwinStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = fresh_twin_store.update_trial
    writes: list[dict[str, Any]] = []

    def recording(trial_id: int, **values: Any) -> None:
        writes.append(values)
        original(trial_id, **values)

    monkeypatch.setattr(fresh_twin_store, "update_trial", recording)
    _run(fresh_twin_store, FakePlant(ticks_per_status=20))
    with_bounds = [w for w in writes if "t_start_s" in w and "status" not in w]
    # pending (no bounds yet) -> running: two distinct pairs at most.
    assert 1 <= len(with_bounds) <= 2
    assert len(writes) > 10


@pytest.mark.parametrize("stage", ["running", "fitting"])
def test_superseded_trial_is_409_without_rewriting_terminal_record_or_error_log(
    plant: FakePlant,
    fresh_twin_store: TwinStore,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    stage: str,
) -> None:
    original = fresh_twin_store.update_trial
    replacements: list[int] = []

    def take_over(trial_id: int, **values: Any) -> int | None:
        if values.get("status") == stage and not replacements:
            current = fresh_twin_store.load_trial(trial_id)
            assert current is not None
            lease_ns = int(FAST.lease_s * 1e9)
            replacement, stale = fresh_twin_store.begin_trial(
                "default", 9, current.heartbeat_ns + lease_ns, lease_ns
            )
            assert stale is not None and stale.trial_id == trial_id
            replacements.append(replacement)
        return original(trial_id, **values)

    monkeypatch.setattr(fresh_twin_store, "update_trial", take_over)
    response = identify()
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "trial_superseded"
    previous = fresh_twin_store.load_trial(detail["trial_id"])
    assert previous is not None
    assert (previous.status, previous.reason) == ("interrupted", "orchestrator_lost")
    replacement = fresh_twin_store.load_trial(replacements[0])
    assert replacement is not None and replacement.status == "starting"
    assert fresh_twin_store.load_model("default").candidate == replacement
    if stage == "running":
        assert plant.calls[-1] == ("cancel", detail["trial_id"])
    assert ("cancel", replacement.trial_id) not in plant.calls
    warnings = [r for r in caplog.records if getattr(r, "reason", None) == "trial_superseded"]
    assert len(warnings) == 1
    warning = warnings[0]
    assert warning.levelno == logging.WARNING and warning.exc_info is None
    assert getattr(warning, "trial_id", None) == detail["trial_id"]
    assert getattr(warning, "session_id", None) == "default"
    assert not any(r.levelno >= logging.ERROR for r in caplog.records)


def test_a_busy_store_during_abort_still_logs_persistence_failure(
    plant: FakePlant, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def busy(trial_id: int, **values: Any) -> None:
        raise StoreBusy("another process writes")

    monkeypatch.setattr(twin.api.store, "update_trial", busy)
    assert identify().status_code == 503
    errors = [r for r in caplog.records if r.getMessage() == "could not persist the trial outcome"]
    assert len(errors) == 1 and errors[0].levelno == logging.ERROR
    assert errors[0].exc_info is not None


def test_openapi_422_admits_both_bodies() -> None:
    schema = twin.api.app.openapi()["paths"]["/twin/identify"]["post"]["responses"]["422"]
    refs = {s["$ref"] for s in schema["content"]["application/json"]["schema"]["anyOf"]}
    assert refs == {
        "#/components/schemas/IdentifyErrorBody",
        "#/components/schemas/ValidationErrorBody",
    }
