"""Detection delay, TPR, FPR and the ROC of the detector (WBS 5.3, Gate 5 → 6).

`twin.criteria` answers whether a scenario met the metric spec §9 writes for
it; this module quantifies the detector itself over a suite run and writes the
CSV and PNG the DoD of 5.3 asks for. Nothing here simulates anything: it reads
the runs `twin.suite_run` produced, the same way the verdict does.

What a ROC means for a CUSUM, and the four choices it took
----------------------------------------------------------

The detector has one knob, the alarm threshold `h`, and one statistic to
compare against it — the largest of the four accumulators (`CusumState.score`,
carried per step as `Step.score`). Sweeping `h` over that statistic is the only
honest ROC here: the alarm state machine of 4.3 is a thresholded view of the
same number, so a curve over `alarm` would have exactly one point on it, the
operating point.

**1. One decision per run, not per sample.** The statistic of a run is its
*peak* score inside a decision window, and the run is the unit that is
classified. A per-sample ROC would count the samples right after the injection,
where a correct detector has accumulated nothing yet, as misses, so its AUC
would measure Page's accumulation lag instead of separability — and the lag is
already measured, exactly, as the detection delay. Only steps the detector
scored contribute (`detection_eligible`), for the reason `twin.criteria` gives.

**2. The decision window is the scenario's own deadline.** For a scenario with
a `detection_delay` criterion the window is `[injection, injection +
max_delay_s]`: the ROC then answers the question the suite asks, "could a
threshold separate this fault from a healthy plant *in time*". Without such a
criterion (F-004, F-005) it is the whole span after the injection.

**3. The nominal arm gets the same exposure.** A peak over 24 h of a healthy
plant is larger than a peak over 45 min of one, so comparing a 45 min fault
window against a 24 h nominal run would measure window length, not detection:
Page's statistic wanders upward with exposure, which is what ARL₀ is about.
The negatives are therefore built to the same exposure as the positives, out of
the control scenario's runs (N-001):

* window no longer than a nominal run — the nominal runs are cut into disjoint
  blocks of the window's length and each block's peak is one negative. Exact,
  and it gives thousands of negatives for a 45 min window.
* window longer than a nominal run (F-003 decides over 30 days against N-001's
  24 h) — the runner runs a healthy plant for exactly that window
  (`twin.suite_run._nominal_arm`) and its peaks are the negatives, reported as
  `negatives_from: matched`. It costs one more 30-day run per seed, and it is
  what the resample below cannot be: Page's accumulator is *not* reset at a day
  boundary, so the largest peak of 30 separate nominal days is a lower bound on
  the peak of 30 consecutive ones — the resample flatters the detector.
* no arm of that length — a negative is the peak over `ceil(exposure / run)`
  nominal runs drawn without replacement by a seeded RNG. Reported as
  `negatives_from: pooled_runs`, because it is a resample and not 30 recorded
  days, and kept beside the matched arm as a cross-check (`auc_resampled`):
  the arm has few, honest exposures and the resample many, optimistic ones, so
  the two bracket the answer.

**4. An unmeasurable number is reported, never guessed.** A run without the
control scenario has no negatives, so the AUC, the FPR and every aggregate over
them come out `None` with a reason — the same rule `twin.criteria` follows for
a criterion whose evidence a run does not carry. The AUC itself is the
rank statistic (Mann–Whitney, ties at half), not the area under the plotted
polygon, so it does not depend on how the curve was sampled.

The FPR this produces is a probability per exposure, which is not the N-001
criterion: that one is episodes per 30 simulated days. The two are reported
side by side (`fpr_per_30_days` extrapolates the first to the second's unit) so
a threshold change can be read against both.
"""

from __future__ import annotations

import csv
import logging
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import numpy as np

from twin.alarm import Alarm
from twin.criteria import DAY_S, SeedRun, scored_exposure_s
from twin.detect import CusumConfig
from twin.scenario import DetectionDelay, Scenario

# Nominal exposures drawn when the decision window is longer than one control
# run (choice 3). 200 is enough for the ROC to be smooth at the 1/200 = 0.5 %
# resolution the Gate 5 → 6 bar (AUC > 0.95) is read at, and the draws cost
# nothing: they are maxima over numbers already computed.
DEFAULT_POOLED_DRAWS: Final = 200
# Fixed so that two readings of the same suite run agree. It seeds only the
# grouping of nominal runs, never a plant or a sensor.
POOLING_SEED: Final = 5_300

CONTROL_ID: Final = "N-001"
_30_DAYS_S: Final = 30.0 * DAY_S


@dataclass(frozen=True, slots=True)
class SeedStatistic:
    """What one seed of one scenario contributes to the metrics.

    `delay_*_s` are measured from the injection with no deadline applied, so
    the CSV keeps the delay a late seed actually took instead of a censored
    value; `alarmed` is the state machine's own verdict inside the decision
    window, which is what `peak_score` is checked against.
    """

    scenario: str
    seed: int
    peak_score: float
    scored_steps: int
    alarmed: bool
    delay_warning_s: float | None
    delay_critical_s: float | None


@dataclass(frozen=True, slots=True)
class RocCurve:
    """The sweep of `h` over one scenario's statistic, against the nominal arm."""

    thresholds: tuple[float, ...]
    fpr: tuple[float, ...]
    tpr: tuple[float, ...]
    auc: float | None
    positives: int
    negatives: int
    negatives_from: str
    note: str


@dataclass(frozen=True, slots=True)
class ScenarioMetrics:
    """Everything 5.3 measures for one scenario."""

    id: str
    name: str
    exposure_s: float
    deadline: bool
    seeds: tuple[SeedStatistic, ...]
    roc: RocCurve
    # The same ROC with the deadline lifted: the decision window is then the
    # whole span after the injection. It separates "the fault is invisible to
    # this statistic" from "the fault is visible but not inside the deadline" —
    # the first is a detector that cannot work, the second a threshold or a
    # deadline that has to move, and the two readings of F-001 differ by
    # exactly that. None when the scenario sets no deadline, where it would be
    # the same curve as `roc`.
    roc_unbounded: RocCurve | None
    unbounded_exposure_s: float
    # The same ROC against the resampled nominal arm, when a matched one was
    # run: many exposures built out of short runs, optimistic for the reason
    # in the module docstring. A cross-check on the few matched negatives,
    # never the headline. None when there was no matched arm to check.
    roc_resampled: RocCurve | None
    # Rate of faulted seeds whose peak reaches `h` **inside the decision
    # window**, and the same for the nominal exposures. Written as
    # `tpr_window`/`fpr_window` wherever they leave this module: the
    # `true_positive_rate` criterion of spec §9 counts any alarm after the
    # injection with no deadline, so on F-001 that one reads 100 % where this
    # one reads 15 %, and a column called `tpr` in both places would look like
    # a contradiction instead of two questions.
    tpr: float | None
    fpr: float | None
    h: float
    delay_median_s: float | None
    delay_worst_s: float | None
    detected: int

    @property
    def fpr_per_30_days(self) -> float | None:
        """The FPR per exposure restated in the unit spec §9 uses for N-001.

        An extrapolation of a probability per window to a count per 30 days,
        valid while false alarms are rare enough not to overlap, which is the
        regime `h = 12` was calibrated into (0.27 per 30 days).
        """
        if self.fpr is None or self.exposure_s <= 0.0:
            return None
        return self.fpr * (_30_DAYS_S / self.exposure_s)


@dataclass(frozen=True, slots=True)
class SuiteMetrics:
    """The per-scenario metrics plus the aggregates the DoD of 5.3 names."""

    h: float
    scenarios: tuple[ScenarioMetrics, ...]
    tpr: float | None
    fpr: float | None
    nominal_runs: int
    nominal_days: float
    # Which construction produced the aggregate's negatives, instead of the
    # literal "blocks" the CSV used to print whatever it was (review of #112).
    negatives_from: str = "none"
    note: str = ""
    missing: tuple[str, ...] = field(default_factory=tuple)


# --- The statistic -----------------------------------------------------------


def _scored_in(run: SeedRun, from_s: float, to_s: float) -> list[tuple[float, float, Alarm]]:
    return [(s.t, s.score, s.alarm) for s in run.measured if s.scored and from_s <= s.t <= to_s]


def exposure_s(scenario: Scenario) -> tuple[float, bool]:
    """The decision window of a scenario, and whether a criterion sets it.

    The scenario's own deadline when it has one (choice 2), otherwise the span
    between the injection and the end of the run. The control scenario has no
    injection, so its exposure is the whole run — it is only ever the source of
    negatives, never a positive arm.
    """
    timeline = scenario.timeline
    for criterion in scenario.criteria:
        if isinstance(criterion, DetectionDelay):
            return criterion.max_delay_s, True
    inject = 0.0 if timeline.inject_at_s is None else timeline.inject_at_s
    return timeline.duration_s - inject, False


def seed_statistic(scenario_id: str, run: SeedRun, exposure: float) -> SeedStatistic:
    """Peak score and delays of one seed inside its decision window."""
    start = run.window_from_s if run.injected_at_s is None else run.injected_at_s
    inside = _scored_in(run, start, start + exposure)
    peak = max((score for _, score, _ in inside), default=0.0)
    warning = run.first_at_least(Alarm.warning, after_s=run.injected_at_s)
    critical = run.first_at_least(Alarm.critical, after_s=run.injected_at_s)
    return SeedStatistic(
        scenario=scenario_id,
        seed=run.seed,
        peak_score=peak,
        scored_steps=len(inside),
        alarmed=any(alarm is not Alarm.none for _, _, alarm in inside),
        delay_warning_s=None if warning is None else warning - start,
        delay_critical_s=None if critical is None else critical - start,
    )


def nominal_peaks(runs: Sequence[SeedRun]) -> list[tuple[float, list[tuple[float, float]]]]:
    """Per control run, the time it covers and the (t, score) pairs inside it.

    The time covered is `twin.criteria.scored_exposure_s`, the same function the
    false-alarm criterion of spec §9 divides by: it counts each contiguous
    stretch of scored steps from its first sample to one cadence past its last
    and drops the holes between them. Measuring from the first to the last
    scored step, as this did, put the settling grace the detector restarts after
    a dropped sample back into the denominator and made the FPR of 5.3
    disagree with the verdict (the review of #114).
    """
    out: list[tuple[float, list[tuple[float, float]]]] = []
    for run in runs:
        inside = [(t, score) for t, score, _ in _scored_in(run, -math.inf, math.inf)]
        if len(inside) < 2:
            continue
        out.append((scored_exposure_s(run.measured), inside))
    return out


def _cadence_s(t: Sequence[float]) -> float:
    """The run's sampling period, as its median gap: robust to a lost sample."""
    gaps = [b - a for a, b in zip(t, t[1:], strict=False)]
    return float(np.median(np.asarray(gaps, dtype=float))) if gaps else 0.0


def nominal_statistics(
    runs: Sequence[SeedRun],
    exposure: float,
    *,
    draws: int = DEFAULT_POOLED_DRAWS,
    seed: int = POOLING_SEED,
    peaks: Sequence[tuple[float, list[tuple[float, float]]]] | None = None,
) -> tuple[list[float], str]:
    """Peaks of healthy-plant exposures of length `exposure` (choice 3).

    Returns the negatives and which construction produced them, so the report
    can say whether they were cut from the recorded runs or resampled.
    """
    # `peaks` is the same arm already measured by the caller: the control runs
    # are swept once per scenario and once for the aggregate, and recomputing
    # them each time walked every N-001 step ten times over (review of #112).
    scored = nominal_peaks(runs) if peaks is None else list(peaks)
    if not scored:
        return [], "none"
    covered = min(span for span, _ in scored)
    if exposure <= covered:
        blocks: list[float] = []
        for _, inside in scored:
            t = np.asarray([pair[0] for pair in inside], dtype=float)
            score = np.asarray([pair[1] for pair in inside], dtype=float)
            dt = _cadence_s(list(t))
            # Disjoint blocks, so two negatives never share a sample and the
            # count is a count of exposures and not a sliding maximum. A block
            # whose samples do not cover the exposure — the trailing part-block,
            # or one eaten by a gap — is dropped: a peak over less time is not
            # an exposure of that length and would bias the nominal arm low.
            index = np.floor((t - t[0]) / exposure).astype(int)
            for block in range(int(index[-1]) + 1):
                inside_block = t[index == block]
                if inside_block.size < 2:
                    continue
                if inside_block[-1] - inside_block[0] + dt < exposure - dt / 2.0:
                    continue
                blocks.append(float(score[index == block].max()))
        return blocks, "blocks"
    per_run = [max(score for _, score in inside) for _, inside in scored]
    group = math.ceil(exposure / covered)
    if group > len(per_run):
        return [], "none"
    rng = np.random.default_rng(seed)
    pooled = [
        float(max(per_run[i] for i in rng.choice(len(per_run), size=group, replace=False)))
        for _ in range(draws)
    ]
    return pooled, "pooled_runs"


# --- The curve ---------------------------------------------------------------


def _auc(positives: Sequence[float], negatives: Sequence[float]) -> float:
    """P(positive > negative) + ½P(equal): the rank statistic, ties at half."""
    neg = np.sort(np.asarray(negatives, dtype=float))
    pos = np.asarray(positives, dtype=float)
    below = np.searchsorted(neg, pos, side="left")
    at_or_below = np.searchsorted(neg, pos, side="right")
    return float(np.mean((below + at_or_below) / 2.0) / neg.size)


def roc_curve(
    positives: Sequence[float], negatives: Sequence[float], negatives_from: str = "blocks"
) -> RocCurve:
    """Sweep the threshold over both arms' statistics.

    The sweep is inclusive (`score >= h`), as the alarm entry of 4.3 is, and it
    starts above the largest statistic so the curve begins at (0, 0).
    """
    if not positives or not negatives:
        missing = "no faulted seed" if not positives else "no nominal exposure"
        return RocCurve((), (), (), None, len(positives), len(negatives), negatives_from, missing)
    pos = np.asarray(positives, dtype=float)
    neg = np.asarray(negatives, dtype=float)
    levels = np.unique(np.concatenate((pos, neg)))
    # Above every statistic, so the curve starts at (0, 0); down to zero, where
    # everything alarms, so it ends at (1, 1) whatever the statistics were.
    thresholds = np.concatenate(([levels[-1] + 1.0], levels[::-1], [0.0]))
    tpr = [float(np.mean(pos >= h)) for h in thresholds]
    fpr = [float(np.mean(neg >= h)) for h in thresholds]
    return RocCurve(
        thresholds=tuple(float(h) for h in thresholds),
        fpr=tuple(fpr),
        tpr=tuple(tpr),
        auc=_auc(positives, negatives),
        positives=len(positives),
        negatives=len(negatives),
        negatives_from=negatives_from,
        note="",
    )


def rate_at(statistics: Sequence[float], h: float) -> float | None:
    """Fraction of exposures whose peak reaches `h` — a TPR or an FPR."""
    if not statistics:
        return None
    return float(np.mean(np.asarray(statistics, dtype=float) >= h))


def _median(values: Sequence[float]) -> float | None:
    return None if not values else float(np.median(np.asarray(values, dtype=float)))


def scenario_metrics(
    scenario: Scenario,
    runs: Sequence[SeedRun],
    control: Sequence[SeedRun],
    *,
    h: float,
    draws: int = DEFAULT_POOLED_DRAWS,
    matched: Sequence[SeedRun] = (),
    control_peaks: Sequence[tuple[float, list[tuple[float, float]]]] | None = None,
) -> ScenarioMetrics:
    """Delay, TPR, FPR and ROC of one faulted scenario.

    `matched` is a nominal arm run at this scenario's own decision window
    (`twin.suite_run._nominal_arm`). When there is one it is the arm, and the
    resample out of `control` is kept beside it as a cross-check.
    """
    exposure, deadline = exposure_s(scenario)
    seeds = tuple(seed_statistic(scenario.id, run, exposure) for run in runs)
    resampled: list[float] = []
    if matched:
        negatives, negatives_from = nominal_statistics(matched, exposure, draws=draws)
        # Only when it yielded one: a matched arm whose runs could not cover the
        # exposure returns nothing, and labelling that "matched" announced an
        # arm the report does not have.
        negatives_from = "matched" if negatives else negatives_from
        resampled, _ = nominal_statistics(control, exposure, draws=draws, peaks=control_peaks)
    else:
        negatives, negatives_from = nominal_statistics(
            control, exposure, draws=draws, peaks=control_peaks
        )
    # A seed the detector never scored inside the window carries no statistic:
    # it used to enter the curve as a peak of 0.0, which is a measured negative
    # the run never measured (the review of #112). The nominal arm already
    # drops an exposure it could not score, so this is the same rule on both
    # sides of the curve.
    positives = [s.peak_score for s in seeds if s.scored_steps]
    curve = roc_curve(positives, negatives, negatives_from)
    cross_check = roc_curve(positives, resampled, "pooled_runs") if resampled else None
    full = scenario.timeline.duration_s - (scenario.timeline.inject_at_s or 0.0)
    unbounded = None
    if deadline and full > exposure:
        wide_seeds = [seed_statistic(scenario.id, run, full) for run in runs]
        wide = [st.peak_score for st in wide_seeds if st.scored_steps]
        wide_negatives, wide_from = nominal_statistics(
            control, full, draws=draws, peaks=control_peaks
        )
        unbounded = roc_curve(wide, wide_negatives, wide_from)
    delays = [s.delay_warning_s for s in seeds if s.delay_warning_s is not None]
    return ScenarioMetrics(
        id=scenario.id,
        name=scenario.name,
        exposure_s=exposure,
        deadline=deadline,
        seeds=seeds,
        roc=curve,
        roc_unbounded=unbounded,
        unbounded_exposure_s=full,
        roc_resampled=cross_check,
        tpr=rate_at(positives, h),
        fpr=rate_at(negatives, h),
        h=h,
        delay_median_s=_median(delays),
        delay_worst_s=max(delays) if delays else None,
        detected=sum(s.alarmed for s in seeds),
    )


def suite_metrics(
    runs_by_scenario: Mapping[str, tuple[Scenario, Sequence[SeedRun]]],
    *,
    h: float | None = None,
    draws: int = DEFAULT_POOLED_DRAWS,
    matched: Mapping[str, Sequence[SeedRun]] | None = None,
) -> SuiteMetrics:
    """Metrics for every faulted scenario of a suite run, plus the aggregates.

    The aggregate TPR pools the seeds of the faulted scenarios, which weights a
    scenario by how many seeds it was run over — the same weighting the suite's
    own cost has. The aggregate FPR is the control arm's, measured once over
    the shortest decision window in the run, because a probability per exposure
    is only comparable at one exposure.
    """
    threshold = CusumConfig().h if h is None else h
    control_entry = runs_by_scenario.get(CONTROL_ID)
    control = list(control_entry[1]) if control_entry is not None else []
    control_peaks = nominal_peaks(control)
    measured: list[ScenarioMetrics] = []
    for scenario_id, (scenario, runs) in sorted(runs_by_scenario.items()):
        if scenario_id == CONTROL_ID or not runs:
            continue
        measured.append(
            scenario_metrics(
                scenario,
                runs,
                control,
                h=threshold,
                draws=draws,
                matched=() if matched is None else matched.get(scenario_id, ()),
                control_peaks=control_peaks,
            )
        )
    pooled = [s.peak_score for m in measured for s in m.seeds if s.scored_steps]
    nominal = control_peaks
    shortest = min((m.exposure_s for m in measured), default=0.0)
    negatives, negatives_from = (
        nominal_statistics(control, shortest, draws=draws, peaks=control_peaks)
        if shortest
        else ([], "none")
    )
    note = "" if control else f"{CONTROL_ID} was not part of this run: no FPR and no ROC"
    return SuiteMetrics(
        h=threshold,
        scenarios=tuple(measured),
        tpr=rate_at(pooled, threshold),
        fpr=rate_at(negatives, threshold),
        nominal_runs=len(nominal),
        nominal_days=sum(span for span, _ in nominal) / DAY_S,
        negatives_from=negatives_from,
        note=note,
        missing=tuple(m.id for m in measured if m.roc.auc is None),
    )


# --- The files ---------------------------------------------------------------

SUMMARY_CSV: Final = "metrics-summary.csv"
SEEDS_CSV: Final = "detection-delay.csv"
ROC_CSV: Final = "roc.csv"
ROC_PNG: Final = "roc.png"
DELAY_PNG: Final = "detection-delay.png"
# The figures end up in a printed report, where 300 dpi is the floor.
PNG_DPI: Final = 300


def _br(value: float, casas: int = 0) -> str:
    """Formata um número no padrão do artigo: vírgula decimal, milhar com espaço.

    As figuras entram num artigo em português, cujo modelo pede essa grafia; o
    ponto decimal do matplotlib destoa do resto do texto.
    """

    texto = f"{value:,.{casas}f}".replace(",", "\u00a0").replace(".", ",")
    return texto


def _round(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(value, digits)


def _curves(m: ScenarioMetrics) -> list[tuple[RocCurve, str, float]]:
    """The curves of one scenario: the deadline's, and the unbounded one if any."""
    curves = [(m.roc, "deadline" if m.deadline else "run", m.exposure_s)]
    if m.roc_unbounded is not None:
        curves.append((m.roc_unbounded, "run", m.unbounded_exposure_s))
    return curves


def _write(path: Path, header: Sequence[str], rows: Iterable[Sequence[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


def write_csv(metrics: SuiteMetrics, directory: Path) -> list[Path]:
    """The three CSVs of the DoD: summary, per-seed delays, ROC points."""
    directory.mkdir(parents=True, exist_ok=True)
    _write(
        directory / SUMMARY_CSV,
        (
            "scenario",
            "name",
            "seeds",
            # Seeds that alarmed *inside the decision window*, which is not the
            # 20/20 the criterion of 5.2 reads over the whole run (review of #112).
            "detected_in_window",
            "exposure_s",
            "exposure_from",
            "h",
            "tpr_window",
            "fpr_window",
            "fpr_per_30_days",
            "auc",
            "auc_resampled",
            "auc_unbounded",
            "unbounded_exposure_s",
            "positives",
            "negatives",
            "negatives_from",
            "delay_median_s",
            "delay_worst_s",
        ),
        [
            (
                m.id,
                m.name,
                len(m.seeds),
                m.detected,
                m.exposure_s,
                "criterion" if m.deadline else "run",
                m.h,
                _round(m.tpr),
                _round(m.fpr),
                _round(m.fpr_per_30_days),
                _round(m.roc.auc),
                None if m.roc_resampled is None else _round(m.roc_resampled.auc),
                None if m.roc_unbounded is None else _round(m.roc_unbounded.auc),
                m.unbounded_exposure_s if m.roc_unbounded is not None else None,
                m.roc.positives,
                m.roc.negatives,
                m.roc.negatives_from,
                m.delay_median_s,
                m.delay_worst_s,
            )
            for m in metrics.scenarios
        ]
        + [
            (
                "SUITE",
                "aggregate over the faulted scenarios",
                sum(len(m.seeds) for m in metrics.scenarios),
                sum(m.detected for m in metrics.scenarios),
                min((m.exposure_s for m in metrics.scenarios), default=0.0),
                "shortest",
                metrics.h,
                _round(metrics.tpr),
                _round(metrics.fpr),
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                metrics.negatives_from,
                None,
                None,
            )
        ],
    )
    _write(
        directory / SEEDS_CSV,
        (
            "scenario",
            "seed",
            "peak_score",
            "scored_steps",
            "alarmed",
            "delay_warning_s",
            "delay_critical_s",
        ),
        [
            (
                s.scenario,
                s.seed,
                round(s.peak_score, 4),
                s.scored_steps,
                int(s.alarmed),
                s.delay_warning_s,
                s.delay_critical_s,
            )
            for m in metrics.scenarios
            for s in m.seeds
        ],
    )
    _write(
        directory / ROC_CSV,
        ("scenario", "window", "exposure_s", "threshold", "fpr", "tpr"),
        [
            (m.id, window, exposure, round(h, 4), round(f, 6), round(t, 6))
            for m in metrics.scenarios
            for curve, window, exposure in _curves(m)
            for h, f, t in zip(curve.thresholds, curve.fpr, curve.tpr, strict=True)
        ],
    )
    return [directory / SUMMARY_CSV, directory / SEEDS_CSV, directory / ROC_CSV]


def plot(metrics: SuiteMetrics, directory: Path) -> list[Path]:
    """The two PNGs of the DoD: the ROC with its operating point, and the delays.

    matplotlib is imported here and not at module scope: it is in the `suite`
    extra, and computing the metrics — which is what the tests and the nightly
    verdict need — must not require a plotting stack.
    """
    import matplotlib

    # Its font scan logs at INFO, which would land in the suite's own
    # structured log stream the first time a container builds the font cache.
    logging.getLogger("matplotlib").setLevel(logging.WARNING)
    # No display on CI or in a container; must be set before pyplot is created.
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter

    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    curves = [m for m in metrics.scenarios if m.roc.auc is not None]
    figure, axes = plt.subplots(figsize=(6.0, 5.5))
    axes.plot([0.0, 1.0], [0.0, 1.0], color="0.7", linestyle=":", linewidth=1.0, label="aleatório")
    for m in curves:
        auc = m.roc.auc
        assert auc is not None  # garantido pelo filtro de `curves`
        label = f"{m.id} AUC {_br(auc, 3)} ({_br(m.exposure_s / 60)} min)"
        (line,) = axes.plot(m.roc.fpr, m.roc.tpr, linewidth=1.6, label=label)
        if m.roc_unbounded is not None and m.roc_unbounded.auc is not None:
            axes.plot(
                m.roc_unbounded.fpr,
                m.roc_unbounded.tpr,
                linewidth=1.1,
                linestyle="--",
                color=line.get_color(),
                label=f"{m.id} sem prazo: AUC {_br(m.roc_unbounded.auc, 3)}",
            )
        if m.tpr is not None and m.fpr is not None:
            # The operating point is where h sits today, so a curve that looks
            # good at some threshold cannot be read as the shipped detector.
            axes.plot([m.fpr], [m.tpr], marker="o", markersize=5, color=line.get_color())
    # Duas linhas: o nome por extenso da sigla não cabe numa só sem ser cortado.
    axes.set_xlabel(
        "Taxa de falsos positivos (FPR)\nfração das exposições nominais de mesma duração",
        fontsize=9,
    )
    axes.set_ylabel(
        "Taxa de verdadeiros positivos (TPR)\nfração das sementes com falha dentro da janela",
        fontsize=9,
    )
    axes.set_title(f"ROC do CUSUM por cenário (ponto: h = {metrics.h:g})")
    axes.set_xlim(-0.02, 1.02)
    axes.set_ylim(-0.02, 1.02)
    axes.xaxis.set_major_formatter(FuncFormatter(lambda v, _: _br(v, 1)))
    axes.yaxis.set_major_formatter(FuncFormatter(lambda v, _: _br(v, 1)))
    axes.grid(alpha=0.3)
    axes.legend(loc="lower right", fontsize=8)
    figure.tight_layout()
    figure.savefig(directory / ROC_PNG, dpi=PNG_DPI)
    plt.close(figure)
    written.append(directory / ROC_PNG)

    # `is not None` and not truthiness: a delay of exactly 0 s is a measurement
    # and used to drop its scenario from the figure (the review of #112).
    delayed = [m for m in metrics.scenarios if any(s.delay_warning_s is not None for s in m.seeds)]
    figure, axes = plt.subplots(figsize=(6.5, 4.5))
    for index, m in enumerate(delayed):
        minutes = [s.delay_warning_s / 60.0 for s in m.seeds if s.delay_warning_s is not None]
        axes.scatter([index] * len(minutes), minutes, s=18, alpha=0.6, color="tab:blue")
        if m.deadline:
            axes.hlines(
                m.exposure_s / 60.0,
                index - 0.3,
                index + 0.3,
                color="tab:red",
                linewidth=1.8,
            )
    axes.set_xticks(range(len(delayed)))
    axes.set_xticklabels(
        [f"{m.id}\n{len(m.seeds)} semente{'s' if len(m.seeds) != 1 else ''}" for m in delayed],
        fontsize=8,
    )
    axes.set_ylabel("atraso até o alarme warning (min)")
    # Symlog and not log: a log axis cannot draw a delay of 0 min, which is what
    # a seed alarmed on the first scored sample after the injection measures.
    axes.set_yscale("symlog", linthresh=1.0)
    # Nenhum atraso é negativo: sem este corte, metade da figura fica vazia e as
    # amostras se achatam na metade de cima.
    axes.set_ylim(bottom=0.0)
    axes.set_title("Atraso de detecção por semente (vermelho: prazo de referência)")
    axes.grid(alpha=0.3, axis="y")
    figure.tight_layout()
    figure.savefig(directory / DELAY_PNG, dpi=PNG_DPI)
    plt.close(figure)
    written.append(directory / DELAY_PNG)
    return written


def summary_lines(metrics: SuiteMetrics) -> list[str]:
    """The metrics as the lines `run_suite.py` prints under the verdict."""
    lines = [f"metrics at h = {metrics.h:g}"]
    for m in metrics.scenarios:
        auc = "unmeasured" if m.roc.auc is None else f"{m.roc.auc:.3f}"
        tpr = "n/a" if m.tpr is None else f"{m.tpr:.0%}"
        fpr = "n/a" if m.fpr is None else f"{m.fpr:.2%}"
        window = f"{m.exposure_s / 60:.0f} min"
        delay = "-" if m.delay_median_s is None else f"{m.delay_median_s / 60:.0f} min"
        wide = ""
        if m.roc_unbounded is not None and m.roc_unbounded.auc is not None:
            wide = (
                f", AUC {m.roc_unbounded.auc:.3f} over the whole "
                f"{m.unbounded_exposure_s / 3600:.0f} h"
            )
        lines.append(
            f"     {m.id} AUC {auc} over {m.roc.positives}+/{m.roc.negatives}- "
            f"({m.roc.negatives_from}, {m.exposure_s / 60:.0f} min) "
            f"TPR({window}) {tpr} FPR({window}) {fpr} median delay {delay}{wide}"
        )
    pooled_tpr = "n/a" if metrics.tpr is None else f"{metrics.tpr:.0%}"
    pooled_fpr = "n/a" if metrics.fpr is None else f"{metrics.fpr:.2%}"
    lines.append(
        f"     pooled TPR {pooled_tpr}, FPR {pooled_fpr} over "
        f"{metrics.nominal_days:.0f} nominal days"
    )
    if metrics.note:
        lines.append(f"     {metrics.note}")
    return lines


def log_fields(metrics: SuiteMetrics) -> dict[str, object]:
    """The metrics as one structured-log object, for `twin.suite_run`."""
    return {
        "h": metrics.h,
        "tpr_window": _round(metrics.tpr),
        "fpr_window": _round(metrics.fpr),
        "nominal_runs": metrics.nominal_runs,
        "nominal_days": round(metrics.nominal_days, 2),
        "unmeasured_auc": list(metrics.missing),
        "note": metrics.note,
        "scenarios": [
            {
                "id": m.id,
                "exposure_s": m.exposure_s,
                "tpr_window": _round(m.tpr),
                "fpr_window": _round(m.fpr),
                "fpr_per_30_days": _round(m.fpr_per_30_days),
                "auc": _round(m.roc.auc),
                "auc_resampled": (None if m.roc_resampled is None else _round(m.roc_resampled.auc)),
                "auc_unbounded": (None if m.roc_unbounded is None else _round(m.roc_unbounded.auc)),
                "positives": m.roc.positives,
                "negatives": m.roc.negatives,
                "negatives_from": m.roc.negatives_from,
                "delay_median_s": m.delay_median_s,
                "delay_worst_s": m.delay_worst_s,
                "detected_in_window": m.detected,
                "seeds": len(m.seeds),
            }
            for m in metrics.scenarios
        ],
    }
