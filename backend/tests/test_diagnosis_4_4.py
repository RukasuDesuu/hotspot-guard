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

import subprocess
from dataclasses import dataclass
from typing import Any, Final

import numpy as np
import numpy.typing as npt
import pytest

import plant_mirror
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
# The DoD's bar, per scenario, at the first alarmed sample. Measured numbers
# are in the validation note; the worst scenario the spec defines is F-003, 18/20.
MIN_ACCURACY: Final = 0.8
# Over every alarmed sample of an episode the measured worst is 98.4 % (a 0.7 K
# sensor bias). The bar sits below it with room for one bad seed, and well above
# the 83.5 % that the same scenario measured before the hold of the hypothesis —
# a bar of 80 % let that pass (found in review of #96).
MIN_EPISODE_ACCURACY: Final = 0.95
# When the route's detector starts scoring a freshly activated model.
GRACE_S: Final = twin.api.CUSUM_SETTLING_CONSTANTS * max(NOMINAL.tau_o_s, NOMINAL.tau_w_s)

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
    bias_since_s: float = 0.0
    # Plant time before which the detector scores nothing, as after an
    # activation. Zero everywhere except where the grace itself is the case.
    grace_s: float = 0.0
    # The first-alarm bar for this scenario, when it is not the DoD's.
    min_first: float = MIN_ACCURACY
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
    # transformer that is exactly where the twin says it is. Twice: from the
    # first sample, and starting at 30 h on a session that was healthy until
    # then — the second one is the case that read `cooling_loss` in 20 of 20
    # seeds before the review of #96, because the window the diagnosis read
    # was mostly healthy samples.
    Scenario("F-004", DAY_S, FaultHypothesis.sensor_bias, bias_hs_k=2.0),
    Scenario(
        "F-004 @30h",
        2 * DAY_S,
        FaultHypothesis.sensor_bias,
        bias_hs_k=2.0,
        bias_since_s=30 * 3600.0,
    ),
    # Not in spec §9: a sensor bias a third the size of F-004's, 2.3 sigma,
    # just above `sensor_loud`. It is the case that flipped to `cooling_loss`
    # on 16.5 % of its alarmed samples whenever the score dipped (review of
    # #96), so it is measured over the episode. At the first alarmed sample it
    # reads 14/20: the rise that crosses h is a sample or two wide, and at
    # 2.3 sigma that is not enough to pass the gap test. Its bar is that
    # measurement, below the DoD's, because the DoD's scenarios are the spec's.
    Scenario(
        "F-004 0,7K",
        2 * DAY_S,
        FaultHypothesis.sensor_bias,
        bias_hs_k=0.7,
        min_first=0.65,
    ),
    # F-002 injected *inside* the settling grace of a fresh activation: the
    # band is recorded from activation on, the detector scores only after the
    # grace, so the day before the episode holds the fault's own residual
    # unless the window is restricted to scored samples. It read `aging` in
    # 20/20 seeds before that (review of #96).
    Scenario(
        "F-002 @11h",
        2 * DAY_S,
        FaultHypothesis.cooling_loss,
        Fault(since_s=11 * 3600.0, mul_dtheta_or=1.15),
        grace_s=GRACE_S,
    ),
    # Not in spec §9: F-001 at a third of its size over six days. It does not
    # stay alarmed: the residual falls with the load every night, the alarm
    # closes and reopens on the next ramp. Before the review of #96 the
    # reopened episode read the first one as "the day before" and was named
    # `aging` for days — 95.9 % on one seed, 6,123 samples. Episodes closer
    # than a day are now one episode (`diagnose.episode_origin`).
    Scenario(
        "F-001 1,1x 6d",
        6 * DAY_S,
        FaultHypothesis.cooling_loss,
        Fault(since_s=18 * 3600.0, mul_tau_o=1.1),
    ),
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
        oil, hs = run.measure(
            seed, bias_hs_k=scenario.bias_hs_k, bias_since_s=scenario.bias_since_s
        )
        z[0, s] = (oil - pred[0]) / SENSOR_SIGMA_K
        z[1, s] = (hs - pred[1]) / SENSOR_SIGMA_K
    return z


def _first_alarm(z: FloatArray, first_scored: int = 0) -> tuple[npt.NDArray[np.int64], ...]:
    """Per seed: the first alarmed sample and the two origins the route carries.

    The accumulators and the state machine are the shipped ones, run across the
    seeds at once; `next_alarm` is called per seed because the hysteresis is a
    branch, not an arithmetic expression. The origins are kept the same way
    `twin_step` keeps them: the rise restarts wherever the score stops climbing
    above zero, and the episode is dated by the last sample whose alarm was
    `none` (-1 while there is none). Before `first_scored` nothing is scored,
    which is the settling grace: no score, so both origins sit on the sample.
    """
    seeds, length = z.shape[1], z.shape[2]
    scores = np.zeros((4, seeds), dtype=np.float64)
    state = [Alarm.none] * seeds
    previous = np.zeros(seeds, dtype=np.float64)
    rise = np.zeros(seeds, dtype=np.int64)
    episode = np.full(seeds, -1, dtype=np.int64)
    first = np.full(seeds, -1, dtype=np.int64)
    first_rise = np.zeros(seeds, dtype=np.int64)
    first_episode = np.full(seeds, -1, dtype=np.int64)
    for i in range(length):
        if i < first_scored:
            rise[:], episode[:] = i, i
            continue
        scores[0] = np.maximum(0.0, scores[0] + z[0, :, i] - CUSUM.k)
        scores[1] = np.maximum(0.0, scores[1] - z[0, :, i] - CUSUM.k)
        scores[2] = np.maximum(0.0, scores[2] + z[1, :, i] - CUSUM.k)
        scores[3] = np.maximum(0.0, scores[3] - z[1, :, i] - CUSUM.k)
        score = scores.max(axis=0)
        rise = np.where((score > 0.0) & (score >= previous), rise, i)
        previous = score
        for s in range(seeds):
            state[s] = next_alarm(state[s], float(score[s]), ALARM)
            if state[s] is Alarm.none:
                episode[s] = i
            elif first[s] < 0:
                first[s], first_rise[s], first_episode[s] = i, rise[s], episode[s]
    return first, first_rise, first_episode


def _window(
    z: FloatArray, t_s: FloatArray, after_t: float, until_i: int, first_scored: int = 0
) -> ResidualWindow:
    """The residuals of (after_t, t_s[until_i]] as the route's SQL would sum them.

    Kelvin alongside sigma, as `residual_window` returns them; here the band is
    the sensor sigma on both channels, so the two differ by that one factor.
    Only scored samples, as the route's join on `step_cusum` restricts it.
    """
    lo = max(int(np.searchsorted(t_s, after_t, side="right")), first_scored)
    if until_i < lo:
        return ResidualWindow(0, 0.0, 0.0, 0.0, 0.0)
    sliced = z[:, lo : until_i + 1]
    sums = (float(sliced[0].sum()), float(sliced[1].sum()))
    return ResidualWindow(
        sliced.shape[1], *sums, sums[0] * SENSOR_SIGMA_K, sums[1] * SENSOR_SIGMA_K
    )


def _classify_at(
    z: FloatArray,
    run: PlantRun,
    i: int,
    rise_i: int,
    episode_i: int,
    first_scored: int = 0,
    held: FaultHypothesis | None = None,
) -> FaultHypothesis | None:
    t = float(run.t_s[i])
    bounds = diagnose.window_bounds(
        t, float(run.t_s[rise_i]), None if episode_i < 0 else float(run.t_s[episode_i])
    )
    rise = _window(z, run.t_s, bounds.rise_after, i, first_scored)
    if bounds.prior_until is None:
        prior = ResidualWindow(0, 0.0, 0.0)
    else:
        until = int(np.searchsorted(run.t_s, bounds.prior_until, side="right")) - 1
        prior = _window(z, run.t_s, bounds.prior_after, until, first_scored)
    lo = int(np.searchsorted(run.t_s, bounds.load_after, side="right"))
    peak = float(run.k_load[lo : i + 1].max())
    return diagnose.classify(rise, prior, peak, alarmed=True, held=held)


def _first_scored(run: PlantRun, case: Scenario) -> int:
    return int(np.searchsorted(run.t_s, case.grace_s, side="left"))


def _injected_at(case: Scenario) -> float:
    """When the fault starts, in plant time. 0.0 for a scenario without one."""
    if case.bias_since_s:
        return case.bias_since_s
    if case.fault is not None:
        return case.fault.since_s
    return 0.0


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

    scored = _first_scored(run, case)
    first, rise, episode = _first_alarm(z, scored)
    if case.expected is None:
        # N-001: the control. At h = 12 the false alarm rate is 0.27 per 30
        # simulated days (4.3), so 20 days should be quiet; what this guards is
        # that a healthy plant is not *classified*, not how often it alarms.
        assert (first >= 0).sum() <= 2
        return

    assert (first >= 0).all(), f"{case.name} went undetected for some seed"
    # The alarm has to be the fault's, not a false alarm that happened to come
    # first: a battery that accepts an alarm from before the injection would
    # pass with a plant that never degraded (found in review of #96).
    injected_at = _injected_at(case)
    alarm_times = run.t_s[first]
    assert (alarm_times >= injected_at).all(), (
        f"{case.name}: alarm before the injection at {injected_at} s"
    )
    hits = sum(
        _classify_at(z[:, s], run, int(first[s]), int(rise[s]), int(episode[s]), scored)
        is case.expected
        for s in range(len(SEEDS))
    )
    assert hits / len(SEEDS) >= case.min_first, f"{case.name}: {hits}/{len(SEEDS)}"


def test_the_whole_alarm_episode_keeps_the_same_hypothesis(
    scenario: tuple[Scenario, PlantRun, FloatArray],
) -> None:
    """Not only the first alarmed sample: what the panel shows for hours after.

    The hypothesis is read live, so it is read many times per episode, and a
    diagnosis that is right once and then drifts is what an operator sees
    change under them. Measured over every alarmed sample after the
    injection, with the hypothesis of the previous alarmed sample held as the
    route holds it.
    """
    case, run, z = scenario
    if case.expected is None or case.unseen_by_the_detector:
        pytest.skip("no fault to follow through an episode")
    scored = _first_scored(run, case)
    injected_at = _injected_at(case)
    hits = total = 0
    for s in range(len(SEEDS)):
        state, rise_i, episode_i, previous = Alarm.none, 0, -1, 0.0
        last_alarmed: float | None = None
        held: FaultHypothesis | None = None
        scores = np.zeros(4)
        for i in range(run.t_s.size):
            if i < scored:
                rise_i = episode_i = i
                continue
            t = float(run.t_s[i])
            scores[0] = max(0.0, scores[0] + z[0, s, i] - CUSUM.k)
            scores[1] = max(0.0, scores[1] - z[0, s, i] - CUSUM.k)
            scores[2] = max(0.0, scores[2] + z[1, s, i] - CUSUM.k)
            scores[3] = max(0.0, scores[3] - z[1, s, i] - CUSUM.k)
            score = float(scores.max())
            if not (score > 0.0 and score >= previous):
                rise_i = i
            previous = score
            state = next_alarm(state, score, ALARM)
            alarmed = state is not Alarm.none
            # The route's own rule, so a quiet night inside a reopening episode
            # keeps the episode's origin exactly as `twin_step` keeps it.
            origin = diagnose.episode_origin(
                t, alarmed, None if episode_i < 0 else float(run.t_s[episode_i]), last_alarmed
            )
            episode_i = -1 if origin is None else int(np.searchsorted(run.t_s, origin, side="left"))
            if not alarmed:
                held = None
                continue
            last_alarmed = t
            held = _classify_at(z[:, s], run, i, rise_i, episode_i, scored, held)
            if run.t_s[i] < injected_at:
                continue
            total += 1
            hits += held is case.expected
    assert total > 0
    assert hits / total >= MIN_EPISODE_ACCURACY, f"{case.name}: {hits}/{total} alarmed samples"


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
    first, _, _ = _first_alarm(z, _first_scored(run, case))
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
        # Only over the samples that carry it: the @30h variant is healthy
        # until then, which is the whole point of that scenario.
        biased = run.t_s >= case.bias_since_s
        assert z[1][:, biased].mean() == pytest.approx(case.bias_hs_k / SENSOR_SIGMA_K, rel=0.05)
        if case.bias_since_s:
            assert abs(float(z[1][:, ~biased].mean())) < 0.1
        return
    if case.unseen_by_the_detector:
        assert run.k_load.max() > quiet.k_load.max() * 1.25
        return
    assert np.abs(run.theta_oil_k - quiet.theta_oil_k).max() > 0.5


@pytest.mark.parametrize(
    "args",
    [
        ["--fault"],
        ["--fault", "86400", "0", "1.4", "1", "1", "0"],
        ["--fault", "wrong", "0", "1.4", "1", "1", "0", "1"],
        ["--fault", "inf", "0", "1.4", "1", "1", "0", "1"],
        ["--fault", "86400", "0", "1.4", "1", "1", "0", "x"],
        ["wrong"],
    ],
    ids=["no-args", "one-short", "word-duration", "inf-duration", "word-scale", "word-nominal"],
)
def test_the_harness_refuses_a_fault_it_cannot_inject(args: list[str]) -> None:
    """A malformed `--fault` must fail loudly, not print a nominal trajectory.

    It used to exit 0 with one nominal sample at t = 0 — `atof` reads the flag
    and a non-number as 0 — so a battery could consume a run with nothing
    injected and record a pass (found in review of #96).
    """
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [str(plant_mirror._plant_binary()), "298.15", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert result.stdout == ""
