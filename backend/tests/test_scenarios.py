"""Scenario schema (WBS 5.1): the six YAMLs load, and broken ones fail early."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from twin.alarm import Alarm
from twin.diagnose import FaultHypothesis
from twin.scenario import (
    DEFAULT_DURATION_S,
    DEFAULT_INJECT_AT_S,
    FAULT_EFFECTS,
    Classification,
    FaultEffect,
    ScenarioError,
    load_scenario,
    load_suite,
)

_ROOT = Path(__file__).resolve().parents[2]
_SCENARIOS = _ROOT / "suite" / "scenarios"
_FAULT_HEADER = _ROOT / "firmware" / "src" / "fault_inject.h"


def _write(tmp_path: Path, name: str, data: Any) -> Path:
    path = tmp_path / f"{name}.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def _f001() -> dict[str, Any]:
    return yaml.safe_load((_SCENARIOS / "F-001.yaml").read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def test_suite_has_the_six_spec_scenarios() -> None:
    suite = load_suite(_SCENARIOS)
    assert [s.id for s in suite] == ["F-001", "F-002", "F-003", "F-004", "F-005", "N-001"]


@pytest.mark.parametrize("sid", ["F-001", "F-002", "F-004", "F-005"])
def test_default_timeline_is_24h_with_injection_at_6h(sid: str) -> None:
    timeline = load_scenario(_SCENARIOS / f"{sid}.yaml").timeline
    assert timeline.duration_s == DEFAULT_DURATION_S == 86_400
    assert timeline.inject_at_s == DEFAULT_INJECT_AT_S == 21_600


def test_long_scenarios_cover_their_30_day_criteria() -> None:
    f003 = load_scenario(_SCENARIOS / "F-003.yaml")
    assert f003.timeline.inject_at_s == DEFAULT_INJECT_AT_S
    assert f003.timeline.duration_s - DEFAULT_INJECT_AT_S == 30 * 86_400
    n001 = load_scenario(_SCENARIOS / "N-001.yaml")
    assert n001.fault is None and n001.timeline.inject_at_s is None
    assert n001.seeds * n001.timeline.duration_s >= 30 * 86_400


def test_f004_expects_sensor_bias() -> None:
    (criterion,) = load_scenario(_SCENARIOS / "F-004.yaml").criteria
    assert isinstance(criterion, Classification)
    assert criterion.hypothesis is FaultHypothesis.sensor_bias


_NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"


def _firmware_effects(header: str) -> dict[str, dict[str, float]]:
    """Every `e.<field> = <value>` inside each `case` of `effect_of`, by fault id.

    Reads whole case blocks rather than commented lines, so an assignment added
    without the `// F-00x` comment still shows up and breaks the mirror test.
    """
    ids = dict(re.findall(r"(k\w+),\s*//\s*(F-00\d)", header))
    body = header[header.index("inline Effect effect_of(") :]
    body = body[: body.index("return e;")]
    out: dict[str, dict[str, float]] = {}
    for enum, block in re.findall(r"case Type::(k\w+):(.*?)break;", body, re.S):
        assigned = re.findall(rf"e\.(\w+)\s*=\s*({_NUMBER})f?\s*;", block)
        if enum in ids:
            out[ids[enum]] = {field: float(value) for field, value in assigned}
        else:
            assert enum == "kNone" and not assigned, f"unmapped case {enum}"
    return out


def test_fault_effects_mirror_the_firmware_whitelist() -> None:
    firmware = _firmware_effects(_FAULT_HEADER.read_text(encoding="utf-8"))
    assert set(firmware) == set(FAULT_EFFECTS)
    for fid, fields in firmware.items():
        assert FAULT_EFFECTS[fid] == FaultEffect(**fields), fid  # type: ignore[index]


def test_mirror_parser_sees_uncommented_and_signed_assignments() -> None:
    header = _FAULT_HEADER.read_text(encoding="utf-8").replace(
        "e.mul_tau_o = 1.4;", "e.mul_tau_o = 1.4;\n      e.mul_dtheta_hr = -1.2e0;"
    )
    assert _firmware_effects(header)["F-001"] == {"mul_tau_o": 1.4, "mul_dtheta_hr": -1.2}


# --- invalid files fail early, naming the file and the field ---------------


def test_unknown_field_is_refused(tmp_path: Path) -> None:
    data = _f001()
    data["timline"] = {"duration_s": 10}
    with pytest.raises(ScenarioError, match=r"(?s)F-001\.yaml.*timline.*Extra inputs"):
        load_scenario(_write(tmp_path, "F-001", data))


def test_effect_disagreeing_with_firmware_is_refused(tmp_path: Path) -> None:
    data = _f001()
    data["fault"]["effect"] = {"mul_tau_o": 1.5}
    with pytest.raises(ScenarioError, match="firmware whitelist"):
        load_scenario(_write(tmp_path, "F-001", data))


def test_fault_type_must_match_id(tmp_path: Path) -> None:
    data = _f001()
    data["fault"] = {"type": "F-002", "effect": {"mul_dtheta_or": 1.15}}
    with pytest.raises(ScenarioError, match="must inject fault type F-001"):
        load_scenario(_write(tmp_path, "F-001", data))


def test_fault_outside_whitelist_is_refused(tmp_path: Path) -> None:
    data = _f001()
    data["fault"]["type"] = "F-009"
    with pytest.raises(ScenarioError, match="fault.type"):
        load_scenario(_write(tmp_path, "F-001", data))


def test_injection_after_end_is_refused(tmp_path: Path) -> None:
    data = _f001()
    data["timeline"] = {"duration_s": 3600, "inject_at_s": 21600}
    with pytest.raises(ScenarioError, match="before the end of the run"):
        load_scenario(_write(tmp_path, "F-001", data))


def test_faulted_scenario_needs_injection_time(tmp_path: Path) -> None:
    data = _f001()
    data["timeline"] = {"inject_at_s": None}
    with pytest.raises(ScenarioError, match="needs inject_at_s"):
        load_scenario(_write(tmp_path, "F-001", data))


def test_control_scenario_cannot_inject(tmp_path: Path) -> None:
    data = yaml.safe_load((_SCENARIOS / "N-001.yaml").read_text(encoding="utf-8"))
    data["timeline"]["inject_at_s"] = 21600
    with pytest.raises(ScenarioError, match="control run"):
        load_scenario(_write(tmp_path, "N-001", data))


def test_false_alarm_rate_needs_30_pooled_days(tmp_path: Path) -> None:
    data = yaml.safe_load((_SCENARIOS / "N-001.yaml").read_text(encoding="utf-8"))
    data["seeds"] = 29
    with pytest.raises(ScenarioError, match="30 days"):
        load_scenario(_write(tmp_path, "N-001", data))


@pytest.mark.parametrize("kind", ["detection_delay", "alarm_reached"])
def test_alarm_criteria_need_a_real_alarm(tmp_path: Path, kind: str) -> None:
    data = _f001()
    criterion: dict[str, Any] = {"kind": kind, "alarm": Alarm.none.value}
    if kind == "detection_delay":
        criterion["max_delay_s"] = 60
    data["criteria"] = [criterion]
    with pytest.raises(ScenarioError, match="warning or critical"):
        load_scenario(_write(tmp_path, "F-001", data))


def test_unknown_criterion_kind_is_refused(tmp_path: Path) -> None:
    data = _f001()
    data["criteria"] = [{"kind": "vibes"}]
    with pytest.raises(ScenarioError, match="criteria"):
        load_scenario(_write(tmp_path, "F-001", data))


def test_file_name_must_match_id(tmp_path: Path) -> None:
    with pytest.raises(ScenarioError, match="file name must be F-001.yaml"):
        load_scenario(_write(tmp_path, "fan", _f001()))


def test_non_mapping_and_bad_yaml_are_refused(tmp_path: Path) -> None:
    listing = tmp_path / "F-001.yaml"
    listing.write_text("- a\n- b\n", encoding="utf-8")
    with pytest.raises(ScenarioError, match="mapping"):
        load_scenario(listing)
    listing.write_text("id: [unclosed\n", encoding="utf-8")
    with pytest.raises(ScenarioError, match="cannot read"):
        load_scenario(listing)


def test_incomplete_suite_is_refused(tmp_path: Path) -> None:
    for path in _SCENARIOS.glob("*.yaml"):
        if path.stem != "F-003":
            (tmp_path / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(ScenarioError, match=r"missing scenarios \['F-003'\]"):
        load_suite(tmp_path)


def test_duplicate_criterion_kind_is_refused(tmp_path: Path) -> None:
    data = _f001()
    data["criteria"].append({"kind": "true_positive_rate", "min_rate": 0.5})
    with pytest.raises(ScenarioError, match="unique"):
        load_scenario(_write(tmp_path, "F-001", data))


def test_frequency_criterion_needs_several_seeds(tmp_path: Path) -> None:
    data = _f001()
    data["seeds"] = 1
    with pytest.raises(ScenarioError, match="needs seeds >= 2"):
        load_scenario(_write(tmp_path, "F-001", data))


def test_classification_must_name_its_population(tmp_path: Path) -> None:
    data = yaml.safe_load((_SCENARIOS / "F-004.yaml").read_text(encoding="utf-8"))
    del data["criteria"][0]["over"]
    with pytest.raises(ScenarioError, match="over"):
        load_scenario(_write(tmp_path, "F-004", data))
