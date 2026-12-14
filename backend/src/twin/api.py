import json
import logging
import math
import os
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from twin import diagnose, identification_trial, identify, life, model, uncertainty
from twin.alarm import Alarm, alarm_config_from_env, next_alarm

# `PROFILE_STEP_S` and `CUSUM_RESET_GAP_S` live in `twin.detect` so that the
# suite's evaluator and the metrics of 5.3 can read the cadence without
# importing the app; they are re-exported here, where every caller expects them.
from twin.detect import (
    CUSUM_RESET_GAP_S,
    PROFILE_STEP_S,
    CusumState,
    cusum_config_from_env,
)
from twin.diagnose import FaultHypothesis
from twin.identification_trial import IdentifyError
from twin.influx import InfluxSink, StepPoint, influx_sink_from_env
from twin.instrumentation import configure_logging, install_instrumentation
from twin.storage import (
    CusumStep,
    Sample,
    SampleLog,
    SessionModel,
    StaleState,
    TwinState,
    sample_log_from_env,
    trial_parameters,
    twin_store_from_env,
)

configure_logging()

# Alarm transitions go to the structured log, not only to the response: a
# `warning` that lasted three samples is invisible to whoever polls the API
# afterwards (DoD of WBS 4.3).
_alarm_log = logging.getLogger("twin.alarm")

# Module-level so tests can swap it; None unless TWIN_SAMPLE_LOG is set.
sample_log: SampleLog | None = sample_log_from_env()
# Optional InfluxDB sink for the Grafana stack; None unless TWIN_INFLUX_URL is set.
influx_sink: InfluxSink | None = influx_sink_from_env()
# Module-level for the same reason; in memory unless TWIN_STATE_DB is set.
store = twin_store_from_env()
# The ESP32's trial routes; None unless TWIN_PLANT_URL is set, and then
# POST /twin/identify answers 503. Tests swap all three.
plant_link: identification_trial.PlantLink | None = identification_trial.plant_link_from_env()
identify_settings = identification_trial.settings_from_env()
fit_runner: identification_trial.FitRunner = identification_trial.fit_in_process
observation_sigmas = uncertainty.observation_sigmas_from_env()


def report_dir_from_env() -> Path | None:
    """Where GET /report/latest looks, from ``TWIN_REPORT_DIR``; None if unset."""
    value = os.environ.get("TWIN_REPORT_DIR")
    return Path(value) if value else None


# Module-level like the store and the sample log, so a test can swap it.
report_dir: Path | None = report_dir_from_env()
cusum_config = cusum_config_from_env()
alarm_config = alarm_config_from_env(cusum_config.h, cusum_config.k)

ZERO_CELSIUS_K = 273.15

# The firmware does not send a session yet, so everything it posts lands in
# this one. Bounded because the id is a primary-key column, not free text.
DEFAULT_SESSION = "default"
SESSION_ID_MAX_LEN = 64


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    identification_trial.shutdown_executor()
    # The last partial batch (< flush_every rows) would otherwise be lost on a
    # clean shutdown, and the Gate run ends with exactly such a batch.
    if sample_log is not None:
        sample_log.flush()
    if influx_sink is not None:
        influx_sink.close()


# Version tracks the /twin/* API contract, not the package (see CHANGELOG.md).
# 0.2.0 froze the POST /twin/step request/response shape (Fase 1, tarefa 1.6);
# 0.3.0 narrows what that shape accepts (I_load capped at the spec's K = 1.5)
# and what a 422 body carries back, both of which clients can observe;
# 0.4.0 puts the nominal model behind /twin/step: real predictions and
# residuals, an optional `session_id`, and 409 for a sample it cannot place;
# 0.5.0 adds GET /twin/state;
# 0.6.0 makes `life_consumed_h` a real integral of the aging law instead of
# the constant 0.0 clients saw until now.
# 0.7.0 accepts pre-boundary load metadata for the identification trial.
# 0.8.0 adds POST /twin/identify.
# 0.9.0 qualifies and activates fitted parameters, exposing detection eligibility.
# 0.10.0 adds simultaneous intervals alongside identify's marginal intervals.
# 0.11.0 exposes the predictive uncertainty of the residuals.
# 0.12.0 reports persisted CUSUM scores and gates detection on readiness.
# 0.13.0 populates `alarm` from the CUSUM and raises the calibrated h to 12.
# 0.14.0 populates `fault_hypothesis` from the residual pattern and the load.
# 0.15.0 adds GET /report/latest.
app = FastAPI(title="Twin Trafo Backend", version="0.15.1", lifespan=_lifespan)
install_instrumentation(app)


def _is_json_safe(value: object) -> bool:
    # JSONResponse renders with allow_nan=False, so the test has to be whether
    # the whole value serializes, not whether it *is* a non-finite float: for a
    # `missing` error Pydantic puts the entire request body under `input`, and
    # for `extra_forbidden` a list, so a NaN can sit nested inside either.
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError):
        return False
    return True


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Pydantic echoes the rejected value back under `input`. A non-finite float
    # there — NaN/±inf from a diverging RK4 step or a failed sensor on the ESP32,
    # which the firmware's json.dumps serializes without complaint — is not
    # JSON-serializable, so the default handler turns this 422 into a 500. Only
    # that case needs sanitizing: dropping `input` for every error would also
    # hide the rejected value on the far more common missing-field/wrong-type
    # 422s, which serialize to JSON just fine and are the ones most worth
    # debugging.
    #
    # The check runs on the *encoded* errors so that jsonable_encoder gets to
    # convert what it can (a ValueError in `ctx`, say) before anything is judged
    # unserializable — only values it cannot make JSON-compliant lose `input`.
    detail = [
        {k: v for k, v in err.items() if k != "input" or _is_json_safe(v)}
        for err in jsonable_encoder(exc.errors())
    ]
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, content={"detail": detail}
    )


class ValidationErrorBody(BaseModel):
    """What validation_error_handler sends: Pydantic's error list, `input` kept when JSON-safe."""

    detail: list[dict[str, Any]]


class HealthResponse(BaseModel):
    status: str


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok")


class StepRequest(BaseModel):
    """One plant sample posted by the ESP32. Field names are the wire contract.

    Every temperature on the wire is in °C, per spec §6. The backend works in SI
    (Kelvin, seconds); the °C→K conversion happens here at the API boundary —
    that boundary is the "UI layer" of the CLAUDE.md units rule — so nothing
    downstream of this model ever sees °C (see `_to_si`).
    """

    # strict=True: a machine-to-machine contract should not silently coerce
    # "0.82" or true into a float — send the right JSON type or get a 422.
    model_config = ConfigDict(extra="forbid", strict=True)

    t: float = Field(ge=0.0, allow_inf_nan=False, description="Plant simulation time [s]")
    # Spec §4: K = I/I_r é definido em 0…1.5; acima disso não há significado
    # físico. A planta (firmware/src/plant.h) declara a mesma faixa, mas só
    # satura K negativo em runtime — o limite superior é checado aqui.
    I_load: float = Field(ge=0.0, le=1.5, allow_inf_nan=False, description="Load factor K [p.u.]")
    I_load_before: float | None = Field(
        default=None,
        ge=0.0,
        le=1.5,
        allow_inf_nan=False,
        description="Load immediately before t; I_load becomes active at t",
    )
    theta_amb: float = Field(allow_inf_nan=False, description="Ambient temperature [°C]")
    theta_oil_meas: float = Field(
        allow_inf_nan=False, description="Measured top-oil temperature [°C]"
    )
    theta_hs_meas: float = Field(
        allow_inf_nan=False, description="Measured hot-spot temperature [°C]"
    )
    session_id: str = Field(
        default=DEFAULT_SESSION,
        min_length=1,
        max_length=SESSION_ID_MAX_LEN,
        description="Simulation session; each one has its own twin state",
    )


PositiveSigma = Annotated[float, Field(gt=0.0, allow_inf_nan=False)]


class ResidualUncertainty(BaseModel):
    sigma_residual_oil_k: PositiveSigma | None
    sigma_residual_hs_k: PositiveSigma | None


class StepResponse(ResidualUncertainty):
    """Twin prediction, residual, CUSUM state, alarm and consumed life (spec §6)."""

    theta_oil_pred: float
    theta_hs_pred: float
    residual_oil: float
    residual_hs: float
    cusum_pos: float
    cusum_neg: float
    alarm: Alarm
    # No default: the server always emits this key (null when no fault), so the
    # OpenAPI schema should mark it required-and-nullable, not optional.
    fault_hypothesis: FaultHypothesis | None
    life_consumed_h: float
    detection_eligible: bool


def _to_si(sample: StepRequest) -> Sample:
    return Sample(
        t=sample.t,
        I_load=sample.I_load,
        theta_amb=sample.theta_amb + ZERO_CELSIUS_K,
        theta_oil_meas=sample.theta_oil_meas + ZERO_CELSIUS_K,
        theta_hs_meas=sample.theta_hs_meas + ZERO_CELSIUS_K,
        I_load_before=sample.I_load_before,
    )


# Cap on the substeps of one interval. Past a ~1 h gap the error is all in the
# straight line assumed for K, not in the discretization: 720 substeps over a
# 12 h gap give the same 6.35 K as 60. Uncapped, a 55 h gap (a ~1 h outage of
# wall clock) took 3300 solve_ivp calls and 584 ms, past twin_client's 500 ms.
MAX_SUBSTEPS = 60
# Thermal error left by activation or a gap decays during continuous telemetry.
CUSUM_SETTLING_CONSTANTS = 5
# Interpolation across 30 minutes stays inside the default deadband on the nominal profile.
CUSUM_SETTLING_GAP_S = 30 * 60.0


def _intervals(last: Sample, sample: Sample) -> Iterator[uncertainty.Interval]:
    # The plant resamples K every simulated second and the load profile is
    # linear between its PROFILE_STEP_S points, so between two consecutive
    # samples K moves linearly from one value to the other. Holding the
    # midpoint integrates that ramp to ~1e-3 K; holding the last K lags the
    # hot-spot by half an interval, ~0.08 K on the daily profile, which is
    # most of Gate 2 -> 3's 0.1 K budget. Ambient gets the same treatment.
    #
    # A longer interval means samples were lost (sample_ring overflow in a
    # long outage). One midpoint step over the whole gap errs by ~0.9 K for
    # a 60 min gap; substeps of at most PROFILE_STEP_S along the straight
    # line between the two samples cut that to ~0.08 K. Past that the
    # profile is not a line between the gap's ends, and only the detector
    # knowing about the gap would help (issue #67).
    dt = sample.t - last.t
    end_load = sample.I_load if sample.I_load_before is None else sample.I_load_before
    n = min(max(1, math.ceil(dt / PROFILE_STEP_S)), MAX_SUBSTEPS)
    for i in range(n):
        f = (i + 0.5) / n
        yield (
            last.I_load + f * (end_load - last.I_load),
            last.theta_amb + f * (sample.theta_amb - last.theta_amb),
            dt / n,
        )


def _advance(
    prev: tuple[Sample, TwinState] | None, sample: Sample, params: model.TwinParams = model.NOMINAL
) -> TwinState:
    if prev is None:
        # The plant starts at steady state (plant_reset), so a new session does
        # too, rather than reporting a 5·τ_o start-up transient as residual.
        y = model.steady_state(params, sample.I_load, sample.theta_amb)
        life_s = 0.0
    else:
        last, state = prev
        y = np.array([state.theta_oil, state.delta_theta_hs])
        # Aging integrates over the same substeps (tarefa 2.4), not over the
        # interval's two ends: V doubles every 6 K, so a gap where the hot-spot
        # moves 50 K is exactly where the quadrature needs the intermediate
        # points. The first sample of a session contributes nothing — no
        # interval has elapsed — and a session resumed from SQLite picks the
        # integral up from the life its last committed state carries.
        life_s = state.life_consumed_s
        for load, ambient, dt in _intervals(last, sample):
            y_next = model.step(y, params, load, ambient, dt)
            life_s += life.life_increment_s(float(y[0] + y[1]), float(y_next[0] + y_next[1]), dt)
            y = y_next
    return TwinState(
        t=sample.t, theta_oil=float(y[0]), delta_theta_hs=float(y[1]), life_consumed_s=life_s
    )


def _advance_uncertainty(
    session: str, session_model: SessionModel, prev: tuple[Sample, TwinState] | None, sample: Sample
) -> tuple[bytes, uncertainty.Sigmas | None] | None:
    covariance = session_model.covariance
    if not session_model.detection_eligible or covariance is None:
        return None

    params = session_model.params
    cached = (
        None if prev is None else store.load_ensemble(session, session_model.revision, prev[0].t)
    )
    if cached == b"":
        return b"", None
    if cached is None:
        initial = None if prev is None else (prev[1].theta_oil, prev[1].delta_theta_hs)
        ensemble = uncertainty.Ensemble.start(
            params,
            np.asarray(covariance, dtype=np.float64),
            session_model.uncertainty_seed,
            sample.I_load,
            sample.theta_amb,
            initial,
        )
        if ensemble is None:
            # Remember sampling exhaustion for this revision across workers.
            return b"", None
    else:
        ensemble = uncertainty.Ensemble.from_bytes(cached)

    if prev is not None:
        ensemble = ensemble.advance(params, _intervals(prev[0], sample))
    return ensemble.to_bytes(), ensemble.sigmas(observation_sigmas)


def _residuals(sample: Sample, state: TwinState) -> tuple[float, float]:
    # Measured minus predicted keeps a hotter plant positive (spec §8).
    return (
        sample.theta_oil_meas - state.theta_oil,
        sample.theta_hs_meas - (state.theta_oil + state.delta_theta_hs),
    )


def _respond(
    sample: Sample,
    state: TwinState,
    sigmas: uncertainty.Sigmas | None,
    scores: CusumState | None,
    alarm: Alarm = Alarm.none,
    hypothesis: FaultHypothesis | None = None,
) -> StepResponse:
    oil_sigma, hs_sigma = sigmas if sigmas is not None else (None, None)
    residual_oil, residual_hs = _residuals(sample, state)
    return StepResponse(
        theta_oil_pred=state.theta_oil - ZERO_CELSIUS_K,
        theta_hs_pred=state.theta_oil + state.delta_theta_hs - ZERO_CELSIUS_K,
        residual_oil=residual_oil,
        residual_hs=residual_hs,
        cusum_pos=0.0 if scores is None else scores.positive,
        cusum_neg=0.0 if scores is None else scores.negative,
        alarm=alarm,
        fault_hypothesis=hypothesis,
        life_consumed_h=state.life_consumed_s / life.SECONDS_PER_HOUR,
        detection_eligible=scores is not None,
        sigma_residual_oil_k=oil_sigma,
        sigma_residual_hs_k=hs_sigma,
    )


def _diagnose(
    session: str,
    revision: int,
    sample: Sample,
    pending: tuple[tuple[float, float], tuple[float, float]] | None,
    alarmed: bool,
    rise_since: float,
    episode_since: float | None,
    held: FaultHypothesis | None,
) -> FaultHypothesis | None:
    """The hypothesis of 4.4 for the step being answered (spec §8).

    Only called for a step the detector scored: without a band there is no
    normalized residual to read a pattern from, and `detection_eligible` is
    already how the contract says so. The two origins come from the detector's
    own carried state, not from a search over the log — see `CusumStep`.
    `pending` is the step's (residuals, normalized) while it is not committed
    yet; a replay passes None, because the step is already in the log.
    """
    t = sample.t
    bounds = diagnose.window_bounds(t, rise_since, episode_since)
    rise = store.residual_window(session, revision, bounds.rise_after, t)
    if pending is not None and bounds.rise_after < t:
        residuals, normalized = pending
        # This step continues the run, so it belongs to it. When it is the step
        # that broke the run, `rise_after` is its own `t` and the window stays
        # empty: a sample that pushed the score down is not evidence of a
        # sustained one-sided deviation.
        rise = rise.with_sample(*normalized, *residuals)
    # No `with_sample` on the prior window either way: the step being answered
    # is part of the episode, not of the day before it.
    prior = (
        diagnose.ResidualWindow(0, 0.0, 0.0)
        if bounds.prior_until is None
        else store.residual_window(session, revision, bounds.prior_after, bounds.prior_until)
    )
    committed_peak = store.peak_load(session, bounds.load_after, t)
    peak = sample.I_load if committed_peak is None else max(committed_peak, sample.I_load)
    return diagnose.classify(rise, prior, peak, alarmed, held=held)


def _step_conflict(session: str, t: float) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=f"t={t} does not follow session {session!r}; start a new session_id",
    )


def _replay_step(session: str, sample: Sample, logged: tuple[Sample, TwinState]) -> StepResponse:
    if logged[0] != sample:
        raise _step_conflict(session, sample.t)
    session_model = store.load_model(session)
    saved = (
        store.load_cusum(session, sample.t, session_model.revision)
        if session_model.detection_eligible
        else None
    )
    # One rule for the three fields the detector owns, so a replay cannot
    # answer with a combination that never happened (found in review of #96):
    # an alarm is only reported with the evidence that justified it, and a
    # hypothesis only with the alarm it explains. `scores_for` drops scores
    # recorded under another `k`, which takes the alarm with it, and
    # `_replayed_alarm` re-derives an alarm recorded under other thresholds; a
    # replay that ends at `none` drops the hypothesis, and one that does not
    # repeats the hypothesis recorded, which no threshold went into.
    scores = None if saved is None else saved.scores_for(cusum_config.k, observation_sigmas)
    alarm = _replayed_alarm(saved, scores)
    sigmas = store.load_sigmas(session, sample.t)
    hypothesis = None
    if saved is not None and alarm is not Alarm.none:
        hypothesis = saved.hypothesis
        if saved.alarm in (None, Alarm.none) and saved.rise_since is not None:
            # The one case where the recorded hypothesis cannot be repeated: a
            # threshold lowered since turned a recorded `none` into an alarm,
            # and `none` was recorded with no hypothesis. Classified again from
            # the origins the step carried, with nothing held: what the live
            # route would have held depends on alarms that, under this
            # threshold, were never answered (review of #96).
            hypothesis = _diagnose(
                session,
                session_model.revision,
                sample,
                None,
                True,
                saved.rise_since,
                diagnose.episode_origin(sample.t, True, saved.episode_since, None),
                None,
            )
    return _respond(*logged, sigmas, scores, alarm, hypothesis)


def _replayed_alarm(saved: CusumStep | None, scores: CusumState | None) -> Alarm:
    """The alarm a replay reports: the recorded one, or what its score justifies now.

    The recorded state is returned whenever the thresholds that produced it are
    still in force, which is every replay the firmware can ever cause — it
    never changes the configuration. Under thresholds changed since, the
    recorded state is not reusable (its hysteresis was measured against a band
    that no longer exists), but answering `none` next to a `cusum_pos` above `h`
    would be a response contradicting itself. So the alarm is derived again from
    the score that *is* reported, without hysteresis memory. A `k` that
    invalidates the scores leaves nothing to derive it from, and then the whole
    triple — alarm, scores, eligibility — reads as no evidence, as it already did.
    """
    if saved is None or scores is None:
        return Alarm.none
    recorded = saved.alarm_for(alarm_config)
    if recorded is not None:
        return recorded
    return next_alarm(Alarm.none, scores.score, alarm_config)


class StepErrorBody(BaseModel):
    """The body of a 409 or 503 from /twin/step: FastAPI's HTTPException shape."""

    detail: str


# The 409/503 split is what the firmware acts on (twin_should_retry in
# twin_wire.cpp drops a 4xx and keeps a 5xx at the head of its ring), so it
# belongs in the schema a client reads and not only in comments (#76). 422 is
# declared too because the custom validation_error_handler, not FastAPI's
# default HTTPValidationError, decides what that body looks like.
_STEP_ERRORS: dict[int | str, dict[str, Any]] = {
    409: {
        "model": StepErrorBody,
        "description": "t does not advance the session, or a different reading at a t already"
        " recorded (a plant restarted under the same session_id): start a new session_id;"
        " retrying the same sample cannot succeed",
    },
    422: {"model": ValidationErrorBody, "description": "request validation"},
    503: {
        "model": StepErrorBody,
        "description": "the session moved or was locked while the sample was integrated; retry",
    },
}


@app.post("/twin/step", response_model=StepResponse, responses=_STEP_ERRORS)
def twin_step(request: StepRequest) -> StepResponse:
    if sample_log is not None:
        sample_log.append(**request.model_dump(exclude={"session_id"}))
    session = request.session_id
    sample = _to_si(request)
    with store.read_snapshot():
        logged = store.load_step(session, sample.t)
        if logged is not None:
            return _replay_step(session, sample, logged)
        session_model = store.load_model(session)
        state = store.load(session)
        prev_t = None if state is None else state.t
        prev = None
        if prev_t is not None:
            if sample.t <= prev_t:
                raise _step_conflict(session, sample.t)
            prev = store.load_step(session, prev_t)
            if prev is None:
                # Restarting from equilibrium here would silently discard consumed life.
                raise RuntimeError(f"session {session!r} has a state at t={prev_t} but no step")
        settling_since, previous_scores = None, None
        # `previous_alarm` is what the state machine carries over; `reported_alarm`
        # is what the previous step actually answered. They differ wherever the
        # evidence is dropped, and the log needs the second one: comparing
        # against the carried-over state would leave an alarm cleared by a gap
        # or by a changed threshold unrecorded, and the history would read as
        # two openings in a row.
        previous_alarm = reported_alarm = Alarm.none
        if prev_t is not None:
            # Deliberately not restricted to the current revision: an alarm that
            # a trial or an activation just dropped to `none` still has to be
            # closed in the log, and its row belongs to the revision before.
            reported_alarm = store.reported_alarm(session, prev_t) or Alarm.none
        previous_rise: float | None = None
        previous_episode: float | None = None
        previous_alarmed: float | None = None
        previous_hypothesis: FaultHypothesis | None = None
        if session_model.detection_eligible:
            revision = session_model.revision
            gap_s = 0.0 if prev_t is None else sample.t - prev_t
            saved = None if prev_t is None else store.load_cusum(session, prev_t, revision)
            if saved is not None:
                # Dates, not evidence: they survive any gap or reconfiguration
                # that discards the accumulators. Dropping them restarted the
                # episode at the first quiet step after a gap, and a fault that
                # reopened minutes later read its own hours of alarm as the day
                # before and was named `aging` (review of #96).
                previous_episode = saved.episode_since
                previous_alarmed = saved.last_alarmed
            if prev_t is None or gap_s > CUSUM_SETTLING_GAP_S:
                settling_since = sample.t
            elif saved is not None and saved.k is not None:
                settling_since = saved.settling_since
                if gap_s <= CUSUM_RESET_GAP_S:
                    previous_scores = saved.scores_for(cusum_config.k, observation_sigmas)
                    # Hysteresis rides on the evidence that justified it. When
                    # the accumulators are discarded — by the gap, or by a `k`
                    # the stored scores were not computed under — the state they
                    # justified goes with them, or the next step would report a
                    # `warning` that no score of its own supports.
                    if previous_scores is not None:
                        previous_alarm = saved.alarm_for(alarm_config) or Alarm.none
                        # The rise window is dated by the same evidence: a gap
                        # that throws the accumulators away throws away the run
                        # of samples they were accumulated over. The episode's
                        # dates are not, and are carried above.
                        previous_rise = saved.rise_since
                        # And the hypothesis rides on the alarm it explained:
                        # under an `h` or release that dropped that alarm, it
                        # explains nothing the next step will answer (review
                        # of #96).
                        if previous_alarm is not Alarm.none:
                            previous_hypothesis = saved.hypothesis
            else:
                legacy_origin = store.legacy_cusum_origin(
                    session,
                    revision,
                    CUSUM_SETTLING_GAP_S,
                    None if saved is None else saved.settling_since,
                )
                settling_since = sample.t if legacy_origin is None else legacy_origin

    new = _advance(prev, sample, session_model.params)
    band = _advance_uncertainty(session, session_model, prev, sample)
    sigmas = None if band is None else band[1]
    scores = None
    alarm = Alarm.none
    hypothesis: FaultHypothesis | None = None
    cusum: CusumStep | None = None
    if settling_since is not None:
        params = session_model.params
        settling_s = CUSUM_SETTLING_CONSTANTS * max(params.tau_o_s, params.tau_w_s)
        normalized = residuals = None
        if sigmas is not None and sample.t - settling_since >= settling_s:
            residuals = _residuals(sample, new)
            oil, hs = residuals
            normalized = (oil / sigmas[0], hs / sigmas[1])
            scores = (previous_scores or CusumState()).advance(*normalized, cusum_config.k)
            if not scores.is_finite:
                # An unrepresentable score would poison every subsequent step.
                scores = None
        alarm = next_alarm(previous_alarm, None if scores is None else scores.score, alarm_config)
        # The run of evidence continues only while the score keeps climbing
        # above zero from a step that is comparable to this one; anything else
        # starts a new run here.
        rise_since = sample.t
        if scores is not None and scores.score > 0.0:
            if previous_scores is None:
                # The first step of fresh accumulators that already scored
                # starts the run, so it belongs to it: dated just before itself,
                # not on itself, or its own window is empty and a single loud
                # sample after a gap or the grace read `cooling_loss` for the
                # ten steps the hold keeps it (review of #96). `prev_t` is the
                # step right before, so nothing from across the gap comes in.
                rise_since = math.nextafter(sample.t, -math.inf) if prev_t is None else prev_t
            elif previous_rise is not None and scores.score >= previous_scores.score:
                rise_since = previous_rise
        alarmed = alarm is not Alarm.none
        episode_since = diagnose.episode_origin(
            sample.t, alarmed, previous_episode, previous_alarmed
        )
        last_alarmed = sample.t if alarmed else previous_alarmed
        # Not called while quiet: the tree answers None without an alarm, and
        # its three window queries are the whole cost of a step (review of #96).
        if alarmed and scores is not None and normalized is not None and residuals is not None:
            hypothesis = _diagnose(
                session,
                session_model.revision,
                sample,
                (residuals, normalized),
                alarmed,
                rise_since,
                episode_since,
                # Only within the episode: the hypothesis of a step that was not
                # alarmed is None, so an episode that closed carries nothing over.
                previous_hypothesis,
            )
        cusum = CusumStep(
            settling_since,
            cusum_config.k,
            scores,
            alarm,
            alarm_config.h,
            alarm_config.release,
            observation_sigmas,
            hypothesis,
            rise_since,
            episode_since,
            last_alarmed,
        )
    try:
        store.commit(
            session,
            sample,
            new,
            prev_t,
            expected_revision=session_model.revision,
            uncertainty=band,
            cusum=cusum,
        )
    except StaleState:
        # A concurrent retry can use the committed output. A different step
        # must be integrated again from the new time or model revision.
        with store.read_snapshot():
            logged = store.load_step(session, sample.t)
            if logged is not None:
                return _replay_step(session, sample, logged)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"session {session!r} moved or was locked while t={request.t}"
            " was integrated; retry",
        ) from None
    if alarm is not reported_alarm:
        # After the commit, not before it: a transition rolled back by StaleState
        # never happened, and a log line claiming it did would be read as the
        # start of a fault that the stored history does not contain.
        #
        # That puts it outside the write lock, so two samples of one session in
        # flight at once can be logged out of order — the opening of an alarm
        # after the closing of it. Ordering the emission would mean logging
        # inside the transaction, which is the rollback problem above, so the
        # record carries the simulated `t` instead and spec §6 says that a
        # consumer orders by it per session, not by arrival.
        _alarm_log.warning(
            "alarm_transition",
            extra={
                "session_id": session,
                "t": sample.t,
                "revision": session_model.revision,
                "alarm_from": str(reported_alarm),
                "alarm_to": str(alarm),
                "score": None if scores is None else scores.score,
                "h": alarm_config.h,
                # The hypothesis of 4.4 rides on the transition line rather
                # than on one of its own: what a log reader wants to know
                # about an alarm is what it was blamed on.
                "fault_hypothesis": None if hypothesis is None else str(hypothesis),
            },
        )
    response = _respond(sample, new, sigmas, scores, alarm, hypothesis)
    if influx_sink is not None:
        # Published only after commit so a rolled-back StaleState never reaches
        # InfluxDB, and omitted on replays so retries do not duplicate points.
        influx_sink.publish(
            StepPoint(
                session_id=session,
                t_sim_s=sample.t,
                I_load=sample.I_load,
                theta_amb=request.theta_amb,
                theta_oil_meas=request.theta_oil_meas,
                theta_oil_pred=response.theta_oil_pred,
                theta_hs_meas=request.theta_hs_meas,
                theta_hs_pred=response.theta_hs_pred,
                residual_oil=response.residual_oil,
                residual_hs=response.residual_hs,
                sigma_residual_oil_k=response.sigma_residual_oil_k,
                sigma_residual_hs_k=response.sigma_residual_hs_k,
                cusum_pos=None if scores is None else scores.positive,
                cusum_neg=None if scores is None else scores.negative,
                cusum_h=alarm_config.h,
                life_consumed_h=response.life_consumed_h,
                alarm=response.alarm,
                fault_hypothesis=response.fault_hypothesis,
                detection_eligible=response.detection_eligible,
            )
        )
    return response


class Confidence95(BaseModel):
    """Intervals [low, high] of the parameters Fase 3 identifies (spec §7).

    R, x and y are fixed by nameplate, so they never get one. Null until the
    identification runs: the keys exist from now on so that filling them in
    does not change the shape.
    """

    tau_o_s: tuple[float, float] | None
    tau_w_s: tuple[float, float] | None
    dtheta_or_k: tuple[float, float] | None
    dtheta_hr_k: tuple[float, float] | None


def _confidence(params: model.TwinParams, half: tuple[float, ...] | None) -> Confidence95:
    return Confidence95(
        **{
            name: None if half is None else _interval(getattr(params, name), half[i])
            for i, name in enumerate(identify.THERMAL_PARAMETER_NAMES)
        }
    )


class QualificationResponse(BaseModel):
    status: Literal["unidentified", "qualified", "rejected"]
    revision: int | None
    trial_id: int | None
    rejected_parameters: tuple[identify.RejectedParameter, ...]


class CandidateResponse(BaseModel):
    trial_id: int
    params: model.TwinParams
    confidence_95: Confidence95


def _qualification(session_model: SessionModel) -> QualificationResponse:
    candidate = session_model.candidate
    rejected: tuple[identify.RejectedParameter, ...] = ()
    if session_model.status == "rejected" and candidate is not None:
        params, _ = trial_parameters(candidate)
        rejected = identify.qualify(params).rejected_parameters
    return QualificationResponse(
        status=session_model.status,
        revision=session_model.revision,
        trial_id=None if candidate is None else candidate.trial_id,
        rejected_parameters=rejected,
    )


class StateResponse(ResidualUncertainty):
    """Current twin parameters, their intervals and accumulated life (spec §6).

    A session with no samples answers 200 with t=null and zero life. Params
    and confidence describe the active model, while candidate and
    qualification describe the latest identification attempt separately.

    An unknown session_id, including a typo, gets that same response: t=null
    means no samples are stored for this id, not that a plant is alive or
    waiting to start. This route cannot distinguish those cases.
    """

    session_id: str
    t: float | None = Field(
        description="Plant time of the session's last sample [s]; null before the first"
    )
    # These are always the parameters actually used to integrate the model.
    params: model.TwinParams
    confidence_95: Confidence95
    life_consumed_h: float
    qualification: QualificationResponse
    candidate: CandidateResponse | None
    detection_eligible: bool


@app.get("/twin/state", response_model=StateResponse)
def twin_state(
    session_id: Annotated[
        str, Query(min_length=1, max_length=SESSION_ID_MAX_LEN)
    ] = DEFAULT_SESSION,
) -> StateResponse:
    with store.read_snapshot():
        state = store.load(session_id)
        session_model = store.load_model(session_id)
        sigmas, cusum = None, None
        if state is not None and session_model.detection_eligible:
            sigmas = store.load_sigmas(session_id, state.t, session_model.revision)
            cusum = store.load_cusum(session_id, state.t, session_model.revision)
    candidate = session_model.candidate
    candidate_response = None
    if candidate is not None and candidate.status == "succeeded":
        params, half = trial_parameters(candidate)
        candidate_response = CandidateResponse(
            trial_id=candidate.trial_id, params=params, confidence_95=_confidence(params, half)
        )
    oil_sigma, hs_sigma = sigmas if sigmas is not None else (None, None)
    return StateResponse(
        sigma_residual_oil_k=oil_sigma,
        sigma_residual_hs_k=hs_sigma,
        session_id=session_id,
        t=None if state is None else state.t,
        params=session_model.params,
        confidence_95=_confidence(session_model.params, session_model.confidence_95),
        life_consumed_h=0.0 if state is None else state.life_consumed_s / 3600.0,
        qualification=_qualification(session_model),
        candidate=candidate_response,
        detection_eligible=cusum is not None
        and cusum.scores_for(cusum_config.k, observation_sigmas) is not None,
    )


class IdentifyRequest(BaseModel):
    """Run the identification trial on the plant posting to ``session_id`` and fit it."""

    model_config = ConfigDict(extra="forbid", strict=True)

    session_id: str = Field(
        default=DEFAULT_SESSION,
        min_length=1,
        max_length=SESSION_ID_MAX_LEN,
        description="Session the plant posts its samples to (firmware TWIN_SESSION_ID)",
    )
    seed: int = Field(
        default=identification_trial.DEFAULT_SEED,
        ge=1,
        le=identification_trial.MAX_SEED,
        description="Seed of the plant's 16-bit PRBS LFSR; zero is its lock-up state",
    )


class IdentifyResponse(BaseModel):
    """Fitted thermal parameters of one trial window (spec §7).

    Params/intervals describe this candidate. Qualification decides the ±10%
    rule; activated confirms it was durably promoted to the session model.
    """

    session_id: str
    trial_id: int
    seed: int
    t_start_s: float = Field(description="Plant time of the trial's first sample [s]")
    t_end_s: float = Field(description="Plant time of the trial's last sample [s]")
    n_samples: int
    params: model.TwinParams
    confidence_95: Confidence95 = Field(description="Marginal 95% intervals, also stored in SQLite")
    confidence_simultaneous_95: Confidence95 = Field(
        description="Approximate joint 95% intervals for the four thermal parameters, "
        "Bonferroni corrected; returned here only, not persisted"
    )
    rms_k: float = Field(description="RMS of the oil and hot-spot residuals together [K]")
    condition_jtj: float = Field(description="cond(J^T J) over the six fitted columns, in SI")
    qualification: QualificationResponse
    activated: bool


class IdentifyErrorDetail(BaseModel):
    code: str
    message: str
    trial_id: int | None


class IdentifyErrorBody(BaseModel):
    detail: IdentifyErrorDetail


def _interval(value: float, half_width: float) -> tuple[float, float]:
    return (value - half_width, value + half_width)


_IDENTIFY_ERRORS: dict[int | str, dict[str, Any]] = {
    code: {"model": IdentifyErrorBody, "description": description}
    for code, description in {
        409: "trial_in_progress, session_mismatch, plant_busy, trial_cancelled,"
        " trial_rejected, trial_lost, window_in_the_past or trial_superseded",
        502: "plant_unreachable or plant_protocol",
        503: "plant_not_configured, store_busy or fit_worker_failed",
        504: "deadline_exceeded",
    }.items()
}
# Two shapes share 422, and a client generated from the schema must see both:
# a request the validator refused (detail is a list) and a window the fit
# refused (incomplete_window, insufficient_excitation, invalid_fit; detail is
# an object).
_IDENTIFY_ERRORS[422] = {
    "model": IdentifyErrorBody | ValidationErrorBody,
    "description": "request validation (detail is a list), or incomplete_window,"
    " insufficient_excitation or invalid_fit (detail is an object)",
}


@app.post("/twin/identify", response_model=IdentifyResponse, responses=_IDENTIFY_ERRORS)
async def twin_identify(request: IdentifyRequest) -> IdentifyResponse:
    """Start the step + PRBS trial on the plant, wait for its window and fit it.

    Blocks for the whole trial: ~41 min of wall clock at 60x compression, with
    a budget of TWIN_IDENTIFY_DEADLINE_S (3000 s by default). A client or proxy
    in front of this route needs a timeout above that. /twin/step keeps being
    served meanwhile: this coroutine only awaits.
    """
    if plant_link is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=IdentifyError(
                503, "plant_not_configured", "set TWIN_PLANT_URL to the ESP32 panel's base URL"
            ).as_detail(),
        )
    try:
        outcome = await identification_trial.run_identification(
            store,
            plant_link,
            request.session_id,
            request.seed,
            settings=identify_settings,
            fit_runner=fit_runner,
        )
    except IdentifyError as e:
        raise HTTPException(status_code=e.status_code, detail=e.as_detail()) from None
    fit = outcome.result
    p = fit.params
    decision = identify.qualify(p)
    return IdentifyResponse(
        session_id=outcome.session_id,
        trial_id=outcome.trial_id,
        seed=outcome.seed,
        t_start_s=outcome.t_start_s,
        t_end_s=outcome.t_end_s,
        n_samples=outcome.n_samples,
        params=p,
        confidence_95=_confidence(p, tuple(float(h) for h in fit.ci95_half_width)),
        confidence_simultaneous_95=_confidence(
            p, tuple(float(h) for h in fit.simultaneous_ci95_half_width)
        ),
        rms_k=fit.rms_k,
        condition_jtj=fit.condition_number,
        qualification=QualificationResponse(
            status=decision.status,
            revision=outcome.model_revision,
            trial_id=outcome.trial_id,
            rejected_parameters=decision.rejected_parameters,
        ),
        activated=outcome.model_revision is not None and decision.status == "qualified",
    )


class ReportNotFound(BaseModel):
    detail: str


_REPORT_MEDIA_TYPES: dict[str, str] = {".pdf": "application/pdf", ".html": "text/html"}


def latest_report(directory: Path | None) -> Path | None:
    """The newest report in `directory`, or None if there is none.

    Newest by modification time and not by name: `twin.report_gen` names a
    report after the commit and the run's end, but a report copied out of a CI
    artifact keeps the name it had and loses nothing by arriving later.

    A PDF wins over an HTML of the same run, whatever the times say:
    `report_gen.py --html` writes the HTML after the PDF, so the newest file was
    the debugging copy and this route served it instead of the report (review of
    #116). The stat is guarded because a file can go between the listing and the
    reading, which answered 500.
    """
    if directory is None or not directory.is_dir():
        return None
    reports: list[tuple[str, float, Path]] = []
    for path in directory.iterdir():
        suffix = path.suffix.lower()
        if suffix not in _REPORT_MEDIA_TYPES:
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if not path.is_file():
            continue
        reports.append((suffix, mtime, path))
    if not reports:
        return None
    # Sort key: PDFs first, then by time. One stem written as both is one
    # report, and the PDF is the one the DoD of 6.1 names.
    return max(reports, key=lambda entry: (entry[0] == ".pdf", entry[1]))[2]


@app.get(
    "/report/latest",
    response_class=FileResponse,
    responses={
        200: {
            "content": {"application/pdf": {}, "text/html": {}},
            "description": "The newest report of TWIN_REPORT_DIR",
        },
        404: {"model": ReportNotFound, "description": "No report has been generated yet"},
    },
)
def report_latest() -> FileResponse:
    """Serve the newest report of `TWIN_REPORT_DIR` (spec §6, WBS 6.1).

    The backend does not generate it: `suite/report_gen.py` reads a run's log
    and writes the file, because a report is of a *suite run* and the backend
    does not run the suite. This route is the delivery half of the DoD — it
    serves what is in the directory and 404s when nothing is.
    """
    report = latest_report(report_dir)
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                "no report yet: generate one with suite/report_gen.py and set "
                "TWIN_REPORT_DIR to its directory"
            ),
        )
    return FileResponse(
        report,
        media_type=_REPORT_MEDIA_TYPES[report.suffix.lower()],
        filename=report.name,
    )
