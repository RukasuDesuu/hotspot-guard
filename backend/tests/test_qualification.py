"""Acceptance is separate from the wider physical fit bounds (issue #21)."""

from dataclasses import replace
from math import inf, nan, nextafter

import pytest

from twin.identify import qualify
from twin.model import NOMINAL


def test_nameplate_is_qualified() -> None:
    result = qualify(NOMINAL)
    assert result.status == "qualified" and result.rejected_parameters == ()


@pytest.mark.parametrize(
    "name,lower,upper",
    [
        ("tau_o_s", 8100.0, 9900.0),
        ("tau_w_s", 378.0, 462.0),
        ("dtheta_or_k", 49.5, 60.5),
        ("dtheta_hr_k", 20.7, 25.3),
    ],
)
@pytest.mark.parametrize("bound,away", [("lower", -inf), ("upper", inf)])
def test_acceptance_limits_are_inclusive_without_rounding(
    name: str, lower: float, upper: float, bound: str, away: float
) -> None:
    limit = lower if bound == "lower" else upper
    assert qualify(replace(NOMINAL, **{name: limit})).status == "qualified"
    rejected = qualify(replace(NOMINAL, **{name: nextafter(limit, away)}))
    assert rejected.status == "rejected"
    assert [p.name for p in rejected.rejected_parameters] == [name]
    p = rejected.rejected_parameters[0]
    assert (p.value, p.lower, p.upper) == (
        nextafter(limit, away),
        lower,
        upper,
    )


def test_every_out_of_range_parameter_is_reported() -> None:
    result = qualify(replace(NOMINAL, tau_o_s=11000.0, dtheta_hr_k=30.0))
    assert result.status == "rejected"
    assert [p.name for p in result.rejected_parameters] == ["tau_o_s", "dtheta_hr_k"]


@pytest.mark.parametrize("value", [nan, inf, -inf])
def test_non_finite_parameters_cannot_qualify(value: float) -> None:
    result = qualify(replace(NOMINAL, dtheta_or_k=value))
    assert result.status == "rejected"
    assert result.rejected_parameters[0].name == "dtheta_or_k"
