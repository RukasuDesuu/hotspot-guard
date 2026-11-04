"""Insulation life consumed by the hot-spot history (spec §4, tarefa 2.4).

The Arrhenius/Montsinger relative aging rate referenced to 98 °C:

    V(θ_h) = 2^((θ_h − 98 °C)/6),    L(t) = ∫₀ᵗ V(θ_h(τ)) dτ

V is the ratio between how fast the insulation ages at θ_h and how fast it ages
at the reference, so L has the dimension of time: the equivalent hours of
nominal aging. At the reference hot-spot V = 1 and one hour of operation
consumes exactly one hour of life, which is what the task's DoD checks.

Units are SI, like the rest of the backend: θ_h in kelvin, L in seconds. The
`life_consumed_h` of the wire contract (spec §6) is this divided by 3600, at
the API boundary.

The twin integrates its *own predicted* hot-spot, not the measured one: the
plant's sensors carry noise and, in the fault scenarios of Fase 5, bias, and V
is convex, so noise alone would inflate L (E[V(θ+ε)] > V(E[θ])). The measured
hot-spot drives the residual and the detector instead.
"""

import math
from typing import Final

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float64]

# Reference hot-spot of the aging law, in SI. 98 °C is the IEC 60076-7 value
# the spec fixes; 273.15 appears here, and not in the rest of this module,
# precisely because the law is the one piece of physics defined at a °C point.
REFERENCE_HOTSPOT_K: Final = 98.0 + 273.15

# Hot-spot rise that doubles the aging rate: the 6 K of the Montsinger
# approximation (spec §4).
HALVING_K: Final = 6.0

SECONDS_PER_HOUR: Final = 3600.0


def relative_aging_rate(theta_h_k: float) -> float:
    """V(θ_h) = 2^((θ_h − 98 °C)/6), the aging rate relative to the reference."""
    if not math.isfinite(theta_h_k):
        raise ValueError("theta_h_k must be finite")
    return math.pow(2.0, (theta_h_k - REFERENCE_HOTSPOT_K) / HALVING_K)


def relative_aging_rate_array(theta_h_k: FloatArray) -> FloatArray:
    """Vectorized `relative_aging_rate`, for a whole trajectory."""
    theta = np.asarray(theta_h_k, dtype=np.float64)
    if not np.isfinite(theta).all():
        raise ValueError("theta_h_k must be finite")
    out: FloatArray = np.exp2((theta - REFERENCE_HOTSPOT_K) / HALVING_K)
    return out


def life_increment_s(theta_h_start_k: float, theta_h_end_k: float, dt_s: float) -> float:
    """Life consumed over one sampling interval, in seconds: dt·(V₁ + V₂)/2.

    V is known only at the interval's ends — one twin state per posted sample —
    so the integral is the trapezoid of the two. The rule matters more than it
    looks, because the DoD of tarefa 2.4 asks for no *systematic* error, and a
    composite trapezoid is the rule that has none: by Euler–Maclaurin its error
    collapses to −(dt²/12)·[V̇(T) − V̇(0)], the two endpoint slopes, so it
    depends on where the run starts and ends and not on how long it ran.

    The alternatives were measured on a 24 h sinusoidal load (K = 0.75 ± 0.55,
    θ_h integrated at 1 s as the reference), sampled every 60 s as the plant
    does:

    | rule                            | relative error of L over 24 h |
    |---------------------------------|-------------------------------|
    | trapezoid in V (this one)       | +6e-9                         |
    | hot-spot linear over the step   | −8e-6                         |
    | V held at the right endpoint    | −4.7e-6                       |

    Taking θ_h linear across the step and integrating the resulting exponential
    exactly (the logarithmic mean of V₁ and V₂) looks more principled and is
    three orders worse: the residual term is −(dt²/12)·∫V′(θ)·θ̈ dt, an integral
    over the whole run, so unlike the trapezoid's it does accumulate. Holding V
    at an endpoint is first-order and biased by construction.

    No rule in this family survives a *wide* interval — the sample gap a
    backlog overflow leaves behind, where the hot-spot can move 50 K between
    consecutive samples: over a 1 h gap taken in one step the trapezoid reads
    +41 % against the true integral and the log-mean −53 %. That is why
    `/twin/step` does not take a gap in one step: it integrates in substeps of
    at most the load profile's own 60 s and accumulates the aging along them,
    so this function always sees an interval the hot-spot barely moved across.
    Past the substep ceiling the error is the straight line assumed for K, not
    the quadrature, and only the detector knowing a gap happened helps
    (issue #67).
    """
    if not (math.isfinite(theta_h_start_k) and math.isfinite(theta_h_end_k)):
        raise ValueError("hot-spot temperatures must be finite")
    if not math.isfinite(dt_s):
        raise ValueError("dt_s must be finite")
    if dt_s < 0.0:
        raise ValueError("dt_s must be non-negative")
    v_start = relative_aging_rate(theta_h_start_k)
    v_end = relative_aging_rate(theta_h_end_k)
    return 0.5 * (v_start + v_end) * dt_s


def cumulative_life_s(theta_h_k: FloatArray, t_s: FloatArray) -> FloatArray:
    """Life consumed up to each sample of a trajectory, in seconds.

    Same trapezoid as `life_increment_s`, interval by interval, so the batch
    form Fase 5's reports and the tests of tarefa 2.6 use cannot drift from the
    accumulation `/twin/step` does online. Element 0 is 0.0: no time has passed
    at the first sample.
    """
    theta = np.asarray(theta_h_k, dtype=np.float64)
    t = np.asarray(t_s, dtype=np.float64)
    if theta.ndim != 1 or t.shape != theta.shape:
        raise ValueError("theta_h_k and t_s must be 1-D and the same length")
    if np.any(np.diff(t) < 0.0):
        raise ValueError("t_s must be non-decreasing")
    out = np.zeros(theta.size, dtype=np.float64)
    if theta.size < 2:
        return out
    v = relative_aging_rate_array(theta)
    np.cumsum(0.5 * (v[:-1] + v[1:]) * np.diff(t), out=out[1:])
    return out
