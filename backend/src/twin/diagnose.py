"""Heuristic fault hypothesis from the residual pattern (WBS 4.4, spec §8).

The detector of 4.2 says *that* the plant left the twin and the state machine
of 4.3 says *how far*; this module says *what it looks like*. Spec §8 names
four patterns, and each one is a branch here:

* a bias on one measured channel while the other stays quiet → `sensor_bias`;
  measured both normalized and in kelvin, because two channels with different
  bands turn one symmetric rise into two different numbers of sigma;
* oil and hotspot drifting together → a thermal fault of the plant, which is
  `cooling_loss` when it arrived with this alarm episode and `aging` when the
  same bias was already in the residual of the day *before* the episode;
* the load itself above nameplate → `overload`.

The spec's fourth pattern, a rise of σ_r with no bias, has no member in the
contract's enum and spec §8 calls it "menos aplicável a trafo" (it describes a
forced-oil pump, which an ONAN/ONAF unit does not have: its second code letter is N,
natural thermosiphon flow, per IEC 60076-2:2011 clause 4.1), so it is deliberately not
a branch. `None` is answered only while the alarm is `none`. Under an alarm
the tree always names something, and what is left after the three tests is
`cooling_loss`: a deviation on both channels that was not already in the day
before. A positive criterion for it was measured and rejected (review of #96):
requiring the same sign on both channels in the rise window, and `None`
otherwise, drops F-001 from 100 % to 50.1 % of its alarmed samples, because a
slower plant reads *below* the twin on the way down of each load cycle. What
the fallback costs is the healthy plant's own false alarm, about one per 600
seed-days at h = 12, which it names `cooling_loss` instead of nothing —
`docs/validation/diagnosis-4-4.md` keeps both measurements.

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

# Ceiling on the rise window, in simulated seconds. The window itself is
# bounded by the CUSUM's own history (see `window_bounds`); this only keeps a
# bias the detector never recovers from — F-004's 2 K is 6.7 sigma, so its
# score rises for the whole session — from turning one classification into a
# scan of every step ever logged. Three hours is 180 samples, and a permanent
# step reads the same over them as over a week.
SHORT_SPAN_S = 3.0 * 3600.0
LONG_SPAN_S = 24.0 * 3600.0
# The load peak the overload branch reads. An hour holds a cyclic peak long
# enough for the panel to keep showing it between two peaks of the profile.
LOAD_SPAN_S = 3600.0


@dataclass(frozen=True, slots=True)
class WindowBounds:
    """Where each window of the diagnosis starts and ends, in plant time.

    Bounds are exclusive below and inclusive above, which is how the store
    queries them. They are in plant time rather than in samples so that a gap
    narrows the windows instead of letting them reach past the span they were
    calibrated over; the sample counts the classifier checks then come back
    smaller, which is what makes it abstain.
    """

    # The unbroken run of evidence building up now: everything after the last
    # step whose CUSUM score fell or sat at zero, floored by SHORT_SPAN_S.
    # Equal to the step's own `t` when that step is the one that broke the run,
    # which leaves the window empty — a step that pushed the score down is not
    # part of a sustained one-sided deviation.
    rise_after: float
    # The day *before* the alarm episode, or None when there is no recorded
    # step outside the episode to end it at. It ends where the episode begins,
    # so that the evidence for a drift being old cannot be the current fault's
    # own residual — which is what classified 25.7 % of F-001's alarmed
    # samples as `aging` (found in review of #96).
    prior_after: float
    prior_until: float | None
    load_after: float


def window_bounds(t: float, rise_since: float, episode_since: float | None) -> WindowBounds:
    """The bounds for the step at `t`, given the two origins the detector carries.

    `rise_since` is the `t` of the last step whose score fell or was zero, `t`
    itself when this step is that one. `episode_since` is the origin
    `episode_origin` carried, None when the episode has no known start, and
    then the aging branch has nothing to stand on. The prior window never
    reaches the step at `t` itself, which is part of the episode.
    """
    prior_until = (
        None if episode_since is None else min(episode_since, math.nextafter(t, -math.inf))
    )
    return WindowBounds(
        rise_after=max(rise_since, t - SHORT_SPAN_S),
        prior_after=(t if prior_until is None else prior_until) - LONG_SPAN_S,
        prior_until=prior_until,
        load_after=t - LOAD_SPAN_S,
    )


def episode_origin(
    t: float, alarmed: bool, previous_origin: float | None, last_alarmed: float | None
) -> float | None:
    """Where the episode the step at `t` belongs to began: the end of its prior window.

    The last step whose alarm was `none`, with one exception: alarms separated
    by less than `LONG_SPAN_S` of quiet are one episode. A weak fault does not
    stay alarmed — F-001 at τ_o × 1.1 closes overnight, when the load falls and
    the residual with it, and reopens on the next ramp — and dating the
    reopened alarm by the quiet night put the first one inside the day the
    aging branch reads, which then named the fault `aging` for days (review of
    #96: 6,123 samples of one seed). Excluding the alarmed steps from the prior
    window instead also fixed that, and cost F-003 three quarters of its
    episode, because an aging drift's own early false alarms are part of the
    evidence that it was already there.

    Both dates are carried across a gap that resets the accumulators: they
    date the episode, they are not evidence accumulated in it. An alarmed step
    with no origin at all — only possible when the revision's log holds no
    quiet step to date it by — gets None, and the aging branch stays off: the
    day before an episode of unknown start may be the episode itself, and
    anchoring it on the step put 12 h of alarmed residual in that window
    (review of #96).
    """
    if alarmed:
        return previous_origin
    if last_alarmed is not None and t - last_alarmed < LONG_SPAN_S:
        # Kept even when it is None: an episode of unknown start that closes
        # is still the same episode for a day, and dating it by its first quiet
        # step put its own alarmed hours in the day before (review of #96).
        return previous_origin
    return t


class FaultHypothesis(StrEnum):
    """Heuristic fault class from the residual pattern (spec §6, §8)."""

    cooling_loss = "cooling_loss"
    sensor_bias = "sensor_bias"
    aging = "aging"
    overload = "overload"


@dataclass(frozen=True, slots=True)
class ResidualWindow:
    """Residuals of one window, as sums so a caller can extend it.

    Normalized (`_z`) and in kelvin (`_k`), because the two are not the same
    comparison: with different bands per channel — 0.3 K on the oil and 1.0 K
    on the hotspot, say — the *same* rise of 1.5 K on both reads as 5 sigma and
    1.5 sigma, an asymmetry introduced by the normalization and not by the
    plant. The sigma scale says whether a deviation is significant; the kelvin
    scale says whether it is asymmetric.

    The sums are over committed steps that have a band; the step being answered
    is not committed yet, so `with_sample` folds it in before the means are read.
    """

    n: int
    sum_oil_z: float
    sum_hs_z: float
    sum_oil_k: float = 0.0
    sum_hs_k: float = 0.0

    def with_sample(
        self, oil_z: float, hs_z: float, oil_k: float = 0.0, hs_k: float = 0.0
    ) -> "ResidualWindow":
        return ResidualWindow(
            self.n + 1,
            self.sum_oil_z + oil_z,
            self.sum_hs_z + hs_z,
            self.sum_oil_k + oil_k,
            self.sum_hs_k + hs_k,
        )

    def _mean(self, total: float) -> float:
        return 0.0 if self.n == 0 else total / self.n

    @property
    def bias_oil(self) -> float:
        return self._mean(self.sum_oil_z)

    @property
    def bias_hs(self) -> float:
        return self._mean(self.sum_hs_z)

    @property
    def loud(self) -> float:
        """The biased channel in sigma: the larger of the two mean magnitudes."""
        return max(abs(self.bias_oil), abs(self.bias_hs))

    @property
    def quiet(self) -> float:
        """The other channel, in sigma."""
        return min(abs(self.bias_oil), abs(self.bias_hs))

    def is_one_sided(self, config: "DiagnosisConfig") -> bool:
        """One channel biased and the other quiet, on both scales.

        Three tests, because a window this short is noisy in three different
        ways. `sensor_loud` is the level: the deviation has to be worth naming.
        `sensor_gap` is its significance: the difference between the channels
        is read against the standard error of that difference, `sqrt(2/n)`, so
        one sample of noise does not out-vote the samples around it — a single
        sample needs 4.2 sigma of gap to pass, ten need 1.3. `sensor_ratio` is
        the shape, and it is checked in kelvin as well: a sensor that drifts
        moves its own channel only, in kelvin, whatever the two bands happen to
        be, while a thermal fault moves oil and hotspot by nearly the same
        kelvin (the hotspot gradient is untouched) and so reads a ratio near 1
        however large it grows.

        Both ratios are taken for the *same* channel, the one loud in sigma. The
        larger magnitude on each scale can come from different channels — 6
        sigma and 0.6 K on the oil against 1 sigma and 2.4 K on the hotspot —
        and then neither channel is three times the other on both scales,
        which is what a drifting sensor looks like (found in review of #96).
        """
        oil_z, hs_z = abs(self.bias_oil), abs(self.bias_hs)
        oil_k, hs_k = abs(self._mean(self.sum_oil_k)), abs(self._mean(self.sum_hs_k))
        loud_z, quiet_z, loud_k, quiet_k = (
            (oil_z, hs_z, oil_k, hs_k) if oil_z >= hs_z else (hs_z, oil_z, hs_k, oil_k)
        )
        return (
            self.n > 0
            and loud_z >= config.sensor_loud
            and (loud_z - quiet_z) * math.sqrt(self.n / 2.0) >= config.sensor_gap
            and loud_z >= config.sensor_ratio * quiet_z
            and loud_k >= config.sensor_ratio * quiet_k
        )


@dataclass(frozen=True, slots=True)
class DiagnosisConfig:
    """Thresholds of the decision tree. Defaults are the calibrated ones."""

    # A sensor bias worth naming is one channel at 2 sigma of mean residual,
    # three times louder than the other, and separated from it by 3 standard
    # errors of the difference. The ratio, not the quiet channel's absolute
    # level, is what the shape test turns on: a thermal fault moves oil and
    # hotspot by nearly the same amount (the hotspot gradient is untouched),
    # so it reads a ratio near 1 however large it grows, while the 2 K bias of
    # F-004 reads 6.7 sigma against 0.3.
    sensor_loud: float = 2.0
    sensor_gap: float = 3.0
    sensor_ratio: float = 3.0
    # How short a rise window is too short to overturn the hypothesis already
    # reported in this episode. Every dip of the score restarts the rise, and
    # for a few samples after it the window is one or two samples wide: a
    # sensor bias of 0.7 K (2.3 sigma) failed the tests above on those samples
    # and read `cooling_loss` in 16.5 % of its alarmed samples (found in review
    # of #96). Ten samples, the ten minutes the classifier used to require of
    # any window, take that to 1.6 % and change no other scenario.
    hold_samples: int = 10
    # Aging (F-003, +0.02 K/day on Δθ_or) is a bias that was already in the
    # residual of the day before this alarm episode. Measured at the first
    # alarm over the day before the episode: F-001 reaches 0.079 sigma and
    # F-004 0.080 — they arrived minutes ago — and the healthy plant sits at
    # 0.045, its own systematic offset, against 0.03 to 0.32 for F-003. 0.10
    # sits above both populations that are not aging.
    aging_long_min: float = 0.10
    # Half a day of history before a day-long mean is allowed to decide
    # anything. Below it the window is mostly absent, not quiet — and it is
    # what keeps F-002, whose episode starts 6 h into the run, out of `aging`
    # whatever its short history happens to average.
    aging_min_samples: int = 720
    # Spec §4's rated load is K = 1.0, and the committed daily profile peaks
    # at 1.007 — just over rated, as a daily peak does — so the margin has to
    # clear that and not the nameplate. 5 % clears it with room for the
    # float32 the firmware sends; F-005 peaks at 1.31.
    rated_load: float = 1.0
    overload_margin: float = 0.05

    def __post_init__(self) -> None:
        values = (
            self.sensor_loud,
            self.sensor_gap,
            self.aging_long_min,
            self.rated_load,
            self.overload_margin,
        )
        if not all(math.isfinite(value) and value >= 0.0 for value in values):
            raise ValueError("diagnosis thresholds must be finite and >= 0")
        if not (math.isfinite(self.sensor_ratio) and self.sensor_ratio >= 1.0):
            raise ValueError("sensor_ratio must be finite and >= 1")
        if self.aging_min_samples < 1:
            raise ValueError("aging_min_samples must be >= 1")
        if self.hold_samples < 0:
            raise ValueError("hold_samples must be >= 0")

    @property
    def overload_on(self) -> float:
        return self.rated_load + self.overload_margin


DEFAULT_CONFIG = DiagnosisConfig()


def classify(
    rise: ResidualWindow,
    prior: ResidualWindow,
    peak_load: float,
    alarmed: bool,
    config: DiagnosisConfig = DEFAULT_CONFIG,
    held: FaultHypothesis | None = None,
) -> FaultHypothesis | None:
    """The hypothesis for one scored step, or None when no pattern fits.

    `rise` is the run of evidence building up now, including the step being
    answered. `prior` is the day *before* the alarm episode and must not
    include it, which is what makes it evidence about the past: both windows
    are anchored on what the detector itself recorded, not on a fixed span,
    because a fixed span either dilutes a step that arrived mid-window or
    reaches into the fault it is supposed to predate (both found in review of
    #96). `alarmed` is whether the state machine of 4.3 is above `none`, and
    nothing is named without it: a residual pattern below the alarm threshold
    is noise with a shape, and the DoD of #26 asks for `null` while the alarm
    is `none`. `held` is the hypothesis the previous step reported in the same
    alarm episode, None when there is none to keep.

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
    # `overload` is not held: it was never read from the rise window, it is
    # read from the load, and the load is already held for LOAD_SPAN_S. Held
    # here too, it outlived the peak by hours whenever the score kept dipping
    # (review of #96: a median of 2.9 h at peak_load 0.80).
    if held is not None and held is not FaultHypothesis.overload and rise.n < config.hold_samples:
        # A window this short says little either way, so it does not get to
        # overturn what a longer one already said in this episode. Held whatever
        # it is, not only `sensor_bias`: holding one answer and re-deciding the
        # others turns every short window into a vote for the held one, which
        # moved 47,603 alarmed samples of F-003 to `sensor_bias` when tried.
        return held
    if rise.is_one_sided(config):
        # One measured channel moved and the other did not, so the plant's
        # physics did not move: a transformer cannot heat its hotspot without
        # its oil, nor its oil without its hotspot.
        return FaultHypothesis.sensor_bias
    if prior.n >= config.aging_min_samples and prior.loud >= config.aging_long_min:
        # The bias was already in the residual of the day before this episode:
        # a slow drift of the static gain, which is what oil aging looks like.
        # No ceiling on the episode's own residual sits next to this test. One
        # was measured and removed: at the first alarmed sample the episode is
        # a single sample wide, so a ceiling on its mean rejects whichever
        # seeds happened to alarm on a loud sample and nothing else — it cost
        # F-003 8 of 20 seeds and separated nothing (review of #96).
        return FaultHypothesis.aging
    # What is left under an alarm: not one channel alone, and not in the day
    # before. Deliberately the fallback rather than a branch with a test of its
    # own; the measured alternative is in the module docstring.
    return FaultHypothesis.cooling_loss
