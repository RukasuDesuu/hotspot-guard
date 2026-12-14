from dataclasses import replace
from time import perf_counter
from types import SimpleNamespace
from typing import cast

import numpy as np
import pytest
from scipy import stats

from twin.host_plant import identification_plant_run
from twin.identify import (
    MAX_CONDITION_NUMBER,
    THERMAL_LOWER,
    THERMAL_NAMEPLATE,
    THERMAL_UPPER,
    IdentificationWindow,
    InsufficientExcitation,
    InvalidFit,
    fit,
)
from twin.model import NOMINAL, FloatArray, TwinParams


def exact_trajectory(
    p: TwinParams, t: FloatArray, k: FloatArray, amb: FloatArray, y0: FloatArray
) -> FloatArray:
    predicted = np.empty((2, t.size))
    predicted[:, 0] = y0
    for i, dt in enumerate(np.diff(t)):
        oil_ss = amb[i] + p.dtheta_or_k * ((1 + p.r_ratio * k[i] ** 2) / (1 + p.r_ratio)) ** p.x_exp
        gradient_ss = p.dtheta_hr_k * k[i] ** p.y_exp
        predicted[0, i + 1] = oil_ss + (predicted[0, i] - oil_ss) * np.exp(-dt / p.tau_o_s)
        predicted[1, i + 1] = gradient_ss + (predicted[1, i] - gradient_ss) * np.exp(
            -dt / p.tau_w_s
        )
    return predicted


def trial_window(
    *, noise_k: float = 0.0, seed: int = 1701, initial_gradient_k: float = 9.0
) -> tuple[IdentificationWindow, TwinParams]:
    """Independent exact recurrence: never use the twin to generate fit data."""
    p = TwinParams(tau_o_s=9720.0, tau_w_s=394.8, dtheta_or_k=57.2, dtheta_hr_k=21.85)
    t = np.arange(0.0, 21601.0, 60.0)
    rng = np.random.default_rng(seed)
    bits = rng.choice([-1.0, 1.0], size=73)
    k = np.where(
        t < 600.0, 0.3, np.where(t < 3600.0, 1.0, 1.0 + 0.15 * bits[(t / 300).astype(int)])
    )
    amb = 298.15 + 2.0 * np.sin(t / 7200.0)
    # Start out of equilibrium, as when a window cuts an already running trial.
    predicted = exact_trajectory(p, t, k, amb, np.array([320.0, initial_gradient_k]))
    measured = np.vstack([predicted[0], predicted.sum(axis=0)])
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
    assert result.jacobian.shape == (722, 6)
    np.testing.assert_allclose(result.initial_state_k, [320.0, 9.0], atol=1e-3)
    # The first pair constrains the nuisance states, not the thermal parameters.
    np.testing.assert_allclose(result.jacobian[0], [0, 0, 0, 0, 1, 0], atol=1e-6)
    np.testing.assert_allclose(result.jacobian[361], [0, 0, 0, 0, 1, 1], atol=1e-6)
    assert np.isfinite(result.jacobian).all()
    assert result.nfev > 0


# Moderately absurd rises can stop microkelvin under the 100 K ceiling without
# SciPy flagging the bound active (seed 1 at 105 K does with ftol=1e-10).
@pytest.mark.parametrize("dtheta_or_k", [105.0, 110.0, 500.0])
@pytest.mark.parametrize("seed", [1, 3])
def test_rejects_fit_with_oil_rise_outside_physical_search_range(
    dtheta_or_k: float, seed: int
) -> None:
    window, truth = trial_window(seed=seed)
    absurd = replace(truth, dtheta_or_k=dtheta_or_k)
    trajectory = exact_trajectory(
        absurd,
        window.t_s,
        window.k_load,
        window.theta_amb_k,
        np.array([320.0, 9.0]),
    )
    outside = replace(
        window,
        theta_oil_k=trajectory[0],
        theta_hs_k=trajectory.sum(axis=0),
    )
    with pytest.raises(InvalidFit, match="search bounds"):
        fit(outside)


def test_nameplate_seed_is_strictly_inside_search_bounds() -> None:
    assert np.all((THERMAL_LOWER < THERMAL_NAMEPLATE) & (THERMAL_NAMEPLATE < THERMAL_UPPER))


def test_recovers_valid_parameters_more_than_ten_percent_from_nameplate() -> None:
    window, _ = trial_window()
    truth = TwinParams(tau_o_s=10800.0, tau_w_s=520.0, dtheta_or_k=63.0, dtheta_hr_k=28.0)
    trajectory = exact_trajectory(
        truth, window.t_s, window.k_load, window.theta_amb_k, np.array([320.0, 9.0])
    )
    off_nominal = replace(window, theta_oil_k=trajectory[0], theta_hs_k=trajectory.sum(axis=0))
    result = fit(off_nominal)
    np.testing.assert_allclose(thermal_vector(result.params), thermal_vector(truth), rtol=1e-3)


@pytest.mark.parametrize("flagged", [True, False])
@pytest.mark.parametrize("direction", [-1, 1])
def test_thermal_bound_is_rejected_with_parameter_and_limit(
    monkeypatch: pytest.MonkeyPatch, direction: int, flagged: bool
) -> None:
    """Rejected whether SciPy flags the bound or the optimum stops just short."""
    window, _ = trial_window()
    x = np.array([9000.0, 420.0, 55.0, 23.0, 320.0, 9.0])
    # 8 uK from the limit, as in the leaks measured during PR #77 review.
    x[2] = 10.0 + 8e-6 if direction < 0 else 100.0 - 8e-6
    active_mask = np.zeros(6, dtype=int)
    if flagged:
        active_mask[2] = direction
    optimum = SimpleNamespace(
        success=True,
        message="converged",
        x=x,
        fun=np.zeros(2 * window.t_s.size),
        jac=np.eye(2 * window.t_s.size, 6),
        active_mask=active_mask,
        nfev=1,
    )
    monkeypatch.setattr("twin.identify.least_squares", lambda *args, **kwargs: optimum)
    expected = "lower dtheta_or_k=10" if direction < 0 else "upper dtheta_or_k=100"
    with pytest.raises(InvalidFit, match=expected):
        fit(window)


def test_every_bound_hit_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    window, _ = trial_window()
    optimum = SimpleNamespace(
        success=True,
        message="converged",
        x=np.array([9000.0, 1800.0, 100.0, 23.0, 320.0, 9.0]),
        fun=np.zeros(2 * window.t_s.size),
        jac=np.eye(2 * window.t_s.size, 6),
        active_mask=np.zeros(6, dtype=int),
        nfev=1,
    )
    monkeypatch.setattr("twin.identify.least_squares", lambda *args, **kwargs: optimum)
    with pytest.raises(InvalidFit, match="upper tau_w_s=1800, upper dtheta_or_k=100$"):
        fit(window)


@pytest.mark.parametrize(("field", "index"), [("x", 2), ("x", 5), ("fun", 0), ("jac", (0, 0))])
def test_non_finite_optimizer_output_is_rejected(
    monkeypatch: pytest.MonkeyPatch, field: str, index: int | tuple[int, int]
) -> None:
    window, _ = trial_window()
    x = np.array([9000.0, 420.0, 55.0, 23.0, 320.0, 9.0])
    fun = np.zeros(2 * window.t_s.size)
    jac = np.ones((2 * window.t_s.size, 6))
    target = {"x": x, "fun": fun, "jac": jac}[field]
    target[index] = np.nan
    optimum = SimpleNamespace(
        success=True,
        message="converged",
        x=x,
        fun=fun,
        jac=jac,
        active_mask=np.zeros(6, dtype=int),
        nfev=1,
    )
    monkeypatch.setattr("twin.identify.least_squares", lambda *args, **kwargs: optimum)
    with pytest.raises(InvalidFit, match="finite"):
        fit(window)


def test_starts_at_nameplate_with_only_nuisance_states_unbounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, _ = trial_window()
    captured: dict[str, object] = {}

    def solve(_residual: object, initial: FloatArray, **kwargs: object) -> SimpleNamespace:
        captured["initial"] = initial.copy()
        captured.update(kwargs)
        return SimpleNamespace(
            success=True,
            message="converged",
            x=initial,
            fun=np.zeros(2 * window.t_s.size),
            jac=np.eye(2 * window.t_s.size, 6),
            active_mask=np.zeros(6, dtype=int),
            nfev=1,
        )

    monkeypatch.setattr("twin.identify.least_squares", solve)
    fit(window)
    np.testing.assert_array_equal(captured["initial"], [9000.0, 420.0, 55.0, 23.0, 320.0, 9.0])
    lower, upper = cast(tuple[FloatArray, FloatArray], captured["bounds"])
    np.testing.assert_array_equal(lower[:4], [1800, 60, 10, 5])
    np.testing.assert_array_equal(upper[:4], [21600, 1800, 100, 60])
    assert np.isneginf(lower[4:]).all() and np.isposinf(upper[4:]).all()


def test_noisy_fit_reports_actual_rms_and_improves_on_nameplate() -> None:
    window, truth = trial_window(noise_k=0.3)
    result = fit(window)
    y0 = np.array([window.theta_oil_k[0], window.theta_hs_k[0] - window.theta_oil_k[0]])
    fitted = exact_trajectory(
        result.params, window.t_s, window.k_load, window.theta_amb_k, result.initial_state_k
    )
    expected = np.concatenate(
        [fitted[0] - window.theta_oil_k, fitted.sum(axis=0) - window.theta_hs_k]
    )
    np.testing.assert_allclose(result.residual_k, expected, atol=1e-5)
    assert result.rms_k == pytest.approx(np.sqrt(np.mean(expected**2)), abs=1e-5)
    assert np.linalg.norm(result.initial_state_k - y0) > 0.01
    assert 0.25 < result.rms_k < 0.4
    assert np.linalg.norm(thermal_vector(result.params) / thermal_vector(truth) - 1) < 0.05
    nominal = exact_trajectory(NOMINAL, window.t_s, window.k_load, window.theta_amb_k, y0)
    nominal_rss = np.sum((nominal[0] - window.theta_oil_k) ** 2)
    nominal_rss += np.sum((nominal.sum(axis=0) - window.theta_hs_k) ** 2)
    assert np.sum(expected**2) < nominal_rss

    # Independent central differences check all six Jacobian columns in SI.
    values = np.concatenate([thermal_vector(result.params), result.initial_state_k])
    for j in range(6):
        h = 1e-4 * max(abs(values[j]), 1.0)
        lo, hi = values.copy(), values.copy()
        lo[j] -= h
        hi[j] += h
        predictions = []
        for v in (lo, hi):
            p = TwinParams(tau_o_s=v[0], tau_w_s=v[1], dtheta_or_k=v[2], dtheta_hr_k=v[3])
            y = exact_trajectory(p, window.t_s, window.k_load, window.theta_amb_k, v[4:])
            predictions.append(np.concatenate([y[0], y.sum(axis=0)]))
        reference = (predictions[1] - predictions[0]) / (2 * h)
        relative_error = np.linalg.norm(result.jacobian[:, j] - reference) / np.linalg.norm(
            reference
        )
        assert relative_error < 0.02, (j, relative_error)


@pytest.mark.parametrize("gradient", [0.0, -0.3])
def test_initial_gradient_can_be_zero_or_negative_without_a_scale_or_bound_error(
    gradient: float,
) -> None:
    window, truth = trial_window(initial_gradient_k=gradient)
    result = fit(window)
    np.testing.assert_allclose(thermal_vector(result.params), thermal_vector(truth), rtol=1e-3)
    np.testing.assert_allclose(result.initial_state_k, [320.0, gradient], atol=1e-3)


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


def constant_load_window(
    k_load: float, y0: FloatArray, noise_k: float = 0.3
) -> IdentificationWindow:
    """No step and no PRBS: whatever the window excites comes from y0 alone."""
    window, truth = trial_window()
    k = np.full(window.t_s.size, k_load)
    y = exact_trajectory(truth, window.t_s, k, window.theta_amb_k, y0)
    measured = np.vstack([y[0], y.sum(axis=0)])
    measured += np.random.default_rng(0).normal(0.0, noise_k, size=measured.shape)
    return replace(window, k_load=k, theta_oil_k=measured[0], theta_hs_k=measured[1])


@pytest.mark.slow
def test_ci95_covers_ground_truth_in_monte_carlo() -> None:
    # Seeds fixed in the #19 plan, kept apart from the Gate 3 -> 4 battery (#22).
    seeds = range(1000, 1040)
    estimates, half_widths, covered, simultaneous_covered = [], [], [], []
    for seed in seeds:
        window, truth = trial_window(noise_k=0.3, seed=seed)
        result = fit(window)
        error = thermal_vector(result.params) - thermal_vector(truth)
        estimates.append(thermal_vector(result.params))
        half_widths.append(result.ci95_half_width)
        covered.append(np.abs(error) <= result.ci95_half_width)
        simultaneous_covered.append(np.all(np.abs(error) <= result.simultaneous_ci95_half_width))
    # Marginal coverage per parameter, not joint: four correct 95 % intervals
    # all hold together in fewer runs. Tolerance fixed before looking at data:
    # one-sided binomial at 5 % does not reject coverage >= 95 % (36 of 40).
    hits = np.sum(covered, axis=0)
    # dtheta_or lands exactly on the bar (36/40): the seeds are fixed, so this is
    # not a flake, but any change in the optimizer path (e.g. a SciPy bump) moves it.
    assert np.all(hits >= stats.binom.ppf(0.05, len(seeds), 0.95)), hits
    assert sum(simultaneous_covered) >= stats.binom.ppf(0.05, len(seeds), 0.95)
    # Coverage alone is loose at this many seeds; the spread of the estimates
    # must also match the width the covariance predicts, and stay unbiased.
    predicted_std = np.mean(half_widths, axis=0) / 1.96
    ratio = np.std(estimates, axis=0, ddof=1) / predicted_std
    assert np.all((0.7 < ratio) & (ratio < 1.3)), ratio
    bias = np.mean(estimates, axis=0) - thermal_vector(trial_window()[1])
    assert np.all(np.abs(bias) < 3 * predicted_std / np.sqrt(len(seeds))), bias


def test_covariance_marginalizes_nuisance_states_with_2n_minus_6_dof() -> None:
    result = fit(trial_window(noise_k=0.3)[0])
    jtj = result.jacobian.T @ result.jacobian
    s2 = np.sum(result.residual_k**2) / (result.residual_k.size - 6)
    expected = s2 * np.linalg.inv(jtj)[:4, :4]
    np.testing.assert_allclose(result.covariance, expected, rtol=1e-12)
    # Holding the fitted states fixed would understate the tau_o variance by
    # ~1.5x here; 1.4 locks that effect rather than a fraction of it.
    assert result.covariance[0, 0] > 1.4 * s2 * np.linalg.inv(jtj[:4, :4])[0, 0]
    # t(0.975, 716) = 1.96328; the normal 1.96 misses by 1.7e-3, 17x this rtol.
    np.testing.assert_allclose(
        result.ci95_half_width, 1.9633 * np.sqrt(np.diag(expected)), rtol=1e-4
    )


def test_simultaneous_ci95_controls_the_four_parameter_family() -> None:
    result = fit(trial_window(noise_k=0.3)[0])
    # t(1 - 0.05/(2*4), 722-6): the two nuisance states only reduce the dof.
    np.testing.assert_allclose(
        result.simultaneous_ci95_half_width,
        2.5040333483584654 * np.sqrt(np.diag(result.covariance)),
        rtol=1e-10,
    )
    assert np.all(result.simultaneous_ci95_half_width > result.ci95_half_width)


def test_identification_trial_is_well_conditioned() -> None:
    trial = fit(trial_window(noise_k=0.3)[0])
    assert trial.condition_number == pytest.approx(
        np.linalg.cond(trial.jacobian.T @ trial.jacobian)
    )
    assert trial.condition_number < MAX_CONDITION_NUMBER


def test_full_firmware_trial_identifies_a_slow_oil_response() -> None:
    tau_o_s = 21_000.0
    run = identification_plant_run(tau_o_s)
    np.testing.assert_array_equal(run.t_s, np.arange(0.0, 147_601.0, 60.0))
    oil_k, hs_k = run.measure(seed=0)
    result = fit(
        IdentificationWindow(
            run.t_s, run.k_load, np.full_like(run.t_s, run.theta_amb_k), oil_k, hs_k
        )
    )
    assert result.condition_number < MAX_CONDITION_NUMBER
    assert result.params.tau_o_s == pytest.approx(tau_o_s, rel=0.02)


@pytest.mark.parametrize(
    ("k_load", "y0"),
    [
        # 1 K off equilibrium: a small transient barely excites the time
        # constants; the fit stays inside the bounds with tau_w ~90 % off.
        (1.0, [298.15 + 57.2 - 1.0, 21.85 - 1.0]),
        # Near zero load the refusal is still the conditioning one, on both legs
        # of the CI matrix (#88): accepting any InvalidFit here would let a
        # bound hit pass as "under-excited", which is not what this case claims.
        (1e-6, [320.0, 9.0]),
        # At K = 0 it does not depend on it at all: the column is zero.
        (0.0, [320.0, 9.0]),
    ],
)
def test_under_excited_window_is_refused(k_load: float, y0: list[float]) -> None:
    with pytest.raises(InsufficientExcitation, match=r"cond\(J\^T J\)"):
        fit(constant_load_window(k_load, np.array(y0)))


@pytest.mark.parametrize(("smallest", "refused"), [(1e-4, True), (1.0001e-4, False)])
def test_condition_ceiling_is_exclusive(
    monkeypatch: pytest.MonkeyPatch, smallest: float, refused: bool
) -> None:
    """The gate asks cond < 1e8, so exactly 1e8 must not pass either."""
    # cond comes out bit-exact at 1e8 here; a LAPACK that rounds it below would
    # fail this loudly (no InsufficientExcitation), never pass it silently.
    window, _ = trial_window()
    jac = np.eye(2 * window.t_s.size, 6)
    jac[5, 5] = smallest
    optimum = SimpleNamespace(
        success=True,
        message="converged",
        x=np.array([9000.0, 420.0, 55.0, 23.0, 320.0, 9.0]),
        fun=np.full(2 * window.t_s.size, 0.3),
        jac=jac,
        active_mask=np.zeros(6, dtype=int),
        nfev=1,
    )
    monkeypatch.setattr("twin.identify.least_squares", lambda *args, **kwargs: optimum)
    if refused:
        with pytest.raises(InsufficientExcitation, match="1e\\+08"):
            fit(window)
    else:
        assert fit(window).condition_number < MAX_CONDITION_NUMBER
