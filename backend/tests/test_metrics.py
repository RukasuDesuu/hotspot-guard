"""What the 5.3 metrics count, and what they refuse to compute (WBS 5.3).

Synthetic runs, for the same reason `test_criteria.py` uses them: the rules
that matter here — a negative arm cut to the positive's exposure, an AUC that
is a rank statistic and not a polygon, an unmeasurable number reported as
null — are not exercised on purpose by a plant run. The real suite's numbers
are in `docs/validation/metrics-5-3.md`.
"""

import csv
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import pytest

from twin.alarm import Alarm
from twin.criteria import DAY_S, SeedRun, Step
from twin.metrics import (
    DEFAULT_POOLED_DRAWS,
    ROC_CSV,
    SEEDS_CSV,
    SUMMARY_CSV,
    exposure_s,
    nominal_statistics,
    plot,
    rate_at,
    roc_curve,
    scenario_metrics,
    seed_statistic,
    suite_metrics,
    write_csv,
)
from twin.scenario import Scenario

PERIOD_S: Final = 60.0
WARMUP_S: Final = DAY_S
H: Final = 12.0


def _run(
    scores: Sequence[float],
    *,
    seed: int = 1,
    injected_at_s: float | None = WARMUP_S,
    scored: bool = True,
    duration_s: float = DAY_S,
) -> SeedRun:
    """One run of `scores`, one score per minute from the window's start."""
    steps = tuple(
        Step(
            t=WARMUP_S + index * PERIOD_S,
            k_load=0.8,
            alarm=Alarm.warning if (scored and score >= H) else Alarm.none,
            hypothesis=None,
            life_consumed_h=0.0,
            scored=scored,
            score=score if scored else 0.0,
        )
        for index, score in enumerate(scores)
    )
    return SeedRun(
        seed=seed,
        steps=steps,
        window_from_s=WARMUP_S,
        window_to_s=WARMUP_S + duration_s,
        injected_at_s=injected_at_s,
    )


def _scenario(**over: object) -> Scenario:
    base: dict[str, object] = {
        "id": "F-001",
        "name": "Ventilador queimado",
        "fault": {"type": "F-001", "effect": {"mul_tau_o": 1.4}},
        "seeds": 2,
        "criteria": [
            {"kind": "detection_delay", "alarm": "warning", "max_delay_s": 600.0},
            {"kind": "true_positive_rate", "min_rate": 0.9},
        ],
    }
    base.update(over)
    return Scenario.model_validate(base)


def _control(scores_per_seed: Sequence[Sequence[float]]) -> list[SeedRun]:
    return [
        _run(scores, seed=index, injected_at_s=None) for index, scores in enumerate(scores_per_seed)
    ]


# --- The window --------------------------------------------------------------


def test_exposure_is_the_scenarios_own_deadline() -> None:
    assert exposure_s(_scenario()) == (600.0, True)


def test_exposure_without_a_deadline_is_the_span_after_the_injection() -> None:
    scenario = _scenario(
        criteria=[
            {
                "kind": "classification",
                "hypothesis": "sensor_bias",
                "min_accuracy": 0.8,
                "over": "first_alarm",
            }
        ]
    )
    assert exposure_s(scenario) == (DAY_S - 21_600.0, False)


def test_statistic_is_the_peak_inside_the_window_only() -> None:
    # 20.0 lands 20 minutes after the injection, outside a 10 minute deadline.
    run = _run([1.0] * 5 + [3.0] + [1.0] * 14 + [20.0])
    statistic = seed_statistic("F-001", run, 600.0)
    assert statistic.peak_score == pytest.approx(3.0)
    assert statistic.scored_steps == 11
    assert not statistic.alarmed


def test_an_unscored_step_carries_no_statistic() -> None:
    """A step inside the settling grace is not evidence of a healthy plant."""
    run = _run([50.0] * 10, scored=False)
    statistic = seed_statistic("F-001", run, 600.0)
    assert statistic.peak_score == 0.0
    assert statistic.scored_steps == 0


def test_delay_is_measured_from_the_injection_and_is_not_censored() -> None:
    run = _run([0.0] * 30 + [H + 1.0])
    statistic = seed_statistic("F-001", run, 600.0)
    assert statistic.delay_warning_s == pytest.approx(30 * PERIOD_S)
    assert statistic.delay_critical_s is None
    # The alarm fell outside the 10 min decision window, so it is not a hit.
    assert not statistic.alarmed


# --- The nominal arm ---------------------------------------------------------


def test_negatives_are_disjoint_blocks_of_the_positives_exposure() -> None:
    # One 10 minute run, cut into two blocks of 5 minutes: peaks 2 and 7.
    control = _control([[1.0, 2.0, 1.0, 1.0, 1.0, 7.0, 1.0, 1.0, 1.0, 1.0]])
    negatives, origin = nominal_statistics(control, 5 * PERIOD_S)
    assert origin == "blocks"
    assert sorted(negatives) == [2.0, 7.0]


def test_a_part_block_at_the_end_is_not_an_exposure() -> None:
    """Keeping it would make the nominal arm look quieter than it is."""
    control = _control([[1.0] * 7 + [9.0]])
    negatives, _ = nominal_statistics(control, 5 * PERIOD_S)
    assert negatives == [1.0]


def test_an_exposure_longer_than_a_control_run_pools_runs() -> None:
    # Ten control runs of two minutes each, against an exposure of six.
    control = _control([[float(value), float(value)] for value in range(10)])
    negatives, origin = nominal_statistics(control, 6 * PERIOD_S, draws=50)
    assert origin == "pooled_runs"
    assert len(negatives) == 50
    # Every draw is the max of three of the ten run peaks, so it cannot be
    # below the third smallest.
    assert min(negatives) >= 2.0


def test_pooling_is_reproducible() -> None:
    control = _control([[float(value), float(value)] for value in range(10)])
    first, _ = nominal_statistics(control, 6 * PERIOD_S, draws=20)
    second, _ = nominal_statistics(control, 6 * PERIOD_S, draws=20)
    assert first == second


def test_no_control_run_yields_no_negative() -> None:
    assert nominal_statistics([], 600.0) == ([], "none")


# --- The curve ---------------------------------------------------------------


def test_perfect_separation_is_auc_one_and_the_curve_spans_the_square() -> None:
    curve = roc_curve([10.0, 11.0], [1.0, 2.0])
    assert curve.auc == pytest.approx(1.0)
    assert (curve.fpr[0], curve.tpr[0]) == (0.0, 0.0)
    assert (curve.fpr[-1], curve.tpr[-1]) == (1.0, 1.0)


def test_identical_arms_are_auc_one_half_with_ties_at_half() -> None:
    curve = roc_curve([1.0, 2.0], [1.0, 2.0])
    assert curve.auc == pytest.approx(0.5)


def test_an_arm_with_no_statistic_is_reported_not_guessed() -> None:
    curve = roc_curve([], [1.0])
    assert curve.auc is None
    assert "no faulted seed" in curve.note


def test_the_threshold_is_inclusive_as_the_alarm_entry_is() -> None:
    assert rate_at([12.0], 12.0) == 1.0
    assert rate_at([11.999], 12.0) == 0.0
    assert rate_at([], 12.0) is None


# --- The scenario and the suite ----------------------------------------------


def _suite_runs() -> dict[str, tuple[Scenario, Sequence[SeedRun]]]:
    """A one-hour scenario with a ten-minute deadline, and four quiet controls."""
    fault = [
        _run([0.0, 5.0, 20.0, 25.0] + [0.0] * 56, seed=index, duration_s=3600.0) for index in (1, 2)
    ]
    control = _control([[0.5] * 60] * 4)
    nominal = Scenario.model_validate(
        {
            "id": "N-001",
            "name": "Sem falha",
            "fault": None,
            "timeline": {"inject_at_s": None},
            "seeds": 30,
            "criteria": [{"kind": "false_alarm_rate", "max_per_30_days": 1.0}],
        }
    )
    scenario = _scenario(timeline={"duration_s": 3600.0, "inject_at_s": 600.0})
    return {"F-001": (scenario, fault), "N-001": (nominal, control)}


def test_scenario_metrics_separate_the_deadline_from_the_detector() -> None:
    scenario = _scenario(timeline={"duration_s": 3600.0, "inject_at_s": 600.0})
    # Alarms at minute 20, far past the 10 minute deadline but visible after.
    runs = [_run([0.5] * 20 + [30.0], seed=index, duration_s=3600.0) for index in (1, 2)]
    control = _control([[0.5] * 60] * 3)
    measured = scenario_metrics(scenario, runs, control, h=H)
    assert measured.tpr == 0.0
    # Inside the deadline the faulted statistic is the nominal one: all ties.
    assert measured.roc.auc == pytest.approx(0.5)
    assert measured.roc_unbounded is not None
    assert measured.roc_unbounded.auc == pytest.approx(1.0)
    assert measured.delay_median_s == pytest.approx(20 * PERIOD_S)


def test_fpr_is_restated_per_30_days() -> None:
    scenario = _scenario()
    control = _control([[0.5] * 9 + [H + 1.0], [0.5] * 10])
    measured = scenario_metrics(scenario, [_run([30.0] * 10)], control, h=H)
    # One of the two 10 minute nominal exposures reached h.
    assert measured.fpr == pytest.approx(0.5)
    assert measured.fpr_per_30_days == pytest.approx(0.5 * 30 * DAY_S / 600.0)


def test_suite_metrics_pool_the_faulted_seeds_and_skip_the_control() -> None:
    report = suite_metrics(_suite_runs(), h=H)
    assert [m.id for m in report.scenarios] == ["F-001"]
    assert report.tpr == pytest.approx(1.0)
    assert report.fpr == pytest.approx(0.0)
    assert report.nominal_runs == 4
    assert report.missing == ()


def test_without_the_control_scenario_the_auc_is_null_with_a_reason() -> None:
    runs = _suite_runs()
    del runs["N-001"]
    report = suite_metrics(runs, h=H)
    assert report.fpr is None
    assert report.scenarios[0].roc.auc is None
    assert report.missing == ("F-001",)
    assert "N-001" in report.note


def test_default_threshold_is_the_detectors_own() -> None:
    assert suite_metrics(_suite_runs()).h == pytest.approx(H)


# --- The files ---------------------------------------------------------------


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_csv_carries_every_seed_and_an_aggregate_row(tmp_path: Path) -> None:
    report = suite_metrics(_suite_runs(), h=H)
    written = write_csv(report, tmp_path / "out")
    assert [p.name for p in written] == [SUMMARY_CSV, SEEDS_CSV, ROC_CSV]

    summary = _rows(tmp_path / "out" / SUMMARY_CSV)
    assert [row["scenario"] for row in summary] == ["F-001", "SUITE"]
    assert float(summary[0]["auc"]) == pytest.approx(1.0)
    assert summary[1]["seeds"] == "2"

    seeds = _rows(tmp_path / "out" / SEEDS_CSV)
    assert [row["seed"] for row in seeds] == ["1", "2"]
    assert all(row["alarmed"] == "1" for row in seeds)

    roc = _rows(tmp_path / "out" / ROC_CSV)
    assert {row["window"] for row in roc} == {"deadline", "run"}
    assert all(0.0 <= float(row["tpr"]) <= 1.0 for row in roc)


def test_plots_are_written(tmp_path: Path) -> None:
    report = suite_metrics(_suite_runs(), h=H)
    written = plot(report, tmp_path)
    assert [p.name for p in written] == ["roc.png", "detection-delay.png"]
    assert all(p.stat().st_size > 1_000 for p in written)


def test_pooled_draws_default_is_what_the_module_documents() -> None:
    control = _control([[float(value), float(value)] for value in range(5)])
    negatives, _ = nominal_statistics(control, 6 * PERIOD_S)
    assert len(negatives) == DEFAULT_POOLED_DRAWS


def test_a_matched_nominal_arm_replaces_the_resample_and_keeps_it_as_a_check() -> None:
    """The arm is the answer; the resample stays beside it, never above it."""
    scenario = _scenario(timeline={"duration_s": 3600.0, "inject_at_s": 600.0})
    runs = [_run([20.0] * 10, seed=index, duration_s=3600.0) for index in (1, 2)]
    # Short control runs: a 10 minute window fits in them, so without an arm
    # the negatives would be cut out of these.
    control = _control([[0.5] * 60] * 3)
    # The arm is 10 minutes long, exactly the scenario's decision window.
    arm = [_run([1.0] * 10, seed=90 + index, injected_at_s=None) for index in range(3)]
    measured = scenario_metrics(scenario, runs, control, h=H, matched=arm)
    assert measured.roc.negatives_from == "matched"
    assert measured.roc.negatives == 3
    assert measured.roc_resampled is not None
    assert measured.roc_resampled.negatives_from == "pooled_runs"
    # Both separate the fault; what differs is how many exposures each had.
    assert measured.roc.auc == pytest.approx(1.0)
    assert measured.roc_resampled.auc == pytest.approx(1.0)


def test_without_a_matched_arm_there_is_no_cross_check() -> None:
    report = suite_metrics(_suite_runs(), h=H)
    assert report.scenarios[0].roc_resampled is None
