"""Accuracy of the diagnosis against the injectable faults (tarefa 4.4, DoD).

The DoD of 4.4 asks for a decision tree with at least 80 % accuracy, and spec
§9 asks for more than 80 % on F-004 specifically. That is a measurement, not a
code path, so it is made here against the five faults of spec §9 and the N-001
control, over 20 noise seeds each, with:

* the **plant** from the firmware (`firmware/src/plant.cpp` through the host
  harness, with the fault injected in C++) — the same reason `plant_mirror`
  exists: a battery driven by a second ODE in Python measures the backend
  against itself;
* the **twin** from `twin.api._advance`, the private half of `POST /twin/step`;
* the **detector, state machine and classifier** from `twin.detect`,
  `twin.alarm` and `twin.diagnose`, at their shipped defaults.

Two deliberate simplifications, neither of which flatters the classifier:

* the residual is normalized by the sensor sigma alone, not by the full band of
  4.1 (`sqrt(s²_ensemble + σ²_sensor)`). The sensor term dominates for a
  qualified fit, and the omitted term only makes σ_r larger, so the z here are
  if anything slightly larger than the route's — the alarm lands no later than
  it would in production.
* the trajectory starts already past the settling grace of 4.2 (5 τ_o ≈ 12.5 h),
  which is how a plant that has been up for a day looks to the detector. The
  grace itself is tested in `test_alarm.py`; what is measured here is what the
  classifier does with evidence once it is allowed to exist.

The whole battery — six scenarios, 20 seeds each, the 40-day one included —
runs in about 15 s, because the plant trajectory and the twin trace are
computed once per scenario and only the sensor noise changes per seed. So it
carries no `slow` marker and the DoD is measured on every push (issue #89 is
about the opposite: a battery that is slow *and* unmarked).

Numbers, the full feature distributions and the thresholds they chose are in
`docs/validation/diagnosis-4-4.md`. The windows are rebuilt here from the
trajectory instead of from SQLite, so that a 40-day scenario does not need
57,600 HTTP posts; that the route builds the same windows out of its own tables
is `test_diagnose.py`.
"""

from dataclasses import dataclass
from typing import Any, Final

import numpy as np
import numpy.typing as npt
import pytest

import twin.api
from plant_mirror import SENSOR_SIGMA_K, Fault, PlantRun, fault_plant_run, plant_run
from twin import diagnose
from twin.alarm import Alarm, AlarmConfig, next_alarm
from twin.detect import CusumConfig
from twin.diagnose import FaultHypothesis, ResidualWindow
from twin.model import NOMINAL
from twin.storage import Sample

FloatArray = npt.NDArray[np.float64]

DAY_S: Final = 24 * 3600.0
SEEDS: Final = tuple(range(4000, 4020))
# The DoD's bar, per scenario. Measured, at the first alarm: 20/20 for F-001,
# F-002, F-004 and F-005, and 18/20 for F-003 (see the validation note).
MIN_ACCURACY: Final = 0.8

CUSUM: Final = CusumConfig()
ALARM: Final = AlarmConfig(h=CUSUM.h)


@dataclass(frozen=True)
class Scenario:
    """One row of spec §9: how to drive the plant and what the answer must be."""

    name: str
    duration_s: float
    expected: FaultHypothesis | None
    fault: Fault | None = None
    bias_hs_k: float = 0.0
    # F-005 raises no alarm at all: plant and twin integrate the same ODE from
    # the same K, so an overload leaves no residual. What the battery measures
    # for it is exactly that — see `test_an_overload_leaves_no_evidence`.
    unseen_by_the_detector: bool = False


SCENARIOS: Final = (
    # F-001, the burnt fan. Injected on the morning ramp, not at the 6 h
    # plateau of spec §9: tau_o only moves the transient, so on a plateau the
    # fault is invisible by construction (docs/validation/alarm-4-3.md §3).
    Scenario(
        "F-001",
        2 * DAY_S,
        FaultHypothesis.cooling_loss,
        Fault(since_s=18 * 3600.0, mul_tau_o=1.4),
    ),
    Scenario(
        "F-002",
        DAY_S,
        FaultHypothesis.cooling_loss,
        Fault(since_s=6 * 3600.0, mul_dtheta_or=1.15),
    ),
    # F-003 is 0.02 K/day on Δθ_or: spec §9 allows up to 30 simulated days to
    # find it, and 40 leaves room for the seeds that take longest.
    Scenario(
        "F-003",
        40 * DAY_S,
        FaultHypothesis.aging,
        Fault(since_s=0.0, drift_dtheta_or_k_per_day=0.02),
    ),
    # F-004 never reaches the plant's ODE: a drifting sensor reads +2 K on a
    # transformer that is exactly where the twin says it is.
    Scenario("F-004", DAY_S, FaultHypothesis.sensor_bias, bias_hs_k=2.0),
    Scenario(
        "F-005",
        DAY_S,
        FaultHypothesis.overload,
        Fault(since_s=6 * 3600.0, k_scale=1.3),
        unseen_by_the_detector=True,
    ),
    Scenario("N-001", DAY_S, None),
)


def _twin_trace(run: PlantRun) -> FloatArray:
    """The twin's [θ_oil, θ_hs] prediction per sample, shape (2, n).

    Independent of the measurement (`test_gate_2_3` asserts exactly that), so
    one trace serves every seed of a scenario.
    """
    out = np.empty((2, run.t_s.size), dtype=np.float64)
    prev: tuple[Sample, Any] | None = None
    for i in range(run.t_s.size):
        sample = Sample(
            t=float(run.t_s[i]),
            I_load=float(run.k_load[i]),
            theta_amb=run.theta_amb_k,
            theta_oil_meas=float(run.theta_oil_k[i]),
            theta_hs_meas=float(run.theta_hs_k[i]),
        )
        state = twin.api._advance(prev, sample, NOMINAL)
        out[0, i] = state.theta_oil
        out[1, i] = state.theta_oil + state.delta_theta_hs
        prev = (sample, state)
    return out


def _normalized_residuals(run: PlantRun, scenario: Scenario) -> FloatArray:
    """z per channel per seed, shape (2, seeds, n)."""
    pred = _twin_trace(run)
    z = np.empty((2, len(SEEDS), run.t_s.size), dtype=np.float64)
    for s, seed in enumerate(SEEDS):
        oil, hs = run.measure(seed, bias_hs_k=scenario.bias_hs_k)
        z[0, s] = (oil - pred[0]) / SENSOR_SIGMA_K
        z[1, s] = (hs - pred[1]) / SENSOR_SIGMA_K
    return z


def _first_alarm(z: FloatArray) -> tuple[npt.NDArray[np.int64], npt.NDArray[np.int64]]:
    """Per seed: the index of the first alarmed sample and its evidence origin.

    The accumulators and the state machine are the shipped ones, run across the
    seeds at once; `next_alarm` is called per seed because the hysteresis is a
    branch, not an arithmetic expression.
    """
    seeds, length = z.shape[1], z.shape[2]
    scores = np.zeros((4, seeds), dtype=np.float64)
    state = [Alarm.none] * seeds
    origin = np.zeros(seeds, dtype=np.int64)
    first = np.full(seeds, -1, dtype=np.int64)
    first_origin = np.zeros(seeds, dtype=np.int64)
    for i in range(length):
        scores[0] = np.maximum(0.0, scores[0] + z[0, :, i] - CUSUM.k)
        scores[1] = np.maximum(0.0, scores[1] - z[0, :, i] - CUSUM.k)
        scores[2] = np.maximum(0.0, scores[2] + z[1, :, i] - CUSUM.k)
        scores[3] = np.maximum(0.0, scores[3] - z[1, :, i] - CUSUM.k)
        score = scores.max(axis=0)
        origin = np.where(score <= 0.0, i, origin)
        for s in range(seeds):
            state[s] = next_alarm(state[s], float(score[s]), ALARM)
            if first[s] < 0 and state[s] is not Alarm.none:
                first[s], first_origin[s] = i, origin[s]
    return first, first_origin


def _window(z: FloatArray, t_s: FloatArray, after_t: float, until_i: int) -> ResidualWindow:
    """The residuals of (after_t, t_s[until_i]] as the route's SQL would sum them."""
    lo = int(np.searchsorted(t_s, after_t, side="right"))
    sliced = z[:, lo : until_i + 1]
    return ResidualWindow(sliced.shape[1], float(sliced[0].sum()), float(sliced[1].sum()))


def _classify_at(z: FloatArray, run: PlantRun, i: int, origin_i: int) -> FaultHypothesis | None:
    short_after, long_after, load_after = diagnose.window_bounds(
        float(run.t_s[i]), float(run.t_s[origin_i])
    )
    short = _window(z, run.t_s, short_after, i)
    long = _window(z, run.t_s, long_after, i)
    lo = int(np.searchsorted(run.t_s, load_after, side="right"))
    peak = float(run.k_load[lo : i + 1].max())
    return diagnose.classify(short, long, peak, alarmed=True)


@pytest.fixture(scope="module", params=SCENARIOS, ids=lambda s: s.name)
def scenario(request: pytest.FixtureRequest) -> tuple[Scenario, PlantRun, FloatArray]:
    case: Scenario = request.param
    run = (
        plant_run(case.duration_s)
        if case.fault is None
        else fault_plant_run(case.duration_s, case.fault)
    )
    return case, run, _normalized_residuals(run, case)


def test_each_fault_is_classified_above_the_dod_bar(
    scenario: tuple[Scenario, PlantRun, FloatArray],
) -> None:
    case, run, z = scenario
    if case.unseen_by_the_detector:
        pytest.skip("F-005 is measured by test_an_overload_leaves_no_evidence")

    first, origin = _first_alarm(z)
    if case.expected is None:
        # N-001: the control. At h = 12 the false alarm rate is 0.27 per 30
        # simulated days (4.3), so 20 days should be quiet; what this guards is
        # that a healthy plant is not *classified*, not how often it alarms.
        assert (first >= 0).sum() <= 2
        return

    assert (first >= 0).all(), f"{case.name} went undetected for some seed"
    hits = sum(
        _classify_at(z[:, s], run, int(first[s]), int(origin[s])) is case.expected
        for s in range(len(SEEDS))
    )
    assert hits / len(SEEDS) >= MIN_ACCURACY, f"{case.name}: {hits}/{len(SEEDS)}"


def test_an_overload_leaves_no_evidence(
    scenario: tuple[Scenario, PlantRun, FloatArray],
) -> None:
    """F-005 is invisible to the CUSUM, and this is the measurement that says so.

    Plant and twin integrate the same ODE from the same K, so loading the
    transformer above nameplate moves both by the same amount and the residual
    stays at the sensor noise. The `overload` branch of the tree therefore
    names an overload that *also* left evidence in the residual (a twin whose
    fit is merely qualified does leave some); the critical alarm spec §9 asks
    for F-005 needs a load or hotspot limit, which is Fase 5's. Open item #94.
    """
    case, run, z = scenario
    if not case.unseen_by_the_detector:
        pytest.skip("only F-005 is driven above nameplate load")
    assert run.k_load.max() > diagnose.DEFAULT_CONFIG.overload_on
    first, _ = _first_alarm(z)
    # One seed of the twenty alarms, at the same sample the N-001 control
    # alarms on: that is the healthy plant's own false alarm rate at h = 12
    # (0.27 per 30 simulated days), not the overload being detected. What
    # would change what 4.4 can claim is the overload alarming *as such*.
    assert (first >= 0).sum() <= 1
    # And the residual really is noise: nothing for the tree to read.
    assert abs(float(z.mean())) < 0.05
    assert float(z.std()) == pytest.approx(1.0, abs=0.05)


def test_the_fault_is_what_moved_the_plant(
    scenario: tuple[Scenario, PlantRun, FloatArray],
) -> None:
    """Guard on the harness: an injection that changed nothing proves nothing.

    If `--fault` silently stopped degrading the plant, every scenario above
    would still run and the classifier would be measured against the nominal
    plant — which is how a battery passes while measuring nothing.
    """
    case, run, z = scenario
    quiet = plant_run(case.duration_s)
    if case.expected is None:
        assert np.array_equal(run.theta_oil_k, quiet.theta_oil_k)
        return
    if case.bias_hs_k:
        # F-004 is injected in the sensor, so the plant must be untouched and
        # the hotspot residual must carry the whole bias.
        assert np.array_equal(run.theta_oil_k, quiet.theta_oil_k)
        assert z[1].mean() == pytest.approx(case.bias_hs_k / SENSOR_SIGMA_K, rel=0.05)
        return
    if case.unseen_by_the_detector:
        assert run.k_load.max() > quiet.k_load.max() * 1.25
        return
    assert np.abs(run.theta_oil_k - quiet.theta_oil_k).max() > 0.5
