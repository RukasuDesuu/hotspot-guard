"""Declarative fault scenarios of the system suite (WBS 5.1, spec §9).

Each `suite/scenarios/<ID>.yaml` describes one scenario: which whitelisted
fault the plant receives, when, how long each run lasts, how many noise seeds
it is repeated over, and which criteria decide that it passed. The schema is
strict (`extra="forbid"`, frozen) so a typo in a YAML fails at load time with
the file and the field in the message, instead of silently becoming a default
halfway through a 30-day run.

The fault itself is *not* parameterizable here. `POST /fault/inject` accepts
only an identifier from the whitelist (task 4.5) and the firmware owns the
numbers in `fault_inject::effect_of`. The YAML still writes the effect down,
because the suite report has to say what was injected, but the loader checks it
against `FAULT_EFFECTS`, the mirror of that table: a YAML that disagrees with
the firmware describes a run that cannot be executed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Final, Literal, get_args

# pyyaml is the optional `suite` extra: the twin API never loads scenarios.
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from twin.alarm import Alarm
from twin.diagnose import FaultHypothesis

FaultId = Literal["F-001", "F-002", "F-003", "F-004", "F-005"]
ScenarioId = FaultId | Literal["N-001"]
ALL_SCENARIO_IDS: Final[frozenset[str]] = frozenset(get_args(FaultId)) | {"N-001"}

# Spec §9: "Cada teste roda 24 h simuladas ... falha injetada em t = 6 h".
DEFAULT_DURATION_S: Final = 86_400.0
DEFAULT_INJECT_AT_S: Final = 21_600.0
_30_DAYS_S: Final = 30 * 86_400.0


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FaultEffect(_Strict):
    """Degradation applied from the injection instant (firmware `Effect`)."""

    mul_tau_o: float = 1.0
    mul_dtheta_or: float = 1.0
    mul_dtheta_hr: float = 1.0
    drift_dtheta_or_k_per_day: float = 0.0
    k_scale: float = 1.0
    bias_hotspot_k: float = 0.0


# Mirror of `fault_inject::effect_of` (firmware/src/fault_inject.h).
FAULT_EFFECTS: Final[dict[FaultId, FaultEffect]] = {
    "F-001": FaultEffect(mul_tau_o=1.4),
    "F-002": FaultEffect(mul_dtheta_or=1.15),
    "F-003": FaultEffect(drift_dtheta_or_k_per_day=0.02),
    "F-004": FaultEffect(bias_hotspot_k=2.0),
    "F-005": FaultEffect(k_scale=1.3),
}


class Fault(_Strict):
    type: FaultId
    effect: FaultEffect

    @model_validator(mode="after")
    def _matches_firmware(self) -> Fault:
        expected = FAULT_EFFECTS[self.type]
        if self.effect != expected:
            raise ValueError(
                f"effect of {self.type} must match the firmware whitelist "
                f"(fault_inject::effect_of): expected {expected.model_dump()}, "
                f"got {self.effect.model_dump()}"
            )
        return self


class Timeline(_Strict):
    duration_s: Annotated[float, Field(gt=0)] = DEFAULT_DURATION_S
    # None only for the control scenario, which injects nothing.
    inject_at_s: Annotated[float, Field(ge=0)] | None = DEFAULT_INJECT_AT_S

    @model_validator(mode="after")
    def _inject_inside_run(self) -> Timeline:
        if self.inject_at_s is not None and self.inject_at_s >= self.duration_s:
            raise ValueError(
                f"inject_at_s ({self.inject_at_s}) must fall before the end of the run "
                f"(duration_s = {self.duration_s})"
            )
        return self


# Success criteria (spec §9, column "Métrica de sucesso"). A tagged union so the
# YAML says which metric it means and task 5.3 dispatches on `kind`.

# Which alarmed samples a classification accuracy is counted over. Task 4.4 measured that the
# choice moves the number (117/120 at the first alarmed sample against
# >= 98.4 % over every alarmed sample of an episode), so the YAML must say it.
RatePopulation = Literal["first_alarm", "alarmed_samples"]


class DetectionDelay(_Strict):
    kind: Literal["detection_delay"]
    alarm: Alarm
    max_delay_s: Annotated[float, Field(gt=0)]


class TruePositiveRate(_Strict):
    """Fraction of seeds whose run raises an alarm after the injection."""

    kind: Literal["true_positive_rate"]
    min_rate: Annotated[float, Field(gt=0, le=1)]


class Classification(_Strict):
    kind: Literal["classification"]
    hypothesis: FaultHypothesis
    min_accuracy: Annotated[float, Field(gt=0, le=1)]
    over: RatePopulation


class FalseAlarmRate(_Strict):
    """False alarms on a healthy plant, pooled over every seed of the scenario.

    Spec §9 says "< 1 in 30 simulated days". A single 30-day run cannot test
    that: the detector was calibrated at 0.27 false alarms per 30 days
    (`docs/validation/alarm-4-3.md` §1), so demanding zero in one run fails a
    correct detector ~24 % of the time. The rate is total alarms over the
    pooled simulated time of all seeds, which is what task 5.4 asks for, and it
    must stay strictly below `max_per_30_days` (the spec's "< 1").
    """

    kind: Literal["false_alarm_rate"]
    max_per_30_days: Annotated[float, Field(gt=0)]


class AlarmReached(_Strict):
    kind: Literal["alarm_reached"]
    alarm: Alarm


class LifeRatio(_Strict):
    """Insulation life consumed relative to a nominal baseline over the same span.

    The suite has no nominal run of the faulted scenario's length, so the
    baseline is the life the twin's model integrates over the nominal daily
    load profile: deterministic, and computed rather than sampled.
    """

    kind: Literal["life_ratio"]
    min_ratio: Annotated[float, Field(gt=0)]
    baseline: Literal["nominal_profile"]


Criterion = Annotated[
    DetectionDelay | TruePositiveRate | Classification | FalseAlarmRate | AlarmReached | LifeRatio,
    Field(discriminator="kind"),
]

_FREQUENCY_CRITERIA: Final = (TruePositiveRate, Classification, FalseAlarmRate)


class Scenario(_Strict):
    id: ScenarioId
    name: Annotated[str, Field(min_length=1)]
    fault: Fault | None
    timeline: Timeline = Timeline()
    # Independent sensor-noise seeds the scenario is run over. Frequency
    # criteria are measured across them; the others must hold on every seed.
    seeds: Annotated[int, Field(ge=1)] = 1
    criteria: Annotated[list[Criterion], Field(min_length=1)]

    @model_validator(mode="after")
    def _consistent(self) -> Scenario:
        if self.id == "N-001":
            if self.fault is not None or self.timeline.inject_at_s is not None:
                raise ValueError("N-001 is the control run: fault and inject_at_s must be null")
        else:
            if self.fault is None or self.fault.type != self.id:
                raise ValueError(f"scenario {self.id} must inject fault type {self.id}")
            if self.timeline.inject_at_s is None:
                raise ValueError(f"scenario {self.id} needs inject_at_s")
        kinds = [c.kind for c in self.criteria]
        if len(set(kinds)) != len(kinds):
            # Two criteria of one kind are almost always an editing slip, and
            # the report would have to pick one of them.
            raise ValueError(f"criteria kinds must be unique, got {kinds}")
        for c in self.criteria:
            if isinstance(c, DetectionDelay | AlarmReached) and c.alarm is Alarm.none:
                raise ValueError(f"{c.kind} needs alarm warning or critical")
            if isinstance(c, _FREQUENCY_CRITERIA) and self.seeds < 2:
                raise ValueError(f"{c.kind} is a frequency and needs seeds >= 2")
            if isinstance(c, FalseAlarmRate) and self.seeds * self.timeline.duration_s < _30_DAYS_S:
                # Under 30 pooled days a "per 30 days" rate is extrapolated
                # from less evidence than the unit it is stated in.
                raise ValueError("false_alarm_rate needs seeds * duration_s >= 30 days")
        return self


class ScenarioError(ValueError):
    """A scenario file that cannot be read or does not satisfy the schema."""


def load_scenario(path: Path) -> Scenario:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ScenarioError(f"{path}: cannot read scenario: {exc}") from exc
    if not isinstance(raw, dict):
        raise ScenarioError(f"{path}: top level must be a mapping, got {type(raw).__name__}")
    try:
        scenario = Scenario.model_validate(raw)
    except ValidationError as exc:
        raise ScenarioError(f"{path}: invalid scenario\n{exc}") from exc
    # The runner finds scenarios by file name, so the two must not disagree.
    if path.stem != scenario.id:
        raise ScenarioError(f"{path}: file name must be {scenario.id}.yaml")
    return scenario


def load_suite(directory: Path) -> list[Scenario]:
    """The six spec §9 scenarios in `directory`, sorted by id.

    Refuses an incomplete suite: a deleted YAML would otherwise run as a suite
    of five that reports green.
    """
    paths = sorted(directory.glob("*.yaml"))
    suite = [load_scenario(p) for p in paths]
    missing = ALL_SCENARIO_IDS - {s.id for s in suite}
    if missing:
        raise ScenarioError(f"{directory}: missing scenarios {sorted(missing)}")
    return suite
