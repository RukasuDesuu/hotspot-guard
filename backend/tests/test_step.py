import json

import pytest
from fastapi.testclient import TestClient

from twin.api import app

client = TestClient(app)

VALID_REQUEST = {
    "t": 1234.5,
    "I_load": 0.82,
    "theta_amb": 25.0,
    "theta_oil_meas": 68.4,
    "theta_hs_meas": 84.2,
}

RESPONSE_KEYS = {
    "theta_oil_pred",
    "theta_hs_pred",
    "residual_oil",
    "residual_hs",
    "cusum_pos",
    "cusum_neg",
    "alarm",
    "fault_hypothesis",
    "life_consumed_h",
}


def test_step_valid_request_returns_full_contract() -> None:
    response = client.post("/twin/step", json=VALID_REQUEST)
    assert response.status_code == 200
    body = response.json()
    assert set(body) == RESPONSE_KEYS


def test_step_echoes_measured_temperatures_into_predictions() -> None:
    # Fase 1: o endpoint ecoa a entrada, sem modelo por trás (plano 1.6).
    body = client.post("/twin/step", json=VALID_REQUEST).json()
    assert body["theta_oil_pred"] == VALID_REQUEST["theta_oil_meas"]
    assert body["theta_hs_pred"] == VALID_REQUEST["theta_hs_meas"]
    assert body["residual_oil"] == 0.0
    assert body["residual_hs"] == 0.0
    assert body["cusum_pos"] == 0.0
    assert body["cusum_neg"] == 0.0
    assert body["life_consumed_h"] == 0.0


def test_step_default_alarm_state_is_none_with_no_fault_hypothesis() -> None:
    body = client.post("/twin/step", json=VALID_REQUEST).json()
    assert body["alarm"] == "none"
    assert body["fault_hypothesis"] is None


def test_step_missing_field_is_rejected() -> None:
    payload = {k: v for k, v in VALID_REQUEST.items() if k != "theta_hs_meas"}
    assert client.post("/twin/step", json=payload).status_code == 422


def test_step_wrong_type_is_rejected() -> None:
    payload = {**VALID_REQUEST, "I_load": "not-a-number"}
    assert client.post("/twin/step", json=payload).status_code == 422


@pytest.mark.parametrize("bad", ["0.82", True])
def test_step_coercible_wrong_type_is_rejected(bad: object) -> None:
    # strict=True no model_config: um contrato máquina-a-máquina não coage
    # "0.82" nem true para float. Sem strict, o modo lax aceitaria os dois e
    # este 422 sumiria — daí o teste segurar a propriedade que o CHANGELOG
    # anuncia como parte do contrato congelado.
    payload = {**VALID_REQUEST, "I_load": bad}
    assert client.post("/twin/step", json=payload).status_code == 422


def test_step_negative_load_is_rejected() -> None:
    payload = {**VALID_REQUEST, "I_load": -0.1}
    assert client.post("/twin/step", json=payload).status_code == 422


def test_step_overload_factor_is_rejected() -> None:
    # Spec §4: K = I/I_r é 0…1.5 — acima disso não há significado físico, e um
    # payload assim é sinal de bug (ex: unidade errada) do lado do ESP32.
    payload = {**VALID_REQUEST, "I_load": 1.51}
    assert client.post("/twin/step", json=payload).status_code == 422


def test_step_load_at_upper_bound_is_accepted() -> None:
    payload = {**VALID_REQUEST, "I_load": 1.5}
    assert client.post("/twin/step", json=payload).status_code == 200


def test_step_negative_time_is_rejected() -> None:
    payload = {**VALID_REQUEST, "t": -1.0}
    assert client.post("/twin/step", json=payload).status_code == 422


def test_step_unknown_field_is_rejected() -> None:
    payload = {**VALID_REQUEST, "theta_core_meas": 90.0}
    assert client.post("/twin/step", json=payload).status_code == 422


@pytest.mark.parametrize("field", sorted(VALID_REQUEST))
@pytest.mark.parametrize("bad", ["NaN", "Infinity", "-Infinity"])
def test_step_non_finite_value_is_rejected(field: str, bad: str) -> None:
    # A planta roda RK4 no ESP32: divergência numérica ou sensor falho vira
    # NaN/±inf, e o json.dumps do firmware serializa isso sem reclamar. Sem
    # allow_inf_nan=False + handler de erro, isto dava 200-com-null (campos sem
    # bound) ou 500 (campos com ge=, ao serializar o valor recusado no 422).
    payload = {**VALID_REQUEST, field: float(bad)}
    response = client.post(
        "/twin/step",
        content=json.dumps(payload),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 422
    # O corpo do 422 tem que ser JSON válido — é aqui que o 500 aparecia.
    assert response.json()["detail"]


def test_step_non_finite_value_error_omits_unserializable_input() -> None:
    # O valor não-finito não pode ir para o JSON (o encoder usa allow_nan=False);
    # só esse caso precisa sumir do detail.
    payload = {**VALID_REQUEST, "I_load": float("nan")}
    response = client.post(
        "/twin/step",
        content=json.dumps(payload),
        headers={"content-type": "application/json"},
    )
    assert "input" not in response.json()["detail"][0]


def test_step_ordinary_validation_error_keeps_input_for_debugging() -> None:
    # Ao contrário do caso não-finito acima: um 422 comum (tipo errado) é
    # perfeitamente serializável, então `input` deve sobreviver — é o valor que
    # quem está depurando o payload do ESP32 quer ver.
    payload = {**VALID_REQUEST, "I_load": "not-a-number"}
    body = client.post("/twin/step", json=payload).json()
    assert body["detail"][0]["input"] == "not-a-number"


def test_step_non_finite_nested_in_missing_field_input_still_returns_422() -> None:
    # Regressão (review do #55): num erro `missing` o Pydantic devolve o corpo
    # *inteiro* em `input`, então o NaN fica aninhado. Um ESP32 com defeito pode
    # mandar payload truncado e com NaN na mesma amostra, e checar só o tipo do
    # próprio `input` deixava esse caso virar 500.
    payload = {k: v for k, v in VALID_REQUEST.items() if k != "t"}
    payload["I_load"] = float("nan")
    response = client.post(
        "/twin/step",
        content=json.dumps(payload),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 422
    assert response.json()["detail"]


def test_step_non_finite_inside_extra_field_input_still_returns_422() -> None:
    # Mesma regressão pelo outro lado: em `extra_forbidden` o `input` é uma
    # lista/valor arbitrário, e o NaN pode estar dentro dela.
    payload = {**VALID_REQUEST, "theta_core_meas": [float("nan")]}
    response = client.post(
        "/twin/step",
        content=json.dumps(payload),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 422
    assert response.json()["detail"]
