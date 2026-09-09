# Changelog

Todas as mudanças notáveis deste projeto são documentadas aqui.

O formato segue [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/).
A numeração de versão referida abaixo é a **versão da API do backend**
(`FastAPI(version=...)` em `backend/src/twin/api.py`), que versiona o contrato
dos endpoints `/twin/*`. Conforme DoD §7 do plano, qualquer mudança em contrato
de API exige bump dessa versão e uma entrada neste arquivo.

## [Não lançado]

_Fase 1 congela o contrato de `POST /twin/step` (tarefa 1.6). A entrada
correspondente e o bump de versão entram aqui quando isso acontecer._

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
