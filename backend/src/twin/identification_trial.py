"""Run the identification trial on the plant and fit its window (tarefa 3.5, spec §7).

``POST /twin/identify`` is one long call: it tells the ESP32 to start the
step + PRBS trial (``trial_signal::Profile`` in the firmware), waits for the
plant to report it done, waits for the last sample of the trial to reach the
twin through ``/twin/step``, reads that window back from SQLite and fits it.

The plant is never driven from here beyond start/status/cancel: samples keep
flowing over ``/twin/step`` exactly as outside a trial, so the online twin and
its residual stay live for the whole ~41 min of wall clock the trial takes.
The window bounds come from the plant's own simulated clock (``t_start_s`` and
``t_end_s`` in its status), never from the server's clock.

Each run is a row of the ``trials`` table, written before every refusal so the
reason survives the response that reported it; the table's partial unique
index keeps one active trial per session even across backend processes.
"""

import asyncio
import json
import logging
import math
import multiprocessing
import os
import time
import urllib.error
import urllib.request
from collections.abc import Awaitable, Callable
from concurrent.futures import BrokenExecutor, ProcessPoolExecutor
from dataclasses import dataclass
from typing import Literal, NoReturn, Protocol
from urllib.parse import urlsplit

import numpy as np
from pydantic import BaseModel, ConfigDict, ValidationError

from twin.identify import (
    THERMAL_PARAMETER_NAMES,
    FitResult,
    IdentificationWindow,
    InsufficientExcitation,
    InvalidFit,
    fit,
)
from twin.model import NOMINAL
from twin.storage import (
    ACTIVE_TRIAL_STATUSES,
    Sample,
    StaleState,
    StoreBusy,
    TrialConflict,
    TrialValue,
    TwinState,
    TwinStore,
)
from twin.uncertainty import checked_covariance

log = logging.getLogger("twin.identify")

# Spacing of the plant's samples in simulated time: firmware/src/trial_signal.h
# kSamplePeriodS (kPlantDtS x kPlantTimeCompression). Every trial transition
# lands on this grid, so a window is complete only if it has every point.
SAMPLE_PERIOD_S = 60.0
# The firmware serializes I_load and I_load_before from the same float, so a
# held interval repeats the number exactly; the slack only absorbs JSON
# round-tripping, far under the 0.15 PRBS amplitude it has to tell apart.
HOLD_TOLERANCE = 1e-9

# Firmware default (trial_signal::kDefaultSeed). The PRBS is a 16-bit LFSR:
# zero is its lock-up state, hence 1..65535.
DEFAULT_SEED = 0xACE1
MAX_SEED = 0xFFFF

# The trial is 147 600 s simulated, 2460 s of wall clock at 60x; the rest of
# the budget covers the wait for the next 60 s boundary, draining the last
# samples and a 20-35 s fit of the 2461-sample window (longer at high tau_o).
DEFAULT_DEADLINE_S = 3000.0
DEFAULT_POLL_S = 5.0
# A trial row whose heartbeat is older than this has lost its orchestrator (a
# backend restart). Several polls plus a full round of plant retries, so a
# live run never looks dead to a second request.
DEFAULT_LEASE_S = 120.0

# Per call to the plant. Start, status and cancel are tiny JSON exchanges with
# the ESP32 on the local network; the retries cover a WebServer task busy
# with the panel. Retrying a start is safe because the plant answers a repeat
# of the active trial_id without restarting it.
PLANT_TIMEOUT_S = 5.0
PLANT_ATTEMPTS = 3
# Status bodies are ~150 bytes; reading a bounded amount keeps a misconfigured
# TWIN_PLANT_URL pointing at a large page from being slurped into memory.
PLANT_MAX_BODY = 4096

# identify.fit's own minimum (2*N - 6 >= 2 degrees of freedom).
MIN_WINDOW_SAMPLES = 4
# How long status polls may keep failing while the trial runs before the call
# gives up: a Wokwi port-forward or WiFi blip must not throw away a 41 min
# trial, but a plant that is really gone should not hold the call for the
# whole budget either.
PLANT_OUTAGE_S = 120.0
# Wall clock the plant's progress is measured over before the deadline is
# projected from it: under Wokwi millis() is simulated time, so a slow
# simulator stretches the 2460 s trial, and finding that out at the end would
# cost the whole trial.
PROJECTION_AFTER_S = 120.0
# Polls spent waiting for a cancelled trial to leave cancel_pending (applied
# at the plant's next 60 s boundary, ~1 s of wall clock).
CANCEL_SETTLE_POLLS = 10

PlantState = Literal[
    "idle", "pending", "running", "cancel_pending", "done", "cancelled", "rejected"
]


class PlantStatus(BaseModel):
    """``GET /trial`` on the ESP32 (firmware/src/trial_control.h). Times are simulated [s]."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    session_id: str
    trial_id: int | None
    seed: int | None
    state: PlantState
    t_s: float
    t_start_s: float | None
    t_end_s: float | None


class PlantError(Exception):
    """The plant could not be reached or answered something unusable."""


class PlantProtocolError(PlantError):
    """The plant answered, but refused the request as malformed (4xx other than 409)."""


class PlantConflict(Exception):
    """The plant refused the command (409): another trial owns it."""

    def __init__(self, status: PlantStatus | None) -> None:
        super().__init__("plant refused the command")
        self.status = status


class PlantLink(Protocol):
    def status(self) -> PlantStatus: ...
    def start(self, trial_id: int, seed: int) -> PlantStatus: ...
    def cancel(self, trial_id: int) -> PlantStatus: ...


class HttpPlantLink:
    """Blocking HTTP client for the ESP32's trial routes; run it off the event loop.

    The base URL is configuration (``TWIN_PLANT_URL``), never request input:
    taking it from the request would turn the backend into a proxy for
    arbitrary hosts.
    """

    def __init__(
        self, base_url: str, *, timeout_s: float = PLANT_TIMEOUT_S, attempts: int = PLANT_ATTEMPTS
    ) -> None:
        parts = urlsplit(base_url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError(f"TWIN_PLANT_URL must be an http(s) URL, got {base_url!r}")
        self.base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s
        self._attempts = attempts

    def status(self) -> PlantStatus:
        return self._call("GET", "/trial", None)

    def start(self, trial_id: int, seed: int) -> PlantStatus:
        return self._call("POST", "/trial/start", {"trial_id": trial_id, "seed": seed})

    def cancel(self, trial_id: int) -> PlantStatus:
        return self._call("POST", "/trial/cancel", {"trial_id": trial_id})

    def _call(self, method: str, path: str, body: dict[str, int] | None) -> PlantStatus:
        data = None if body is None else json.dumps(body).encode()
        last = "no attempt made"
        for _ in range(self._attempts):
            request = urllib.request.Request(
                self.base_url + path,
                data=data,
                method=method,
                headers={"Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(request, timeout=self._timeout_s) as response:
                    code, raw = response.status, response.read(PLANT_MAX_BODY)
            except urllib.error.HTTPError as e:
                code, raw = e.code, e.read(PLANT_MAX_BODY)
            except (urllib.error.URLError, OSError) as e:
                last = f"{method} {path}: {e}"
                continue
            if code == 409:
                raise PlantConflict(_parse_status_or_none(raw))
            if 200 <= code < 300:
                return _parse_status(raw, f"{method} {path}")
            last = f"{method} {path}: HTTP {code}"
            if code < 500:
                # Same body, same refusal: a 4xx is a contract mismatch with
                # the firmware, not something a retry can fix.
                raise PlantProtocolError(last)
        raise PlantError(last)


def _parse_status(raw: bytes, what: str) -> PlantStatus:
    try:
        return PlantStatus.model_validate_json(raw)
    except ValidationError as e:
        raise PlantError(f"{what}: unusable trial status from the plant: {e}") from None


def _parse_status_or_none(raw: bytes) -> PlantStatus | None:
    try:
        return PlantStatus.model_validate_json(raw)
    except ValidationError:
        return None


def plant_link_from_env() -> HttpPlantLink | None:
    """``TWIN_PLANT_URL`` (the ESP32's panel, e.g. http://localhost:8180), or None if unset."""
    url = os.getenv("TWIN_PLANT_URL")
    return HttpPlantLink(url) if url else None


@dataclass(frozen=True)
class Settings:
    deadline_s: float = DEFAULT_DEADLINE_S
    poll_s: float = DEFAULT_POLL_S
    lease_s: float = DEFAULT_LEASE_S

    def __post_init__(self) -> None:
        if not (self.deadline_s > 0 and self.poll_s > 0 and self.lease_s > self.poll_s):
            raise ValueError("deadline and poll must be positive and the lease longer than a poll")


def settings_from_env() -> Settings:
    """``TWIN_IDENTIFY_DEADLINE_S`` overrides the 3000 s total budget of one call."""
    raw = os.getenv("TWIN_IDENTIFY_DEADLINE_S")
    return Settings() if raw is None else Settings(deadline_s=float(raw))


class IdentifyError(Exception):
    """A refusal of POST /twin/identify, with the HTTP status and a stable code."""

    def __init__(
        self, status_code: int, code: str, message: str, trial_id: int | None = None
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.trial_id = trial_id

    def as_detail(self) -> dict[str, str | int | None]:
        return {"code": self.code, "message": self.message, "trial_id": self.trial_id}


class IncompleteWindow(ValueError):
    """The logged window has a gap or a transition without its hold metadata."""


@dataclass(frozen=True)
class IdentificationOutcome:
    trial_id: int
    session_id: str
    seed: int
    t_start_s: float
    t_end_s: float
    n_samples: int
    result: FitResult
    model_revision: int | None = None


FitRunner = Callable[[IdentificationWindow], Awaitable[FitResult]]


def window_from_samples(
    samples: list[Sample], t_start_s: float, t_end_s: float
) -> IdentificationWindow:
    """Check the trial window is whole and turn it into the fit's arrays.

    A lost sample is refused, not interpolated: the PRBS bit it carried is
    gone, and a straight line in its place invents excitation the plant never
    saw (identify.py, issue #67). For the same reason every interval must carry
    the hold metadata: I_load_before at sample i is the K the plant held over
    [t[i-1], t[i]), and it has to equal I_load[i-1], the K the fit holds there.
    """
    span = t_end_s - t_start_s
    intervals = round(span / SAMPLE_PERIOD_S)
    if span <= 0 or not math.isclose(intervals * SAMPLE_PERIOD_S, span, abs_tol=1e-6):
        raise IncompleteWindow(
            f"trial window [{t_start_s}, {t_end_s}] s is not a whole number of"
            f" {SAMPLE_PERIOD_S:g} s intervals"
        )
    grid = t_start_s + SAMPLE_PERIOD_S * np.arange(intervals + 1)
    t = np.array([s.t for s in samples], dtype=np.float64)
    if t.size != grid.size or not np.allclose(t, grid, rtol=0.0, atol=1e-6):
        missing = [g for g in grid if not np.any(np.isclose(t, g, rtol=0.0, atol=1e-6))]
        where = f"; first missing t={missing[0]:g} s" if missing else ""
        raise IncompleteWindow(
            f"expected {grid.size} samples every {SAMPLE_PERIOD_S:g} s on"
            f" [{t_start_s:g}, {t_end_s:g}] s, the twin logged {t.size}{where}"
        )
    if t.size < MIN_WINDOW_SAMPLES:
        # identify.fit needs 2*N - 6 > 0 degrees of freedom.
        raise IncompleteWindow(f"a window of {t.size} samples is too short to fit")
    for previous, sample in zip(samples, samples[1:], strict=False):
        before = sample.I_load_before
        if before is None or abs(before - previous.I_load) > HOLD_TOLERANCE:
            raise IncompleteWindow(
                f"interval ending at t={sample.t:g} s has I_load_before={before}, expected the"
                f" held K={previous.I_load} of the sample before it"
            )
    return IdentificationWindow(
        t_s=t,
        k_load=np.array([s.I_load for s in samples], dtype=np.float64),
        theta_amb_k=np.array([s.theta_amb for s in samples], dtype=np.float64),
        theta_oil_k=np.array([s.theta_oil_meas for s in samples], dtype=np.float64),
        theta_hs_k=np.array([s.theta_hs_meas for s in samples], dtype=np.float64),
    )


_executor: ProcessPoolExecutor | None = None


async def fit_in_process(window: IdentificationWindow) -> FitResult:
    """Fit in a worker process: ~25 s of LSODA must not starve /twin/step.

    In a thread the fit would hold the GIL between solve_ivp calls and stretch
    the online steps that share the interpreter. One worker, so two sessions'
    fits queue instead of competing for the same cores. Spawn, not fork: the
    server is multi-threaded, and forking it can copy a lock mid-held.

    A fit abandoned at the deadline keeps running in the worker (a process
    cannot be interrupted mid-call) and delays the next one by its ~25 s.
    """
    global _executor
    if _executor is None:
        _executor = ProcessPoolExecutor(
            max_workers=1, mp_context=multiprocessing.get_context("spawn")
        )
    try:
        return await asyncio.get_running_loop().run_in_executor(_executor, fit, window)
    except BrokenExecutor:
        # A dead worker (OOM, killed) breaks the pool for good: drop it so the
        # next request gets a fresh one instead of the same failure.
        shutdown_executor()
        raise


def shutdown_executor() -> None:
    global _executor
    if _executor is not None:
        _executor.shutdown(wait=False, cancel_futures=True)
        _executor = None


class _Run:
    """One call's state: the trial row, the deadline and the plant link.

    Every store call goes through asyncio.to_thread: TwinStore serializes on a
    lock that /twin/step holds while it commits, and waiting on it on the
    event loop would stall every other request.
    """

    def __init__(
        self,
        store: TwinStore,
        plant: PlantLink,
        settings: Settings,
        session_id: str,
        seed: int,
        monotonic: Callable[[], float],
        wall_ns: Callable[[], int],
        sleep: Callable[[float], Awaitable[None]],
    ) -> None:
        self.store = store
        self.plant = plant
        self.settings = settings
        self.session_id = session_id
        self.seed = seed
        self.monotonic = monotonic
        self.wall_ns = wall_ns
        self.sleep = sleep
        self.started_at = monotonic()
        self.deadline = self.started_at + settings.deadline_s
        self.trial_id: int | None = None
        # Set once the plant may have applied the start: from then on, giving
        # up has to cancel the trial or the plant keeps running a PRBS nobody
        # will read.
        self.started_on_plant = False

    def context(self, **extra: object) -> dict[str, object]:
        return {
            "trial_id": self.trial_id,
            "session_id": self.session_id,
            "seed": self.seed,
            **extra,
        }

    def fail(self, status_code: int, code: str, message: str) -> NoReturn:
        raise IdentifyError(status_code, code, message, self.trial_id)

    async def plant_call(self, call: Callable[[], PlantStatus]) -> PlantStatus:
        try:
            return await asyncio.to_thread(call)
        except PlantProtocolError as e:
            self.fail(502, "plant_protocol", f"the plant refused the trial command: {e}")
        except PlantError as e:
            self.fail(502, "plant_unreachable", f"plant did not answer the trial command: {e}")

    async def heartbeat(self, **values: str | float | int | None) -> int | None:
        """Record liveness, plus any status change passed in ``values``.

        A bare heartbeat skips a busy store (another process holding the write
        lock): the lease is many polls long. A status change retries, since
        losing it would misreport the run.
        """
        assert self.trial_id is not None
        trial_id = self.trial_id
        for attempt in range(3):
            try:
                return await asyncio.to_thread(
                    self.store.update_trial, trial_id, heartbeat_ns=self.wall_ns(), **values
                )
            except StoreBusy:
                if not values:
                    return None
                if attempt == 2:
                    raise
                await self.sleep(0.2)
        raise AssertionError("unreachable")  # pragma: no cover

    def check_deadline(self, what: str) -> None:
        if self.monotonic() >= self.deadline:
            self.fail(
                504,
                "deadline_exceeded",
                f"{self.settings.deadline_s:g} s budget exhausted while {what}",
            )

    async def wait(self, what: str) -> None:
        self.check_deadline(what)
        await self.sleep(min(self.settings.poll_s, max(0.0, self.deadline - self.monotonic())))


async def run_identification(
    store: TwinStore,
    plant: PlantLink,
    session_id: str,
    seed: int,
    *,
    settings: Settings,
    fit_runner: FitRunner = fit_in_process,
    monotonic: Callable[[], float] = time.monotonic,
    wall_ns: Callable[[], int] = time.time_ns,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> IdentificationOutcome:
    """Start the trial, wait for it and its samples, fit; raise IdentifyError on refusal."""
    if not 1 <= seed <= MAX_SEED:
        raise ValueError(f"seed must be in 1..{MAX_SEED}")
    run = _Run(store, plant, settings, session_id, seed, monotonic, wall_ns, sleep)
    try:
        run.trial_id, stale = await asyncio.to_thread(
            store.begin_trial, session_id, seed, wall_ns(), int(settings.lease_s * 1e9)
        )
    except TrialConflict as e:
        raise IdentifyError(
            409,
            "trial_in_progress",
            f"session {session_id!r} already has trial {e.trial_id} running; wait for it",
            e.trial_id,
        ) from None
    except StoreBusy as e:
        raise IdentifyError(503, "store_busy", f"{e}; retry") from None
    log.info("identification trial registered", extra=run.context())
    try:
        if stale is not None:
            log.warning(
                "replacing an identification trial whose orchestrator was lost",
                extra=run.context(stale_trial_id=stale.trial_id),
            )
            await _cancel_and_settle(run, stale.trial_id)
        outcome = await _orchestrate(run, fit_runner)
    except StoreBusy as e:
        await _abort(run, "failed", "store_busy", str(e))
        log.warning("identification store stayed busy", extra=run.context(reason="store_busy"))
        raise IdentifyError(503, "store_busy", f"{e}; retry", run.trial_id) from None
    except StaleState as e:
        await _abort(run, "interrupted", "trial_superseded", str(e))
        log.warning("identification trial superseded", extra=run.context(reason="trial_superseded"))
        raise IdentifyError(409, "trial_superseded", str(e), run.trial_id) from None
    except IdentifyError as e:
        await _abort(run, "failed", e.code, e.message)
        log.warning("identification trial refused", extra=run.context(reason=e.code))
        raise
    except asyncio.CancelledError:
        # The coroutine was cancelled: a backend shutting down, or a client
        # disconnect the server turned into a cancellation. Either way the row
        # must not stay active, or the next request waits out the lease.
        await asyncio.shield(
            _abort(run, "interrupted", "cancelled", "request cancelled (shutdown or disconnect)")
        )
        raise
    except Exception as e:
        await _abort(run, "failed", "internal_error", repr(e))
        raise
    log.info(
        "identification trial fitted",
        extra=run.context(
            n_samples=outcome.n_samples,
            t_start_s=outcome.t_start_s,
            t_end_s=outcome.t_end_s,
            rms_k=outcome.result.rms_k,
            condition_jtj=outcome.result.condition_number,
            nfev=outcome.result.nfev,
        ),
    )
    return outcome


async def _cancel_quietly(run: _Run, trial_id: int) -> bool:
    """Ask the plant to cancel ``trial_id``; False if the plant could not be told."""
    try:
        await asyncio.to_thread(run.plant.cancel, trial_id)
    except PlantConflict:
        # Not (or no longer) that trial: there is nothing to cancel.
        return True
    except PlantError as e:
        log.warning(
            "cancel not delivered", extra=run.context(cancelled_trial_id=trial_id, why=repr(e))
        )
        return False
    return True


async def _cancel_and_settle(run: _Run, trial_id: int) -> None:
    """Cancel a trial of ours and wait until the plant has applied it.

    The plant applies a cancel at its next 60 s boundary; a start sent before
    that meets a trial still in cancel_pending and is refused as plant_busy.
    """
    await _cancel_quietly(run, trial_id)
    for _ in range(CANCEL_SETTLE_POLLS):
        status = await run.plant_call(run.plant.status)
        if status.trial_id != trial_id or status.state != "cancel_pending":
            return
        await run.wait(f"the plant applied the cancel of trial {trial_id}")


async def _abort(run: _Run, status: str, reason: str, detail: str) -> None:
    if run.trial_id is None:
        return
    if run.started_on_plant and not await _cancel_quietly(run, run.trial_id):
        # Recorded so the operator knows the plant may still run it; the next
        # request also cancels it when the plant reports it busy with it.
        detail += "; cancel not confirmed by the plant"
    try:
        await asyncio.to_thread(
            run.store.update_trial,
            run.trial_id,
            status=status,
            reason=reason,
            detail=detail,
            heartbeat_ns=run.wall_ns(),
        )
    except Exception as e:
        # The successor owns the terminal record and its persisted reason.
        if isinstance(e, StaleState) and not isinstance(e, StoreBusy):
            return
        log.exception("could not persist the trial outcome", extra=run.context())


async def _start(run: _Run, trial_id: int) -> PlantStatus:
    # Before the call, not after: a start whose reply is lost may still have
    # been applied, and cancelling a trial the plant never queued is harmless
    # (it refuses an id it does not own).
    run.started_on_plant = True
    for may_reclaim in (True, False):
        try:
            return await run.plant_call(lambda: run.plant.start(trial_id, run.seed))
        except PlantConflict as e:
            owner = None if e.status is None else e.status.trial_id
            record = (
                None
                if owner is None or owner == trial_id
                else await asyncio.to_thread(run.store.load_trial, owner)
            )
            if (
                may_reclaim
                and owner is not None
                and record is not None
                and record.session_id == run.session_id
                and record.status not in ACTIVE_TRIAL_STATUSES
            ):
                # Ours, and already given up on (a failed run whose cancel did
                # not get through): nobody will read it, so it yields.
                log.warning(
                    "cancelling an orphaned trial on the plant",
                    extra=run.context(orphan_trial_id=owner),
                )
                await _cancel_and_settle(run, owner)
                continue
            run.started_on_plant = False
            label = "unknown" if owner is None else owner
            run.fail(409, "plant_busy", f"the plant is running trial {label}; cancel it or wait")
    raise AssertionError("unreachable")  # pragma: no cover


async def _poll_status(run: _Run, trial_id: int) -> PlantStatus:
    """Status while the trial runs, riding out short outages of the link."""
    outage_since: float | None = None
    while True:
        try:
            return await asyncio.to_thread(run.plant.status)
        except PlantProtocolError as e:
            run.fail(502, "plant_protocol", f"the plant refused the status request: {e}")
        except PlantError as e:
            now = run.monotonic()
            outage_since = now if outage_since is None else outage_since
            if now - outage_since >= PLANT_OUTAGE_S:
                run.fail(
                    502,
                    "plant_unreachable",
                    f"no status from the plant for {now - outage_since:g} s: {e}",
                )
            log.info("plant status failed; retrying", extra=run.context(why=repr(e)))
            await run.heartbeat()
            await run.wait(f"trial {trial_id} waited for the plant to answer")


def _check_progress(run: _Run, first: tuple[float, float] | None, status: PlantStatus) -> None:
    """Fail early when the plant's pace cannot reach t_end before the deadline."""
    if first is None or status.t_end_s is None:
        return
    wall0, t0 = first
    now = run.monotonic()
    elapsed = now - wall0
    if elapsed < PROJECTION_AFTER_S:
        return
    rate = (status.t_s - t0) / elapsed
    finish = math.inf if rate <= 0 else now + (status.t_end_s - status.t_s) / rate
    if finish > run.deadline:
        run.fail(
            504,
            "deadline_exceeded",
            f"the plant advances {rate:.1f} simulated s per s; t_end={status.t_end_s:g} s"
            f" would arrive {finish - run.started_at:.0f} s after the request, past the"
            f" {run.settings.deadline_s:g} s budget",
        )


async def _orchestrate(run: _Run, fit_runner: FitRunner) -> IdentificationOutcome:
    assert run.trial_id is not None
    trial_id = run.trial_id
    status = await run.plant_call(run.plant.status)
    _check_session(run, status)
    # Where the twin's history for this session ends before the trial exists.
    # The plant only moves forward, so a trial it starts lies after this; one
    # that does not is a plant that restarted under the same session (#71),
    # and the steps already logged on [t_start, t_end] belong to its previous
    # run — possibly a complete window of an older trial that would be fitted
    # and reported under this request's trial_id and seed.
    before = await asyncio.to_thread(run.store.load, run.session_id)
    status = await _start(run, trial_id)
    await run.heartbeat(status="running")

    first_running: tuple[float, float] | None = None
    bounds: tuple[float | None, float | None] = (None, None)
    while True:
        _check_session(run, status)
        if status.trial_id != trial_id:
            run.started_on_plant = False
            run.fail(
                409,
                "trial_lost",
                f"the plant reports trial {status.trial_id} ({status.state}), not {trial_id}:"
                " it rebooted or another client took it over",
            )
        if status.state == "done":
            # A plant that finished between two polls never showed "running".
            _check_not_in_the_past(run, before, status)
            break
        if status.state in ("cancelled", "rejected"):
            run.started_on_plant = False
            run.fail(
                409,
                f"trial_{status.state}",
                f"the plant {status.state} trial {trial_id} at t={status.t_s:g} s",
            )
        _check_not_in_the_past(run, before, status)
        if status.state == "running" and first_running is None:
            first_running = (run.monotonic(), status.t_s)
        _check_progress(run, first_running, status)
        if (status.t_start_s, status.t_end_s) != bounds:
            # A change of record, written with retries; otherwise a plain beat
            # that a busy store may skip.
            await run.heartbeat(t_start_s=status.t_start_s, t_end_s=status.t_end_s)
            bounds = (status.t_start_s, status.t_end_s)
        else:
            await run.heartbeat()
        await run.wait(f"trial {trial_id} ran on the plant ({status.state}, t={status.t_s:g} s)")
        status = await _poll_status(run, trial_id)
    # Done on the plant: nothing left to cancel, whatever happens next.
    run.started_on_plant = False
    if status.t_start_s is None or status.t_end_s is None:
        run.fail(502, "plant_protocol", f"the plant finished trial {trial_id} without bounds")
    t_start, t_end = status.t_start_s, status.t_end_s
    await run.heartbeat(status="collecting", t_start_s=t_start, t_end_s=t_end)

    # The sample at t_end travels through twin_client's queue like any other
    # and may still be in the backlog; the twin's state passes t_end once it
    # has been integrated.
    while True:
        state = await asyncio.to_thread(run.store.load, run.session_id)
        if state is not None and state.t >= t_end:
            break
        await run.heartbeat()
        await run.wait(f"the twin waited for the sample at t={t_end:g} s to drain")

    samples = await asyncio.to_thread(run.store.steps_between, run.session_id, t_start, t_end)
    try:
        window = window_from_samples(samples, t_start, t_end)
    except IncompleteWindow as e:
        run.fail(422, "incomplete_window", str(e))
    await run.heartbeat(status="fitting", n_samples=len(samples))

    task = asyncio.ensure_future(fit_runner(window))
    try:
        while not task.done():
            await asyncio.wait(
                {task}, timeout=max(0.0, min(run.settings.poll_s, run.deadline - run.monotonic()))
            )
            if not task.done():
                await run.heartbeat()
                run.check_deadline("the fit ran")
        result = task.result()
        try:
            covariance = checked_covariance(result.covariance)
        except ValueError as e:
            raise InvalidFit(str(e)) from e
        if (
            any(
                half.shape != (4,) or not np.isfinite(half).all() or np.any(half < 0)
                for half in (result.ci95_half_width, result.simultaneous_ci95_half_width)
            )
            or any(not math.isfinite(getattr(result.params, n)) for n in THERMAL_PARAMETER_NAMES)
            or any(
                getattr(result.params, n) != getattr(NOMINAL, n)
                for n in ("r_ratio", "x_exp", "y_exp")
            )
        ):
            raise InvalidFit("fit must have finite parameters, valid confidence and fixed R/x/y")
    except InsufficientExcitation as e:
        run.fail(422, "insufficient_excitation", str(e))
    except BrokenExecutor as e:
        run.fail(503, "fit_worker_failed", f"the fit worker process died: {e!r}; retry")
    except (InvalidFit, RuntimeError) as e:
        # A plain RuntimeError is TRF not converging or LSODA failing; both
        # are properties of this window, not a server fault. ValueError is not
        # caught: window_from_samples already vetted the window, so one from
        # fit is a bug and must surface as a 500.
        run.fail(422, "invalid_fit", str(e))
    finally:
        task.cancel()

    record: dict[str, TrialValue] = {
        "tau_o_s": result.params.tau_o_s,
        "tau_w_s": result.params.tau_w_s,
        "dtheta_or_k": result.params.dtheta_or_k,
        "dtheta_hr_k": result.params.dtheta_hr_k,
        "ci95_tau_o_s": float(result.ci95_half_width[0]),
        "ci95_tau_w_s": float(result.ci95_half_width[1]),
        "ci95_dtheta_or_k": float(result.ci95_half_width[2]),
        "ci95_dtheta_hr_k": float(result.ci95_half_width[3]),
        "rms_k": result.rms_k,
        "condition_jtj": result.condition_number,
        "covariance_json": json.dumps(covariance.tolist(), allow_nan=False),
    }
    model_revision = None
    try:
        model_revision = await run.heartbeat(status="succeeded", **record)
    except StoreBusy:
        # Another process held the file through every retry. The fit is
        # valid and cost a 41 min trial: answer it, and leave the parameters
        # in the log, rather than turn a success into a 500 and a row that
        # says it failed. The row stays 'fitting' and its lease expires.
        log.error(
            "fitted trial could not be recorded; the store stayed busy",
            extra=run.context(**record),
        )
    return IdentificationOutcome(
        trial_id=trial_id,
        session_id=run.session_id,
        seed=run.seed,
        t_start_s=t_start,
        t_end_s=t_end,
        n_samples=len(samples),
        result=result,
        model_revision=model_revision,
    )


def _check_not_in_the_past(run: _Run, before: TwinState | None, status: PlantStatus) -> None:
    if before is not None and status.t_start_s is not None and before.t >= status.t_start_s:
        run.fail(
            409,
            "window_in_the_past",
            f"the twin already holds session {run.session_id!r} up to t={before.t:g} s,"
            f" at or past the trial's start t={status.t_start_s:g} s: the plant"
            " restarted under the same session (#71); rebuild the firmware with a new"
            " TWIN_SESSION_ID and request that session_id",
        )


def _check_session(run: _Run, status: PlantStatus) -> None:
    # The firmware's session is fixed at build time (TWIN_SESSION_ID): a
    # mismatch means the request names a session this plant does not post to,
    # and its window would never fill.
    if status.session_id != run.session_id:
        run.fail(
            409,
            "session_mismatch",
            f"the plant posts to session {status.session_id!r}, not {run.session_id!r}",
        )
