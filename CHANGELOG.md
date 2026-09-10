# Changelog

Todas as mudanças notáveis deste projeto são documentadas aqui.

O formato segue [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/).
A numeração de versão referida abaixo é a **versão da API do backend**
(`FastAPI(version=...)` em `backend/src/twin/api.py`), que versiona o contrato
dos endpoints `/twin/*`. Conforme DoD §7 do plano, qualquer mudança em contrato
de API exige bump dessa versão e uma entrada neste arquivo.

## [Não lançado]

Fase 1, tarefa 1.6: primeiro corte de `POST /twin/step`. O contrato do
endpoint fica **congelado** antes da Fase 2 — ainda sem modelo por trás.

### Adicionado
- `POST /twin/step`: request Pydantic v2 (`StepRequest`, `extra="forbid"`)
  valida `t` ≥ 0, `I_load` ≥ 0, `theta_amb`, `theta_oil_meas`,
  `theta_hs_meas`; entrada malformada → 422.
- Response (`StepResponse`) com a forma final do contrato (spec §6):
  `theta_oil_pred`, `theta_hs_pred`, `residual_oil`, `residual_hs`,
  `cusum_pos`, `cusum_neg`, `alarm`, `fault_hypothesis`, `life_consumed_h`.
- `alarm` e `fault_hypothesis` como enums (`Alarm`, `FaultHypothesis`), não
  strings livres.

### Comportamento provisório
- O endpoint ecoa `theta_*_meas` em `theta_*_pred` e zera resíduo, CUSUM e
  vida; `alarm = none`, `fault_hypothesis = null`. Modelo IEC 60076-7,
  CUSUM e estimador de vida entram nas Fases 2-4.

### Alterado
- `FastAPI(version=...)`: `0.1.0` → `0.2.0` (primeiro contrato `/twin/*`).

## [0.1.0] — 2026-09-02

Fundação do repositório (Fase 0). Ainda **não há contrato de API estável**:
apenas `GET /health` existe, e a versão `0.1.0` marca o ponto de partida.

### Adicionado
- Layout do repo conforme plano §2: `firmware/`, `backend/`, `wokwi/`,
  `suite/`, `docker-compose.yml`, `.github/workflows/ci.yml`.
- `backend/`: esqueleto FastAPI (uv, Python 3.11+), `GET /health` → 200,
  `FastAPI(title="Twin Trafo Backend", version="0.1.0")`. Lint (`ruff`),
  type-check (`mypy --strict`) e `pytest` verdes.
- `firmware/`: projeto PlatformIO (Arduino-ESP32), blink hello-world que
  builda com `pio run`.
- `wokwi/`: `diagram.json` inicial (ESP32 + 4 LEDs de status + OLED SSD1306)
  e `wokwi.toml`.
- `docker-compose.yml`: InfluxDB 2.7 + Grafana com healthchecks (opcional).
- CI GitHub Actions: matriz `{3.11, 3.12}`, lint + mypy + pytest no backend,
  `pio check` + `pio run` + `clang-format` no firmware.

[Não lançado]: https://github.com/RukasuDesuu/hotspot-guard/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/RukasuDesuu/hotspot-guard/releases/tag/v0.1.0
