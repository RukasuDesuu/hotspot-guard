"""What the suite's verdict counts, and what it refuses to count (WBS 5.2).

Every criterion of spec §9 is measured here against synthetic episodes, which
is the only way to pin the rules that no plant run exercises on purpose: an
alarm that opened before the fault, a frequency asked of two seeds, a rate
whose denominator is the settling grace. The runs that come from the real plant
and the real route are in `test_suite_run.py`.
"""

from collections.abc import Sequence
from typing import Any, Final

import pytest

from twin.alarm import Alarm
from twin.criteria import DAY_S, SEEDS_KIND, SeedRun, Step, evaluate, evaluate_criterion
from twin.diagnose import FaultHypothesis
from twin.scenario import FalseAlarmRate, Scenario

PERIOD_S: Final = 60.0
WARMUP_S: Final = DAY_S


def _steps(
    pattern: Sequence[tuple[int, Alarm, FaultHypothesis | None]],
    *,
    start_s: float = 0.0,
    scored_from_s: float = 0.0,
    k_load: float = 0.8,
    life_per_step_h: float = 0.0,
    period_s: float = PERIOD_S,
) -> tuple[Step, ...]:
    """One step per `period_s` (60 s by default), with the alarm `pattern` gives."""
    steps: list[Step] = []
    t = start_s
    life = 0.0
    for count, alarm, hypothesis in pattern:
        for _ in range(count):
            scored = t >= scored_from_s
            steps.append(
                Step(
                    t=t,
                    k_load=k_load,
                    alarm=alarm if scored else Alarm.none,
                    hypothesis=hypothesis if scored else None,
                    life_consumed_h=life,
                    scored=scored,
                )
            )
            t += period_s
            life += life_per_step_h
    return tuple(steps)


def _run(
    pattern: Sequence[tuple[int, Alarm, FaultHypothesis | None]],
    *,
    seed: int = 1,
    injected_at_s: float | None = WARMUP_S,
    window_from_s: float = 0.0,
    scored_from_s: float = 0.0,
    life_per_step_h: float = 0.0,
) -> SeedRun:
    steps = _steps(pattern, scored_from_s=scored_from_s, life_per_step_h=life_per_step_h)
    return SeedRun(
        seed=seed,
        steps=steps,
        window_from_s=window_from_s,
        window_to_s=steps[-1].t,
        injected_at_s=injected_at_s,
    )


def _scenario(*criteria: dict[str, Any], **extra: Any) -> Scenario:
    body: dict[str, Any] = {
        "id": "F-001",
        "name": "test",
        "fault": {"type": "F-001", "effect": {"mul_tau_o": 1.4}},
        "criteria": list(criteria),
        # Two seeds by default: the schema refuses a frequency criterion on a
        # scenario that defines one seed, and most of these are frequencies.
        "seeds": 2,
        **extra,
    }
    return Scenario.model_validate(body)


WARN: Final = (Alarm.warning, FaultHypothesis.cooling_loss)
QUIET: Final = (Alarm.none, None)


# --- detection delay ---------------------------------------------------------


def test_detection_delay_measures_from_the_injection() -> None:
    # Quiet for the warm-up day, then the alarm 10 steps after the injection.
    run = _run([(1440 + 10, *QUIET), (10, *WARN)])
    outcome = evaluate_criterion(
        _scenario({"kind": "detection_delay", "alarm": "warning", "max_delay_s": 1800}).criteria[0],
        [run],
    )
    assert outcome.passed
    assert outcome.measured["worst_delay_s"] == 10 * PERIOD_S


def test_detection_delay_ignores_an_alarm_from_before_the_injection() -> None:
    """An alarm that opened before the fault existed is a false alarm, not a detection.

    Without this rule a plant that never degraded satisfies the criterion with
    a delay of zero — the trap the review of #96 found in the 4.4 battery.
    """
    run = _run([(60, *WARN), (1400, *QUIET), (30, *WARN)])
    outcome = evaluate_criterion(
        _scenario({"kind": "detection_delay", "alarm": "warning", "max_delay_s": 600}).criteria[0],
        [run],
    )
    assert not outcome.passed
    assert outcome.measured["worst_delay_s"] == 20 * PERIOD_S


def test_detection_delay_needs_every_seed_and_reports_the_median() -> None:
    fast = _run([(1450, *QUIET), (10, *WARN)], seed=1)
    slow = _run([(1500, *QUIET), (10, *WARN)], seed=2)
    criterion = _scenario(
        {"kind": "detection_delay", "alarm": "warning", "max_delay_s": 3000}
    ).criteria[0]
    outcome = evaluate_criterion(criterion, [fast, slow])
    # 10 and 60 steps after the injection: the median passes, the worst does not.
    assert outcome.measured["median_delay_s"] == pytest.approx(35 * PERIOD_S)
    assert outcome.measured["worst_delay_s"] == 60 * PERIOD_S
    assert not outcome.passed
    assert evaluate_criterion(criterion, [fast]).passed


def test_detection_delay_counts_a_seed_that_never_alarms() -> None:
    criterion = _scenario(
        {"kind": "detection_delay", "alarm": "warning", "max_delay_s": 1800}
    ).criteria[0]
    outcome = evaluate_criterion(
        criterion, [_run([(1450, *QUIET), (10, *WARN)]), _run([(1500, *QUIET)], seed=2)]
    )
    assert not outcome.passed
    assert outcome.measured["seeds_missed"] == 1


def test_detection_delay_wants_the_level_the_criterion_names() -> None:
    run = _run([(1440, *QUIET), (30, *WARN)])
    criterion = _scenario(
        {"kind": "detection_delay", "alarm": "critical", "max_delay_s": 3600}
    ).criteria[0]
    assert not evaluate_criterion(criterion, [run]).passed
    louder = _run([(1440, *QUIET), (10, Alarm.critical, FaultHypothesis.cooling_loss)])
    assert evaluate_criterion(criterion, [louder]).passed


# --- true positive rate ------------------------------------------------------


def test_true_positive_rate_is_the_fraction_of_seeds_that_alarm() -> None:
    runs = [_run([(1440, *QUIET), (10, *WARN)], seed=i) for i in range(3)]
    runs.append(_run([(1450, *QUIET)], seed=3))
    criterion = _scenario({"kind": "true_positive_rate", "min_rate": 0.7}).criteria[0]
    outcome = evaluate_criterion(criterion, runs)
    assert outcome.passed and outcome.measured["rate"] == pytest.approx(0.75)
    assert not evaluate_criterion(
        _scenario({"kind": "true_positive_rate", "min_rate": 0.8}).criteria[0], runs
    ).passed


# --- classification ----------------------------------------------------------


def test_classification_at_the_first_alarm_divides_by_every_seed() -> None:
    """A seed that never alarms answers no hypothesis, which is not a hit.

    Dividing by the seeds that alarmed instead would let F-004 — whose only
    criterion is this one — read 100 % off the one seed that happened to alarm.
    """
    hit = _run([(1440, *QUIET), (10, Alarm.warning, FaultHypothesis.sensor_bias)], seed=1)
    quiet = _run([(1450, *QUIET)], seed=2)
    criterion = _scenario(
        {
            "kind": "classification",
            "hypothesis": "sensor_bias",
            "min_accuracy": 0.8,
            "over": "first_alarm",
        }
    ).criteria[0]
    outcome = evaluate_criterion(criterion, [hit, quiet])
    assert not outcome.passed
    assert (outcome.measured["hits"], outcome.measured["total"]) == (1, 2)


def test_classification_over_an_episode_pools_every_alarmed_step() -> None:
    run = _run(
        [
            (1440, *QUIET),
            (6, Alarm.warning, FaultHypothesis.sensor_bias),
            (2, Alarm.warning, FaultHypothesis.aging),
        ]
    )
    criterion = _scenario(
        {
            "kind": "classification",
            "hypothesis": "sensor_bias",
            "min_accuracy": 0.7,
            "over": "alarmed_samples",
        }
    ).criteria[0]
    outcome = evaluate_criterion(criterion, [run])
    assert outcome.passed
    assert outcome.measured["accuracy"] == pytest.approx(0.75)


def test_classification_without_an_alarm_is_not_a_pass() -> None:
    criterion = _scenario(
        {
            "kind": "classification",
            "hypothesis": "sensor_bias",
            "min_accuracy": 0.8,
            "over": "alarmed_samples",
        }
    ).criteria[0]
    outcome = evaluate_criterion(criterion, [_run([(1450, *QUIET)])])
    assert not outcome.passed and outcome.measured["total"] == 0


# --- false alarm rate --------------------------------------------------------


def _control(
    seeds: int, *, pattern: Sequence[tuple[int, Alarm, FaultHypothesis | None]]
) -> list[SeedRun]:
    return [
        SeedRun(
            seed=i,
            steps=_steps(pattern),
            window_from_s=0.0,
            window_to_s=_steps(pattern)[-1].t,
            injected_at_s=None,
        )
        for i in range(seeds)
    ]


def test_false_alarm_rate_counts_episodes_over_scored_days() -> None:
    # 31 seeds of one quiet day each; one of them opens two alarm episodes.
    runs = _control(30, pattern=[(1440, *QUIET)])
    twice = [(400, *QUIET), (3, *WARN), (400, *QUIET), (3, *WARN), (634, *QUIET)]
    runs += _control(1, pattern=twice)
    criterion = _scenario({"kind": "false_alarm_rate", "max_per_30_days": 3.0}, seeds=31).criteria[
        0
    ]
    outcome = evaluate_criterion(criterion, runs)
    assert outcome.measured["episodes"] == 2
    assert outcome.measured["scored_days"] == pytest.approx(31 * (1439 / 1440), rel=1e-3)
    assert outcome.passed
    stricter = _scenario({"kind": "false_alarm_rate", "max_per_30_days": 1.9}, seeds=31).criteria[0]
    assert not evaluate_criterion(stricter, runs).passed


def test_false_alarm_rate_refuses_a_denominator_shorter_than_its_unit() -> None:
    # Built without the schema on purpose: it already refuses a scenario whose
    # seeds times duration fall short of 30 days, and this is the same rule one
    # layer down, where a driver that ran fewer seeds than asked lands.
    outcome = evaluate_criterion(
        FalseAlarmRate(kind="false_alarm_rate", max_per_30_days=1.0),
        _control(2, pattern=[(1440, *QUIET)]),
    )
    assert not outcome.passed
    assert "30" in outcome.detail


def test_false_alarm_rate_excludes_the_settling_grace_from_its_denominator() -> None:
    """Only time the detector scored is a denominator: a grace cannot alarm.

    Counting it would make the rate look better the longer the grace is.
    """
    pattern = [(1440, *QUIET)]
    half = [
        SeedRun(
            seed=i,
            steps=_steps(pattern, scored_from_s=DAY_S / 2),
            window_from_s=0.0,
            window_to_s=_steps(pattern)[-1].t,
            injected_at_s=None,
        )
        for i in range(31)
    ]
    outcome = evaluate_criterion(
        _scenario({"kind": "false_alarm_rate", "max_per_30_days": 1.0}, seeds=31).criteria[0], half
    )
    assert outcome.measured["scored_days"] == pytest.approx(31 * 0.5, rel=1e-2)


# --- alarm reached and life ratio -------------------------------------------


def test_alarm_reached_wants_every_seed() -> None:
    criterion = _scenario({"kind": "alarm_reached", "alarm": "critical"}).criteria[0]
    loud = _run([(1440, *QUIET), (5, Alarm.critical, FaultHypothesis.overload)], seed=1)
    quiet = _run([(1445, *QUIET)], seed=2)
    assert evaluate_criterion(criterion, [loud]).passed
    assert not evaluate_criterion(criterion, [loud, quiet]).passed


def test_life_ratio_is_the_window_against_the_baseline() -> None:
    # 100 steps inside a window of 1000, 0.01 h of life each: 1 h over the window.
    run = _run([(1000, *QUIET)], life_per_step_h=0.001)
    criterion = _scenario(
        {"kind": "life_ratio", "min_ratio": 2.0, "baseline": "nominal_profile"}
    ).criteria[0]
    assert evaluate_criterion(criterion, [run], baseline_life_h=0.4).passed
    assert not evaluate_criterion(criterion, [run], baseline_life_h=0.6).passed


def test_life_ratio_without_a_baseline_is_not_a_pass() -> None:
    run = _run([(100, *QUIET)], life_per_step_h=0.1)
    criterion = _scenario(
        {"kind": "life_ratio", "min_ratio": 2.0, "baseline": "nominal_profile"}
    ).criteria[0]
    for baseline in (None, 0.0):
        outcome = evaluate_criterion(criterion, [run], baseline_life_h=baseline)
        assert not outcome.passed and "baseline" in outcome.detail


# --- the window and the scenario verdict ------------------------------------


def test_nothing_in_the_warm_up_is_evidence() -> None:
    """An alarm before the measurement window neither detects nor false-alarms."""
    run = _run([(100, *WARN), (1350, *QUIET), (10, *WARN)], window_from_s=WARMUP_S)
    assert run.episodes_opened() == 1
    delay = evaluate_criterion(
        _scenario({"kind": "detection_delay", "alarm": "warning", "max_delay_s": 1800}).criteria[0],
        [run],
    )
    assert delay.passed and delay.measured["worst_delay_s"] == 10 * PERIOD_S


def test_an_alarm_already_open_when_the_window_starts_is_not_a_new_episode() -> None:
    run = SeedRun(
        seed=1,
        steps=_steps([(10, *WARN), (10, *QUIET), (10, *WARN)]),
        window_from_s=5 * PERIOD_S,
        window_to_s=30 * PERIOD_S,
        injected_at_s=None,
    )
    assert run.episodes_opened() == 1


def test_a_short_run_fails_every_frequency_and_still_measures_the_rest() -> None:
    """The suite may be run with fewer seeds; the frequencies then say so.

    A true-positive rate over 2 of 20 seeds is not the rate F-001 defines, and
    reporting it as one would be the defect of the #79 in a new place.
    """
    scenario = _scenario(
        {"kind": "detection_delay", "alarm": "warning", "max_delay_s": 1800},
        {"kind": "true_positive_rate", "min_rate": 0.95},
        seeds=20,
    )
    runs = [_run([(1440 + 5, *QUIET), (10, *WARN)], seed=i) for i in range(2)]
    outcome = evaluate(scenario, runs)
    short, delay, rate = outcome.outcomes
    assert short.kind == SEEDS_KIND and not short.passed
    assert "2 of the 20 seeds" in short.detail
    assert delay.passed
    assert not rate.passed and "2 of the 20 seeds" in rate.detail
    assert not outcome.passed
    assert outcome.seeds_run == 2 and outcome.seeds_required == 20


def test_a_short_run_of_a_scenario_with_no_frequency_still_fails() -> None:
    """F-003 and F-005 declare no frequency, and used to pass over one seed.

    Every criterion they have is deterministic, so nothing in `evaluate` marked
    the run as short and `passed` read green off a single seed (review of #111).
    """
    scenario = _scenario(
        {"kind": "detection_delay", "alarm": "warning", "max_delay_s": 1800},
        seeds=20,
    )
    outcome = evaluate(scenario, [_run([(1440 + 5, *QUIET), (10, *WARN)], seed=0)])
    assert not outcome.passed
    assert [o.kind for o in outcome.outcomes] == [SEEDS_KIND, "detection_delay"]
    assert outcome.outcomes[1].passed


def test_a_scenario_with_no_run_at_all_fails() -> None:
    outcome = evaluate(
        _scenario({"kind": "detection_delay", "alarm": "warning", "max_delay_s": 1800}), []
    )
    assert not outcome.passed
    # The shortfall first, then the criterion that had nothing to measure.
    assert outcome.outcomes[0].kind == SEEDS_KIND
    assert outcome.outcomes[1].detail == "the scenario produced no run"


def test_simulated_days_adds_the_windows_up() -> None:
    runs = [_run([(1441, *QUIET)], seed=i, window_from_s=0.0) for i in range(3)]
    outcome = evaluate(_scenario({"kind": "alarm_reached", "alarm": "warning"}), runs)
    assert outcome.simulated_days == pytest.approx(3.0, rel=1e-3)


def test_scored_span_leaves_out_a_stretch_the_detector_did_not_score() -> None:
    """A gap in the middle is not a false-alarm denominator (review of #111).

    The Wokwi leg loses samples (#67/#68) and the detector restarts its grace
    after one, so a run can score the first hour and the last and nothing in
    between. Reading the span from the first to the last scored step counted
    the hole and made the rate optimistic.
    """
    first_hour = _steps([(60, *QUIET)], start_s=0.0)
    # Six hours the detector did not score, then one more scored hour.
    dark = _steps([(360, *QUIET)], start_s=60 * PERIOD_S, scored_from_s=float("inf"))
    last_hour = _steps([(60, *QUIET)], start_s=420 * PERIOD_S)
    run = SeedRun(
        seed=1,
        steps=first_hour + dark + last_hour,
        window_from_s=0.0,
        window_to_s=480 * PERIOD_S,
        injected_at_s=None,
    )
    # Two scored hours, not the eight the window spans. Each stretch counts
    # from its first sample to one cadence past its last, because a sample
    # stands for the interval it opens — the rule the nominal arm of 5.3 shares
    # since the review of #114.
    assert run.scored_span_s == pytest.approx(2 * 60 * PERIOD_S)


def test_scored_span_does_not_bridge_a_hole_between_two_scored_steps() -> None:
    """Past two cadences the route resets the accumulators, so nothing crossed.

    `CUSUM_RESET_GAP_S` is two sample periods: beyond it no evidence survives
    the hole, so the hole is not time the detector was watching. One cadence of
    jitter still counts, because the detector carries across it.
    """
    before = _steps([(10, *QUIET)], start_s=0.0)
    after = _steps([(10, *QUIET)], start_s=3600.0)
    run = SeedRun(
        seed=1,
        steps=before + after,
        window_from_s=0.0,
        window_to_s=3600.0 + 10 * PERIOD_S,
        injected_at_s=None,
    )
    assert run.scored_span_s == pytest.approx(2 * 10 * PERIOD_S)


def test_scored_span_of_an_uninterrupted_run_is_still_its_whole_window() -> None:
    """The host driver has no gaps: a day of samples is a day of exposure."""
    run = _run([(1440, *QUIET)], injected_at_s=None)
    assert run.scored_span_s == pytest.approx(1440 * PERIOD_S)


def test_scored_span_uses_the_route_constant_and_not_the_runs_own_median() -> None:
    """A recording slower than the reset gap must not read as contiguous.

    The gap used to be inferred as twice the run's median spacing, so at a
    90 s cadence a 150 s hole — past the 120 s where the route restarts the
    accumulators — counted as time the detector was watching, and the rate came
    out optimistic (review of #114).
    """
    before = _steps([(3, *QUIET)], start_s=0.0, period_s=90.0)
    after = _steps([(3, *QUIET)], start_s=3 * 90.0 + 150.0, period_s=90.0)
    run = SeedRun(
        seed=1,
        steps=before + after,
        window_from_s=0.0,
        window_to_s=1000.0,
        injected_at_s=None,
    )
    # Two stretches of three samples at 90 s: 2 x (2 gaps + one cadence).
    assert run.scored_span_s == pytest.approx(2 * 3 * 90.0)
