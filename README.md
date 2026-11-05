# Twin Trafo — Digital Twin de Transformador de Potência

[![CI](https://github.com/RukasuDesuu/hotspot-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/RukasuDesuu/hotspot-guard/actions/workflows/ci.yml)

Digital twin de um transformador de potência de distribuição (classe ONAN),
rodando em paralelo a uma planta térmica simulada num ESP32 (Wokwi), com
detecção de falhas incipientes via CUSUM sobre o resíduo térmico e estimativa
de perda de vida útil da isolação (IEC 60076-7).

**Status:** Fase 1 — Planta simulada + link (em andamento).

Documentação completa:
- [`docs/spec-twin-transformador.md`](docs/spec-twin-transformador.md) — especificação do sistema.
- [`docs/plano-twin-transformador.md`](docs/plano-twin-transformador.md) — plano de execução (WBS, gates, decisões técnicas).
- [`CONTRIBUTING.md`](CONTRIBUTING.md) — fluxo de trabalho: branches, rebase, PR, definition of done.

## Estrutura do repositório

```
firmware/    Projeto PlatformIO (ESP32/Arduino) — planta simulada, cliente HTTP, dashboard local
backend/     FastAPI — modelo IEC 60076-7, identificação, detecção CUSUM, vida útil
wokwi/       Diagrama de simulação Wokwi
suite/       Suíte de testes de sistema (cenários de falha F-001..F-005, N-001)
docker-compose.yml   InfluxDB + Grafana (opcional)
docs/        Especificação e plano de execução
```

## Setup local

Pré-requisitos: Python 3.11+, [`uv`](https://docs.astral.sh/uv/), [PlatformIO Core](https://platformio.org/install/cli), Docker (opcional, para InfluxDB/Grafana).

### Backend

```bash
cd backend
uv sync
uv run uvicorn twin.api:app --reload
# GET http://localhost:8000/health -> {"status": "ok"}
```

### Firmware

```bash
cd firmware
pio run           # build
pio run -t upload # flash (hardware físico — fora do escopo V1)
```

Simulação: abra `wokwi/diagram.json` na extensão Wokwi do VS Code, ou via `wokwi-cli`.
Com a simulação rodando, o painel do ESP32 (curvas medido vs. previsto e resíduo)
fica em <http://localhost:8180/>. O navegador precisa de internet para carregar o Chart.js do CDN.

O painel v0 mostra uma visão parcial: busca somente a última resposta a cada 2 s,
enquanto a planta envia uma amostra por segundo de relógio. Amostras intermediárias
podem não aparecer, sobretudo durante a drenagem do backlog; uma excursão curta do
resíduo pode ficar fora do gráfico. As linhas apenas ligam os pontos recebidos.
Para analisar todas as amostras aceitas, use o log Parquet do backend
(`TWIN_SAMPLE_LOG`). O painel indica dados desatualizados após 6 s sem nova resposta
e mostra RTT “—” até existir uma medição. Números grandes são serializados em
notação científica; valores não finitos, inclusive na reconstrução do medido,
deixam a resposta indisponível no painel, preservando o estado do link.

### Stack opcional (InfluxDB + Grafana)

```bash
docker compose up -d
```

## Testes

```bash
cd backend && uv run pytest
```

A suíte de testes de sistema (cenários de falha, `suite/`) é adicionada na Fase 5 — ver o plano de execução.
