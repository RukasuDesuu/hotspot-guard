"""N-001 with the sensor noise fuzzed (WBS 5.4, spec §9 / §12).

The control scenario is what measures false alarm, and `docs/validation/alarm-4-3.md`
closes on an explicit limitation: *everything is calibrated for σ = 0.3 K per
channel; z = residual/σ, so changing σ rescales both axes at once and both
protocols have to be repeated.* This module repeats them. It runs the control
scenario of `suite/scenarios/N-001.yaml` — same plant, same route, same
evaluator — with the plant's sensor σ drawn per seed instead of fixed at the
nameplate 0.3 K, and pools the alarm episodes into the rate per 30 days the
scenario already defines.

Three things it decides, and why:

**The bar is the scenario's, not a second copy of it.** The seeds, the duration
and the `false_alarm_rate` limit come from the YAML and the verdict from
`twin.criteria.evaluate`, so the fuzzing cannot pass under a rule the suite
does not use. Issue #79 is a bar restated in two places, and it is not repeated
here.

**σ is drawn log-uniformly.** What the detector sees is `z = r/σ_r`, so what
matters about a σ is its *ratio* to the σ the twin was told — a factor, not a
difference. The range is [0.1, 0.6] K: a factor of two either side of the
nameplate 0.3 K of spec §5, which is where a PT100- or DS18B20-class channel
lands in the field. One `np.random.default_rng(seed)` draws the whole vector, so
the σ of seed *i* is reproducible from the base seed alone (DoD of 5.4).

**The mismatch is a separate measurement, not the criterion.** With the twin
told the σ the plant actually has, the residual is pure sensor noise and
`z` is standard whatever σ is: the rate must hold. What a *mis-declared* σ
costs is a different question — `mismatch` runs the plant at σ and the twin at
σ/mismatch, which is the real failure mode of a deployment whose
`TWIN_SENSOR_SIGMA_OIL_K` was left at the nameplate. It is reported in
`docs/validation/sigma-fuzz-5-4.md` and doubles as the positive control of the
battery: a sweep that can never see an episode would read "zero false alarms"
while measuring nothing.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Iterator, Sequence
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final

import numpy as np

import twin.api as api
from twin import host_plant, suite_run
from twin.alarm import Alarm, next_alarm
from twin.criteria import DAY_S, ScenarioOutcome, SeedRun, Step, evaluate
from twin.detect import PROFILE_STEP_S, CusumState
from twin.host_plant import PlantRun
from twin.scenario import DEFAULT_DURATION_S, FalseAlarmRate, Scenario, load_scenario

# Where the fuzzed sensor σ of a seed may land, in kelvin: a factor of two
# either side of the nameplate `sensors::kDefaultSigmaK` (spec §5), which the
# low end did not keep — 0.10 K is a factor of *three* below 0.3 K, and it is
# the end that stresses the detector, so the battery was quietly harder than
# its own description (review of #114).
SIGMA_LOW_K: Final = 0.15
SIGMA_HIGH_K: Final = 0.6
# The σ draw's own stream, and a seed block disjoint from the suite's (5_200
# for a scenario, 6_200 for a matched nominal arm), so a run of this module
# never reuses a noise stream the suite already judged.
SIGMA_RNG_SEED: Final = 5_400
BASE_SEED: Final = 7_400
CONTROL_YAML: Final = suite_run.DEFAULT_SCENARIOS / "N-001.yaml"


def control_scenario(path: Path = CONTROL_YAML) -> Scenario:
    """The control scenario, which owns the seed count and the rate limit."""
    scenario = load_scenario(path)
    if not any(isinstance(c, FalseAlarmRate) for c in scenario.criteria):
        raise AssertionError(f"{path}: the control scenario must carry a false_alarm_rate")
    return scenario


def fuzzed_sigmas(count: int, *, rng_seed: int = SIGMA_RNG_SEED) -> list[float]:
    """`count` sensor σ, log-uniform over [SIGMA_LOW_K, SIGMA_HIGH_K]."""
    rng = np.random.default_rng(rng_seed)
    ratio = SIGMA_HIGH_K / SIGMA_LOW_K
    return [float(SIGMA_LOW_K * ratio**u) for u in rng.random(count)]


@dataclass(frozen=True, slots=True)
class SigmaTask:
    """One seed of the sweep, as it crosses into a worker process."""

    plant: PlantRun
    seed: int
    sigma_plant_k: float
    sigma_twin_k: float
    window_from_s: float
    window_to_s: float


@dataclass(frozen=True, slots=True)
class SigmaSeed:
    """What one seed measured, beside the run the evaluator judges."""

    seed: int
    sigma_plant_k: float
    sigma_twin_k: float
    episodes: int
    scored_days: float
    # The detector's own input, pooled over both channels of the scored steps:
    # standard when the twin was told the truth, inflated by
    # sigma_plant / sigma_twin when it was not. This is the quantity that makes
    # the rate below σ-invariant, so it is measured and not assumed.
    z_mean: float
    z_sd: float
    worst_score: float


@contextmanager
def declared_sigma(sigma_k: float) -> Iterator[None]:
    """Tell the twin the sensor σ for the duration, then put it back.

    The twin's assumed observation σ is module state read by the step
    (`api.observation_sigmas`, from `TWIN_SENSOR_SIGMA_OIL_K`/`_HS_K`), so a
    sweep sets it per seed rather than through the environment — a σ drawn per
    seed cannot come from a variable read at import. Restored on the way out
    because `jobs=1` runs in the caller's own process, and a σ left behind
    there is a σ every later caller silently inherits.
    """
    previous = api.observation_sigmas
    api.observation_sigmas = (sigma_k, sigma_k)
    try:
        yield
    finally:
        api.observation_sigmas = previous


@contextmanager
def _quiet_twin_log() -> Iterator[None]:
    """Silence the twin's per-alarm log for the sweep, then put it back.

    `jobs=1` runs in the caller's own process — pytest's — and the level used to
    be lowered and never restored, so every later test in the session lost its
    warnings (review of #114).
    """
    logger = logging.getLogger("twin")
    previous = logger.level
    logger.setLevel(logging.ERROR)
    try:
        yield
    finally:
        logger.setLevel(previous)


def _run_seed(task: SigmaTask) -> tuple[SigmaSeed, SeedRun]:
    """Post one noise realization through the shipped route at a given σ."""
    oil, hs = task.plant.measure(task.seed, sigma_k=task.sigma_plant_k)
    steps: list[Step] = []
    z: list[float] = []
    with _quiet_twin_log(), declared_sigma(task.sigma_twin_k), suite_run.twin_session() as store:
        suite_run.activate_nominal_fit(store)
        for step, answer in suite_run.step_responses(task.plant, oil, hs):
            steps.append(step)
            if (
                not step.scored
                or answer.sigma_residual_oil_k is None
                or answer.sigma_residual_hs_k is None
                or not task.window_from_s <= step.t <= task.window_to_s
            ):
                continue
            z.append(answer.residual_oil / answer.sigma_residual_oil_k)
            z.append(answer.residual_hs / answer.sigma_residual_hs_k)
    run = SeedRun(
        seed=task.seed,
        steps=tuple(steps),
        window_from_s=task.window_from_s,
        window_to_s=task.window_to_s,
        injected_at_s=None,
    )
    scored = [s for s in run.measured if s.scored]
    sample = np.array(z, dtype=np.float64)
    seed_report = SigmaSeed(
        seed=task.seed,
        sigma_plant_k=task.sigma_plant_k,
        sigma_twin_k=task.sigma_twin_k,
        episodes=run.episodes_opened(),
        scored_days=run.scored_span_s / DAY_S,
        z_mean=float(sample.mean()) if sample.size else 0.0,
        z_sd=float(sample.std(ddof=1)) if sample.size > 1 else 0.0,
        worst_score=max((s.score for s in scored), default=0.0),
    )
    return seed_report, run


@dataclass(frozen=True, slots=True)
class FuzzReport:
    """The sweep: the scenario's own verdict, and the σ behind each seed."""

    outcome: ScenarioOutcome
    seeds: tuple[SigmaSeed, ...]
    mismatch: float
    sigma_low_k: float
    sigma_high_k: float

    @property
    def episodes(self) -> int:
        return sum(s.episodes for s in self.seeds)

    @property
    def scored_days(self) -> float:
        return sum(s.scored_days for s in self.seeds)

    @property
    def rate_per_30_days(self) -> float | None:
        """Alarm episodes per 30 scored days, or None with under 30 pooled.

        Deliberately the same arithmetic as `twin.criteria`: the number the
        criterion decided on, not a second estimate of it.
        """
        for outcome in self.outcome.outcomes:
            if outcome.kind == "false_alarm_rate":
                rate = outcome.measured.get("rate_per_30_days")
                return None if rate is None else float(rate)
        return None

    def log_fields(self) -> dict[str, object]:
        return {
            "passed": self.outcome.passed,
            "mismatch": self.mismatch,
            "sigma_range_k": [self.sigma_low_k, self.sigma_high_k],
            "seeds": len(self.seeds),
            "episodes": self.episodes,
            "scored_days": round(self.scored_days, 3),
            "rate_per_30_days": self.rate_per_30_days,
            "z_sd_min": min((s.z_sd for s in self.seeds), default=0.0),
            "z_sd_max": max((s.z_sd for s in self.seeds), default=0.0),
            "worst_score": max((s.worst_score for s in self.seeds), default=0.0),
        }


def fuzz(
    *,
    scenario: Scenario | None = None,
    seeds: int | None = None,
    sigmas: Sequence[float] | None = None,
    mismatch: float = 1.0,
    warmup_s: float = suite_run.DEFAULT_WARMUP_S,
    base_seed: int = BASE_SEED,
    rng_seed: int = SIGMA_RNG_SEED,
    jobs: int = 1,
) -> FuzzReport:
    """Run the control scenario over `seeds` noise seeds, σ fuzzed per seed.

    `mismatch` is `σ_plant / σ_twin`: 1.0 declares the truth to the twin, which
    is the criterion, and anything else measures a deployment that did not.
    `sigmas` replaces the draw with a given list, which is how a test pins one
    σ and still runs this code path; by default `fuzzed_sigmas` draws one per
    seed. The plant trajectory is computed once and read by every seed — the
    plant is deterministic and only the sensors are not, which is what makes
    100 seeds of a simulated day affordable (`twin.suite_run`).
    """
    if mismatch <= 0.0:
        raise ValueError("mismatch must be positive")
    scenario = control_scenario() if scenario is None else scenario
    n_seeds = scenario.seeds if seeds is None else seeds
    drawn = fuzzed_sigmas(n_seeds, rng_seed=rng_seed) if sigmas is None else list(sigmas)
    if len(drawn) != n_seeds:
        raise ValueError(f"{len(drawn)} sigmas for {n_seeds} seeds")
    window = (warmup_s, warmup_s + scenario.timeline.duration_s)
    plant = host_plant.plant_run(window[1])
    tasks = [
        SigmaTask(
            plant=plant,
            seed=base_seed + index,
            sigma_plant_k=sigma,
            sigma_twin_k=sigma / mismatch,
            window_from_s=window[0],
            window_to_s=window[1],
        )
        for index, sigma in enumerate(drawn)
    ]
    results: list[tuple[SigmaSeed, SeedRun]] = []
    if jobs > 1 and len(tasks) > 1:
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            # In submission order, so the report reads the same whatever the
            # machine's core count.
            results.extend(pool.map(_run_seed, tasks))
    else:
        results.extend(_run_seed(task) for task in tasks)
    return FuzzReport(
        outcome=evaluate(scenario, [run for _, run in results]),
        seeds=tuple(seed for seed, _ in results),
        mismatch=mismatch,
        sigma_low_k=SIGMA_LOW_K,
        sigma_high_k=SIGMA_HIGH_K,
    )


# --- Mismatch on synthetic z -------------------------------------------------


def mismatch_rate_per_30_days(
    factor: float, *, samples: int = 1_000_000, rng_seed: int = 11
) -> float:
    """Alarm episodes per 30 simulated days when z is inflated by `factor`.

    Measured on synthetic z, exactly as protocol A of `alarm-4-3.md` §1 did and
    for the same reason: the detector's real input was measured to be N(0,1)
    and independent (`cusum-4-2.md`), which is the hypothesis Page's ARL is
    defined under, so a rate this rare costs a million samples here instead of
    thousands of simulated days of plant. A mis-declared σ changes nothing but
    the scale of that input, so `factor = σ_plant / σ_twin` is the whole effect.

    It walks `CusumState.advance` and `next_alarm` — the functions the route
    calls — and counts entries into an alarm, which is what the suite counts.
    """
    # The configuration the route is actually running, not a default pair: with
    # `TWIN_CUSUM_H` or `TWIN_ALARM_RELEASE` set, a default `CusumConfig` would
    # measure a detector nobody ships (review of #114).
    config = api.cusum_config
    alarm_config = api.alarm_config
    rng = np.random.default_rng(rng_seed)
    state, alarm, episodes = CusumState(), Alarm.none, 0
    done = 0
    while done < samples:
        chunk = min(250_000, samples - done)
        z = rng.normal(0.0, factor, (chunk, 2))
        for i in range(chunk):
            state = state.advance(z[i, 0], z[i, 1], config.k)
            nxt = next_alarm(alarm, state.score, alarm_config)
            episodes += nxt is not Alarm.none and alarm is Alarm.none
            alarm = nxt
        done += chunk
    # The cadence the plant posts at, not a hard-coded minute.
    samples_per_30_days = 30 * DAY_S / PROFILE_STEP_S
    return episodes / samples * samples_per_30_days


# --- Entry point -------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m twin.sigma_fuzz",
        description="Run N-001 with the sensor sigma fuzzed per seed (WBS 5.4).",
    )
    parser.add_argument("--seeds", type=int, help="noise seeds (default: the scenario's)")
    parser.add_argument(
        "--mismatch",
        type=float,
        default=1.0,
        help="sigma_plant / sigma_twin; 1.0 tells the twin the truth (default)",
    )
    parser.add_argument("--warmup-s", type=float, default=suite_run.DEFAULT_WARMUP_S)
    parser.add_argument("--base-seed", type=int, default=BASE_SEED)
    parser.add_argument("--rng-seed", type=int, default=SIGMA_RNG_SEED)
    parser.add_argument("--jobs", type=int, default=1, help="seeds in parallel")
    parser.add_argument("--json", type=Path, help="write the per-seed measurements here")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the sweep; exit 0 only if the scenario's criteria all passed.

    Same three codes as the suite runner (`twin.suite_run.main`): 1 is a rate
    above the limit, 2 is a sweep that could not be run at all.
    """
    args = _parser().parse_args(argv)
    try:
        report = fuzz(
            seeds=args.seeds,
            mismatch=args.mismatch,
            warmup_s=args.warmup_s,
            base_seed=args.base_seed,
            rng_seed=args.rng_seed,
            jobs=args.jobs,
        )
    except (*suite_run.RUN_ERRORS, ValueError) as error:
        # `ValueError` too: `--mismatch 0` and `--seeds 0` are a run that cannot
        # happen, and exit 1 is reserved for a measured failure (review of #114).
        print(f"sigma_fuzz: {error}", file=sys.stderr)
        return suite_run.EXIT_ERROR
    print(json.dumps(report.log_fields(), sort_keys=False))
    for outcome in report.outcome.outcomes:
        print(f"{'PASS' if outcome.passed else 'FAIL'} {outcome.kind}: {outcome.detail}")
    if args.json is not None:
        args.json.write_text(
            json.dumps(
                {
                    "summary": report.log_fields(),
                    "seeds": [asdict(seed) for seed in report.seeds],
                },
                indent=2,
                sort_keys=False,
            ),
            encoding="utf-8",
        )
    return suite_run.EXIT_OK if report.outcome.passed else suite_run.EXIT_FAILED


if __name__ == "__main__":  # pragma: no cover - entry point
    raise SystemExit(main())


__all__ = [
    "BASE_SEED",
    "CONTROL_YAML",
    "DEFAULT_DURATION_S",
    "SIGMA_HIGH_K",
    "SIGMA_LOW_K",
    "SIGMA_RNG_SEED",
    "FuzzReport",
    "SigmaSeed",
    "control_scenario",
    "declared_sigma",
    "fuzz",
    "fuzzed_sigmas",
    "main",
    "mismatch_rate_per_30_days",
]
