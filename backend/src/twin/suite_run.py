"""Headless runner for the system suite of spec §9 (WBS 5.2).

Drives each scenario of `suite/scenarios/*.yaml` from end to end, writes one
structured line per scenario and per criterion, and exits non-zero unless every
scenario met every metric. `suite/run_suite.py` is the entry point the plan
names; everything it does is here, where ruff, `mypy --strict` and pytest reach
it.

Three things this runner had to decide, none of which the YAML says:

**1. Who plays the plant.** Two drivers, one evaluator
(`twin.criteria`), because the twin's own record is what is judged either way:

* `host` — the firmware's plant compiled for this machine
  (`twin.host_plant`, the same C++ the ESP32 runs) feeding the shipped
  `POST /twin/step`. One trajectory per scenario, then one noise seed per run.
* `recorded` — judge a run already in a store, which is how the Wokwi leg is
  measured: the ESP32 posts to a backend with `TWIN_STATE_DB` set, and this
  reads the session back afterwards.

The ESP32 cannot stand in for the host driver, and that is a measurement, not a
preference. The suite is 191 simulated days (`suite/README.md`); at the
firmware's 60x compression that is ~76 h of wall clock, and the sensor seed is
fixed at build time (`sensors::kDefaultSeed`), so the 20 and 100 seeds the
scenarios ask for would need as many firmware builds. Through the host driver
the same 191 days cost ~0.8 ms per step (measured), which is why the default
runs the whole suite in minutes.

**2. When the fault lands.** Spec §9 injects at t = 6 h, but the detector
scores nothing for the first 5·τ_o ≈ 12.5 h of a session (the settling grace of
4.2), so a fault injected at 6 h of a fresh session is invisible *by
construction* and every detection criterion would fail for a reason that has
nothing to do with detection. The runner therefore conditions the plant for one
simulated day before the scenario starts and injects at `warmup + inject_at_s`.
A whole day, not just the 12.5 h: the daily load profile is phase-locked to
plant time and the delay depends strongly on the hour the fault lands (22 min
at 18 h against 213 min at 06 h, `docs/validation/alarm-4-3.md` §3), so the
warm-up has to be a whole number of days or the scenario's "6 h" would mean a
different hour of the day. Nothing in the warm-up is evidence — see
`twin.criteria`.

**3. Which twin.** `activate_nominal_fit` activates the nameplate parameters
with a zero covariance instead of running `POST /twin/identify` per seed. That
is the convention every published measurement of Fase 4 was made under
(`alarm-4-3.md` protocol B, `diagnosis-4-4.md`): the band is then the sensor
sigma alone, σ_r = 0.3001 K, and the residual carries the fault with no
identification error on top. It also makes the suite's numbers comparable with
those notes instead of with a fit that differs per seed. The direction of the
bias is known and written down: a real fit gives a wider band, so a real
deployment alarms *no earlier* than this suite says. Running the trial per seed
is an open item on the #94.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final, Literal

import numpy as np

import twin.api as api
from twin import host_plant, life, metrics
from twin.alarm import Alarm
from twin.criteria import DAY_S, ScenarioOutcome, SeedRun, Step, evaluate
from twin.host_plant import FloatArray, PlantRun
from twin.known_failures import compare, load_known_failures
from twin.model import NOMINAL
from twin.scenario import FaultEffect, LifeRatio, Scenario, ScenarioError, load_suite
from twin.storage import MEMORY, TwinStore

# One simulated day of conditioning before the scenario's own timeline, so the
# fault lands past the detector's settling grace at the hour of day spec §9
# names. See the module docstring.
DEFAULT_WARMUP_S: Final = DAY_S
# Noise seeds are `BASE_SEED + i`, the same set for every scenario: the
# trajectories differ, so the streams are independent across scenarios anyway,
# and a fixed base makes a failing seed reproducible by number alone.
DEFAULT_BASE_SEED: Final = 5_200
# Where the seeds of a matched nominal arm start, far enough from the
# scenario's own block that the two never overlap.
NOMINAL_ARM_SEED_OFFSET: Final = 1_000
SUITE_SESSION: Final = "suite"

EXIT_OK: Final = 0
EXIT_FAILED: Final = 1
EXIT_ERROR: Final = 2

# What "the suite could not be run at all" is made of, which is exit code 2 and
# never 1. `CalledProcessError` and `BrokenProcessPool` are the two that were
# missing and that matter most: a firmware checkout the C++ compiler refuses
# raises the first (it is a `SubprocessError`, not an `OSError`), a worker the
# kernel killed raises the second, and both used to surface as "the detector
# failed a metric" — the one distinction the nightly job of 5.5 needs. A
# missing dependency is not in this list: it is caught where it can happen, so
# that a broken import inside the twin still raises instead of reading as "the
# environment could not run this".
RUN_ERRORS: Final = (
    ScenarioError,
    AssertionError,
    OSError,
    subprocess.SubprocessError,
    BrokenProcessPool,
    # A recording this run cannot read is a run that could not happen, not a
    # metric that failed; `sqlite3.Error` is not an `OSError` (review of #111).
    sqlite3.Error,
)

Driver = Literal["host", "recorded"]

_REPO: Final = Path(__file__).resolve().parents[3]
DEFAULT_SCENARIOS: Final = _REPO / "suite" / "scenarios"


@dataclass(frozen=True, slots=True)
class SeedReport:
    """What one seed did, for the structured log; the verdict is in `twin.criteria`."""

    seed: int
    steps: int
    scored_steps: int
    alarm_episodes: int
    first_alarm_s: float | None
    worst_alarm: str
    life_consumed_h: float


@dataclass(frozen=True, slots=True)
class ScenarioResult:
    outcome: ScenarioOutcome
    seeds: tuple[SeedReport, ...]
    # The runs themselves, because the metrics of 5.3 sweep the CUSUM
    # statistic over them and `SeedReport` is only what the log prints.
    runs: tuple[SeedRun, ...]
    # Healthy-plant runs as long as this scenario's decision window, when that
    # window is longer than a control run of the suite (only F-003, which
    # decides over 30 days against N-001's 24 h). Without them the nominal arm
    # of the ROC would have to be resampled out of short runs, which assumes
    # the accumulator carries nothing across a day boundary — and it does.
    # Empty whenever the control runs already cover the window.
    nominal_runs: tuple[SeedRun, ...]
    injected_at_s: float | None
    window_s: tuple[float, float]
    baseline_life_h: float | None
    wall_s: float


def _report(run: SeedRun) -> SeedReport:
    window = run.measured
    scored = [s for s in window if s.scored]
    alarmed = [s for s in window if s.alarm is not Alarm.none]
    worst = Alarm.none
    if alarmed:
        worst = Alarm.critical if any(s.alarm is Alarm.critical for s in alarmed) else Alarm.warning
    return SeedReport(
        seed=run.seed,
        steps=len(window),
        scored_steps=len(scored),
        alarm_episodes=run.episodes_opened(),
        first_alarm_s=alarmed[0].t if alarmed else None,
        worst_alarm=str(worst),
        life_consumed_h=(window[-1].life_consumed_h - window[0].life_consumed_h) if window else 0.0,
    )


# --- The twin side -----------------------------------------------------------


@contextmanager
def twin_session(db: Path | str = MEMORY) -> Iterator[TwinStore]:
    """A store the shipped route writes to, swapped in for the duration.

    `twin.api.store` is module state, as it is for the tests: the runner is a
    client of the same route the ESP32 posts to, not a second implementation of
    it, so it swaps the store rather than reimplementing the step.
    """
    store = TwinStore(db)
    previous = api.store
    api.store = store
    try:
        yield store
    finally:
        api.store = previous
        store.close()


def activate_nominal_fit(store: TwinStore, session: str = SUITE_SESSION) -> int:
    """Make the session detection-eligible with the nameplate parameters.

    A trial row marked `succeeded` is what qualifies and activates a model
    (`TwinStore.update_trial`), so this is the shipped activation path with the
    fit itself stood in for — see point 3 of the module docstring for why the
    covariance is zero and what it costs.
    """
    trial, _ = store.begin_trial(session, 0, time.time_ns(), 10**12)
    values: dict[str, float | str] = {
        "status": "succeeded",
        # A fit of the nominal plant: the RMS the injected sensor noise leaves
        # and a condition number inside the 1e8 ceiling of Gate 3 → 4.
        "rms_k": host_plant.SENSOR_SIGMA_K,
        "condition_jtj": 4e6,
        "covariance_json": json.dumps(np.zeros((4, 4)).tolist()),
    }
    for name in ("tau_o_s", "tau_w_s", "dtheta_or_k", "dtheta_hr_k"):
        values[name] = getattr(NOMINAL, name)
        values[f"ci95_{name}"] = 1.0
    store.update_trial(trial, **values)
    return trial


def step_responses(
    run: PlantRun,
    oil_meas_k: FloatArray,
    hs_meas_k: FloatArray,
    session: str = SUITE_SESSION,
) -> Iterator[tuple[Step, api.StepResponse]]:
    """Post a whole trajectory to `POST /twin/step`, yielding both readings of it.

    `Step` is what the criteria judge; the response beside it is the whole
    answer, for a caller that needs a field the criteria never look at — the
    sigma fuzzing of 5.4 reads the residual and its sigma to measure the
    detector's own input. Everything else wants the list, which is `post_run`.

    `I_load_before` is not sent: the harness prints the load the plant drew at
    each sample and the profile is continuous between its 60 s knots, so the
    two are the same value except on the sample where an injected load scale
    steps (F-005). That is the same approximation the 4.3 and 4.4 batteries
    measured under.
    """
    zero_c = api.ZERO_CELSIUS_K
    for i in range(run.t_s.size):
        answer = api.twin_step(
            api.StepRequest(
                t=float(run.t_s[i]),
                I_load=float(run.k_load[i]),
                theta_amb=run.theta_amb_k - zero_c,
                theta_oil_meas=float(oil_meas_k[i]) - zero_c,
                theta_hs_meas=float(hs_meas_k[i]) - zero_c,
                session_id=session,
            )
        )
        yield (
            Step(
                t=float(run.t_s[i]),
                k_load=float(run.k_load[i]),
                alarm=answer.alarm,
                hypothesis=answer.fault_hypothesis,
                life_consumed_h=answer.life_consumed_h,
                scored=answer.detection_eligible,
                score=max(answer.cusum_pos, answer.cusum_neg),
            ),
            answer,
        )


def post_run(
    run: PlantRun,
    oil_meas_k: FloatArray,
    hs_meas_k: FloatArray,
    session: str = SUITE_SESSION,
) -> list[Step]:
    """The steps of a whole trajectory posted to `POST /twin/step`."""
    return [step for step, _ in step_responses(run, oil_meas_k, hs_meas_k, session)]


# --- The plant side ----------------------------------------------------------


def _host_fault(effect: FaultEffect, since_s: float) -> host_plant.Fault | None:
    """The scenario's effect as the host harness takes it, or None for a plant it leaves alone.

    `bias_hotspot_k` is deliberately dropped here: F-004 never reaches the
    plant's ODE (`fault_inject.h` says the same thing), it is an argument of
    `PlantRun.measure`, and a plant run built for it must stay nominal.
    """
    fault = host_plant.Fault(
        since_s=since_s,
        mul_tau_o=effect.mul_tau_o,
        mul_dtheta_or=effect.mul_dtheta_or,
        mul_dtheta_hr=effect.mul_dtheta_hr,
        drift_dtheta_or_k_per_day=effect.drift_dtheta_or_k_per_day,
        k_scale=effect.k_scale,
    )
    return None if fault == host_plant.Fault(since_s=since_s) else fault


def _baseline_life_h(duration_s: float, window: tuple[float, float]) -> float:
    """Life the twin integrates over the nominal daily profile across `window`.

    The baseline `LifeRatio` names (`nominal_profile`). Computed, not sampled:
    the twin's life integral reads the reported load and the ambient only, so
    it does not depend on the sensor noise, and posting the plant's own
    temperatures as the measurement changes nothing in it.
    """
    nominal = host_plant.plant_run(duration_s)
    with twin_session() as store:
        activate_nominal_fit(store)
        steps = post_run(nominal, nominal.theta_oil_k, nominal.theta_hs_k)
    inside = [s for s in steps if window[0] <= s.t <= window[1]]
    if len(inside) < 2:
        return 0.0
    return inside[-1].life_consumed_h - inside[0].life_consumed_h


def _nominal_arm(duration_s: float, seeds: int, base_seed: int, warmup_s: float) -> list[SeedRun]:
    """`seeds` healthy-plant runs of `duration_s`, for a ROC's nominal arm.

    Same plant, same warm-up and same route as a scenario run, with no fault
    and no bias: what differs between the seeds is the sensor noise alone. One
    trajectory serves every seed, as everywhere else in this runner.
    """
    plant = host_plant.plant_run(warmup_s + duration_s)
    arm: list[SeedRun] = []
    for index in range(seeds):
        seed = base_seed + index
        oil, hs = plant.measure(seed)
        with twin_session() as store:
            activate_nominal_fit(store)
            steps = post_run(plant, oil, hs)
        arm.append(
            SeedRun(
                seed=seed,
                steps=tuple(steps),
                window_from_s=warmup_s,
                window_to_s=warmup_s + duration_s,
                injected_at_s=None,
            )
        )
    return arm


def run_scenario_host(
    scenario: Scenario,
    *,
    seeds: int | None = None,
    warmup_s: float = DEFAULT_WARMUP_S,
    base_seed: int = DEFAULT_BASE_SEED,
    control_duration_s: float | None = None,
    nominal_arm_seeds: int | None = None,
) -> ScenarioResult:
    """Run one scenario against the firmware's plant and judge it.

    The trajectory is computed once and read by every seed, because the plant
    is deterministic and only the sensors are not — which is what makes 100
    seeds of N-001 affordable.

    `control_duration_s` is how long one run of the control scenario is. When
    this scenario decides over a longer window than that, a nominal arm of the
    window's own length is run here (`nominal_arm_seeds`, as many seeds as the
    scenario by default), so the ROC of 5.3 can compare like with like instead
    of resampling short runs.
    """
    started = time.perf_counter()
    window = (warmup_s, warmup_s + scenario.timeline.duration_s)
    duration_s = window[1]
    injected_at_s = (
        None if scenario.timeline.inject_at_s is None else warmup_s + scenario.timeline.inject_at_s
    )
    effect = None if scenario.fault is None else scenario.fault.effect
    fault = None if effect is None or injected_at_s is None else _host_fault(effect, injected_at_s)
    plant = (
        host_plant.plant_run(duration_s)
        if fault is None
        else host_plant.fault_plant_run(duration_s, fault)
    )
    bias_hs_k = 0.0 if effect is None else effect.bias_hotspot_k
    n_seeds = scenario.seeds if seeds is None else min(scenario.seeds, seeds)

    runs: list[SeedRun] = []
    for index in range(n_seeds):
        seed = base_seed + index
        oil, hs = plant.measure(
            seed,
            bias_hs_k=bias_hs_k,
            bias_since_s=0.0 if injected_at_s is None else injected_at_s,
        )
        with twin_session() as store:
            activate_nominal_fit(store)
            steps = post_run(plant, oil, hs)
        runs.append(
            SeedRun(
                seed=seed,
                steps=tuple(steps),
                window_from_s=window[0],
                window_to_s=window[1],
                injected_at_s=injected_at_s,
            )
        )
    baseline = (
        _baseline_life_h(duration_s, window)
        if any(isinstance(c, LifeRatio) for c in scenario.criteria)
        else None
    )
    exposure, _ = metrics.exposure_s(scenario)
    arm: list[SeedRun] = []
    if control_duration_s is not None and exposure > control_duration_s:
        arm = _nominal_arm(
            exposure,
            n_seeds if nominal_arm_seeds is None else nominal_arm_seeds,
            # Its own seed block, so a nominal arm never shares a noise stream
            # with the faulted run it is compared against.
            base_seed + NOMINAL_ARM_SEED_OFFSET,
            warmup_s,
        )
    return ScenarioResult(
        outcome=evaluate(scenario, runs, baseline),
        seeds=tuple(_report(run) for run in runs),
        runs=tuple(runs),
        nominal_runs=tuple(arm),
        injected_at_s=injected_at_s,
        window_s=window,
        baseline_life_h=baseline,
        wall_s=time.perf_counter() - started,
    )


def run_scenario_recorded(
    scenario: Scenario,
    db: Path,
    *,
    session: str = api.DEFAULT_SESSION,
    warmup_s: float = DEFAULT_WARMUP_S,
) -> ScenarioResult:
    """Judge a scenario from a run already recorded in `db`.

    This is how the Wokwi leg is measured: the ESP32 posts to a backend started
    with `TWIN_STATE_DB`, and the session it wrote is read back here and put
    through the same evaluator as a host run. The plant's own clock starts at
    zero on boot, so the window is placed exactly as the host driver places it;
    a recording made without the warm-up is judged with `--warmup-s 0`.
    """
    started = time.perf_counter()
    window = (warmup_s, warmup_s + scenario.timeline.duration_s)
    injected_at_s = (
        None if scenario.timeline.inject_at_s is None else warmup_s + scenario.timeline.inject_at_s
    )
    # Read-only: the recording is the evidence this run is judged from, and
    # opening it for writing created it on a typo and migrated it in place.
    with TwinStore(db, read_only=True) as store:
        recorded = store.recorded_episode(session)
    if not recorded:
        raise ScenarioError(f"{db}: session {session!r} has no step logged")
    steps = tuple(
        Step(
            t=row.t,
            k_load=row.I_load,
            alarm=row.alarm,
            hypothesis=row.hypothesis,
            life_consumed_h=row.life_consumed_s / life.SECONDS_PER_HOUR,
            scored=row.scored,
            score=row.score,
        )
        for row in recorded
    )
    # One recording is one seed: the firmware's sensor seed is fixed at build
    # time, so a frequency criterion over it is reported as unmeasured rather
    # than computed off a single stream (see `twin.criteria.evaluate`).
    run = SeedRun(
        seed=0,
        steps=steps,
        window_from_s=window[0],
        window_to_s=window[1],
        injected_at_s=injected_at_s,
    )
    baseline = (
        _baseline_life_h(window[1], window)
        if any(isinstance(c, LifeRatio) for c in scenario.criteria)
        else None
    )
    return ScenarioResult(
        outcome=evaluate(scenario, [run], baseline),
        seeds=(_report(run),),
        runs=(run,),
        nominal_runs=(),
        injected_at_s=injected_at_s,
        window_s=window,
        baseline_life_h=baseline,
        wall_s=time.perf_counter() - started,
    )


# --- The run -----------------------------------------------------------------


class _Log:
    """The structured log: one JSON object per line, to a file and/or stderr.

    Lines, not a document, so a run that is killed halfway still leaves the
    scenarios it finished — a 30-day scenario is minutes of wall clock, and the
    nightly job of 5.5 has to be able to say where it stopped.
    """

    def __init__(self, path: Path | None, echo: bool) -> None:
        self._file = None if path is None else path.open("w", encoding="utf-8")
        self._echo = echo

    def write(self, event: str, **fields: object) -> None:
        line = json.dumps({"event": event, **fields}, allow_nan=False, sort_keys=False)
        if self._file is not None:
            self._file.write(line + "\n")
            self._file.flush()
        if self._echo:
            print(line, file=sys.stderr, flush=True)

    def close(self) -> None:
        if self._file is not None:
            self._file.close()


def _log_result(log: _Log, result: ScenarioResult) -> None:
    outcome = result.outcome
    log.write(
        "scenario",
        id=outcome.id,
        name=outcome.name,
        passed=outcome.passed,
        seeds_run=outcome.seeds_run,
        seeds_required=outcome.seeds_required,
        simulated_days=round(outcome.simulated_days, 3),
        window_s=list(result.window_s),
        injected_at_s=result.injected_at_s,
        baseline_life_h=result.baseline_life_h,
        # The matched nominal arm of 5.3 is simulated time this scenario spent
        # and `simulated_days` does not count, because it is not the scenario.
        nominal_arm_runs=len(result.nominal_runs),
        nominal_arm_days=round(
            sum(r.window_to_s - r.window_from_s for r in result.nominal_runs) / DAY_S, 3
        ),
        wall_s=round(result.wall_s, 2),
        seeds=[asdict(seed) for seed in result.seeds],
    )
    for criterion in outcome.outcomes:
        log.write(
            "criterion",
            id=outcome.id,
            kind=criterion.kind,
            passed=criterion.passed,
            detail=criterion.detail,
            measured=criterion.measured,
        )


def _write_metrics(
    log: _Log,
    scenarios: Sequence[Scenario],
    results: Sequence[ScenarioResult],
    directory: Path,
) -> None:
    """Quantify the detector over what the run produced (WBS 5.3).

    Separate from the verdict on purpose: the metrics are a measurement of the
    detector and never decide the exit code, which belongs to the criteria of
    spec §9 alone. A run of a subset of the suite still gets its numbers; the
    ones it cannot measure — an AUC with no control scenario in the run — come
    out null with a reason, from `twin.metrics`.
    """
    by_id = {s.id: s for s in scenarios}
    runs: dict[str, tuple[Scenario, Sequence[SeedRun]]] = {
        r.outcome.id: (by_id[r.outcome.id], r.runs) for r in results if r.outcome.id in by_id
    }
    arms = {r.outcome.id: r.nominal_runs for r in results if r.nominal_runs}
    report = metrics.suite_metrics(runs, matched=arms)
    written = metrics.write_csv(report, directory) + metrics.plot(report, directory)
    log.write(
        "metrics",
        directory=str(directory),
        files=[written_path.name for written_path in written],
        **metrics.log_fields(report),
    )
    for line in metrics.summary_lines(report):
        print(line)


@dataclass(frozen=True, slots=True)
class _HostTask:
    """One scenario's arguments, as they cross into a worker process."""

    scenario: Scenario
    seeds: int | None
    warmup_s: float
    base_seed: int
    twin_log: bool
    control_duration_s: float | None
    nominal_arm_seeds: int | None


def _host_worker(task: _HostTask) -> ScenarioResult:
    """ProcessPoolExecutor entry point: one scenario per process.

    Per scenario and not per seed, because the plant trajectory is shared by
    every seed of a scenario and is the expensive part of the run.

    The twin's log level is set here and not only in `main`: a worker inherits
    it under `fork`, but not under every start method a future Python may
    default to, and the difference would be hundreds of lines on stderr.
    """
    _twin_log_level(task.twin_log)
    return run_scenario_host(
        task.scenario,
        seeds=task.seeds,
        warmup_s=task.warmup_s,
        base_seed=task.base_seed,
        control_duration_s=task.control_duration_s,
        nominal_arm_seeds=task.nominal_arm_seeds,
    )


def _twin_log_level(twin_log: bool) -> None:
    """Quiet the twin's own log unless it was asked for.

    The twin logs every alarm transition it answers (DoD of 4.3). Over 100
    seeds of a scenario that is hundreds of lines interleaved with the suite's
    own log on the same stream, and what the suite needs from them — the first
    alarm of each seed — is in the `scenario` line.
    """
    if not twin_log:
        logging.getLogger("twin").setLevel(logging.ERROR)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_suite.py",
        description="Run the system suite of spec §9 and report whether every scenario passed.",
    )
    parser.add_argument(
        "--scenarios",
        type=Path,
        default=DEFAULT_SCENARIOS,
        help="directory of scenario YAMLs (default: suite/scenarios)",
    )
    parser.add_argument(
        "--scenario",
        action="append",
        dest="only",
        metavar="ID",
        help="run only this scenario; repeatable",
    )
    parser.add_argument(
        "--driver",
        choices=("host", "recorded"),
        default="host",
        help="host: the firmware's plant on this machine; recorded: judge a logged run",
    )
    parser.add_argument("--db", type=Path, help="store of a recorded run (--driver recorded)")
    parser.add_argument(
        "--session",
        default=api.DEFAULT_SESSION,
        help=f"session of the recorded run (default: {api.DEFAULT_SESSION})",
    )
    parser.add_argument(
        "--seeds",
        type=int,
        help="cap the noise seeds per scenario; a frequency criterion then fails as unmeasured",
    )
    parser.add_argument(
        "--warmup-s",
        type=float,
        default=DEFAULT_WARMUP_S,
        help="simulated conditioning before the scenario's timeline (default: one day)",
    )
    parser.add_argument("--base-seed", type=int, default=DEFAULT_BASE_SEED)
    parser.add_argument(
        "--jobs",
        type=int,
        # `os.cpu_count()` and not `os.sched_getaffinity`, which exists only on
        # Linux and broke even `--help` elsewhere (review of #111).
        default=min(os.cpu_count() or 1, 6),
        help="scenarios in parallel (host driver)",
    )
    parser.add_argument(
        "--nominal-arm-seeds",
        type=int,
        help=(
            "seeds of the nominal arm run for a scenario whose decision window is longer "
            "than a control run (default: as many as the scenario)"
        ),
    )
    parser.add_argument(
        "--metrics-dir",
        type=Path,
        help="write the CSV and PNG metrics of 5.3 to this directory",
    )
    parser.add_argument(
        "--known-failures",
        type=Path,
        metavar="FILE",
        help=(
            "tolerate exactly the failures this baseline lists (suite/known-failures.yaml); "
            "a new failure or a tolerated one that now passes still exits 1"
        ),
    )
    parser.add_argument("--log", type=Path, help="write the structured log to this file")
    parser.add_argument(
        "--quiet", action="store_true", help="do not echo the structured log to stderr"
    )
    parser.add_argument(
        "--twin-log",
        action="store_true",
        help="keep the twin's own structured log (one line per alarm transition, per seed)",
    )
    return parser


def _selected(scenarios: Sequence[Scenario], only: Sequence[str] | None) -> list[Scenario]:
    if not only:
        return list(scenarios)
    wanted = set(only)
    chosen = [s for s in scenarios if s.id in wanted]
    missing = wanted - {s.id for s in chosen}
    if missing:
        raise ScenarioError(f"no such scenario: {sorted(missing)}")
    return chosen


def main(argv: Sequence[str] | None = None) -> int:
    """Run the suite; return the process exit code.

    `0` only when every scenario met every criterion — which is what the DoD of
    5.2 asks of the exit code. `1` means the suite ran and something failed the
    metric, `2` that it could not be run at all (a scenario that does not load,
    a missing recording, no compiler for the plant, a worker the kernel killed,
    a `--metrics-dir` with no matplotlib to write it, which is turned into one
    of them where it happens). The two are different
    because a nightly job has to tell a red detector from a broken checkout —
    see `RUN_ERRORS`, which is the list of the second kind.

    `--known-failures` changes what `0` means, and only that: with a baseline,
    `0` is "exactly the failures that file lists, no more and no fewer". A new
    failure and a tolerated one that started passing both still exit `1`. See
    `twin.known_failures` for why the nightly job of 5.5 needs it.
    """
    args = _parser().parse_args(argv)
    _twin_log_level(args.twin_log)
    started = time.perf_counter()
    log = _Log(None, echo=not args.quiet)
    try:
        # Inside the `try`, like everything else that can fail before a scenario
        # runs: a `--log` under a directory that does not exist used to leave a
        # traceback and exit 1, the code reserved for "a criterion failed"
        # (review of #111, and `make suite` in a fresh clone, review of #117).
        if args.log is not None:
            log = _Log(args.log, echo=not args.quiet)
        if args.seeds is not None and args.seeds < 1:
            raise ScenarioError("--seeds has to be at least 1")
        if args.jobs < 1:
            raise ScenarioError("--jobs has to be at least 1")
        scenarios = _selected(load_suite(args.scenarios), args.only)
        # Before the run, not after it: a baseline with a typo in it must not
        # cost eleven minutes of simulation to find out.
        baseline = None if args.known_failures is None else load_known_failures(args.known_failures)
        if args.driver == "recorded" and args.db is None:
            raise ScenarioError("--driver recorded needs --db")
        if args.driver == "recorded" and len(scenarios) != 1:
            # One recording is one run of one scenario; judging six against it
            # would report five scenarios nobody ran.
            raise ScenarioError("--driver recorded needs exactly one --scenario")
        log.write(
            "suite_start",
            driver=args.driver,
            scenarios=[s.id for s in scenarios],
            warmup_s=args.warmup_s,
            base_seed=args.base_seed,
            seeds_cap=args.seeds,
            jobs=args.jobs if args.driver == "host" else 1,
        )
        results: list[ScenarioResult] = []
        if args.driver == "recorded":
            results.append(
                run_scenario_recorded(
                    scenarios[0], args.db, session=args.session, warmup_s=args.warmup_s
                )
            )
            _log_result(log, results[0])
        else:
            # How long one control run is: the window a nominal arm has to
            # beat before the metrics would have to resample it. Unknown when
            # the control scenario is not part of this run, and then no arm is
            # built — the metrics say so instead of inventing one.
            # Only when the metrics are asked for: the arm exists for the ROC of
            # 5.3 and nothing else reads it, and for F-003 it is five 30-day
            # runs on the critical path of a plain `run_suite.py` (review of #112).
            control_duration_s = (
                next((s.timeline.duration_s for s in scenarios if s.id == metrics.CONTROL_ID), None)
                if args.metrics_dir is not None
                else None
            )
            tasks = [
                _HostTask(
                    scenario=s,
                    seeds=args.seeds,
                    warmup_s=args.warmup_s,
                    base_seed=args.base_seed,
                    twin_log=args.twin_log,
                    control_duration_s=control_duration_s,
                    nominal_arm_seeds=args.nominal_arm_seeds,
                )
                for s in scenarios
            ]
            if args.jobs > 1 and len(tasks) > 1:
                with ProcessPoolExecutor(max_workers=args.jobs) as pool:
                    # In submission order, not completion order: the log should
                    # read the same way whatever the machine's core count.
                    for result in pool.map(_host_worker, tasks):
                        results.append(result)
                        _log_result(log, result)
            else:
                for task in tasks:
                    result = _host_worker(task)
                    results.append(result)
                    _log_result(log, result)
    except RUN_ERRORS as error:
        log.write("suite_error", error=str(error))
        print(f"run_suite: {error}", file=sys.stderr)
        log.close()
        return EXIT_ERROR
    failed = [r.outcome.id for r in results if not r.outcome.passed]
    verdict = None if baseline is None else compare(baseline, [r.outcome for r in results])
    log.write(
        "suite",
        passed=not failed,
        scenarios=len(results),
        failed=failed,
        simulated_days=round(sum(r.outcome.simulated_days for r in results), 2),
        wall_s=round(time.perf_counter() - started, 2),
    )
    if verdict is not None:
        log.write(
            "known_failures",
            baseline=str(args.known_failures),
            passed=verdict.passed,
            tolerated=list(verdict.tolerated),
            regressions=list(verdict.regressions),
            stale=list(verdict.stale),
            worsened=list(verdict.worsened),
            not_exercised=list(verdict.not_exercised),
        )
    for result in results:
        mark = "PASS" if result.outcome.passed else "FAIL"
        print(f"{mark} {result.outcome.id} {result.outcome.name}")
        for criterion in result.outcome.outcomes:
            prefix = "ok " if criterion.passed else "no "
            print(f"     {prefix} {criterion.kind}: {criterion.detail}")
    # After the verdict was logged and printed, never in its place: a
    # `--metrics-dir` that cannot be written is still exit code 2 ("the run did
    # not produce what it was asked for"), but the measured PASS/FAIL has to
    # reach the log and the terminal first (review of #112 and #114).
    if args.metrics_dir is not None:
        try:
            _write_metrics(log, scenarios, results, args.metrics_dir)
        except ImportError as error:
            name = error.name or ""
            detail = (
                f"--metrics-dir needs matplotlib: {error}"
                if "matplotlib" in name
                else f"--metrics-dir could not be written: {error}"
            )
            log.write("suite_error", error=detail)
            print(f"run_suite: {detail}", file=sys.stderr)
            log.close()
            return EXIT_ERROR
        except RUN_ERRORS as error:
            log.write("suite_error", error=str(error))
            print(f"run_suite: {error}", file=sys.stderr)
            log.close()
            return EXIT_ERROR
    log.close()
    if verdict is None:
        return EXIT_FAILED if failed else EXIT_OK
    # The baseline changes the exit code and nothing else: every failure above
    # was printed in full, whether it is tolerated or not.
    print(f"known failures ({args.known_failures}): {verdict.summary()}")
    for key in verdict.tolerated:
        print(f"     tolerated {key}")
    for key in verdict.regressions:
        print(f"     NEW       {key} - not in the baseline", file=sys.stderr)
    for key in verdict.worsened:
        print(f"     WORSE     {key}", file=sys.stderr)
    for key in verdict.stale:
        print(f"     FIXED     {key} - remove it from the baseline", file=sys.stderr)
    return EXIT_OK if verdict.passed else EXIT_FAILED


if __name__ == "__main__":  # pragma: no cover - module entry point
    raise SystemExit(main())
