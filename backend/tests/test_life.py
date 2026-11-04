"""Insulation life consumed by integrating V(θ_h) (tarefa 2.4)."""

import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import strategies as st

import twin.api
from twin.life import (
    HALVING_K,
    REFERENCE_HOTSPOT_K,
    SECONDS_PER_HOUR,
    FloatArray,
    cumulative_life_s,
    life_increment_s,
    relative_aging_rate,
    relative_aging_rate_array,
)
from twin.model import NOMINAL, steady_state, step, theta_hotspot_k
from twin.storage import TwinStore

client = TestClient(twin.api.app)
ZERO_C = 273.15
# IEC 60076-7's reference ambient. It is what makes the DoD of this task a
# round number: at K = 1 the nominal rises sum to 20 + 55 + 23 = 98 °C, the
# reference hot-spot, so nominal load ages the insulation at exactly 1 h/h.
AMB_C = 20.0


def _post(body: dict[str, Any]) -> Any:
    response = client.post("/twin/step", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _sample(t: float, k: float, **extra: Any) -> dict[str, Any]:
    # The measured temperatures are irrelevant to life: the twin integrates its
    # own prediction, so they are only here to satisfy the contract.
    return {
        "t": t,
        "I_load": k,
        "theta_amb": AMB_C,
        "theta_oil_meas": 70.0,
        "theta_hs_meas": 90.0,
        **extra,
    }


# --- the aging law ------------------------------------------------------------


def test_reference_hotspot_ages_at_unit_rate() -> None:
    assert relative_aging_rate(REFERENCE_HOTSPOT_K) == 1.0
    assert relative_aging_rate(REFERENCE_HOTSPOT_K + HALVING_K) == pytest.approx(2.0)
    assert relative_aging_rate(REFERENCE_HOTSPOT_K - HALVING_K) == pytest.approx(0.5)


def test_reference_hotspot_is_98_celsius() -> None:
    assert REFERENCE_HOTSPOT_K == pytest.approx(98.0 + ZERO_C)


def test_array_and_scalar_rates_agree() -> None:
    theta = REFERENCE_HOTSPOT_K + np.array([-30.0, -6.0, 0.0, 6.0, 40.0])
    expected = [relative_aging_rate(float(x)) for x in theta]
    assert relative_aging_rate_array(theta) == pytest.approx(expected)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_hotspot_is_rejected(bad: float) -> None:
    with pytest.raises(ValueError, match="finite"):
        relative_aging_rate(bad)
    with pytest.raises(ValueError, match="finite"):
        relative_aging_rate_array(np.array([REFERENCE_HOTSPOT_K, bad]))
    with pytest.raises(ValueError, match="finite"):
        life_increment_s(REFERENCE_HOTSPOT_K, bad, 60.0)
    with pytest.raises(ValueError, match="finite"):
        life_increment_s(REFERENCE_HOTSPOT_K, REFERENCE_HOTSPOT_K, bad)


def test_negative_interval_is_rejected() -> None:
    with pytest.raises(ValueError, match="non-negative"):
        life_increment_s(REFERENCE_HOTSPOT_K, REFERENCE_HOTSPOT_K, -1.0)


def test_zero_interval_consumes_nothing() -> None:
    assert life_increment_s(REFERENCE_HOTSPOT_K + 40.0, REFERENCE_HOTSPOT_K + 40.0, 0.0) == 0.0


@given(
    theta_start=st.floats(min_value=250.0, max_value=500.0),
    theta_end=st.floats(min_value=250.0, max_value=500.0),
    dt_s=st.floats(min_value=0.0, max_value=3600.0),
)
def test_increment_lies_between_the_endpoint_rectangles(
    theta_start: float, theta_end: float, dt_s: float
) -> None:
    # Any sane quadrature of a monotone-in-θ integrand is bracketed by holding
    # the colder and the hotter end for the whole interval. The property is
    # what rules out a sign slip or a swapped argument, whatever the rule.
    rates = [relative_aging_rate(theta_start), relative_aging_rate(theta_end)]
    got = life_increment_s(theta_start, theta_end, dt_s)
    assert min(rates) * dt_s <= got <= max(rates) * dt_s
    # Order of the ends must not matter: time is reversible in the integrand.
    assert got == pytest.approx(life_increment_s(theta_end, theta_start, dt_s))


# --- DoD: nominal load for 24 h consumes 24 h of life -------------------------


def _twin_hotspot_trajectory(k_load: float, dt_s: float, n: int) -> tuple[FloatArray, FloatArray]:
    """The twin's own hot-spot at n+1 samples of `dt_s`, held at `k_load`."""
    amb = AMB_C + ZERO_C
    y = steady_state(NOMINAL, k_load, amb)
    theta = [float(theta_hotspot_k(y))]
    for _ in range(n):
        y = step(y, NOMINAL, k_load, amb, dt_s)
        theta.append(float(theta_hotspot_k(y)))
    return np.array(theta), np.arange(n + 1, dtype=np.float64) * dt_s


def test_nominal_load_for_24h_consumes_24h_of_life() -> None:
    theta, t = _twin_hotspot_trajectory(1.0, 60.0, 24 * 60)
    life_h = float(cumulative_life_s(theta, t)[-1]) / SECONDS_PER_HOUR
    # Equality, not an approximation with slack: at nominal load and the
    # reference ambient the twin sits exactly on 98 °C, so V = 1 at every
    # sample and the quadrature has nothing to approximate.
    assert life_h == pytest.approx(24.0, rel=1e-12)


def test_overload_ages_faster_and_light_load_slower() -> None:
    nominal = cumulative_life_s(*_twin_hotspot_trajectory(1.0, 60.0, 60))[-1]
    hot = cumulative_life_s(*_twin_hotspot_trajectory(1.2, 60.0, 60))[-1]
    cold = cumulative_life_s(*_twin_hotspot_trajectory(0.6, 60.0, 60))[-1]
    assert cold < nominal < hot
    # At K = 1.2 the twin settles at 120.2 °C, 22.2 K over the reference, so
    # it ages 2^(22.2/6) ≈ 13 times faster: the point of the exponential law is
    # that a 20 % overload is not a 20 % problem.
    assert hot / nominal == pytest.approx(13.0, rel=0.02)


# --- DoD: no systematic error against the sampling step -----------------------


# A hot-spot history with a daily swing and an hourly ripple on top, in kelvin.
# Analytic on purpose: the quadrature error has to be measured against the
# integral of a known θ_h(t), not against another numerical integration of the
# ODE, whose own discretization error (~4e-4 over a day) would swamp it.
def _analytic_hotspot_k(t_s: FloatArray) -> FloatArray:
    out: FloatArray = (
        REFERENCE_HOTSPOT_K
        + 18.0 * np.sin(2.0 * np.pi * t_s / 86400.0)
        + 3.0 * np.sin(2.0 * np.pi * t_s / 3600.0)
    )
    return out


def _analytic_life_s(duration_s: float, dt_s: float) -> float:
    t = np.arange(0.0, duration_s + 0.5 * dt_s, dt_s)
    return float(cumulative_life_s(_analytic_hotspot_k(t), t)[-1])


@pytest.mark.parametrize(("dt_s", "tolerance"), [(60.0, 1e-7), (300.0, 2e-6), (600.0, 1e-5)])
def test_sampling_step_barely_moves_the_integral(dt_s: float, tolerance: float) -> None:
    day = 86400.0
    reference = _analytic_life_s(day, 1.0)
    assert abs(_analytic_life_s(day, dt_s) / reference - 1.0) < tolerance


def test_error_does_not_grow_with_the_length_of_the_run() -> None:
    # The point of the trapezoid (see `life_increment_s`): its composite error
    # telescopes into the two endpoint slopes, so integrating three days at the
    # plant's 60 s sampling is no less accurate per hour than integrating one.
    # A rule with a per-interval bias would show three times the error here.
    day = 86400.0
    one = abs(_analytic_life_s(day, 60.0) / _analytic_life_s(day, 1.0) - 1.0)
    three = abs(_analytic_life_s(3 * day, 60.0) / _analytic_life_s(3 * day, 1.0) - 1.0)
    assert three < 2.0 * one + 1e-12


def test_cumulative_matches_the_online_accumulation() -> None:
    # The batch form and the one `/twin/step` runs must be the same integral.
    theta, t = _twin_hotspot_trajectory(0.9, 60.0, 50)
    online = 0.0
    for i in range(theta.size - 1):
        online += life_increment_s(float(theta[i]), float(theta[i + 1]), float(t[i + 1] - t[i]))
    assert float(cumulative_life_s(theta, t)[-1]) == pytest.approx(online, rel=1e-12)


def test_cumulative_starts_at_zero_and_is_non_decreasing() -> None:
    theta, t = _twin_hotspot_trajectory(1.1, 60.0, 20)
    out = cumulative_life_s(theta, t)
    assert out[0] == 0.0
    assert np.all(np.diff(out) > 0.0)


@pytest.mark.parametrize("n", [0, 1])
def test_cumulative_of_a_trajectory_with_no_interval_is_zero(n: int) -> None:
    out = cumulative_life_s(np.full(n, REFERENCE_HOTSPOT_K), np.zeros(n))
    assert out.shape == (n,)
    assert not out.any()


def test_cumulative_rejects_mismatched_or_unordered_times() -> None:
    theta = np.full(3, REFERENCE_HOTSPOT_K)
    with pytest.raises(ValueError, match="same length"):
        cumulative_life_s(theta, np.array([0.0, 60.0]))
    with pytest.raises(ValueError, match="non-decreasing"):
        cumulative_life_s(theta, np.array([0.0, 120.0, 60.0]))


# --- DoD: the value travels with the session state ----------------------------


def test_first_sample_of_a_session_consumes_no_life() -> None:
    # No interval has elapsed yet, so there is nothing to integrate over.
    assert _post(_sample(0.0, 1.0))["life_consumed_h"] == 0.0


def test_nominal_load_reports_one_hour_of_life_per_hour() -> None:
    body = {}
    for i in range(60):
        body = _post(_sample(60.0 * i, 1.0))
    # 59 intervals of 60 s at exactly 98 °C.
    assert body["life_consumed_h"] == pytest.approx(59.0 / 60.0, rel=1e-9)


def test_light_load_consumes_less_than_the_elapsed_time() -> None:
    for i in range(10):
        body = _post(_sample(60.0 * i, 0.5))
    assert 0.0 < body["life_consumed_h"] < 9.0 / 60.0


def test_life_accumulates_across_a_backend_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    samples = [_sample(60.0 * i, 1.0) for i in range(10)]
    uninterrupted = [_post(s)["life_consumed_h"] for s in samples]

    path = tmp_path / "twin.db"
    monkeypatch.setattr(twin.api, "store", TwinStore(path))
    resumed = [_post(s)["life_consumed_h"] for s in samples[:5]]
    twin.api.store.close()
    # A new store on the same file is what a restarted backend opens: the
    # integral has to pick up from the life the last committed state carries,
    # not from zero.
    monkeypatch.setattr(twin.api, "store", TwinStore(path))
    resumed += [_post(s)["life_consumed_h"] for s in samples[5:]]
    twin.api.store.close()
    assert resumed == uninterrupted
    assert resumed[-1] > 0.0


def test_sessions_accumulate_life_independently() -> None:
    for i in range(5):
        hot = _post(_sample(60.0 * i, 1.3, session_id="hot"))
        cold = _post(_sample(60.0 * i, 0.7, session_id="cold"))
    assert hot["life_consumed_h"] > cold["life_consumed_h"]


def test_a_sample_gap_integrates_life_over_the_substeps() -> None:
    # A gap (sample_ring overflow in a long outage) is integrated in substeps
    # of at most PROFILE_STEP_S, and the aging follows them. It has to: V
    # doubles every 6 K, and over an hour of rising load the hot-spot moves
    # tens of kelvin, so the trapezoid between the gap's two ends alone would
    # read far too much.
    def ramp(t: float) -> float:
        return 0.4 + 1.0 * t / 3600.0

    for i in range(61):
        fine = _post(_sample(60.0 * i, ramp(60.0 * i), session_id="fine"))
    start = _post(_sample(0.0, ramp(0.0), session_id="gap"))
    gap = _post(_sample(3600.0, ramp(3600.0), session_id="gap"))

    # 3600 s in substeps of 60 s is the resolution the uninterrupted session
    # had, and the substep load is the same midpoint, so the two integrals have
    # to agree to the model's tolerance.
    assert gap["life_consumed_h"] == pytest.approx(fine["life_consumed_h"], rel=1e-3)

    # For scale: the trapezoid between the gap's two ends, which is what a
    # single step over the whole hour would have integrated.
    two_ends_h = (
        life_increment_s(start["theta_hs_pred"] + ZERO_C, gap["theta_hs_pred"] + ZERO_C, 3600.0)
        / SECONDS_PER_HOUR
    )
    assert two_ends_h > 1.3 * gap["life_consumed_h"]
