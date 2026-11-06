"""Fit the four IEC thermal parameters to an identification window (spec §7).

Inputs are SI. Load and ambient are held on [t[i], t[i+1]), matching
model.simulate and the controlled experiment. Windows with lost transitions
must be repaired or rejected by the collector; interpolating them invents
excitation. R/x/y stay at nameplate throughout the optimization.
"""

from dataclasses import dataclass

import numpy as np
from scipy.optimize import least_squares

from twin.model import NOMINAL, FloatArray, TwinParams, simulate

# Engineering search limits for this reference ONAN unit: they surround the
# nameplate values while excluding fits that cannot describe this transformer.
# They are not universal IEC limits or the later ±10% qualification criterion.
THERMAL_PARAMETER_NAMES = ("tau_o_s", "tau_w_s", "dtheta_or_k", "dtheta_hr_k")
THERMAL_LOWER = np.array([1800.0, 60.0, 10.0, 5.0])
THERMAL_UPPER = np.array([21600.0, 1800.0, 100.0, 60.0])


class InvalidFit(RuntimeError):
    """Optimizer converged to an unusable or physically bounded solution."""


@dataclass(frozen=True)
class IdentificationWindow:
    t_s: FloatArray
    k_load: FloatArray
    theta_amb_k: FloatArray
    theta_oil_k: FloatArray
    theta_hs_k: FloatArray


@dataclass(frozen=True)
class FitResult:
    params: TwinParams
    initial_state_k: FloatArray
    rms_k: float
    residual_k: FloatArray
    jacobian: FloatArray
    nfev: int


def fit(window: IdentificationWindow, *, max_nfev: int = 100) -> FitResult:
    """Return TRF/LSODA fit; raise on invalid data or failed convergence.

    The first measurements seed two fitted nuisance states: oil temperature
    and hotspot-to-oil gradient, returned separately as initial_state_k.
    All samples contribute, ordered oil[:] then hotspot[:]. Jacobian columns
    are tau_o_s, tau_w_s, dtheta_or_k, dtheta_hr_k, theta_o0_k, delta_theta_h0_k,
    in physical units. RMS uses both sensors equally, including the first pair.
    Covariance work (#19) must marginalize the last two columns using the full
    Jacobian, with 2*N - 6 residual degrees of freedom, not hold the states fixed.
    """
    arrays = [
        np.asarray(values, dtype=np.float64)
        for values in (
            window.t_s,
            window.k_load,
            window.theta_amb_k,
            window.theta_oil_k,
            window.theta_hs_k,
        )
    ]
    t, k, amb, oil, hs = arrays
    if t.ndim != 1 or t.size < 4 or any(v.shape != t.shape for v in arrays):
        raise ValueError("window requires at least four samples in equally sized 1-D arrays")
    if any(not np.isfinite(v).all() for v in arrays):
        raise ValueError("window values must be finite")
    if t[0] < 0.0 or np.any(np.diff(t) <= 0.0):
        raise ValueError("sample times must be non-negative and strictly increasing")
    if np.any((k < 0.0) | (k > 1.5)):
        raise ValueError("k_load must be between 0 and 1.5")
    if any(np.any(v <= 0.0) for v in (amb, oil, hs)):
        raise ValueError("temperatures must be positive kelvin")
    y0 = np.array([oil[0], hs[0] - oil[0]])

    def params(values: FloatArray) -> TwinParams:
        return TwinParams(
            tau_o_s=float(values[0]),
            tau_w_s=float(values[1]),
            dtheta_or_k=float(values[2]),
            dtheta_hr_k=float(values[3]),
        )

    def residual(values: FloatArray) -> FloatArray:
        predicted = simulate(values[4:], params(values), t, k, amb)
        return np.concatenate([predicted[0] - oil, predicted.sum(axis=0) - hs])

    thermal_initial = np.array(
        [NOMINAL.tau_o_s, NOMINAL.tau_w_s, NOMINAL.dtheta_or_k, NOMINAL.dtheta_hr_k]
    )
    if not np.all((thermal_initial > THERMAL_LOWER) & (thermal_initial < THERMAL_UPPER)):
        raise RuntimeError("nameplate thermal parameters must be strictly inside search bounds")
    initial = np.concatenate([thermal_initial, y0])
    optimum = least_squares(
        residual,
        initial,
        method="trf",
        # Scale seconds and kelvin by nameplate rather than treating 1 s as
        # the same trust-region displacement as 1 K.
        # State scales use nameplate rises: a measured gradient can be zero
        # or negative, while TRF requires strictly positive scales.
        x_scale=np.concatenate([thermal_initial, [NOMINAL.dtheta_or_k, NOMINAL.dtheta_hr_k]]),
        bounds=(
            np.concatenate([THERMAL_LOWER, [-np.inf] * 2]),
            np.concatenate([THERMAL_UPPER, [np.inf] * 2]),
        ),
        # Default cost-change stopping can end the bounded solve before the
        # LSODA-based Jacobian is accurate enough for the noisy-fit check.
        ftol=1e-12,
        max_nfev=max_nfev,
    )
    if not optimum.success:
        raise RuntimeError(f"identification did not converge: {optimum.message}")
    for i, direction in enumerate(optimum.active_mask[:4]):
        if direction:
            limit = THERMAL_LOWER[i] if direction < 0 else THERMAL_UPPER[i]
            side = "lower" if direction < 0 else "upper"
            raise InvalidFit(
                f"identification reached {side} bound for {THERMAL_PARAMETER_NAMES[i]}: {limit:g}"
            )
    if not np.isfinite(optimum.x).all():
        raise InvalidFit("optimizer parameters and initial states must be finite")
    residual_k = np.asarray(optimum.fun, dtype=np.float64)
    jacobian = np.asarray(optimum.jac, dtype=np.float64)
    rms_k = float(np.sqrt(np.mean(residual_k**2)))
    if (
        not np.isfinite(residual_k).all()
        or not np.isfinite(jacobian).all()
        or not np.isfinite(rms_k)
    ):
        raise InvalidFit("optimizer residuals, Jacobian, and RMS must be finite")
    return FitResult(
        params=params(optimum.x),
        initial_state_k=np.asarray(optimum.x[4:], dtype=np.float64),
        rms_k=rms_k,
        residual_k=residual_k,
        jacobian=jacobian,
        nfev=int(optimum.nfev),
    )
