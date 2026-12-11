"""Fit the four IEC thermal parameters to an identification window (spec §7).

Inputs are SI. Load and ambient are held on [t[i], t[i+1]), matching
model.simulate and the controlled experiment. Windows with lost transitions
must be repaired or rejected by the collector; interpolating them invents
excitation. R/x/y stay at nameplate throughout the optimization.
"""

from dataclasses import dataclass
from math import isfinite
from typing import Literal

import numpy as np
from scipy import stats
from scipy.optimize import least_squares

from twin.model import NOMINAL, FloatArray, TwinParams, simulate

# Engineering search limits for this reference ONAN/ONAF unit: they surround the
# nameplate values while excluding fits that cannot describe this transformer.
# They are not universal IEC limits or the later ±10% qualification criterion.
THERMAL_PARAMETER_NAMES = ("tau_o_s", "tau_w_s", "dtheta_or_k", "dtheta_hr_k")
THERMAL_LOWER = np.array([1800.0, 60.0, 10.0, 5.0])
THERMAL_UPPER = np.array([21600.0, 1800.0, 100.0, 60.0])
THERMAL_NAMEPLATE = np.array(
    [NOMINAL.tau_o_s, NOMINAL.tau_w_s, NOMINAL.dtheta_or_k, NOMINAL.dtheta_hr_k]
)


@dataclass(frozen=True)
class RejectedParameter:
    name: str
    value: float
    lower: float
    upper: float


@dataclass(frozen=True)
class QualificationResult:
    status: Literal["qualified", "rejected"]
    rejected_parameters: tuple[RejectedParameter, ...]


def qualify(params: TwinParams) -> QualificationResult:
    """Apply inclusive ±10% nameplate limits without rounding or clipping."""
    rejected = []
    for name in THERMAL_PARAMETER_NAMES:
        value = getattr(params, name)
        # Integer ratios avoid admitting the first float above e.g. 462 s.
        lower, upper = getattr(NOMINAL, name) * 9 / 10, getattr(NOMINAL, name) * 11 / 10
        if not isfinite(value) or not lower <= value <= upper:
            rejected.append(RejectedParameter(name, value, lower, upper))
    return QualificationResult("rejected" if rejected else "qualified", tuple(rejected))


# Hard exclusion: an optimum this close to a limit is refused. SciPy's
# active_mask alone only flags xtol*|limit| (1e-6 K at 100 K), so optima a few
# microkelvin under the ceiling leaked through as valid fits. A fraction of
# each span is physically zero yet an order of magnitude above those leaks.
BOUND_TOLERANCE = 1e-6 * (THERMAL_UPPER - THERMAL_LOWER)


class InvalidFit(RuntimeError):
    """Optimizer converged to an unusable or physically bounded solution."""


class InsufficientExcitation(InvalidFit):
    """The window cannot identify every parameter: a test-signal fault, not the unit's."""


# Gate 3 -> 4 ceiling on cond(J^T J), exclusive (the gate asks < 1e8). J has
# all six columns: by eigenvalue interlacing that bounds both the 4x4 thermal
# block and the marginalized (Schur) information from above, so it is the
# conservative choice. The number only discriminates in SI units: weak
# excitation shows up as small seconds-per-kelvin sensitivities, and
# normalizing the columns would erase it, so 1e8 holds only under the SI
# convention locked in CLAUDE.md.
MAX_CONDITION_NUMBER = 1e8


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
    covariance: FloatArray
    ci95_half_width: FloatArray
    condition_number: float

    @property
    def simultaneous_ci95_half_width(self) -> FloatArray:
        """Approximate joint 95% intervals for the four thermal parameters."""
        # Bonferroni controls the family error without assuming independent estimates.
        critical = stats.t.ppf(
            1 - 0.05 / (2 * len(THERMAL_PARAMETER_NAMES)), self.residual_k.size - 6
        )
        return critical * np.sqrt(np.diag(self.covariance))


def fit(window: IdentificationWindow, *, max_nfev: int = 100) -> FitResult:
    """Return TRF/LSODA fit; raise on invalid data or failed convergence.

    The first measurements seed two fitted nuisance states: oil temperature
    and hotspot-to-oil gradient, returned separately as initial_state_k.
    All samples contribute, ordered oil[:] then hotspot[:]. Jacobian columns
    are tau_o_s, tau_w_s, dtheta_or_k, dtheta_hr_k, theta_o0_k, delta_theta_h0_k,
    in physical units. RMS uses both sensors equally, including the first pair.
    covariance is the 4x4 thermal block of s^2 (J^T J)^-1 over all six columns,
    s^2 = RSS / (2*N - 6), so the nuisance states are marginalized rather than
    held at their fitted values; ci95_half_width is Student-t on that variance,
    params ± half-width. The linearization assumes independent residuals with
    one variance shared by both sensors. The four-sample window minimum keeps
    2*N - 6 >= 2. condition_number is cond(J^T J); a window at or above
    MAX_CONDITION_NUMBER raises InsufficientExcitation instead of a fit.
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

    initial = np.concatenate([THERMAL_NAMEPLATE, y0])
    optimum = least_squares(
        residual,
        initial,
        method="trf",
        # Scale seconds and kelvin by nameplate rather than treating 1 s as
        # the same trust-region displacement as 1 K.
        # State scales use nameplate rises: a measured gradient can be zero
        # or negative, while TRF requires strictly positive scales.
        x_scale=np.concatenate([THERMAL_NAMEPLATE, [NOMINAL.dtheta_or_k, NOMINAL.dtheta_hr_k]]),
        bounds=(
            np.concatenate([THERMAL_LOWER, [-np.inf] * 2]),
            np.concatenate([THERMAL_UPPER, [np.inf] * 2]),
        ),
        # With bounds, the default 1e-8 stops early enough that the returned
        # Jacobian's delta_theta_h0 column misses central differences by 2.6%
        # (the noisy-fit test allows 2%); #19 builds the CI from that Jacobian.
        # 1e-10 already keeps every column within 2%; 1e-12 only cost nfev.
        ftol=1e-10,
        max_nfev=max_nfev,
    )
    if not optimum.success:
        raise RuntimeError(f"identification did not converge: {optimum.message}")
    thermal = optimum.x[:4]
    at_lower = (optimum.active_mask[:4] < 0) | (thermal <= THERMAL_LOWER + BOUND_TOLERANCE)
    at_upper = (optimum.active_mask[:4] > 0) | (thermal >= THERMAL_UPPER - BOUND_TOLERANCE)
    # Report every hit: fits compensate one parameter with another, so the
    # first index at a limit is often not the one the plant actually violates.
    hits = [
        f"lower {THERMAL_PARAMETER_NAMES[i]}={THERMAL_LOWER[i]:g}" for i in np.flatnonzero(at_lower)
    ]
    hits += [
        f"upper {THERMAL_PARAMETER_NAMES[i]}={THERMAL_UPPER[i]:g}" for i in np.flatnonzero(at_upper)
    ]
    if hits:
        raise InvalidFit(f"identification reached search bounds: {', '.join(hits)}")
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
    jtj = jacobian.T @ jacobian
    condition_number = float(np.linalg.cond(jtj))
    if condition_number >= MAX_CONDITION_NUMBER:
        raise InsufficientExcitation(
            f"cond(J^T J) = {condition_number:.3g} >= {MAX_CONDITION_NUMBER:.0e}: "
            "the window does not excite every parameter"
        )
    dof = residual_k.size - 6
    # Below the ceiling a plain inverse loses at most ~8 of 16 digits; SVD
    # agreed to 1e-12 even at 3e9. Revisit if the ceiling is ever raised.
    covariance = np.sum(residual_k**2) / dof * np.linalg.inv(jtj)[:4, :4]
    return FitResult(
        params=params(optimum.x),
        initial_state_k=np.asarray(optimum.x[4:], dtype=np.float64),
        rms_k=rms_k,
        residual_k=residual_k,
        jacobian=jacobian,
        nfev=int(optimum.nfev),
        covariance=covariance,
        ci95_half_width=stats.t.ppf(0.975, dof) * np.sqrt(np.diag(covariance)),
        condition_number=condition_number,
    )
