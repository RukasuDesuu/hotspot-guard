"""The baseline the nightly job of 5.5 judges against (WBS 5.5).

Two things are tested here, and they are different. The first is the ratchet
itself: tolerate what the file lists, go red on anything else, and go red just
as loudly when a tolerated failure starts passing — otherwise the file becomes
permanent permission and the badge means nothing. The second is that the
baseline shipped in `suite/known-failures.yaml` still describes the suite the
repository has: a criterion renamed or deleted in a scenario YAML has to fail
here, at `pytest` speed, instead of at 02:00 in the nightly.

What is *not* tested here is which failures are in the file. That is a
measurement, kept in `docs/validation/ci-nightly-5-5.md` and open on the #94.
"""

import json
import re
from pathlib import Path
from typing import Final

import pytest

from twin import suite_run
from twin.criteria import Outcome, ScenarioOutcome
from twin.known_failures import (
    CRITERION_KINDS,
    KnownFailure,
    KnownFailures,
    compare,
    load_known_failures,
)
from twin.scenario import ScenarioError, load_suite
from twin.suite_run import DEFAULT_SCENARIOS, EXIT_ERROR, EXIT_FAILED, EXIT_OK

REPO: Final = Path(__file__).resolve().parents[2]
BASELINE: Final = REPO / "suite" / "known-failures.yaml"


def _entry(scenario: str = "F-001", criterion: str = "detection_delay") -> KnownFailure:
    return KnownFailure(
        scenario=scenario,  # type: ignore[arg-type]  # a literal id, checked by pydantic
        criterion=criterion,
        issue="https://github.com/RukasuDesuu/hotspot-guard/issues/94",
        reason="measured in 5.2",
    )


def _outcome(scenario: str, **criteria: bool) -> ScenarioOutcome:
    return ScenarioOutcome(
        id=scenario,
        name=scenario,
        seeds_run=20,
        seeds_required=20,
        simulated_days=1.0,
        outcomes=tuple(Outcome(kind, passed, "detail") for kind, passed in criteria.items()),
    )


def test_a_listed_failure_is_tolerated_and_an_unlisted_one_is_not() -> None:
    baseline = KnownFailures(failures=(_entry(),))
    verdict = compare(
        baseline,
        [_outcome("F-001", detection_delay=False, true_positive_rate=False)],
    )
    assert verdict.tolerated == ("F-001/detection_delay",)
    assert verdict.regressions == ("F-001/true_positive_rate",)
    assert not verdict.passed


def test_a_tolerated_failure_that_starts_passing_fails_the_job() -> None:
    """The ratchet. A fixed defect has to be deleted from the file, not inherited."""
    verdict = compare(
        KnownFailures(failures=(_entry(),)),
        [_outcome("F-001", detection_delay=True)],
    )
    assert verdict.stale == ("F-001/detection_delay",)
    assert not verdict.passed
    assert "remove from the baseline" in verdict.summary()


def test_a_criterion_the_scenario_no_longer_declares_is_stale_too() -> None:
    """The YAML changed under the baseline: nothing matched, and that is not a pass."""
    verdict = compare(
        KnownFailures(failures=(_entry(criterion="alarm_reached"),)),
        [_outcome("F-001", detection_delay=True)],
    )
    assert verdict.stale == ("F-001/alarm_reached",)
    assert not verdict.passed


def test_a_scenario_this_run_did_not_evaluate_is_not_called_fixed() -> None:
    """`--scenario F-002` must not report the F-001 entry as repaired."""
    verdict = compare(
        KnownFailures(failures=(_entry(),)),
        [_outcome("F-002", detection_delay=True)],
    )
    assert verdict.not_exercised == ("F-001/detection_delay",)
    assert verdict.passed


def test_a_scenario_that_produced_no_criterion_at_all_is_a_regression() -> None:
    """Nothing to match means nothing was measured, which never reads as tolerated."""
    verdict = compare(KnownFailures(failures=(_entry(),)), [_outcome("F-001")])
    assert verdict.regressions == ("F-001/*",)
    assert not verdict.passed


def test_an_empty_baseline_tolerates_nothing() -> None:
    verdict = compare(KnownFailures(), [_outcome("F-001", detection_delay=False)])
    assert verdict.regressions == ("F-001/detection_delay",)


def test_the_criterion_kinds_come_from_the_schema_of_5_1() -> None:
    """So a kind added to a scenario needs no second list here."""
    assert CRITERION_KINDS == {
        "detection_delay",
        "true_positive_rate",
        "classification",
        "false_alarm_rate",
        "alarm_reached",
        "life_ratio",
    }


@pytest.mark.parametrize(
    "body",
    [
        "failures: [{scenario: F-001, criterion: nonsense, issue: '#94', reason: x}]",
        "failures: [{scenario: F-009, criterion: detection_delay, issue: '#94', reason: x}]",
        "failures: [{scenario: F-001, criterion: detection_delay, reason: x}]",
        "failures: [{scenario: F-001, criterion: detection_delay, issue: '', reason: x}]",
        "failures: [{scenario: F-001, criterion: detection_delay, issue: '#94', reason: x},"
        " {scenario: F-001, criterion: detection_delay, issue: '#94', reason: y}]",
        "- not a mapping",
    ],
    ids=["unknown-kind", "unknown-scenario", "no-issue", "empty-issue", "duplicate", "not-a-map"],
)
def test_a_baseline_that_cannot_be_trusted_is_refused(tmp_path: Path, body: str) -> None:
    path = tmp_path / "known-failures.yaml"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(ScenarioError):
        load_known_failures(path)


def test_an_emptied_baseline_loads_as_tolerating_nothing(tmp_path: Path) -> None:
    """The file exists to be emptied, and an empty one must not read as unreadable."""
    path = tmp_path / "known-failures.yaml"
    path.write_text("# everything is fixed\n", encoding="utf-8")
    assert load_known_failures(path).failures == ()


@pytest.mark.parametrize(
    "name, body",
    [("missing.yaml", None), ("broken.yaml", "failures: [{unclosed\n")],
    ids=["file-not-there", "not-yaml"],
)
def test_a_baseline_that_cannot_be_read_is_an_error_not_an_empty_baseline(
    tmp_path: Path, name: str, body: str | None
) -> None:
    """A file the job cannot read must never read as "tolerate nothing"."""
    path = tmp_path / name
    if body is not None:
        path.write_text(body, encoding="utf-8")
    with pytest.raises(ScenarioError):
        load_known_failures(path)


def test_the_shipped_baseline_names_criteria_the_scenarios_still_have() -> None:
    """Guards the drift the nightly would otherwise discover at 02:00."""
    baseline = load_known_failures(BASELINE)
    declared = {
        f"{scenario.id}/{criterion.kind}"
        for scenario in load_suite(DEFAULT_SCENARIOS)
        for criterion in scenario.criteria
    }
    assert {f.key for f in baseline.failures} <= declared
    for failure in baseline.failures:
        # A reference somebody can follow, whichever issue it is: the schema
        # validates the shape and this asserts the shape is used, instead of
        # demanding one particular number (review of #115).
        assert re.fullmatch(r"https?://\S+|#\d+", failure.issue), (
            "a tolerated failure has to point at what tracks it"
        )
        assert failure.worse_than or failure.better_than or "alarm_reached" in failure.key, (
            "a tolerated measurement has to record the number it is tolerated at"
        )


def _one_hour_scenario(tmp_path: Path, scenario_id: str = "F-005") -> Path:
    """A one-seed, one-hour copy of a scenario, so the runner can be driven fast.

    The end-to-end legs below used to run the shipped F-005 and assert that it
    fails, which tied two tests about the *baseline* to a defect of the
    *detector*: whoever implements the load-limit rule the #94 asks for would
    have broken them (review of #115). The verdict itself is stubbed, so what is
    exercised here is the baseline's effect on the exit code and nothing else.
    """
    directory = tmp_path / "scenarios"
    directory.mkdir()
    # Every scenario, because `load_suite` refuses a directory missing one of
    # the six of spec §9; only the one under test is shortened.
    for shipped in DEFAULT_SCENARIOS.glob("*.yaml"):
        (directory / shipped.name).write_text(shipped.read_text(encoding="utf-8"), encoding="utf-8")
    (directory / f"{scenario_id}.yaml").write_text(
        f"id: {scenario_id}\n"
        "name: cenário sintético de uma hora\n"
        "fault: {type: " + scenario_id + ", effect: {k_scale: 1.3}}\n"
        "timeline: {duration_s: 3600, inject_at_s: 1800}\n"
        "seeds: 1\n"
        "criteria:\n"
        "  - {kind: alarm_reached, alarm: critical}\n",
        encoding="utf-8",
    )
    return directory


def _stub_verdict(
    monkeypatch: pytest.MonkeyPatch, *, scenario_id: str = "F-005", passed: bool = False
) -> None:
    """Make `alarm_reached` fail (or pass) whatever the plant did."""

    def fake_evaluate(
        scenario: object, runs: object, baseline_life_h: float | None = None
    ) -> ScenarioOutcome:
        return ScenarioOutcome(
            id=scenario_id,
            name="cenário sintético de uma hora",
            seeds_run=1,
            seeds_required=1,
            simulated_days=1 / 24,
            outcomes=(
                Outcome(
                    "alarm_reached",
                    passed,
                    "stub",
                    {"seeds_reached": 1 if passed else 0, "seeds": 1},
                ),
            ),
        )

    monkeypatch.setattr(suite_run, "evaluate", fake_evaluate)


def test_the_runner_exits_zero_when_the_only_failure_is_the_baselined_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End to end: a failure the baseline names moves the exit code and nothing else."""
    _stub_verdict(monkeypatch)
    log = tmp_path / "run.jsonl"
    code = suite_run.main(
        [
            "--scenarios",
            str(_one_hour_scenario(tmp_path)),
            "--scenario",
            "F-005",
            "--warmup-s",
            "0",
            "--jobs",
            "1",
            "--log",
            str(log),
            "--quiet",
            "--known-failures",
            str(BASELINE),
        ]
    )
    assert code == EXIT_OK
    events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    # The verdict on the criterion is unchanged: the baseline moves the exit
    # code and nothing else.
    assert events[-2]["event"] == "suite" and events[-2]["failed"] == ["F-005"]
    tail = events[-1]
    assert tail["event"] == "known_failures" and tail["passed"]
    assert tail["tolerated"] == ["F-005/alarm_reached"]
    assert tail["not_exercised"] == ["F-001/detection_delay"]


def test_a_baseline_that_does_not_cover_the_failure_still_exits_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_verdict(monkeypatch)
    empty = tmp_path / "known-failures.yaml"
    empty.write_text("failures: []\n", encoding="utf-8")
    code = suite_run.main(
        [
            "--scenarios",
            str(_one_hour_scenario(tmp_path)),
            "--scenario",
            "F-005",
            "--warmup-s",
            "0",
            "--jobs",
            "1",
            "--quiet",
            "--known-failures",
            str(empty),
        ]
    )
    assert code == EXIT_FAILED


def _measured_outcome(scenario: str, kind: str, **measured: float) -> ScenarioOutcome:
    # One failing criterion, with the numbers a baseline bound is read against.
    return ScenarioOutcome(
        id=scenario,
        name=scenario,
        seeds_run=20,
        seeds_required=20,
        simulated_days=1.0,
        outcomes=(Outcome(kind, False, "detail", dict(measured)),),
    )


def test_a_tolerated_failure_that_got_worse_is_a_regression(tmp_path: Path) -> None:
    """The tolerance is of a measured defect, not of a criterion for ever.

    F-001's delay going from 54 min to three hours used to stay `tolerated` and
    the badge kept saying "no new regression" (review of #115).
    """
    path = tmp_path / "known-failures.yaml"
    path.write_text(
        "failures:\n"
        "  - scenario: F-001\n"
        "    criterion: detection_delay\n"
        "    issue: '#94'\n"
        "    reason: measured at 69 min of worst case\n"
        "    worse_than: {worst_delay_s: 5400.0}\n",
        encoding="utf-8",
    )
    baseline = load_known_failures(path)
    inside = _measured_outcome("F-001", "detection_delay", worst_delay_s=4140.0)
    assert compare(baseline, [inside]).passed
    worse = _measured_outcome("F-001", "detection_delay", worst_delay_s=10800.0)
    verdict = compare(baseline, [worse])
    assert not verdict.passed
    assert verdict.tolerated == ("F-001/detection_delay",)
    assert verdict.worsened == ("F-001/detection_delay: worst_delay_s 10800 > 5400",)


def test_a_broken_baseline_is_refused_before_anything_is_simulated(tmp_path: Path) -> None:
    """Exit 2, and fast: a typo must not cost a suite run to find."""
    path = tmp_path / "known-failures.yaml"
    path.write_text("failures: [{scenario: F-001, criterion: typo}]\n", encoding="utf-8")
    assert (
        suite_run.main(["--scenario", "F-005", "--quiet", "--known-failures", str(path)])
        == EXIT_ERROR
    )
