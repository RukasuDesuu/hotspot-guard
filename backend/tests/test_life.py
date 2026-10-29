import math

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from twin.life import (
    REFERENCE_HOTSPOT_K,
    LifeEstimator,
    aging_rate,
    aging_rate_array,
    life_consumed_h,
)

# K = 1 at 20 °C ambient: 20 + Δθ_or 55 + Δθ_hr 23 = 98 °C, the reference hotspot.
NOMINAL_HOTSPOT_K = 293.15 + 55.0 + 23.0


def test_aging_rate_reference_and_doubling() -> None:
    assert aging_rate(REFERENCE_HOTSPOT_K) == 1.0
    assert aging_rate(REFERENCE_HOTSPOT_K + 6.0) == pytest.approx(2.0)
    assert aging_rate(REFERENCE_HOTSPOT_K - 12.0) == pytest.approx(0.25)
    theta = np.array([REFERENCE_HOTSPOT_K - 6.0, REFERENCE_HOTSPOT_K, REFERENCE_HOTSPOT_K + 6.0])
    np.testing.assert_allclose(aging_rate_array(theta), [0.5, 1.0, 2.0])


def test_nominal_load_for_24h_consumes_24h() -> None:
    # WBS 2.4 DoD: unit aging under nominal load.
    assert NOMINAL_HOTSPOT_K == pytest.approx(REFERENCE_HOTSPOT_K)
    est = LifeEstimator()
    for t in np.arange(0.0, 86400.0 + 1.0, 60.0):
        est.update(float(t), NOMINAL_HOTSPOT_K)
    assert est.consumed_h == pytest.approx(24.0, rel=1e-12)


def test_daily_cycle_matches_exact_integral_without_bias() -> None:
    # A ±10 K daily swing around the reference, sampled at the plant's 60 s.
    # V is convex in θ_h, so this is where a rectangle rule would drift. Over a
    # full period ∫ exp(a·sin ωt) dt = T·I0(a) exactly, with a = 10·ln2/6.
    amp = 10.0

    def theta(t: float) -> float:
        return REFERENCE_HOTSPOT_K + amp * math.sin(2.0 * math.pi * t / 86400.0)

    exact_h = 24.0 * float(np.i0(amp * math.log(2.0) / 6.0))
    est = LifeEstimator()
    for t in np.arange(0.0, 86400.0 + 1.0, 60.0):
        est.update(float(t), theta(float(t)))
    assert est.consumed_h == pytest.approx(exact_h, rel=1e-5)


def test_long_session_sum_does_not_drift() -> None:
    # 300k samples at 0.1 s with a hotspot that makes every term inexact. The
    # compensated online sum must match the exactly rounded math.fsum of the
    # batch form; a plain running sum lands measurably off.
    n = 300_000
    t = np.arange(n, dtype=np.float64) * 0.1
    theta = np.full(n, REFERENCE_HOTSPOT_K + 1.0)
    est = LifeEstimator()
    naive = 0.0
    prev = None
    for ti, th in zip(t, theta, strict=True):
        est.update(float(ti), float(th))
        if prev is not None:
            naive += 0.5 * (aging_rate(prev[1]) + aging_rate(float(th))) * (float(ti) - prev[0])
        prev = (float(ti), float(th))
    exact_h = life_consumed_h(t, theta)
    assert est.consumed_h == pytest.approx(exact_h, rel=1e-15)
    assert abs(naive / 3600.0 - exact_h) > abs(est.consumed_h - exact_h)


def test_first_sample_only_anchors() -> None:
    est = LifeEstimator()
    assert est.update(100.0, REFERENCE_HOTSPOT_K + 30.0) == 0.0
    assert est.state.last_t_s == 100.0


def test_resent_or_out_of_order_sample_adds_nothing() -> None:
    est = LifeEstimator()
    est.update(0.0, REFERENCE_HOTSPOT_K)
    est.update(3600.0, REFERENCE_HOTSPOT_K)
    assert est.consumed_h == pytest.approx(1.0)
    est.update(3600.0, REFERENCE_HOTSPOT_K + 60.0)  # retry of the same t
    est.update(1800.0, REFERENCE_HOTSPOT_K + 60.0)  # stale backlog entry
    assert est.consumed_h == pytest.approx(1.0)
    # The stale samples must not have moved the trapezoid's left edge either.
    est.update(7200.0, REFERENCE_HOTSPOT_K)
    assert est.consumed_h == pytest.approx(2.0)


def test_state_round_trip_resumes_the_integral() -> None:
    a = LifeEstimator()
    for t in range(0, 7201, 60):
        a.update(float(t), REFERENCE_HOTSPOT_K + 6.0)
    b = LifeEstimator(a.state)
    for t in range(7260, 14401, 60):
        a.update(float(t), REFERENCE_HOTSPOT_K + 6.0)
        b.update(float(t), REFERENCE_HOTSPOT_K + 6.0)
    assert b.consumed_h == a.consumed_h == pytest.approx(8.0)


@settings(max_examples=50, deadline=None)
@given(
    theta=st.lists(st.floats(330.0, 420.0), min_size=2, max_size=200),
    dt=st.floats(1.0, 600.0),
)
def test_online_and_batch_agree(theta: list[float], dt: float) -> None:
    t = np.arange(len(theta), dtype=np.float64) * dt
    est = LifeEstimator()
    for ti, th in zip(t, theta, strict=True):
        est.update(float(ti), th)
    assert est.consumed_h == pytest.approx(life_consumed_h(t, np.array(theta)), rel=1e-12)


def test_batch_edge_cases_and_validation() -> None:
    assert life_consumed_h(np.array([]), np.array([])) == 0.0
    assert life_consumed_h(np.array([5.0]), np.array([REFERENCE_HOTSPOT_K])) == 0.0
    with pytest.raises(ValueError):
        life_consumed_h(np.array([0.0, 1.0]), np.array([REFERENCE_HOTSPOT_K]))
    with pytest.raises(ValueError):
        life_consumed_h(np.array([1.0, 0.0]), np.full(2, REFERENCE_HOTSPOT_K))
    with pytest.raises(ValueError):
        LifeEstimator().update(math.nan, REFERENCE_HOTSPOT_K)
    with pytest.raises(ValueError):
        LifeEstimator().update(0.0, math.inf)
