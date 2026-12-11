"""That the two CI workflows still split the work the way 5.5 split it (#33, #89).

A YAML in `.github/workflows/` is the one part of this repository that nothing
else checks: it is not imported, not linted and not typed, and it is read by a
machine once a night. These are the three properties the split depends on, and
each of them has already been wrong once:

* the per-push job deselects the `slow` batteries (#89 — they used to run in
  both matrix legs of every push, ~22 min of runner each);
* the nightly runs them, so deselecting is not the same as dropping them;
* the nightly judges the suite against the baseline file that lives in the
  repository, which is what makes the README badge mean "no new regression".

Nothing here asserts the schedule or the timeouts: those are operational
choices, written down in `docs/validation/ci-nightly-5-5.md`.
"""

from pathlib import Path
from typing import Any, Final

import pytest
import yaml

WORKFLOWS: Final = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def _workflow(name: str) -> dict[str, Any]:
    raw = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return raw


def _steps(workflow: dict[str, Any], job: str) -> list[dict[str, Any]]:
    return list(workflow["jobs"][job]["steps"])


def _commands(workflow: dict[str, Any], job: str) -> str:
    return "\n".join(str(step.get("run", "")) for step in _steps(workflow, job))


def test_the_push_job_deselects_the_slow_batteries() -> None:
    commands = _commands(_workflow("ci.yml"), "backend")
    assert "pytest" in commands
    assert '-m "not slow"' in commands


def test_the_nightly_runs_the_slow_batteries_that_the_push_job_skips() -> None:
    assert "-m slow" in _commands(_workflow("suite-nightly.yml"), "batteries")


def test_the_nightly_runs_the_suite_against_the_baseline_in_the_repository() -> None:
    commands = _commands(_workflow("suite-nightly.yml"), "suite")
    assert "run_suite.py" in commands
    assert "--known-failures suite/known-failures.yaml" in commands
    # Without this the artifacts of a red run — the one night they are worth
    # reading — would not be uploaded.
    assert "--metrics-dir" in commands


@pytest.mark.parametrize("job", ["suite", "batteries"])
def test_the_nightly_keeps_its_evidence_even_when_the_job_fails(job: str) -> None:
    uploads = [
        step
        for step in _steps(_workflow("suite-nightly.yml"), job)
        if str(step.get("uses", "")).startswith("actions/upload-artifact")
    ]
    assert uploads, f"{job} publishes no artifact"
    assert all(step.get("if") == "always()" for step in uploads)


def test_the_nightly_is_scheduled_and_can_be_dispatched() -> None:
    # `on` is parsed by yaml 1.1 as the boolean True, which is why it is read
    # by key rather than by name.
    triggers = _workflow("suite-nightly.yml")[True]
    assert "schedule" in triggers and "workflow_dispatch" in triggers


def test_the_nightly_builds_the_report_of_the_run_it_just_made() -> None:
    """The report of 6.1 is of a run, and the nightly is where a full run happens."""
    steps = _steps(_workflow("suite-nightly.yml"), "suite")
    report = [s for s in steps if "report_gen.py" in str(s.get("run", ""))]
    assert len(report) == 1
    # `always()`: the report of a red run is the one worth reading, and
    # `continue-on-error` so a failed render cannot turn a measured suite
    # failure into a broken job.
    assert report[0].get("if") == "always()" and report[0].get("continue-on-error")
    upload = next(s for s in steps if str(s.get("uses", "")).startswith("actions/upload-artifact"))
    assert "reports" in str(upload["with"]["path"])
