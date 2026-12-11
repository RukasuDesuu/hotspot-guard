"""Nominal IEC 60076-7 thermal model of the transformer — the twin (spec §4).

Same ODEs as the plant in `firmware/src/plant.cpp`, integrated here with
`solve_ivp(method="LSODA")` instead of RK4 (locked decision, plan §1). At
nameplate τ_o / τ_w ≈ 21 — only mildly stiff — but the identification of
Fase 3 moves both constants inside their bounds, and LSODA detects stiffness
and switches between Adams and BDF on its own, so no step size has to be
re-tuned per parameter set.

Units are SI throughout: temperatures in kelvin, time in seconds. The °C on the
wire is converted at the API boundary, never here.

The state is the 2-vector y = [θ_o, Δθ_h]. θ_h = θ_o + Δθ_h is derived, not
integrated, exactly as on the plant: integrating θ_h directly would couple the
two equations and lose the diagonal Jacobian below.
"""

import math
from dataclasses import dataclass
from threading import Lock
from typing import ClassVar

import numpy as np
import numpy.typing as npt
from scipy.integrate import solve_ivp

FloatArray = npt.NDArray[np.float64]

# Tolerances picked to sit two orders of magnitude below the ±0.01 K the twin
# has to reproduce (WBS 2.1) while staying far above float64 noise on a
# ~350 K state. RTOL alone would allow ~3.5e-6 K per step on θ_o; ATOL keeps
# Δθ_h honest near zero load, where a relative tolerance means nothing.
RTOL = 1e-8
ATOL = 1e-6
# ODEPACK's LSODA instance is shared within a process. Requests for
# independent sessions must not interleave nominal and ensemble solves.
LSODA_LOCK = Lock()


@dataclass(frozen=True)
class TwinParams:
    """Thermal parameters. Defaults are the 25 MVA ONAN/ONAF nameplate (spec §4).

    Frozen because the identification of Fase 3 replaces the whole parameter
    set atomically; a twin mutated field by field could step with a τ_o from
    one fit and a Δθ_or from another.
    """

    # Read by Pydantic when GET /twin/state serializes this class. Every field
    # has a nameplate default, so without it the OpenAPI schema would mark all
    # seven keys optional, though the response always carries them. A plain
    # dict, so the physics module does not import pydantic for one flag.
    # Pydantic silently ignores unknown keys; keep
    # test_openapi_marks_every_key_required when refactoring this config.
    __pydantic_config__: ClassVar[dict[str, bool]] = {
        "json_schema_serialization_defaults_required": True
    }

    tau_o_s: float = 150.0 * 60.0  # τ_o, oil time constant
    tau_w_s: float = 7.0 * 60.0  # τ_w, winding time constant
    dtheta_or_k: float = 55.0  # Δθ_or, rated top-oil rise over ambient
    dtheta_hr_k: float = 23.0  # Δθ_hr, rated hotspot-to-oil gradient
    r_ratio: float = 6.0  # R, load losses / no-load losses
    # Table 4 of IEC 60076-7:2018, medium-power ONAF column. Not the exponents of
    # Table 3 of IEC 60076-2:2011, which are conservative test-report corrections and
    # give 0.9 / 1.6 for the same column; spec §4.1 j) says why. The whole set is the
    # reduced form of the standard's Equations (5)-(8), with k11 = k21 = k22 = 1;
    # spec §4.1 a) declares that reduction and what it costs.
    x_exp: float = 0.8  # x, oil exponent
    y_exp: float = 1.3  # y, winding exponent

    def __post_init__(self) -> None:
        # A zero or negative τ turns the decay into growth and LSODA will
        # happily integrate it to infinity; reject it before it reaches there.
        if not (self.tau_o_s > 0.0 and self.tau_w_s > 0.0):
            raise ValueError("time constants must be positive")


NOMINAL = TwinParams()


def _safe_load(k_load: float) -> float:
    # K^y with a negative base is NaN, and a NaN in the forcing poisons the
    # state for the rest of the session. Same saturation as the plant, so the
    # twin cannot disagree with it on an input the API should never pass.
    return k_load if k_load > 0.0 else 0.0


def steady_dtheta_oil_k(p: TwinParams, k_load: float) -> float:
    """Steady-state top-oil rise for constant K: Δθ_or·[(1 + R·K²)/(1 + R)]^x."""
    k = _safe_load(k_load)
    return p.dtheta_or_k * math.pow((1.0 + p.r_ratio * k * k) / (1.0 + p.r_ratio), p.x_exp)


def steady_dtheta_h_k(p: TwinParams, k_load: float) -> float:
    """Steady-state hotspot-to-oil gradient for constant K: Δθ_hr·K^y."""
    return p.dtheta_hr_k * math.pow(_safe_load(k_load), p.y_exp)


def steady_state(p: TwinParams, k_load: float, theta_amb_k: float) -> FloatArray:
    """Equilibrium state [θ_o, Δθ_h] for a held operating point.

    The twin starts here, like the plant does after `plant_reset`, so the two
    agree from the first sample instead of differing by a 5·τ_o start-up
    transient that would read as a residual.
    """
    return np.array(
        [theta_amb_k + steady_dtheta_oil_k(p, k_load), steady_dtheta_h_k(p, k_load)],
        dtype=np.float64,
    )


def derivative(y: FloatArray, p: TwinParams, k_load: float, theta_amb_k: float) -> FloatArray:
    """IEC 60076-7 vector field (spec §4), vectorized over columns of `y`.

        τ_o·dθ_o/dt  = -(θ_o - θ_a) + Δθ_or·[(1 + R·K²)/(1 + R)]^x
        τ_w·dΔθ_h/dt = -Δθ_h + Δθ_hr·K^y

    `y` is shape (2,) or (2, m). Accepting (2, m) is what lets `solve_ivp`
    evaluate m states per call (`vectorized=True`) and what lets the Monte
    Carlo of Fase 4 push its N samples through one call instead of N.
    """
    oil_forcing = steady_dtheta_oil_k(p, k_load)
    h_forcing = steady_dtheta_h_k(p, k_load)
    dy = np.empty_like(y, dtype=np.float64)
    dy[0] = (-(y[0] - theta_amb_k) + oil_forcing) / p.tau_o_s
    dy[1] = (-y[1] + h_forcing) / p.tau_w_s
    return dy


def jacobian(p: TwinParams) -> FloatArray:
    """Constant, diagonal Jacobian of `derivative`.

    K enters only as forcing, so the system is linear in the state and its
    eigenvalues are exactly -1/τ_o and -1/τ_w at every operating point. Handing
    LSODA the exact matrix spares it the finite-difference columns it would
    otherwise recompute each time it switches to BDF.
    """
    return np.diag([-1.0 / p.tau_o_s, -1.0 / p.tau_w_s])


def step(
    y0: FloatArray, p: TwinParams, k_load: float, theta_amb_k: float, dt_s: float
) -> FloatArray:
    """Advance the state by `dt_s` seconds with the input held constant.

    Which constant is the caller's choice: `simulate` holds each sample's input
    (zero-order hold), while `/twin/step` holds the interval's midpoint. One
    call per interval rather than one `solve_ivp` over many samples: within a
    call the input must not jump, and LSODA's step-size control does not see a
    jump in the forcing that falls inside its step — it would smear it across
    the step instead.
    """
    if dt_s < 0.0:
        raise ValueError("dt_s must be non-negative")
    y0 = np.asarray(y0, dtype=np.float64)
    # Non-finite inputs are rejected here, not downstream: a NaN in the forcing
    # does not fail the solve (LSODA reports success and returns a NaN state),
    # and a NaN K is worse — `_safe_load` saturates it to zero load, so the
    # state comes back finite but silently wrong. `/twin/step` never posts
    # either, since Pydantic refuses them, but the identification of Fase 3
    # reads windows off the log, where a NaN would reach `least_squares` as a
    # NaN residual with nothing pointing at the sample that produced it.
    if not (math.isfinite(k_load) and math.isfinite(theta_amb_k) and math.isfinite(dt_s)):
        raise ValueError("k_load, theta_amb_k and dt_s must be finite")
    if not np.isfinite(y0).all():
        raise ValueError("state must be finite")
    if dt_s == 0.0:
        return y0.copy()
    jac = jacobian(p)
    with LSODA_LOCK:
        sol = solve_ivp(
            lambda _t, y: derivative(y, p, k_load, theta_amb_k),
            (0.0, dt_s),
            y0,
            method="LSODA",
            jac=lambda _t, _y: jac,
            vectorized=True,
            rtol=RTOL,
            atol=ATOL,
        )
    out: FloatArray = sol.y[:, -1] if sol.y.size else np.full(2, np.nan)
    # `success` alone is not enough: with finite inputs an overflow inside the
    # integration still comes back as a successful solve with a non-finite
    # state, and a prediction of NaN must fail loudly instead of propagating.
    if not sol.success or not np.isfinite(out).all():
        raise RuntimeError(f"LSODA failed: {sol.message}")
    return out


def simulate(
    y0: FloatArray,
    p: TwinParams,
    t_s: FloatArray,
    k_load: FloatArray,
    theta_amb_k: FloatArray,
) -> FloatArray:
    """Trajectory over sample times `t_s`, input held from each sample to the next.

    `k_load[i]` and `theta_amb_k[i]` apply on [t_s[i], t_s[i+1]). Returns shape
    (2, len(t_s)) with column 0 equal to `y0` — the state at t_s[0], before any
    input acts. This is the batch form the identification of Fase 3 fits
    against; the online twin calls `step` once per posted sample instead.
    """
    t = np.asarray(t_s, dtype=np.float64)
    k = np.asarray(k_load, dtype=np.float64)
    amb = np.asarray(theta_amb_k, dtype=np.float64)
    if t.ndim != 1 or k.shape != t.shape or amb.shape != t.shape:
        raise ValueError("t_s, k_load and theta_amb_k must be 1-D and the same length")
    if np.any(np.diff(t) < 0.0):
        raise ValueError("t_s must be non-decreasing")
    out = np.empty((2, t.size), dtype=np.float64)
    if t.size == 0:
        return out
    out[:, 0] = y0
    for i in range(t.size - 1):
        out[:, i + 1] = step(out[:, i], p, float(k[i]), float(amb[i]), float(t[i + 1] - t[i]))
    return out


def theta_hotspot_k(y: FloatArray) -> FloatArray:
    """θ_h = θ_o + Δθ_h, for a state of shape (2,) or a trajectory (2, n)."""
    out: FloatArray = np.asarray(y[0] + y[1], dtype=np.float64)
    return out
