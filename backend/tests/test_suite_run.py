"""The headless runner against the firmware's plant and the shipped route (WBS 5.2).

What is measured here is the runner's end of the suite: that an injected fault
really is detected through `POST /twin/step` when the runner drives it, that
the warm-up it prepends is what makes that possible, that judging a recorded
run gives the same verdict as judging the one just driven, and that the exit
code and the structured log say what the DoD asks them to say.

The scenarios are built in code and last hours instead of days: the numbers the
suite reports for the spec's own scenarios are a measurement, kept in
`docs/validation/suite-5-2.md`, not an assertion — a test that pinned them
would fail on every recalibration of the detector. The rules behind the verdict
are in `test_criteria.py`.
"""

import json
from pathlib import Path
from typing import Any, Final

import pytest

import twin.api
from twin import suite_run
from twin.alarm import Alarm
from twin.criteria import DAY_S, SeedRun, evaluate
from twin.host_plant import SAMPLE_PERIOD_S, _plant_binary, fault_plant_run
from twin.scenario import Scenario
from twin.storage import TwinStore
from twin.suite_run import (
    EXIT_ERROR,
    EXIT_FAILED,
    SUITE_SESSION,
    activate_nominal_fit,
    post_run,
    run_scenario_host,
    run_scenario_recorded,
    twin_session,
)

# F-002 (Δθ_or x 1.15) is the fastest fault of spec §9 to detect — 24 min at
# worst over the full suite — so it is the one a test can afford: injected an
# hour into the day after the warm-up, with two hours to be seen in.
FAST_SCENARIO: Final[dict[str, Any]] = {
    "id": "F-002",
    "name": "radiator fouling, short",
    "fault": {"type": "F-002", "effect": {"mul_dtheta_or": 1.15}},
    "timeline": {"duration_s": 2 * 3600.0, "inject_at_s": 3600.0},
    "criteria": [{"kind": "detection_delay", "alarm": "warning", "max_delay_s": 3600.0}],
}


def _scenario(**overrides: Any) -> Scenario:
    return Scenario.model_validate({**FAST_SCENARIO, **overrides})


def test_activation_makes_the_session_detection_eligible() -> None:
    """The stand-in for `POST /twin/identify`: without it nothing is scored."""
    with twin_session() as store:
        activate_nominal_fit(store)
        model = store.load_model(SUITE_SESSION)
        assert model.status == "qualified" and model.detection_eligible
        assert model.covariance is not None


def test_the_host_driver_detects_an_injected_fault() -> None:
    result = run_scenario_host(_scenario(), warmup_s=DAY_S)
    assert result.outcome.passed, result.outcome.outcomes
    delay = result.outcome.outcomes[0]
    assert 0.0 < float(delay.measured["worst_delay_s"] or 0.0) <= 3600.0
    # The window is the scenario's own timeline, placed after the warm-up.
    assert result.window_s == (DAY_S, DAY_S + 2 * 3600.0)
    assert result.injected_at_s == DAY_S + 3600.0
    seeds = result.seeds
    assert len(seeds) == 1
    # Every step of the window was scored: that is what the warm-up buys.
    assert seeds[0].scored_steps == seeds[0].steps
    assert seeds[0].first_alarm_s is not None


def test_without_the_warm_up_the_fault_lands_inside_the_settling_grace() -> None:
    """The measurement that justifies conditioning the plant for a day.

    The detector scores nothing for the first 5·τ_o ≈ 12.5 h of a session, so
    the 6 h injection of spec §9 on a fresh session cannot be detected however
    large the fault is. A suite that ran this way would report every detection
    criterion red for a reason that has nothing to do with detection.
    """
    result = run_scenario_host(_scenario(), warmup_s=0.0)
    assert not result.outcome.passed
    assert result.seeds[0].scored_steps == 0
    assert result.seeds[0].first_alarm_s is None


def test_the_fault_is_what_raised_the_alarm() -> None:
    """A guard on the runner: the same plant without the injection stays quiet.

    If `_host_fault` ever stopped translating the YAML's effect, every scenario
    above would still run, against a nominal plant, and only the detection
    criteria would fail — which reads like a detector regression, not a broken
    runner.
    """
    scenario = _scenario(fault=None, id="N-001", timeline={"inject_at_s": None})
    result = run_scenario_host(scenario, warmup_s=DAY_S)
    assert result.seeds[0].alarm_episodes == 0
    assert result.seeds[0].scored_steps == result.seeds[0].steps


def test_a_recorded_run_is_judged_as_the_run_that_made_it(tmp_path: Path) -> None:
    """The Wokwi leg's path: drive once, judge from the store afterwards.

    The twin's answers and the rows it logged have to agree, or the verdict
    would depend on which of the two the suite happened to read.
    """
    scenario = _scenario()
    warmup_s = DAY_S
    injected_at_s = warmup_s + 3600.0
    duration_s = warmup_s + scenario.timeline.duration_s
    assert scenario.fault is not None
    fault = suite_run._host_fault(scenario.fault.effect, injected_at_s)
    assert fault is not None
    plant = fault_plant_run(duration_s, fault)
    oil, hs = plant.measure(suite_run.DEFAULT_BASE_SEED)
    db = tmp_path / "recorded.db"
    with twin_session(db) as store:
        activate_nominal_fit(store, twin.api.DEFAULT_SESSION)
        live = post_run(plant, oil, hs, session=twin.api.DEFAULT_SESSION)

    recorded = run_scenario_recorded(scenario, db, warmup_s=warmup_s)
    direct = evaluate(
        scenario,
        [
            SeedRun(
                seed=0,
                steps=tuple(live),
                window_from_s=warmup_s,
                window_to_s=duration_s,
                injected_at_s=injected_at_s,
            )
        ],
    )
    assert recorded.outcome.passed
    assert recorded.outcome.outcomes[0].measured == direct.outcomes[0].measured
    # The CUSUM statistic survives the store too, or the ROC of 5.3 would read
    # zeros off a recorded run while the host driver read the real scores.
    inside = [step for step in live if step.t >= warmup_s]
    assert [step.score for step in recorded.runs[0].measured] == [step.score for step in inside]
    assert max(step.score for step in inside) > 0.0
    assert recorded.seeds[0].steps == int(duration_s / SAMPLE_PERIOD_S) + 1 - int(
        warmup_s / SAMPLE_PERIOD_S
    )


def test_a_recorded_run_of_a_session_that_posted_nothing_is_an_error(tmp_path: Path) -> None:
    db = tmp_path / "empty.db"
    with TwinStore(db) as store:
        activate_nominal_fit(store, twin.api.DEFAULT_SESSION)
    assert (
        suite_run.main(["--driver", "recorded", "--scenario", "F-002", "--db", str(db), "--quiet"])
        == EXIT_ERROR
    )


@pytest.mark.parametrize(
    "argv",
    [
        ["--scenario", "F-009"],
        ["--driver", "recorded", "--scenario", "F-001"],
        ["--driver", "recorded", "--scenario", "F-001", "--db", "/nonexistent/dir/state.db"],
        ["--scenarios", "/nonexistent/dir"],
    ],
    ids=["unknown-scenario", "recorded-without-db", "missing-db", "missing-directory"],
)
def test_a_suite_that_cannot_run_exits_two(argv: list[str]) -> None:
    """`2`, not `1`: a nightly job has to tell a red detector from a broken checkout."""
    assert suite_run.main([*argv, "--quiet"]) == EXIT_ERROR


def test_a_failed_criterion_exits_one_and_the_log_says_why(tmp_path: Path) -> None:
    """F-005 is the scenario that fails on purpose: an overload raises no alarm.

    Plant and twin integrate the same ODE from the same reported load, so the
    residual stays at the sensor noise (`docs/validation/diagnosis-4-4.md`).
    The critical alarm spec §9 asks for it needs a load or hot-spot limit rule,
    which is not the CUSUM's — so the suite is red here by design, and what is
    tested is that the runner says so instead of exiting 0.
    """
    log = tmp_path / "run.jsonl"
    code = suite_run.main(
        ["--scenario", "F-005", "--seeds", "1", "--log", str(log), "--quiet", "--jobs", "1"]
    )
    assert code == EXIT_FAILED
    events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    kinds = [e["event"] for e in events]
    assert kinds[0] == "suite_start" and kinds[-1] == "suite"
    criteria = {e["kind"]: e for e in events if e["event"] == "criterion"}
    assert not criteria["alarm_reached"]["passed"]
    assert criteria["life_ratio"]["passed"]
    assert events[-1]["failed"] == ["F-005"]
    # Every line stands on its own, so a killed run still says where it got to.
    assert all(isinstance(event, dict) for event in events)


def test_two_scenarios_run_in_parallel_and_both_reach_the_log(tmp_path: Path) -> None:
    """The pool path: one scenario per process, logged in submission order.

    F-004 and F-005 are the two cheapest scenarios of the suite at one seed.
    Both fail at one seed — F-004's only criterion is a frequency over 20 — so
    what is measured here is the plumbing: the scenarios are judged, logged in
    the order they were given whatever the core count, and the exit code is the
    suite's, not a worker's.
    """
    log = tmp_path / "parallel.jsonl"
    code = suite_run.main(
        [
            "--scenario",
            "F-004",
            "--scenario",
            "F-005",
            "--seeds",
            "1",
            "--jobs",
            "2",
            "--log",
            str(log),
            "--quiet",
        ]
    )
    assert code == EXIT_FAILED
    events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [e["id"] for e in events if e["event"] == "scenario"] == ["F-004", "F-005"]
    assert events[-1]["failed"] == ["F-004", "F-005"]


def test_the_runner_quiets_the_twins_own_log_unless_asked() -> None:
    import logging

    logger = logging.getLogger("twin")
    previous = logger.level
    try:
        suite_run._twin_log_level(False)
        assert logger.level == logging.ERROR
        logger.setLevel(logging.NOTSET)
        suite_run._twin_log_level(True)
        assert logger.level == logging.NOTSET
    finally:
        logger.setLevel(previous)


def test_a_seed_report_summarizes_what_the_window_saw() -> None:
    result = run_scenario_host(_scenario(), warmup_s=DAY_S)
    report = result.seeds[0]
    assert report.worst_alarm in (str(Alarm.warning), str(Alarm.critical))
    assert report.alarm_episodes >= 1
    assert report.life_consumed_h > 0.0


def test_metrics_dir_writes_the_csv_and_png_of_5_3(tmp_path: Path) -> None:
    """The CLI leg of 5.3: the files land, and the metrics do not touch the verdict.

    F-004 and N-001 at one seed each: the suite is red (both criteria are
    frequencies over more seeds than this), and the metrics are still written,
    because they measure the detector and never decide the exit code.
    """
    out = tmp_path / "metrics"
    log = tmp_path / "metrics.jsonl"
    code = suite_run.main(
        [
            "--scenario",
            "F-004",
            "--scenario",
            "N-001",
            "--seeds",
            "1",
            "--jobs",
            "1",
            "--metrics-dir",
            str(out),
            "--log",
            str(log),
            "--quiet",
        ]
    )
    assert code == EXIT_FAILED
    assert sorted(p.name for p in out.iterdir()) == [
        "detection-delay.csv",
        "detection-delay.png",
        "metrics-summary.csv",
        "roc.csv",
        "roc.png",
    ]
    events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    (measured,) = [e for e in events if e["event"] == "metrics"]
    assert [s["id"] for s in measured["scenarios"]] == ["F-004"]
    # One nominal run of 24 h, cut to the 18 h F-004 decides over.
    assert measured["scenarios"][0]["negatives_from"] == "blocks"
    assert measured["h"] == 12.0


def test_a_long_decision_window_gets_a_nominal_arm_of_its_own_length() -> None:
    """A window longer than a control run is matched, not resampled (5.3).

    The scenario below decides over an hour against a control run of half an
    hour, which is F-003's situation in miniature: 30 days against 24 h.
    """
    scenario = _scenario()
    result = run_scenario_host(
        scenario, warmup_s=DAY_S, control_duration_s=1800.0, nominal_arm_seeds=2
    )
    assert len(result.nominal_runs) == 2
    for run in result.nominal_runs:
        window = run.measured
        # As long as the decision window, healthy, and scored throughout.
        assert window[-1].t - window[0].t == pytest.approx(3600.0, abs=SAMPLE_PERIOD_S)
        assert run.injected_at_s is None
        assert all(step.alarm is Alarm.none for step in window)
    # Its seeds are its own block, never the faulted run's.
    assert {run.seed for run in result.nominal_runs}.isdisjoint(
        {suite_run.DEFAULT_BASE_SEED + i for i in range(scenario.seeds)}
    )


def test_a_window_the_control_runs_cover_needs_no_arm() -> None:
    result = run_scenario_host(_scenario(), warmup_s=DAY_S, control_duration_s=DAY_S)
    assert result.nominal_runs == ()


def test_a_plant_that_will_not_compile_exits_two(monkeypatch: pytest.MonkeyPatch) -> None:
    """A broken checkout is `2`, not `1` (review of #111).

    The compiler is run through `subprocess.run(check=True)`, which raises
    `CalledProcessError` — a `SubprocessError`, not an `OSError`, so it used to
    fall through as "a criterion failed". `CXX` pointing at a program that
    fails is how the review reproduced it.
    """
    monkeypatch.setenv("CXX", "/bin/false")
    # The harness is compiled once per process and the result memoized, so a
    # test that ran before this one would otherwise hand it a working binary.
    # Clearing it again afterwards costs the next test one compile.
    _plant_binary.cache_clear()
    try:
        assert (
            suite_run.main(["--scenario", "F-002", "--seeds", "1", "--jobs", "1", "--quiet"])
            == EXIT_ERROR
        )
    finally:
        _plant_binary.cache_clear()


def test_metrics_that_cannot_be_written_exit_two(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--metrics-dir` without matplotlib produced a verdict it had not written.

    The metrics never decide the verdict, but a run asked for files it could
    not produce did not run — the same distinction the nightly job needs.
    """
    monkeypatch.setattr(
        suite_run.metrics,
        "plot",
        lambda *a, **k: (_ for _ in ()).throw(ImportError("no matplotlib")),
    )
    code = suite_run.main(
        [
            "--scenario",
            "N-001",
            "--seeds",
            "1",
            "--jobs",
            "1",
            "--metrics-dir",
            str(tmp_path / "m"),
            "--quiet",
        ]
    )
    assert code == EXIT_ERROR
