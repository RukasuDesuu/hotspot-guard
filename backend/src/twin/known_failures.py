"""Which failing criteria the nightly job already knows about (WBS 5.5).

The suite of 5.2 does not pass today, and both reasons are measured, written
down and open on the #94: F-001 detects in 54 min of median against the 45 min
of spec §9, and F-005 never alarms because plant and twin integrate the same
ODE from the same reported K. A nightly job whose only answer is "the suite
failed" would therefore be red every night from its first run, and a badge that
is always red reports nothing — the next regression would look exactly like
last night.

So the nightly run compares what failed against this baseline instead of
against "nothing failed". It is a ratchet, not a mute:

* a criterion that fails and is **not** in the baseline is a regression, and
  the job goes red;
* a criterion that is in the baseline whose measurement got **worse** than the
  number the entry records is a regression too (`worse_than`/`better_than`).
  Without it the tolerance was of the pair (scenario, criterion) and not of the
  defect: F-001's delay could go from 54 min to three hours and the badge would
  still read "no new regression" (review of #115);
* a criterion that is in the baseline and **passes** fails the job too, with
  "remove it from the baseline" as the message. A tolerated failure that got
  fixed cannot rot into permanent permission;
* nothing is hidden either way: the verdict, the detail and the numbers of a
  tolerated failure are printed and logged exactly as before, and the process
  exit code of a run *without* `--known-failures` is unchanged. Only the
  nightly job passes the file.

A baseline entry has to name the issue that tracks it, because the point of the
file is to be emptied: `suite/known-failures.yaml` is the list of what the Gate
5 → 6 is still waiting on, in machine-readable form.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Final, get_args

# pyyaml is the optional `suite` extra, like the scenarios of 5.1.
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from twin.criteria import ScenarioOutcome
from twin.scenario import Criterion, ScenarioError, ScenarioId

# The criterion kinds of 5.1, as literals, so a typo in the baseline is refused
# at load time instead of silently tolerating nothing.
CRITERION_KINDS: Final[frozenset[str]] = frozenset(
    kind
    for member in get_args(get_args(Criterion)[0])
    for kind in get_args(member.model_fields["kind"].annotation)
)


# An issue reference: a full URL or a `#123`. The point of the field is that
# somebody can follow it.
ISSUE_PATTERN: Final = r"^(https?://\S+|#\d+)$"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class KnownFailure(_Strict):
    """One (scenario, criterion) pair the nightly job tolerates, and why."""

    scenario: ScenarioId
    criterion: str
    # What tracks it. Required: a tolerated failure nobody is tracking is just
    # a lowered bar, which is the defect of the #79. Validated as a reference
    # and not as "any non-empty string", which accepted `issue: "-"` while a
    # test demanded one particular number (review of #115).
    issue: Annotated[str, Field(pattern=ISSUE_PATTERN)]
    reason: Annotated[str, Field(min_length=1)]
    # Ceilings and floors on the numbers of `Outcome.measured`, so that the
    # entry tolerates a measured defect and not a criterion for ever. Keys are
    # the measured names the criterion reports (`worst_delay_s`, `rate`, ...);
    # anything the run does not measure is ignored.
    worse_than: dict[str, float] = Field(default_factory=dict)
    better_than: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _known_kind(self) -> KnownFailure:
        if self.criterion not in CRITERION_KINDS:
            raise ValueError(
                f"criterion must be one of {sorted(CRITERION_KINDS)}, got {self.criterion!r}"
            )
        overlap = set(self.worse_than) & set(self.better_than)
        if overlap:
            raise ValueError(f"a measurement cannot have both bounds: {sorted(overlap)}")
        return self

    def worsened(self, measured: dict[str, float | str | None]) -> list[str]:
        """Which recorded bounds this measurement broke, if any."""
        broken = []
        for name, ceiling in sorted(self.worse_than.items()):
            value = measured.get(name)
            if isinstance(value, int | float) and value > ceiling:
                broken.append(f"{name} {value:.6g} > {ceiling:.6g}")
        for name, floor in sorted(self.better_than.items()):
            value = measured.get(name)
            if isinstance(value, int | float) and value < floor:
                broken.append(f"{name} {value:.6g} < {floor:.6g}")
        return broken

    @property
    def key(self) -> str:
        return f"{self.scenario}/{self.criterion}"


class KnownFailures(_Strict):
    failures: tuple[KnownFailure, ...] = ()

    @model_validator(mode="after")
    def _unique(self) -> KnownFailures:
        keys = [f.key for f in self.failures]
        if len(set(keys)) != len(keys):
            raise ValueError(f"duplicate entries: {sorted(k for k in keys if keys.count(k) > 1)}")
        return self


@dataclass(frozen=True, slots=True)
class BaselineVerdict:
    """How a run's failures line up with the baseline.

    `tolerated` and `not_exercised` are reported but decide nothing;
    `regressions`, `worsened` and `stale` are each enough to fail the job.
    """

    tolerated: tuple[str, ...]
    regressions: tuple[str, ...]
    stale: tuple[str, ...]
    worsened: tuple[str, ...]
    not_exercised: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.regressions and not self.stale and not self.worsened

    def summary(self) -> str:
        parts = [
            f"{len(self.tolerated)} tolerated",
            f"{len(self.regressions)} new",
            f"{len(self.worsened)} worse than the baseline records",
            f"{len(self.stale)} fixed (remove from the baseline)",
        ]
        if self.not_exercised:
            parts.append(f"{len(self.not_exercised)} not exercised by this run")
        return ", ".join(parts)


def load_known_failures(path: Path) -> KnownFailures:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ScenarioError(f"{path}: cannot read known failures: {exc}") from exc
    if raw is None:
        # An emptied file is the goal, and it has to mean "tolerate nothing"
        # rather than "cannot be read".
        return KnownFailures()
    if not isinstance(raw, dict):
        raise ScenarioError(f"{path}: top level must be a mapping, got {type(raw).__name__}")
    try:
        return KnownFailures.model_validate(raw)
    except ValidationError as exc:
        raise ScenarioError(f"{path}: invalid known failures\n{exc}") from exc


def compare(baseline: KnownFailures, outcomes: Sequence[ScenarioOutcome]) -> BaselineVerdict:
    """Line up the failures of one run against the baseline.

    A scenario the run did not evaluate makes its entries `not_exercised`: a
    `--scenario F-002` run must not report the F-001 entry as fixed. A scenario
    that failed without producing a single criterion outcome is a regression
    under the key `<id>/*` — there is nothing to match it against, and a run
    that measured nothing must never read as tolerated.
    """
    by_key = {f.key: f for f in baseline.failures}
    evaluated = {outcome.id for outcome in outcomes}
    failed: set[str] = set()
    passed: set[str] = set()
    regressions: list[str] = []
    measured: dict[str, dict[str, float | str | None]] = {}
    for outcome in outcomes:
        if not outcome.outcomes:
            regressions.append(f"{outcome.id}/*")
            continue
        for criterion in outcome.outcomes:
            key = f"{outcome.id}/{criterion.kind}"
            (passed if criterion.passed else failed).add(key)
            measured[key] = dict(criterion.measured)
    regressions.extend(sorted(failed - set(by_key)))
    tolerated = sorted(failed & set(by_key))
    stale = sorted(passed & set(by_key))
    # A baselined criterion its scenario no longer declares is stale too: the
    # YAML changed under the baseline and nobody noticed.
    stale.extend(
        sorted(
            key
            for key, entry in by_key.items()
            if entry.scenario in evaluated and key not in failed and key not in passed
        )
    )
    not_exercised = sorted(key for key, entry in by_key.items() if entry.scenario not in evaluated)
    # A tolerated failure that got worse than the number the entry records is a
    # regression of its own kind: the defect is the same, its size is not.
    worsened = [
        f"{key}: {', '.join(broken)}"
        for key in tolerated
        if (broken := by_key[key].worsened(measured.get(key, {})))
    ]
    return BaselineVerdict(
        tolerated=tuple(tolerated),
        regressions=tuple(sorted(regressions)),
        stale=tuple(sorted(stale)),
        not_exercised=tuple(not_exercised),
        worsened=tuple(sorted(worsened)),
    )
