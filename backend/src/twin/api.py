from enum import StrEnum

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field

# Version tracks the /twin/* API contract, not the package (see CHANGELOG.md).
# 0.2.0 freezes the POST /twin/step request/response shape (Fase 1, tarefa 1.6).
app = FastAPI(title="Twin Trafo Backend", version="0.2.0")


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
    """One plant sample posted by the ESP32. Field names are the wire contract."""

    model_config = ConfigDict(extra="forbid")

    t: float = Field(ge=0.0, description="Plant simulation time [s]")
    I_load: float = Field(ge=0.0, description="Load factor K [p.u.]")
    theta_amb: float = Field(description="Ambient temperature [°C]")
    theta_oil_meas: float = Field(description="Measured top-oil temperature [°C]")
    theta_hs_meas: float = Field(description="Measured hot-spot temperature [°C]")


class StepResponse(BaseModel):
    """Twin prediction, residual, CUSUM state, alarm and consumed life (spec §6)."""

    theta_oil_pred: float
    theta_hs_pred: float
    residual_oil: float
    residual_hs: float
    cusum_pos: float
    cusum_neg: float
    alarm: Alarm
    fault_hypothesis: FaultHypothesis | None = None
    life_consumed_h: float


@app.post("/twin/step", response_model=StepResponse)
def twin_step(sample: StepRequest) -> StepResponse:
    # Fase 1: contract stub. The endpoint echoes the measured temperatures and
    # reports a quiet state; the IEC 60076-7 model, CUSUM and life estimator
    # arrive in Fases 2-4 (plano 1.6: "ecoa entrada, sem lógica ainda").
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
