"""Bilateral Page CUSUM on normalized thermal residuals (WBS 4.2)."""

import math
import os
from dataclasses import dataclass
from typing import Final

# --- Cadence of the plant's samples -----------------------------------------
#
# Here and not in `twin.api`, because the suite's evaluator (`twin.criteria`)
# and the metrics of 5.3 need the same two numbers and must not import the app
# to get them. The review of #114 found the two copies measuring the same rate
# against different denominators, which is the defect this placement removes.

# Spacing of the load profile's points and of the plant's samples alike. The
# firmware ties both to 60 s: load_profile.h's kSampleIntervalS, and one 1 Hz
# tick = kPlantTimeCompression (60) x kPlantDtS (1 s) in plant.h. Change either
# and samples stop landing on profile points, K is no longer a straight line
# between two samples, and the ~1e-3 K midpoint error grows.
PROFILE_STEP_S: Final = 60.0
# Allow one missed reading at the nominal cadence before clearing evidence.
CUSUM_RESET_GAP_S: Final = 2 * PROFILE_STEP_S


@dataclass(frozen=True, slots=True)
class CusumConfig:
    k: float = 0.5
    # The alarm state machine of 4.3 enters `warning` at h and `critical` at 2h
    # (spec §8). 5.0 — the plan's default — produces ~247 false alarm episodes
    # per 30 simulated days on a healthy plant against the one spec §12 allows;
    # 12.0 is the calibrated value (0.27 per 30 days) and still detects F-001
    # inside the Gate 4 -> 5 window when the fault lands on a load ramp.
    # Measurements and the full trade-off curve: docs/validation/alarm-4-3.md.
    h: float = 12.0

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
    def score(self) -> float:
        """What the alarm state machine compares against h: the largest accumulator."""
        return max(self.positive, self.negative)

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
