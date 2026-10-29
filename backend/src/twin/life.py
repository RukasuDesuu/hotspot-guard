"""Insulation loss of life by the Montsinger aging law (spec §4).

    V = 2^((θ_h - 98 °C) / 6 K),   L(t) = ∫ V dτ

V is the relative aging rate: 1 at a 98 °C hotspot, doubling every 6 K above.
L is the aged-equivalent time, so a unit held at 98 °C for 24 h consumes
exactly 24 h of life — the check WBS 2.4 asks for.

Units are SI on the way in (kelvin, seconds); L is reported in hours because
that is how the wire contract names it (`life_consumed_h`).
"""

import math
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float64]

REFERENCE_HOTSPOT_K = 98.0 + 273.15
DOUBLING_K = 6.0

_S_PER_H = 3600.0


def aging_rate(theta_h_k: float) -> float:
    """Relative aging rate V(θ_h); 1.0 at the 98 °C reference."""
    return math.pow(2.0, (theta_h_k - REFERENCE_HOTSPOT_K) / DOUBLING_K)


def aging_rate_array(theta_h_k: FloatArray) -> FloatArray:
    """`aging_rate` over an array, for batch reports and the test suite."""
    out: FloatArray = np.exp2(
        (np.asarray(theta_h_k, dtype=np.float64) - REFERENCE_HOTSPOT_K) / DOUBLING_K
    )
    return out


@dataclass(frozen=True)
class LifeState:
    """Everything needed to resume the integral after a backend restart.

    Kept as plain floats so the session store (WBS 2.2) can persist it as-is;
    dropping `compensation` would only lose the sub-ULP carry, but dropping the
    last sample would lose the trapezoid's left edge for the next interval.
    """

    consumed_s: float = 0.0
    compensation: float = 0.0
    last_t_s: float | None = None
    last_rate: float | None = None


class LifeEstimator:
    """Online trapezoidal integral of V over the samples the plant posts.

    Trapezoid rather than a left or right rectangle: under a rising hotspot a
    rectangle rule is biased low (left) or high (right) by O(dt) every
    interval, and that bias does not cancel over a day that is mostly ramps.
    The trapezoid's error is O(dt²) and, at 60 s per sample against τ_w = 420 s,
    stays far below the life budget's resolution.

    The running sum is Kahan-compensated. A session at 1 sample/s for a year is
    ~3e7 additions of ~1 s onto a total of ~3e7 s; plain summation would drop
    the low bits of every term in the same direction, which is exactly the
    systematic drift WBS 2.4 rules out.
    """

    def __init__(self, state: LifeState | None = None) -> None:
        s = state if state is not None else LifeState()
        self._consumed_s = s.consumed_s
        self._comp = s.compensation
        self._last_t_s = s.last_t_s
        self._last_rate = s.last_rate

    @property
    def consumed_h(self) -> float:
        return self._consumed_s / _S_PER_H

    @property
    def state(self) -> LifeState:
        return LifeState(self._consumed_s, self._comp, self._last_t_s, self._last_rate)

    def update(self, t_s: float, theta_h_k: float) -> float:
        """Add the interval since the previous sample; return L in hours.

        A sample at or before the last one adds nothing. The firmware retries
        and drains its offline backlog in order, so such a sample is a resend
        of one already counted — integrating it again, or backwards, would age
        the insulation by a network fault.
        """
        if not (math.isfinite(t_s) and math.isfinite(theta_h_k)):
            raise ValueError("t_s and theta_h_k must be finite")
        rate = aging_rate(theta_h_k)
        if self._last_t_s is None or self._last_rate is None:
            self._last_t_s, self._last_rate = t_s, rate
            return self.consumed_h
        dt = t_s - self._last_t_s
        if dt <= 0.0:
            return self.consumed_h
        self._add(0.5 * (self._last_rate + rate) * dt)
        self._last_t_s, self._last_rate = t_s, rate
        return self.consumed_h

    def _add(self, term: float) -> None:
        # Kahan summation: carry the rounding error of each addition into the
        # next one instead of discarding it.
        y = term - self._comp
        total = self._consumed_s + y
        self._comp = (total - self._consumed_s) - y
        self._consumed_s = total


def life_consumed_h(t_s: FloatArray, theta_h_k: FloatArray) -> float:
    """Batch L over a whole trajectory, same trapezoid as `LifeEstimator`."""
    t = np.asarray(t_s, dtype=np.float64)
    theta = np.asarray(theta_h_k, dtype=np.float64)
    if t.ndim != 1 or theta.shape != t.shape:
        raise ValueError("t_s and theta_h_k must be 1-D and the same length")
    if np.any(np.diff(t) < 0.0):
        raise ValueError("t_s must be non-decreasing")
    if t.size < 2:
        return 0.0
    rate = aging_rate_array(theta)
    # math.fsum for the same reason the online form compensates its sum.
    return math.fsum(0.5 * (rate[1:] + rate[:-1]) * np.diff(t)) / _S_PER_H
