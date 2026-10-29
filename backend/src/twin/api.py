import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from enum import StrEnum

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from twin.instrumentation import configure_logging, install_instrumentation
from twin.storage import SampleLog, sample_log_from_env

configure_logging()

# Module-level so tests can swap it; None unless TWIN_SAMPLE_LOG is set.
sample_log: SampleLog | None = sample_log_from_env()


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    # The last partial batch (< flush_every rows) would otherwise be lost on a
    # clean shutdown, and the Gate run ends with exactly such a batch.
    if sample_log is not None:
        sample_log.flush()


# Version tracks the /twin/* API contract, not the package (see CHANGELOG.md).
# 0.2.0 froze the POST /twin/step request/response shape (Fase 1, tarefa 1.6);
# 0.3.0 narrows what that shape accepts (I_load capped at the spec's K = 1.5)
# and what a 422 body carries back, both of which clients can observe.
app = FastAPI(title="Twin Trafo Backend", version="0.3.0", lifespan=_lifespan)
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


class HealthResponse(BaseModel):
    status: str


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok")


class Alarm(StrEnum):
    """CUSUM alarm state (spec §8): none < h ≤ warning < 2h ≤ critical."""

    none = "none"
    warning = "warning"
    critical = "critical"


class FaultHypothesis(StrEnum):
    """Heuristic fault class from the residual pattern (spec §6, §8)."""

    cooling_loss = "cooling_loss"
    sensor_bias = "sensor_bias"
    aging = "aging"
    overload = "overload"


class StepRequest(BaseModel):
    """One plant sample posted by the ESP32. Field names are the wire contract.

    Every temperature on the wire is in °C, per spec §6. The backend works in SI
    (Kelvin, seconds); the °C→K conversion happens here at the API boundary —
    that boundary is the "UI layer" of the CLAUDE.md units rule — so nothing
    downstream of this model ever sees °C. The conversion lands with the IEC
    60076-7 model in Fase 2; the current stub still echoes °C straight back.
    """

    # strict=True: a machine-to-machine contract should not silently coerce
    # "0.82" or true into a float — send the right JSON type or get a 422.
    model_config = ConfigDict(extra="forbid", strict=True)

    t: float = Field(ge=0.0, allow_inf_nan=False, description="Plant simulation time [s]")
    # Spec §4: K = I/I_r é definido em 0…1.5; acima disso não há significado
    # físico. A planta (firmware/src/plant.h) declara a mesma faixa, mas só
    # satura K negativo em runtime — o limite superior é checado aqui.
    I_load: float = Field(ge=0.0, le=1.5, allow_inf_nan=False, description="Load factor K [p.u.]")
    theta_amb: float = Field(allow_inf_nan=False, description="Ambient temperature [°C]")
    theta_oil_meas: float = Field(
        allow_inf_nan=False, description="Measured top-oil temperature [°C]"
    )
    theta_hs_meas: float = Field(
        allow_inf_nan=False, description="Measured hot-spot temperature [°C]"
    )


class StepResponse(BaseModel):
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


@app.post("/twin/step", response_model=StepResponse)
def twin_step(sample: StepRequest) -> StepResponse:
    # Fase 1: contract stub. The endpoint echoes the measured temperatures and
    # reports a quiet state; the IEC 60076-7 model, CUSUM and life estimator
    # arrive in Fases 2-4 (plano 1.6: "ecoa entrada, sem lógica ainda").
    if sample_log is not None:
        sample_log.append(**sample.model_dump())
    return StepResponse(
        theta_oil_pred=sample.theta_oil_meas,
        theta_hs_pred=sample.theta_hs_meas,
        residual_oil=0.0,
        residual_hs=0.0,
        cusum_pos=0.0,
        cusum_neg=0.0,
        alarm=Alarm.none,
        fault_hypothesis=None,
        life_consumed_h=0.0,
    )
