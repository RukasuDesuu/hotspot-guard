"""N-001 with the sensor noise fuzzed (WBS 5.4, spec §9 / §12).

`docs/validation/alarm-4-3.md` closes on a limitation: the threshold h = 12 was
calibrated at σ = 0.3 K per channel, `z = residual/σ`, and changing σ rescales
both axes at once. This is the battery that repeats the measurement over a
range of σ instead of the nameplate one, and the numbers it produced are in
`docs/validation/sigma-fuzz-5-4.md`.

Two legs, because they answer different questions:

* **Matched** — the twin is told the σ the plant actually has. The residual is
  then pure sensor noise and `z` is standard whatever σ is, so the false-alarm
  rate must hold. This is the criterion, and the bar is the one
  `suite/scenarios/N-001.yaml` already carries: 100 seeds, under one episode
  per 30 pooled days.
* **Mis-declared** — the plant is noisier than the twin was told. That is the
  failure mode of a deployment that left `TWIN_SENSOR_SIGMA_OIL_K` at the
  nameplate, and it is also the positive control: a sweep that could never see
  an episode would report "zero false alarms" while measuring nothing.

The 100-seed leg is `slow`; everything else here runs in seconds.
"""

import json
import os
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from twin import sigma_fuzz
from twin.criteria import DAY_S
from twin.scenario import FalseAlarmRate, Scenario
from twin.suite_run import EXIT_ERROR, EXIT_FAILED


def _jobs() -> int:
    return max(1, min(len(os.sched_getaffinity(0)), 4))


# --- the sweep's own inputs --------------------------------------------------


def test_the_fuzzed_sigmas_are_reproducible_from_the_seed_alone() -> None:
    """DoD of 5.4: seeds explicit through `np.random.default_rng(seed)`."""
    first = sigma_fuzz.fuzzed_sigmas(100)
    assert first == sigma_fuzz.fuzzed_sigmas(100)
    assert first != sigma_fuzz.fuzzed_sigmas(100, rng_seed=sigma_fuzz.SIGMA_RNG_SEED + 1)
    # A prefix of the draw is the draw of that many seeds, so `--seeds 8`
    # measures eight of the hundred and not eight other sigmas.
    assert sigma_fuzz.fuzzed_sigmas(8) == first[:8]


def test_the_fuzzed_sigmas_cover_the_declared_range_by_factor() -> None:
    """Log-uniform: what a sigma does to `z` is its ratio to the declared one."""
    sigmas = sigma_fuzz.fuzzed_sigmas(100)
    assert all(sigma_fuzz.SIGMA_LOW_K <= s <= sigma_fuzz.SIGMA_HIGH_K for s in sigmas)
    assert min(sigmas) < 0.2 and max(sigmas) > 0.5
    # The range is symmetric around the nameplate 0.3 K by a factor of two, in
    # both directions: the low end used to be 0.10 K, a factor of three, which
    # made the battery harder than its own description (review of #114).
    assert sigma_fuzz.SIGMA_LOW_K == pytest.approx(0.3 / 2, rel=0.01)
    assert sigma_fuzz.SIGMA_HIGH_K == pytest.approx(0.3 * 2, rel=0.01)
    # Half the draws below the geometric centre of the range, within the
    # spread of a hundred samples; a uniform draw would sit at 0.35 instead.
    centre = (sigma_fuzz.SIGMA_LOW_K * sigma_fuzz.SIGMA_HIGH_K) ** 0.5
    assert abs(sum(s < centre for s in sigmas) - 50) < 15


def test_the_bar_is_the_scenario_s_and_not_a_second_copy_of_it() -> None:
    """Issue #79 is a bar written down twice; this one is read from the YAML."""
    scenario = sigma_fuzz.control_scenario()
    assert scenario.id == "N-001" and scenario.fault is None
    assert scenario.seeds == 100
    rate = next(c for c in scenario.criteria if isinstance(c, FalseAlarmRate))
    assert rate.max_per_30_days == 1.0
    assert scenario.timeline.duration_s == sigma_fuzz.DEFAULT_DURATION_S


def test_a_scenario_without_a_false_alarm_rate_is_refused() -> None:
    faulted = sigma_fuzz.CONTROL_YAML.with_name("F-001.yaml")
    with pytest.raises(AssertionError, match="false_alarm_rate"):
        sigma_fuzz.control_scenario(faulted)


def test_a_mismatch_that_is_not_a_ratio_is_refused() -> None:
    with pytest.raises(ValueError, match="positive"):
        sigma_fuzz.fuzz(mismatch=0.0, seeds=1)


# --- the invariance the criterion rests on -----------------------------------


@settings(
    max_examples=6,
    deadline=None,
    # The body drives the C++ plant and the real route; hypothesis cannot
    # shrink a wall-clock cost, and the function under test holds no state
    # between examples.
    suppress_health_check=[HealthCheck.too_slow],
)
@given(sigma_k=st.floats(min_value=sigma_fuzz.SIGMA_LOW_K, max_value=sigma_fuzz.SIGMA_HIGH_K))
def test_the_detector_s_input_is_standard_at_any_declared_sigma(sigma_k: float) -> None:
    """`z` has mean 0 and sd 1 whatever σ is, as long as the twin knows it.

    This is *why* the rate below is σ-invariant, and it is the cheap half of
    the measurement: one seed of a simulated day is 1,440 samples on two
    channels, which pins a standard deviation far more tightly than a rate as
    rare as one episode per month ever could.

    Property-based over σ and not over the seed: the seed decides a noise
    realization, which the 100-seed leg already sweeps, while σ decides the
    normalization — and the normalization is the claim.
    """
    report = sigma_fuzz.fuzz(
        seeds=1,
        sigmas=[sigma_k],
        scenario=_half_day_scenario(),
        base_seed=sigma_fuzz.BASE_SEED + 900,
    )
    (seed,) = report.seeds
    assert seed.sigma_plant_k == pytest.approx(sigma_k)
    assert seed.sigma_twin_k == pytest.approx(sigma_k)
    assert seed.scored_days == pytest.approx(0.5, abs=0.01)
    assert abs(seed.z_mean) < 0.1
    assert seed.z_sd == pytest.approx(1.0, abs=0.08)


def _half_day_scenario() -> Scenario:
    """The control scenario shortened to half a day of window.

    Enough scored samples to measure the standardization of `z` — 720 of them
    on two channels — at a quarter of the cost of a whole day, which is what
    makes this affordable per hypothesis example.
    """
    body = sigma_fuzz.control_scenario().model_dump()
    body["seeds"] = 1
    body["timeline"]["duration_s"] = DAY_S / 2
    # A one-seed scenario cannot carry a frequency criterion (the schema says
    # so), and this leg measures `z`, not a rate.
    body["criteria"] = [{"kind": "alarm_reached", "alarm": "warning"}]
    return Scenario.model_validate(body)


# --- what a mis-declared sigma costs ----------------------------------------


def test_a_mis_declared_sigma_breaks_the_rate_within_ten_percent() -> None:
    """The rate is σ-invariant, not σ-*mismatch*-invariant.

    Measured on synthetic `z` for the same reason protocol A of 4.3 was: the
    detector's real input was measured N(0,1) and independent, which is Page's
    hypothesis, so a rate this rare costs a million samples instead of
    thousands of simulated days. A plant 10 % noisier than the twin was told
    already spends the whole budget of spec §12.
    """
    matched = sigma_fuzz.mismatch_rate_per_30_days(1.0, samples=500_000)
    tenth = sigma_fuzz.mismatch_rate_per_30_days(1.1, samples=500_000)
    half = sigma_fuzz.mismatch_rate_per_30_days(1.5, samples=500_000)
    assert matched < 1.0 < tenth < half
    # And quieter when the twin over-declares σ: the same rescaling, the other
    # way, which buys silence at the price of the detection delay.
    assert sigma_fuzz.mismatch_rate_per_30_days(0.8, samples=500_000) <= matched


def test_the_sweep_can_see_a_false_alarm_at_all() -> None:
    """The positive control of the matched leg, on the real route.

    "Zero episodes" is only evidence if an episode was reachable. The plant
    runs 50 % noisier than the twin was told, which the synthetic table above
    puts at ~120 episodes per 30 days, and the sweep sees them — through the
    same `POST /twin/step` and the same evaluator the criterion uses.
    """
    report = sigma_fuzz.fuzz(seeds=4, mismatch=1.5, jobs=_jobs())
    assert report.episodes > 0
    assert report.scored_days == pytest.approx(4.0, abs=0.01)
    # And the mismatch is in the detector's input, where it was injected.
    assert all(s.z_sd == pytest.approx(1.5, abs=0.1) for s in report.seeds)
    assert all(s.sigma_twin_k == pytest.approx(s.sigma_plant_k / 1.5) for s in report.seeds)
    # A rate over 4 of the 100 seeds the scenario defines is not that rate.
    assert not report.outcome.passed and report.rate_per_30_days is None


# --- the CLI ----------------------------------------------------------------


def test_the_entry_point_writes_the_per_seed_measurements(tmp_path: Path) -> None:
    out = tmp_path / "sigma.json"
    code = sigma_fuzz.main(["--seeds", "2", "--jobs", "1", "--json", str(out)])
    # Two of a hundred seeds: the rate is unmeasured, so the sweep is red.
    assert code == EXIT_FAILED
    body = json.loads(out.read_text(encoding="utf-8"))
    assert body["summary"]["seeds"] == 2 and body["summary"]["mismatch"] == 1.0
    assert [s["seed"] for s in body["seeds"]] == [sigma_fuzz.BASE_SEED + i for i in range(2)]
    assert body["summary"]["rate_per_30_days"] is None


def test_the_entry_point_exits_two_when_the_sweep_cannot_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Same three codes as the suite runner, from the same `RUN_ERRORS`."""
    monkeypatch.setenv("CXX", "/bin/false")
    sigma_fuzz.host_plant._plant_binary.cache_clear()
    try:
        assert sigma_fuzz.main(["--seeds", "1"]) == EXIT_ERROR
    finally:
        sigma_fuzz.host_plant._plant_binary.cache_clear()


# --- the battery -------------------------------------------------------------


@pytest.mark.slow
def test_false_alarm_rate_over_a_hundred_fuzzed_sigmas(tmp_path: Path) -> None:
    """The DoD of 5.4: 100 seeds, under one false alarm per simulated month.

    One hundred seeds of one simulated day, each with its own sensor σ drawn
    log-uniformly over [0.1, 0.6] K and declared to the twin, pooled into the
    100-day denominator `suite/scenarios/N-001.yaml` asks for. The verdict is
    `twin.criteria.evaluate` against that YAML's own criterion, so this test
    adds no bar of its own.

    The measurement is in `docs/validation/sigma-fuzz-5-4.md` (0.30 episodes
    per 30 days over the 100 seeds, against the 0.27 that protocol A of 4.3
    predicted on synthetic z). What is asserted is the contract, not that
    number: a recalibration of the detector may move it, and a *rate* has a
    distribution — at 0.3 per 30 days the bar admits up to three episodes in
    the pooled 100 days, and a correct detector fails this battery about 1 %
    of the time. That is the #79 trade-off, stated rather than hidden.
    """
    report = sigma_fuzz.fuzz(jobs=_jobs())
    evidence = tmp_path / "sigma-fuzz-5-4.json"
    evidence.write_text(json.dumps(report.log_fields(), indent=2), encoding="utf-8")
    assert len(report.seeds) == 100
    assert report.scored_days == pytest.approx(100.0, abs=0.1)
    rate = report.rate_per_30_days
    assert rate is not None and rate < 1.0, evidence.read_text(encoding="utf-8")
    assert report.outcome.passed, [o.detail for o in report.outcome.outcomes]
    # The invariance, over the whole range at once: no seed's `z` drifted from
    # standard, so the rate above is the rate of the calibrated detector and
    # not of a rescaled one.
    assert all(abs(s.z_mean) < 0.1 for s in report.seeds)
    assert all(s.z_sd == pytest.approx(1.0, abs=0.08) for s in report.seeds)


def test_the_sweep_puts_the_declared_sigma_back() -> None:
    """A σ left in module state is a σ every later caller inherits.

    `api.observation_sigmas` is read by the route, and `jobs=1` runs in the
    caller's own process: the first version of this module set it per seed and
    never restored it, which quietly moved the band of every test that ran
    afterwards.
    """
    import twin.api as api

    before = api.observation_sigmas
    sigma_fuzz.fuzz(seeds=1, sigmas=[0.55], scenario=_half_day_scenario())
    assert api.observation_sigmas == before
    with sigma_fuzz.declared_sigma(0.42):
        assert api.observation_sigmas == (0.42, 0.42)
    assert api.observation_sigmas == before
