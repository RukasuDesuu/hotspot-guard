"""Heuristic fault hypothesis from the residual pattern (WBS 4.4, spec §8).

The detector of 4.2 says *that* the plant left the twin and the state machine
of 4.3 says *how far*; this module says *what it looks like*. Spec §8 names
four patterns, and each one is a branch here:

* a bias on one measured channel while the other stays quiet → `sensor_bias`;
* oil and hotspot drifting together → a thermal fault of the plant, which is
  `cooling_loss` when it arrived with this alarm episode and `aging` when the
  same bias was already in the previous day's residual;
* the load itself above nameplate → `overload`.

The spec's fourth pattern, a rise of σ_r with no bias, has no member in the
contract's enum and spec §8 calls it "menos aplicável a trafo" (it describes a
forced-oil pump, which an ONAN unit does not have), so it is deliberately not
a branch. A pattern that matches none of the four answers `None`: the alarm
still reports the deviation, with no hypothesis attached to it.

Every threshold below was measured against the plant, not chosen — the six
scenarios of spec §9 over 20 noise seeds each, in
`docs/validation/diagnosis-4-4.md`. They were also calibrated *together*
against that one battery, which is why they are constants and not environment
knobs: moving one of them alone has no measured meaning. The battery is
`backend/tests/test_diagnosis_4_4.py` and it is what a new value has to beat.
"""

import math
from dataclasses import dataclass
from enum import StrEnum

# Window spans, in simulated seconds. The short window is the alarm episode's
# own evidence (it starts where the CUSUM last had nothing), which is what
# separates a sensor step from thermal drift; the long one is a full day, the
# period of the load profile, which is what separates a fault that just
# arrived from a drift that was already there.
SHORT_SPAN_S = 3.0 * 3600.0
# Floor under the short window. The CUSUM can cross h in one sample under a
# 2 K sensor bias (6.7 sigma), and the mean of a single sample puts a whole
# sigma of noise on the quiet channel, which is what decided `sensor_bias`
# wrongly in 3 of 20 seeds. Ten samples cut that noise to 0.32 sigma while
# a real step, being permanent, reads the same over them.
SHORT_MIN_SPAN_S = 600.0
LONG_SPAN_S = 24.0 * 3600.0
# The load peak the overload branch reads. An hour holds a cyclic peak long
# enough for the panel to keep showing it between two peaks of the profile.
LOAD_SPAN_S = 3600.0


def window_bounds(t: float, evidence_origin: float | None) -> tuple[float, float, float]:
    """Exclusive lower bounds of the three windows ending at `t`.

    Returns `(short_after, long_after, load_after)`. The short window is the
    current alarm episode — everything after the last step that carried no
    evidence — widened to `SHORT_MIN_SPAN_S` when the episode started inside
    it, and never reaching further back than `SHORT_SPAN_S`. `evidence_origin`
    is None when no such step is in range, which means the episode is at least
    that long already.

    The bounds are in plant time rather than in samples so that a gap narrows
    the windows instead of letting them reach past the span they were
    calibrated over; the sample counts the classifier checks then come back
    smaller, which is what makes it abstain.
    """
    floor_t = t - SHORT_SPAN_S
    short_after = (
        floor_t
        if evidence_origin is None
        else max(floor_t, min(evidence_origin, t - SHORT_MIN_SPAN_S))
    )
    return short_after, t - LONG_SPAN_S, t - LOAD_SPAN_S


class FaultHypothesis(StrEnum):
    """Heuristic fault class from the residual pattern (spec §6, §8)."""

    cooling_loss = "cooling_loss"
    sensor_bias = "sensor_bias"
    aging = "aging"
    overload = "overload"


@dataclass(frozen=True, slots=True)
class ResidualWindow:
    """Normalized residuals of one window, as sums so a caller can extend it.

    The sums are over committed steps that have a band; the step being answered
    is not committed yet, so `with_sample` folds it in before the means are read.
    """

    n: int
    sum_oil: float
    sum_hs: float

    def with_sample(self, oil_z: float, hs_z: float) -> "ResidualWindow":
        return ResidualWindow(self.n + 1, self.sum_oil + oil_z, self.sum_hs + hs_z)

    @property
    def bias_oil(self) -> float:
        return 0.0 if self.n == 0 else self.sum_oil / self.n

    @property
    def bias_hs(self) -> float:
        return 0.0 if self.n == 0 else self.sum_hs / self.n

    @property
    def loud(self) -> float:
        """The biased channel: the larger of the two mean magnitudes."""
        return max(abs(self.bias_oil), abs(self.bias_hs))

    @property
    def quiet(self) -> float:
        """The other channel."""
        return min(abs(self.bias_oil), abs(self.bias_hs))


@dataclass(frozen=True, slots=True)
class DiagnosisConfig:
    """Thresholds of the decision tree. Defaults are the calibrated ones."""

    # A sensor bias worth naming is one channel at 2 sigma of mean residual
    # with the other at least three times quieter. The ratio, not the quiet
    # channel's absolute level, is what the test turns on: a thermal fault
    # moves oil and hotspot by nearly the same amount (the hotspot gradient is
    # untouched), so it reads a ratio near 1 however large it grows, while the
    # 2 K bias of F-004 reads 6.7 sigma against 0.3.
    sensor_loud: float = 2.0
    sensor_quiet: float = 2.0
    sensor_ratio: float = 3.0
    # Aging (F-003, +0.02 K/day on Δθ_or) is a bias that was already in
    # yesterday's residual. At the first alarm the day-long mean of F-001 and
    # F-002 reaches 0.084 sigma — they arrived minutes ago — against 0.03 to
    # 0.34 for F-003; 0.10 sits between the two populations.
    aging_long_min: float = 0.10
    # Half a day of history before a day-long mean is allowed to decide
    # anything. Below it the window is mostly absent, not quiet.
    aging_min_samples: int = 720
    # A drift of 0.02 K/day is still under a sigma when the detector finds it,
    # so a bias of several sigma is a fault of the plant, not aging — this is
    # what keeps a settled F-002 (12 sigma on both channels) out of `aging`
    # once its own day-long mean has caught up.
    aging_short_max: float = 2.0
    # Spec §4's rated load is K = 1.0, and the committed daily profile peaks
    # at 1.007 — just over rated, as a daily peak does — so the margin has to
    # clear that and not the nameplate. 5 % clears it with room for the
    # float32 the firmware sends; F-005 peaks at 1.31.
    rated_load: float = 1.0
    overload_margin: float = 0.05

    def __post_init__(self) -> None:
        values = (
            self.sensor_loud,
            self.sensor_quiet,
            self.aging_long_min,
            self.aging_short_max,
            self.rated_load,
            self.overload_margin,
        )
        if not all(math.isfinite(value) and value >= 0.0 for value in values):
            raise ValueError("diagnosis thresholds must be finite and >= 0")
        if not (math.isfinite(self.sensor_ratio) and self.sensor_ratio >= 1.0):
            raise ValueError("sensor_ratio must be finite and >= 1")
        if self.aging_min_samples < 1:
            raise ValueError("aging_min_samples must be >= 1")

    @property
    def overload_on(self) -> float:
        return self.rated_load + self.overload_margin


DEFAULT_CONFIG = DiagnosisConfig()


def classify(
    short: ResidualWindow,
    long: ResidualWindow,
    peak_load: float,
    alarmed: bool,
    config: DiagnosisConfig = DEFAULT_CONFIG,
) -> FaultHypothesis | None:
    """The hypothesis for one scored step, or None when no pattern fits.

    `short` and `long` already include the step being answered. `alarmed` is
    whether the state machine of 4.3 is above `none`, and nothing is named
    without it: a residual pattern below the alarm threshold is noise with a
    shape, and the DoD of #26 asks for `null` while the alarm is `none`.

    What that costs is written down: F-005 (K peak 1.0 -> 1.3) raises no alarm
    at all under a nominal twin, because plant and twin integrate the same ODE
    from the same K, so the residual of an overload is zero by construction
    (measured over 20 seeds in `docs/validation/diagnosis-4-4.md`). The
    `overload` branch below therefore names an overload that *also* left
    evidence in the residual; the alarm that spec §9 expects for F-005 needs a
    load or hotspot limit, which is not the detector's and not this task's.
    """
    if not alarmed:
        return None
    # Tested first: above rated load the twin is extrapolating a model fitted
    # at K <= 1, so every residual-pattern branch below would be reasoning
    # about the error of that extrapolation. The load itself is read, not
    # inferred — it comes from the plant's own `I_load`.
    if peak_load >= config.overload_on:
        return FaultHypothesis.overload
    if (
        short.loud >= config.sensor_loud
        and short.quiet <= config.sensor_quiet
        and short.loud >= config.sensor_ratio * short.quiet
    ):
        # One measured channel moved and the other did not, so the plant's
        # physics did not move: a transformer cannot heat its hotspot without
        # its oil, nor its oil without its hotspot.
        return FaultHypothesis.sensor_bias
    if (
        long.n >= config.aging_min_samples
        and long.loud >= config.aging_long_min
        and short.loud <= config.aging_short_max
    ):
        # The same bias was in yesterday's residual, and it is small: a slow
        # drift of the static gain, which is what oil aging looks like.
        return FaultHypothesis.aging
    # Oil and hotspot drifting together, and only since this episode started.
    return FaultHypothesis.cooling_loss
