"""Predictive residual uncertainty from a qualified thermal model (WBS 4.1)."""

import math
import os
from collections.abc import Iterable
from dataclasses import dataclass, replace

import numpy as np
from scipy.integrate import solve_ivp

from twin import model
from twin.identify import (
    THERMAL_LOWER,
    THERMAL_NAMEPLATE,
    THERMAL_PARAMETER_NAMES,
    THERMAL_UPPER,
)
from twin.model import FloatArray, TwinParams

MEMBERS = 500
MAX_DRAW_BATCHES = 20
SIGMA_FLOOR_K = 1e-6
Sigmas = tuple[float, float]
Interval = tuple[float, float, float]


def observation_sigmas_from_env() -> Sigmas:
    oil = float(os.getenv("TWIN_SENSOR_SIGMA_OIL_K", "0.3"))
    hs = float(os.getenv("TWIN_SENSOR_SIGMA_HS_K", "0.3"))
    if any(not math.isfinite(sigma) or sigma < 0 for sigma in (oil, hs)):
        raise ValueError(
            "TWIN_SENSOR_SIGMA_OIL_K and TWIN_SENSOR_SIGMA_HS_K need finite values >= 0"
        )
    return oil, hs


def checked_covariance(matrix: FloatArray) -> FloatArray:
    if matrix.shape != (4, 4) or not np.isfinite(matrix).all():
        raise ValueError("covariance must be a finite 4×4 matrix")
    # Scale by nameplate so the PSD check does not compare seconds² to kelvin².
    scaled = matrix / np.outer(THERMAL_NAMEPLATE, THERMAL_NAMEPLATE)
    scale = float(np.max(np.abs(scaled)))
    if not scale:
        return matrix
    scaled = scaled / scale
    if np.max(np.abs(scaled - scaled.T)) > 1e-12:
        raise ValueError("covariance must be symmetric")
    symmetric = (scaled + scaled.T) / 2.0
    values, vectors = np.linalg.eigh(symmetric)
    if values[0] < -1e-12:
        raise ValueError("covariance must be positive semidefinite")
    if values[0] < 0.0:
        symmetric = (vectors * values.clip(min=0.0)) @ vectors.T
    return symmetric * scale * np.outer(THERMAL_NAMEPLATE, THERMAL_NAMEPLATE)


@dataclass(frozen=True)
class Ensemble:
    parameters: FloatArray  # rows follow THERMAL_PARAMETER_NAMES
    temperatures: FloatArray  # rows are top oil and hotspot-to-oil gradient

    @classmethod
    def start(
        cls,
        params: TwinParams,
        covariance: FloatArray,
        seed: int,
        load: float,
        ambient: float,
        initial: tuple[float, float] | None,
    ) -> "Ensemble | None":
        mean = np.array([getattr(params, name) for name in THERMAL_PARAMETER_NAMES])
        rng = np.random.default_rng(seed)
        draws = np.empty((MEMBERS, 4))
        count = 0
        for _ in range(MAX_DRAW_BATCHES):
            candidates = rng.multivariate_normal(mean, covariance, size=MEMBERS - count)
            within = ((candidates >= THERMAL_LOWER) & (candidates <= THERMAL_UPPER)).all(axis=1)
            accepted = candidates[within]
            draws[count : count + len(accepted)] = accepted
            count += len(accepted)
            if count == MEMBERS:
                break
        if count < MEMBERS:
            return None

        parameters = draws.T.copy()
        unit_rise = replace(params, dtheta_or_k=1.0, dtheta_hr_k=1.0)
        temperatures = (
            _equilibrium(parameters, unit_rise, load, ambient)
            if initial is None
            else np.broadcast_to(np.asarray(initial)[:, None], (2, MEMBERS)).copy()
        )
        return cls(parameters, temperatures)

    def advance(self, params: TwinParams, intervals: Iterable[Interval]) -> "Ensemble":
        unit_rise = replace(params, dtheta_or_k=1.0, dtheta_hr_k=1.0)
        decay = -1.0 / self.parameters[:2].ravel()
        y = self.temperatures.ravel()
        for load, ambient, duration in intervals:
            target = _equilibrium(self.parameters, unit_rise, load, ambient).ravel()

            def derivative(_t: float, state: FloatArray, target: FloatArray = target) -> FloatArray:
                return decay * (state - target)

            # lband=uband=0 lets LSODA use the packed diagonal in its stiff mode.
            with model.LSODA_LOCK:
                solution = solve_ivp(
                    derivative,
                    (0.0, duration),
                    y,
                    method="LSODA",
                    lband=0,
                    uband=0,
                    jac=lambda _t, _state: decay[None, :],
                    t_eval=[duration],
                    rtol=model.RTOL,
                    atol=model.ATOL,
                )
            if not solution.success:
                raise RuntimeError(f"ensemble LSODA failed: {solution.message}")
            y = solution.y[:, -1]
            if not np.isfinite(y).all():
                raise RuntimeError("ensemble LSODA returned non-finite temperatures")
        return Ensemble(self.parameters, y.reshape(2, MEMBERS))

    def sigmas(self, observation: Sigmas) -> Sigmas | None:
        oil, gradient = self.temperatures
        oil_sigma = math.hypot(_sample_std(oil), observation[0])
        hs_sigma = math.hypot(_sample_std(oil + gradient), observation[1])
        if not (math.isfinite(oil_sigma) and math.isfinite(hs_sigma)):
            return None
        return max(SIGMA_FLOOR_K, oil_sigma), max(SIGMA_FLOOR_K, hs_sigma)

    def to_bytes(self) -> bytes:
        return np.vstack((self.parameters, self.temperatures)).astype("<f8", copy=False).tobytes()

    @classmethod
    def from_bytes(cls, payload: bytes) -> "Ensemble":
        rows = np.frombuffer(payload, dtype="<f8").reshape(6, MEMBERS)
        return cls(rows[:4], rows[4:])


def _equilibrium(
    parameters: FloatArray, unit_rise: TwinParams, load: float, ambient: float
) -> FloatArray:
    return np.vstack(
        (
            ambient + parameters[2] * model.steady_dtheta_oil_k(unit_rise, load),
            parameters[3] * model.steady_dtheta_h_k(unit_rise, load),
        )
    )


def _sample_std(values: FloatArray) -> float:
    # Scaling prevents squared deviations from overflowing. Centering
    # identical large temperatures before the mean preserves zero dispersion.
    scale = float(np.max(np.abs(values)))
    if scale == 0.0:
        return 0.0
    scaled = values / scale
    return float(np.std(scaled - scaled[0], ddof=1)) * scale
