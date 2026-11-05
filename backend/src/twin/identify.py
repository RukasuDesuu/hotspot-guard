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
    rms_k: float
    residual_k: FloatArray
    jacobian: FloatArray
    nfev: int


def fit(window: IdentificationWindow, *, max_nfev: int = 100) -> FitResult:
    """Return TRF/LSODA fit; raise on invalid data or failed convergence.

    The first oil/hotspot measurements fix the initial state; no equilibrium
    is assumed and no additional parameter is optimized. Residuals exclude
    that first pair, which is exactly matched by construction. Their ordering
    is oil[1:] followed by hotspot[1:]; Jacobian columns are tau_o_s, tau_w_s,
    dtheta_or_k, dtheta_hr_k, in physical units. RMS uses both sensors equally.
    Uncertainty of the measured initial state is not estimated by this fit.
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
        predicted = simulate(y0, params(values), t, k, amb)
        return np.concatenate([predicted[0, 1:] - oil[1:], predicted[:, 1:].sum(axis=0) - hs[1:]])

    initial = np.array([NOMINAL.tau_o_s, NOMINAL.tau_w_s, NOMINAL.dtheta_or_k, NOMINAL.dtheta_hr_k])
    optimum = least_squares(
        residual,
        initial,
        method="trf",
        # Scale seconds and kelvin by nameplate rather than treating 1 s as
        # the same trust-region displacement as 1 K. Positivity keeps every
        # LSODA evaluation physical; tighter plausibility limits belong to #18.
        x_scale=initial,
        bounds=(np.full(4, 1e-3), np.full(4, np.inf)),
        max_nfev=max_nfev,
    )
    if not optimum.success:
        raise RuntimeError(f"identification did not converge: {optimum.message}")
    residual_k = np.asarray(optimum.fun, dtype=np.float64)
    return FitResult(
        params=params(optimum.x),
        rms_k=float(np.sqrt(np.mean(residual_k**2))),
        residual_k=residual_k,
        jacobian=np.asarray(optimum.jac, dtype=np.float64),
        nfev=int(optimum.nfev),
    )
