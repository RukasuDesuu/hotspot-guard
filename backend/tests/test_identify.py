from dataclasses import replace
from time import perf_counter

import numpy as np
import pytest

from twin.identify import IdentificationWindow, fit
from twin.model import NOMINAL, FloatArray, TwinParams, simulate


def trial_window(*, noise_k: float = 0.0) -> tuple[IdentificationWindow, TwinParams]:
    """Independent exact recurrence: never use the twin to generate fit data."""
    p = TwinParams(tau_o_s=9720.0, tau_w_s=394.8, dtheta_or_k=57.2, dtheta_hr_k=21.85)
    t = np.arange(0.0, 21601.0, 60.0)
    rng = np.random.default_rng(1701)
    bits = rng.choice([-1.0, 1.0], size=73)
    k = np.where(
        t < 600.0, 0.3, np.where(t < 3600.0, 1.0, 1.0 + 0.15 * bits[(t / 300).astype(int)])
    )
    amb = 298.15 + 2.0 * np.sin(t / 7200.0)
    oil = np.empty_like(t)
    gradient = np.empty_like(t)
    # Start out of equilibrium, as when a window cuts an already running trial.
    oil[0], gradient[0] = 320.0, 9.0
    for i, dt in enumerate(np.diff(t)):
        oil_ss = amb[i] + p.dtheta_or_k * ((1 + 6 * k[i] ** 2) / 7) ** 0.8
        gradient_ss = p.dtheta_hr_k * k[i] ** 1.3
        oil[i + 1] = oil_ss + (oil[i] - oil_ss) * np.exp(-dt / p.tau_o_s)
        gradient[i + 1] = gradient_ss + (gradient[i] - gradient_ss) * np.exp(-dt / p.tau_w_s)
    measured = np.vstack([oil, oil + gradient])
    measured += rng.normal(0.0, noise_k, size=measured.shape)
    return IdentificationWindow(t, k, amb, measured[0], measured[1]), p


def thermal_vector(p: TwinParams) -> FloatArray:
    return np.array([p.tau_o_s, p.tau_w_s, p.dtheta_or_k, p.dtheta_hr_k])


def test_recovers_four_parameters_from_six_hours_in_under_30_seconds() -> None:
    window, truth = trial_window()
    start = perf_counter()
    result = fit(window)
    elapsed = perf_counter() - start
    assert elapsed < 30.0
    np.testing.assert_allclose(thermal_vector(result.params), thermal_vector(truth), rtol=1e-3)
    assert (result.params.r_ratio, result.params.x_exp, result.params.y_exp) == (6.0, 0.8, 1.3)
    assert result.rms_k < 1e-4
    assert result.jacobian.shape == (720, 4)
    assert np.isfinite(result.jacobian).all()
    assert result.nfev > 0


def test_noisy_fit_reports_actual_rms_and_improves_on_nameplate() -> None:
    window, truth = trial_window(noise_k=0.3)
    result = fit(window)
    y0 = np.array([window.theta_oil_k[0], window.theta_hs_k[0] - window.theta_oil_k[0]])
    fitted = simulate(y0, result.params, window.t_s, window.k_load, window.theta_amb_k)
    expected = np.concatenate(
        [fitted[0, 1:] - window.theta_oil_k[1:], fitted[:, 1:].sum(axis=0) - window.theta_hs_k[1:]]
    )
    np.testing.assert_allclose(result.residual_k, expected)
    assert result.rms_k == pytest.approx(np.sqrt(np.mean(expected**2)))
    assert 0.25 < result.rms_k < 0.4
    assert np.linalg.norm(thermal_vector(result.params) / thermal_vector(truth) - 1) < 0.05
    nominal = simulate(y0, NOMINAL, window.t_s, window.k_load, window.theta_amb_k)
    nominal_rss = np.sum((nominal[0, 1:] - window.theta_oil_k[1:]) ** 2)
    nominal_rss += np.sum((nominal[:, 1:].sum(axis=0) - window.theta_hs_k[1:]) ** 2)
    assert np.sum(expected**2) < nominal_rss


@pytest.mark.parametrize("field", ["t_s", "k_load", "theta_amb_k", "theta_oil_k", "theta_hs_k"])
@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf])
def test_non_finite_input_is_rejected(field: str, bad: float) -> None:
    window, _ = trial_window()
    values = getattr(window, field).copy()
    values[5] = bad
    with pytest.raises(ValueError, match="finite"):
        fit(replace(window, **{field: values}))


@pytest.mark.parametrize(
    ("field", "values"),
    [
        ("t_s", np.array([])),
        ("t_s", np.array([0.0, 1.0, 2.0])),
        ("k_load", np.ones((361, 1))),
        ("theta_oil_k", np.ones(360)),
        ("t_s", np.zeros(361)),
        ("t_s", -np.arange(361.0)),
        ("k_load", np.full(361, -0.1)),
        ("k_load", np.full(361, 1.51)),
        ("theta_amb_k", np.zeros(361)),
        ("theta_oil_k", np.full(361, -1.0)),
        ("theta_hs_k", np.zeros(361)),
    ],
)
def test_invalid_window_is_rejected(field: str, values: FloatArray) -> None:
    window, _ = trial_window()
    with pytest.raises(ValueError):
        fit(replace(window, **{field: values}))


def test_exhausted_budget_is_not_reported_as_a_fit() -> None:
    window, _ = trial_window()
    with pytest.raises(RuntimeError, match="converge"):
        fit(window, max_nfev=1)
