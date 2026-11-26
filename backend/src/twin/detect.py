"""Bilateral Page CUSUM on normalized thermal residuals (WBS 4.2)."""

import math
import os
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CusumConfig:
    k: float = 0.5
    h: float = 5.0  # The alarm state machine in #25 will consume this threshold.

    def __post_init__(self) -> None:
        if not math.isfinite(self.k) or self.k < 0.0:
            raise ValueError("TWIN_CUSUM_K must be finite and >= 0")
        if not math.isfinite(self.h) or self.h <= 0.0:
            raise ValueError("TWIN_CUSUM_H must be finite and > 0")


def cusum_config_from_env() -> CusumConfig:
    defaults = CusumConfig()

    def read(name: str, default: float) -> float:
        try:
            return float(os.getenv(name, str(default)))
        except ValueError as exc:
            raise ValueError(f"{name} must be a number") from exc

    return CusumConfig(k=read("TWIN_CUSUM_K", defaults.k), h=read("TWIN_CUSUM_H", defaults.h))


@dataclass(frozen=True, slots=True)
class CusumState:
    oil_pos: float = 0.0
    oil_neg: float = 0.0
    hs_pos: float = 0.0
    hs_neg: float = 0.0

    @property
    def positive(self) -> float:
        return max(self.oil_pos, self.hs_pos)

    @property
    def negative(self) -> float:
        return max(self.oil_neg, self.hs_neg)

    @property
    def is_finite(self) -> bool:
        return all(
            math.isfinite(score) for score in (self.oil_pos, self.oil_neg, self.hs_pos, self.hs_neg)
        )

    def advance(self, oil_z: float, hs_z: float, k: float) -> "CusumState":
        return CusumState(
            max(0.0, self.oil_pos + oil_z - k),
            max(0.0, self.oil_neg - oil_z - k),
            max(0.0, self.hs_pos + hs_z - k),
            max(0.0, self.hs_neg - hs_z - k),
        )
