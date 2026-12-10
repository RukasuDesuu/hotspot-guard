"""What a recorded run has to show for a scenario to pass (WBS 5.2, spec §9).

`twin.scenario` says what each criterion of `suite/scenarios/*.yaml` *is*; this
module says how a run is measured against it, and `twin.suite_run` drives the
plant and the twin that produce the run. The split is deliberate: everything
here is a pure function of what the twin already answered, so the suite's
verdict can be recomputed from a recorded run without simulating anything
again — which is how the Wokwi leg of the Gate 4 → 5 is judged by the same code
as the host runs.

Three rules hold for every criterion, because each of them was a way to pass
while measuring nothing:

* **Only the measurement window counts.** A run may be conditioned before the
  scenario starts (`twin.suite_run` prepends a day so the detector's settling
  grace is over by the time the fault is injected). Nothing in that warm-up is
  evidence: its alarms are not detections and its quiet samples are not a false
  alarm rate's denominator.
* **Nothing before the injection is a detection.** An alarm that opened before
  the fault existed is a false alarm; counting it would let a plant that never
  degraded satisfy a detection delay (the same trap the review of #96 found in
  the 4.4 battery).
* **An unmeasurable criterion is not a pass.** A criterion whose evidence the
  run does not carry — a frequency over fewer seeds than the scenario asks, a
  life ratio with no baseline — returns `passed=False` with a reason, never a
  silent green.

Only steps the detector scored can carry an alarm, so every rate here is over
scored steps and every count is of alarms it actually answered. The field that
says so on the wire is `detection_eligible` (spec §6).
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final

from twin.alarm import Alarm
from twin.diagnose import FaultHypothesis
from twin.scenario import (
    AlarmReached,
    Classification,
    Criterion,
    DetectionDelay,
    FalseAlarmRate,
    LifeRatio,
    Scenario,
    TruePositiveRate,
)

_30_DAYS_S: Final = 30 * 86_400.0
DAY_S: Final = 86_400.0

# `Alarm` is a StrEnum, so "at least warning" needs an order of its own.
_SEVERITY: Final[dict[Alarm, int]] = {Alarm.none: 0, Alarm.warning: 1, Alarm.critical: 2}


def at_least(alarm: Alarm, level: Alarm) -> bool:
    return _SEVERITY[alarm] >= _SEVERITY[level]


@dataclass(frozen=True, slots=True)
class Step:
    """One step as the twin answered it (spec §6), in plant time.

    `scored` is the response's `detection_eligible`: false means the detector
    had no band or was still inside its settling grace, so `alarm` is `none`
    because nothing was measured, not because the plant was healthy. The
    difference decides whether the step belongs in a rate's denominator.
    """

    t: float
    k_load: float
    alarm: Alarm
    hypothesis: FaultHypothesis | None
    life_consumed_h: float
    scored: bool
    # The statistic the state machine compares against h: the largest of the
    # four accumulators (`CusumState.score`). The alarm is a thresholded view
    # of it, so a criterion reads `alarm` and only the ROC of 5.3 reads this.
    # Zero on a step the detector did not score, where there is no evidence.
    score: float = 0.0


@dataclass(frozen=True, slots=True)
class SeedRun:
    """One (scenario, noise seed) run, restricted to its measurement window.

    `window_from_s` is the first plant time that counts and `injected_at_s`
    when the fault was requested, both in plant time, so that a run whose
    warm-up shifted them stays self-describing. `steps` is ordered by `t`.
    """

    seed: int
    steps: tuple[Step, ...]
    window_from_s: float
    window_to_s: float
    injected_at_s: float | None

    @property
    def measured(self) -> tuple[Step, ...]:
        return tuple(s for s in self.steps if self.window_from_s <= s.t <= self.window_to_s)

    @property
    def scored_span_s(self) -> float:
        """Simulated time the detector scored inside the window.

        Time, not a count times the cadence, and only the time it actually
        scored: the sum of the gaps between *consecutive* scored steps, so a
        stretch in the middle that the detector did not score — the settling
        grace it restarts after a dropped sample (#67/#68, the Wokwi leg) — is
        not in the denominator of a false-alarm rate. Reading the span from the
        first to the last scored step instead counted that stretch and made the
        rate optimistic, which is what the review of #111 found.

        A pair separated by more than two cadences contributes nothing. Two is
        where the route resets the accumulators (`CUSUM_RESET_GAP_S`, two
        sample periods), so beyond it no evidence crossed the hole. The cadence
        is the run's own — the median spacing of its steps — and not that
        constant, so that a recording at another rate is still measured against
        itself; the two agree on every path that exists today, because the
        firmware posts at the profile step. They would part on a recording
        slower than the reset gap, where every step resets and this sum would
        call contiguous a pair that carried nothing across. No episode can open
        under that regime (an accumulator restarted at zero would need a single
        sample past `h`), so the bound stays an upper one.
        """
        steps = self.measured
        if len(steps) < 2:
            return 0.0
        spacings = [b.t - a.t for a, b in zip(steps, steps[1:], strict=False) if b.t > a.t]
        if not spacings:
            return 0.0
        contiguous = 2.0 * statistics.median(spacings)
        return sum(
            b.t - a.t
            for a, b in zip(steps, steps[1:], strict=False)
            if a.scored and b.scored and 0.0 < b.t - a.t <= contiguous
        )

    def first_at_least(self, level: Alarm, *, after_s: float | None) -> float | None:
        """Plant time of the first step inside the window at or above `level`."""
        floor = self.window_from_s if after_s is None else max(after_s, self.window_from_s)
        for step in self.measured:
            if step.t >= floor and at_least(step.alarm, level):
                return step.t
        return None

    def episodes_opened(self) -> int:
        """Alarms the state machine opened inside the window.

        An alarm already open when the window starts is not counted: it opened
        on evidence from outside the window, so the step before the window is
        what the first transition is read against. Transitions out of `none`
        are what the hysteresis of 4.3 makes countable — `alarm-4-3.md` §1
        counts episodes for exactly this reason.
        """
        opened = 0
        before = [s for s in self.steps if s.t < self.window_from_s]
        previous = before[-1].alarm if before else Alarm.none
        for step in self.measured:
            if step.alarm is not Alarm.none and previous is Alarm.none:
                opened += 1
            previous = step.alarm
        return opened


@dataclass(frozen=True, slots=True)
class Outcome:
    """The verdict on one criterion, and the numbers behind it."""

    kind: str
    passed: bool
    detail: str
    measured: dict[str, float | str | None] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ScenarioOutcome:
    id: str
    name: str
    seeds_run: int
    seeds_required: int
    simulated_days: float
    outcomes: tuple[Outcome, ...]

    @property
    def passed(self) -> bool:
        return bool(self.outcomes) and all(o.passed for o in self.outcomes)


def _alarmed_seeds(runs: Sequence[SeedRun], level: Alarm) -> list[float | None]:
    return [r.first_at_least(level, after_s=r.injected_at_s) for r in runs]


def _detection_delay(criterion: DetectionDelay, runs: Sequence[SeedRun]) -> Outcome:
    """`alarm` reached within `max_delay_s` of the injection, on every seed.

    Every seed, not the median of them: the YAML says a criterion that is not a
    frequency holds on every seed (`suite/README.md`), and the schema has no
    field yet to say otherwise. The median is reported alongside because that
    is the statistic `alarm-4-3.md` published for F-001 (48 min over 400
    seeds), so the two can be compared without rerunning anything; which of
    them the criterion should use is the open item of 5.3 on the #94.
    """
    delays: list[float] = []
    missed = 0
    for run in runs:
        first = run.first_at_least(criterion.alarm, after_s=run.injected_at_s)
        if first is None or run.injected_at_s is None:
            missed += 1
            continue
        delays.append(first - run.injected_at_s)
    if not delays:
        return Outcome(
            criterion.kind,
            False,
            f"no seed reached {criterion.alarm} after the injection ({missed} of {len(runs)})",
            {"seeds_missed": missed, "seeds": len(runs)},
        )
    worst = max(delays)
    measured: dict[str, float | str | None] = {
        "alarm": str(criterion.alarm),
        "max_delay_s": criterion.max_delay_s,
        "seeds_missed": missed,
        "worst_delay_s": worst,
        "median_delay_s": statistics.median(delays),
        "best_delay_s": min(delays),
    }
    if missed:
        return Outcome(
            criterion.kind,
            False,
            f"{missed} of {len(runs)} seeds never reached {criterion.alarm}; "
            f"the rest took up to {worst / 60:.0f} min",
            measured,
        )
    passed = worst <= criterion.max_delay_s
    return Outcome(
        criterion.kind,
        passed,
        f"{criterion.alarm} in {worst / 60:.0f} min at worst "
        f"({statistics.median(delays) / 60:.0f} min median) "
        f"against {criterion.max_delay_s / 60:.0f} min",
        measured,
    )


def _true_positive_rate(criterion: TruePositiveRate, runs: Sequence[SeedRun]) -> Outcome:
    """Fraction of seeds that raise any alarm after the injection."""
    hits = sum(first is not None for first in _alarmed_seeds(runs, Alarm.warning))
    rate = hits / len(runs)
    return Outcome(
        criterion.kind,
        rate >= criterion.min_rate,
        f"{hits}/{len(runs)} seeds detected ({rate:.0%}) against {criterion.min_rate:.0%}",
        {"min_rate": criterion.min_rate, "rate": rate, "seeds_detected": hits, "seeds": len(runs)},
    )


def _classification(criterion: Classification, runs: Sequence[SeedRun]) -> Outcome:
    """Accuracy of the hypothesis, over the population the YAML names.

    `first_alarm` divides by every seed run, not by the seeds that alarmed: a
    seed that never alarms answers no hypothesis, and that is not a correct
    classification. Otherwise a scenario whose only criterion is this one —
    F-004 is exactly that — would read 100 % off the single seed that happened
    to alarm. `alarmed_samples` pools every alarmed step after the injection,
    which is what 4.4 measured over an episode.
    """
    if criterion.over == "first_alarm":
        hits = 0
        for run in runs:
            first = run.first_at_least(Alarm.warning, after_s=run.injected_at_s)
            if first is None:
                continue
            hits += any(s.t == first and s.hypothesis is criterion.hypothesis for s in run.measured)
        total = len(runs)
        unit = "seeds"
    else:
        hits = total = 0
        for run in runs:
            floor = run.window_from_s if run.injected_at_s is None else run.injected_at_s
            for step in run.measured:
                if step.t < floor or step.alarm is Alarm.none:
                    continue
                total += 1
                hits += step.hypothesis is criterion.hypothesis
        unit = "alarmed samples"
    if total == 0:
        return Outcome(
            criterion.kind,
            False,
            f"no {unit} to classify: the run raised no alarm after the injection",
            {"over": criterion.over, "hits": 0, "total": 0},
        )
    accuracy = hits / total
    return Outcome(
        criterion.kind,
        accuracy >= criterion.min_accuracy,
        f"{criterion.hypothesis} on {hits}/{total} {unit} ({accuracy:.1%}) "
        f"against {criterion.min_accuracy:.0%}",
        {
            "hypothesis": str(criterion.hypothesis),
            "over": criterion.over,
            "min_accuracy": criterion.min_accuracy,
            "accuracy": accuracy,
            "hits": hits,
            "total": total,
        },
    )


def _false_alarm_rate(criterion: FalseAlarmRate, runs: Sequence[SeedRun]) -> Outcome:
    """Alarm episodes per 30 simulated days, pooled over the seeds.

    The denominator is the time the detector *scored*, not the time simulated:
    a step inside the settling grace cannot alarm, so counting it would make
    the rate look better the longer the grace is. Strictly below the limit,
    as spec §9 writes it ("< 1 em 30 dias").
    """
    episodes = sum(run.episodes_opened() for run in runs)
    scored_s = sum(run.scored_span_s for run in runs)
    measured: dict[str, float | str | None] = {
        "max_per_30_days": criterion.max_per_30_days,
        "episodes": episodes,
        "scored_days": scored_s / DAY_S,
        "seeds": len(runs),
    }
    if scored_s < _30_DAYS_S:
        return Outcome(
            criterion.kind,
            False,
            f"only {scored_s / DAY_S:.1f} scored days pooled over {len(runs)} seeds: "
            "a rate per 30 days needs at least 30",
            measured,
        )
    rate = episodes / scored_s * _30_DAYS_S
    measured["rate_per_30_days"] = rate
    return Outcome(
        criterion.kind,
        rate < criterion.max_per_30_days,
        f"{episodes} alarm episodes in {scored_s / DAY_S:.1f} scored days "
        f"= {rate:.2f} per 30 days against < {criterion.max_per_30_days:.2f}",
        measured,
    )


def _alarm_reached(criterion: AlarmReached, runs: Sequence[SeedRun]) -> Outcome:
    """`alarm` reached after the injection on every seed, with no deadline."""
    reached = sum(first is not None for first in _alarmed_seeds(runs, criterion.alarm))
    return Outcome(
        criterion.kind,
        reached == len(runs),
        f"{criterion.alarm} on {reached}/{len(runs)} seeds",
        {"alarm": str(criterion.alarm), "seeds_reached": reached, "seeds": len(runs)},
    )


def _life_ratio(
    criterion: LifeRatio, runs: Sequence[SeedRun], baseline_life_h: float | None
) -> Outcome:
    """Life consumed over the window against the nominal baseline of the same span.

    `baseline_life_h` is the life the twin integrates over the nominal daily
    profile for this window, which the driver computes (`nominal_profile` is
    the only baseline the schema allows). It is the twin's own integral in both
    terms, so the ratio does not depend on the sensor noise and one seed
    settles it; the minimum over the seeds is reported anyway, in case a driver
    ever feeds measurement-dependent life.
    """
    measured: dict[str, float | str | None] = {
        "baseline": criterion.baseline,
        "min_ratio": criterion.min_ratio,
        "baseline_life_h": baseline_life_h,
    }
    if baseline_life_h is None or baseline_life_h <= 0.0:
        return Outcome(
            criterion.kind,
            False,
            "no nominal baseline for the life consumed: nothing to take a ratio against",
            measured,
        )
    ratios: list[float] = []
    for run in runs:
        window = run.measured
        if not window:
            continue
        ratios.append((window[-1].life_consumed_h - window[0].life_consumed_h) / baseline_life_h)
    if not ratios:
        return Outcome(criterion.kind, False, "no step inside the measurement window", measured)
    worst = min(ratios)
    measured["ratio"] = worst
    measured["life_consumed_h"] = worst * baseline_life_h
    return Outcome(
        criterion.kind,
        worst >= criterion.min_ratio,
        f"{worst:.2f}x the nominal life over the same span "
        f"({worst * baseline_life_h:.2f} h against {baseline_life_h:.2f} h) "
        f"against {criterion.min_ratio:.2f}x",
        measured,
    )


def evaluate_criterion(
    criterion: Criterion, runs: Sequence[SeedRun], baseline_life_h: float | None = None
) -> Outcome:
    """The verdict on one criterion over every seed of a scenario."""
    if not runs:
        return Outcome(criterion.kind, False, "the scenario produced no run", {})
    if isinstance(criterion, DetectionDelay):
        return _detection_delay(criterion, runs)
    if isinstance(criterion, TruePositiveRate):
        return _true_positive_rate(criterion, runs)
    if isinstance(criterion, Classification):
        return _classification(criterion, runs)
    if isinstance(criterion, FalseAlarmRate):
        return _false_alarm_rate(criterion, runs)
    if isinstance(criterion, AlarmReached):
        return _alarm_reached(criterion, runs)
    return _life_ratio(criterion, runs, baseline_life_h)


def evaluate(
    scenario: Scenario, runs: Sequence[SeedRun], baseline_life_h: float | None = None
) -> ScenarioOutcome:
    """Every criterion of `scenario` against the runs that were executed.

    A suite run with fewer seeds than the scenario asks for is reported as
    such, and every frequency criterion fails: a true-positive rate over 2 of
    20 seeds is not the rate the scenario defines. The deterministic criteria
    are still measured, because they hold on every seed and a short run is a
    sample of them.
    """
    outcomes: list[Outcome] = []
    short = len(runs) < scenario.seeds
    for criterion in scenario.criteria:
        if short and isinstance(criterion, TruePositiveRate | Classification | FalseAlarmRate):
            outcomes.append(
                Outcome(
                    criterion.kind,
                    False,
                    f"a frequency over {len(runs)} of the {scenario.seeds} seeds "
                    f"{scenario.id} defines is not that frequency",
                    {"seeds": len(runs), "seeds_required": scenario.seeds},
                )
            )
            continue
        outcomes.append(evaluate_criterion(criterion, runs, baseline_life_h))
    simulated_s = sum(r.window_to_s - r.window_from_s for r in runs)
    return ScenarioOutcome(
        id=scenario.id,
        name=scenario.name,
        seeds_run=len(runs),
        seeds_required=scenario.seeds,
        simulated_days=simulated_s / DAY_S,
        outcomes=tuple(outcomes),
    )
