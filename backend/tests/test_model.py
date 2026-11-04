import math

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from twin.model import (
    NOMINAL,
    TwinParams,
    derivative,
    jacobian,
    simulate,
    steady_dtheta_h_k,
    steady_dtheta_oil_k,
    steady_state,
    step,
    theta_hotspot_k,
)

T_AMB = 298.15
# WBS 2.1 DoD: the twin reproduces the constant-K analytic curve within ±0.01 K.
TOL_K = 0.01


def analytic(y0: np.ndarray, p: TwinParams, k: float, amb: float, t: np.ndarray) -> np.ndarray:
    # Both ODEs are first-order linear with constant forcing under constant K,
    # so each state relaxes exponentially to its steady value with its own τ.
    oil_ss = amb + steady_dtheta_oil_k(p, k)
    h_ss = steady_dtheta_h_k(p, k)
    return np.vstack(
        [
            oil_ss + (y0[0] - oil_ss) * np.exp(-t / p.tau_o_s),
            h_ss + (y0[1] - h_ss) * np.exp(-t / p.tau_w_s),
        ]
    )


def test_nominal_params_match_spec() -> None:
    assert NOMINAL.tau_o_s == 9000.0
    assert NOMINAL.tau_w_s == 420.0
    assert (NOMINAL.dtheta_or_k, NOMINAL.dtheta_hr_k) == (55.0, 23.0)
    assert (NOMINAL.r_ratio, NOMINAL.x_exp, NOMINAL.y_exp) == (6.0, 0.8, 1.3)


def test_rated_load_steady_state_is_the_rated_rises() -> None:
    # At K = 1 the loss ratio is 1, so the rises are the nameplate values exactly.
    y = steady_state(NOMINAL, 1.0, T_AMB)
    assert y[0] == pytest.approx(T_AMB + 55.0)
    assert y[1] == pytest.approx(23.0)
    assert theta_hotspot_k(y) == pytest.approx(T_AMB + 78.0)


def test_steady_state_is_a_fixed_point() -> None:
    y = steady_state(NOMINAL, 0.8, T_AMB)
    np.testing.assert_allclose(derivative(y, NOMINAL, 0.8, T_AMB), 0.0, atol=1e-12)
    np.testing.assert_allclose(step(y, NOMINAL, 0.8, T_AMB, 3600.0), y, atol=1e-6)


def test_negative_load_saturates_at_no_load() -> None:
    assert steady_dtheta_h_k(NOMINAL, -0.5) == 0.0
    assert steady_dtheta_oil_k(NOMINAL, -0.5) == steady_dtheta_oil_k(NOMINAL, 0.0)


@pytest.mark.parametrize(
    ("y0", "k"),
    [
        # Cold start to rated load: the full oil transient, ~78 K of hotspot swing.
        (np.array([T_AMB, 0.0]), 1.0),
        # Overload step from the daily-profile mean.
        (steady_state(NOMINAL, 0.6, T_AMB), 1.5),
        # Load drop: both states decay.
        (steady_state(NOMINAL, 1.2, T_AMB), 0.3),
    ],
)
def test_constant_load_matches_analytic_curve(y0: np.ndarray, k: float) -> None:
    # 24 h at 60 s per sample: the cadence the twin sees from the plant, and
    # long enough (~9.6 τ_o) to cover the transient and the settled tail.
    t = np.arange(0.0, 86400.0 + 1.0, 60.0)
    y = simulate(y0, NOMINAL, t, np.full_like(t, k), np.full_like(t, T_AMB))
    expected = analytic(y0, NOMINAL, k, T_AMB, t)
    assert np.max(np.abs(y - expected)) < TOL_K
    assert np.max(np.abs(theta_hotspot_k(y) - theta_hotspot_k(expected))) < TOL_K


@settings(max_examples=40, deadline=None)
@given(
    k=st.floats(0.0, 1.5),
    amb=st.floats(253.15, 323.15),
    oil0=st.floats(-20.0, 100.0),
    h0=st.floats(0.0, 40.0),
    dt=st.floats(1.0, 7200.0),
    tau_scale=st.floats(0.5, 2.0),
)
def test_single_step_matches_analytic_over_param_space(
    k: float, amb: float, oil0: float, h0: float, dt: float, tau_scale: float
) -> None:
    # Fase 3 will move τ_o and τ_w inside their bounds; the tolerance must hold
    # there too, not only at nameplate.
    p = TwinParams(tau_o_s=9000.0 * tau_scale, tau_w_s=420.0 * tau_scale)
    y0 = np.array([amb + oil0, h0])
    y = step(y0, p, k, amb, dt)
    expected = analytic(y0, p, k, amb, np.array([dt]))[:, 0]
    np.testing.assert_allclose(y, expected, rtol=0.0, atol=TOL_K)


def test_derivative_is_vectorized_over_columns() -> None:
    ys = np.array([[T_AMB, T_AMB + 40.0, T_AMB + 80.0], [0.0, 10.0, 30.0]])
    batched = derivative(ys, NOMINAL, 0.9, T_AMB)
    for j in range(ys.shape[1]):
        np.testing.assert_array_equal(batched[:, j], derivative(ys[:, j], NOMINAL, 0.9, T_AMB))


def test_jacobian_matches_finite_difference() -> None:
    y = np.array([T_AMB + 30.0, 12.0])
    eps = 1e-3
    fd = np.column_stack(
        [
            (derivative(y + eps * e, NOMINAL, 1.1, T_AMB) - derivative(y, NOMINAL, 1.1, T_AMB))
            / eps
            for e in np.eye(2)
        ]
    )
    np.testing.assert_allclose(jacobian(NOMINAL), fd, rtol=1e-9, atol=1e-15)


def test_piecewise_load_switches_at_the_sample() -> None:
    # Input held on [t_i, t_{i+1}): a step at t = 3600 s must not leak into the
    # first interval, and the second interval starts from the first's end state.
    t = np.array([0.0, 3600.0, 7200.0])
    y0 = steady_state(NOMINAL, 0.5, T_AMB)
    y = simulate(y0, NOMINAL, t, np.array([0.5, 1.2, 1.2]), np.full(3, T_AMB))
    np.testing.assert_allclose(y[:, 1], y0, atol=1e-6)
    expected = analytic(y0, NOMINAL, 1.2, T_AMB, np.array([3600.0]))[:, 0]
    np.testing.assert_allclose(y[:, 2], expected, atol=TOL_K)


def test_simulate_edge_cases() -> None:
    y0 = steady_state(NOMINAL, 1.0, T_AMB)
    assert simulate(y0, NOMINAL, np.array([]), np.array([]), np.array([])).shape == (2, 0)
    one = simulate(y0, NOMINAL, np.array([5.0]), np.array([1.0]), np.array([T_AMB]))
    np.testing.assert_array_equal(one[:, 0], y0)
    np.testing.assert_array_equal(step(y0, NOMINAL, 0.2, T_AMB, 0.0), y0)


def test_rejects_bad_inputs() -> None:
    y0 = steady_state(NOMINAL, 1.0, T_AMB)
    with pytest.raises(ValueError):
        TwinParams(tau_o_s=0.0)
    with pytest.raises(ValueError):
        TwinParams(tau_w_s=-1.0)
    with pytest.raises(ValueError):
        step(y0, NOMINAL, 1.0, T_AMB, -1.0)
    with pytest.raises(ValueError):
        simulate(y0, NOMINAL, np.array([0.0, 1.0]), np.array([1.0]), np.array([T_AMB]))
    with pytest.raises(ValueError):
        simulate(y0, NOMINAL, np.array([1.0, 0.0]), np.ones(2), np.full(2, T_AMB))


def test_non_finite_state_raises() -> None:
    # A state that cannot be integrated must raise rather than hand back garbage
    # that would be reported as a prediction.
    with pytest.raises(ValueError):
        step(np.array([math.inf, 0.0]), NOMINAL, 1.0, T_AMB, 60.0)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_forcing_raises(bad: float) -> None:
    # The solve succeeds on a non-finite forcing: NaN ambient returns a NaN
    # state and NaN load is saturated to zero by `_safe_load`, so neither the
    # solver's status nor the finiteness of the result catches it. Fase 3 feeds
    # `simulate` from the log, where one such sample would otherwise become a
    # NaN residual inside `least_squares`.
    y0 = steady_state(NOMINAL, 1.0, T_AMB)
    with pytest.raises(ValueError):
        step(y0, NOMINAL, 1.0, bad, 60.0)
    with pytest.raises(ValueError):
        step(y0, NOMINAL, bad, T_AMB, 60.0)
    with pytest.raises(ValueError):
        step(y0, NOMINAL, 1.0, T_AMB, bad)
    with pytest.raises(ValueError):
        simulate(y0, NOMINAL, np.array([0.0, 60.0]), np.array([1.0, 1.0]), np.full(2, bad))
