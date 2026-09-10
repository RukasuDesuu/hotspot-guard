# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project state

**Fase 0 (Fundação) is complete and Gate 0 → 1 ("CI verde end-to-end num commit trivial") is met** — CI runs green on `main`. The repo is therefore no longer plans-only: the firmware, backend, Wokwi and infrastructure skeletons all exist (see the repo layout below). What exists is scaffolding — none of the thermal plant, twin model, identification, detection or life-estimation logic has been written yet.

**Fase 1 — Planta simulada + link is the phase currently open.** Before starting work, read `docs/plano-twin-transformador.md` §3, section "Fase 1": tasks 1.1–1.7 and the **Gate 1 → 2** criteria (median round-trip < 200 ms, 3600 consecutive samples with no loss, Parquet log written by the backend). Ignore §10 ("Próximo passo imediato") — it describes the Fase 0 bootstrap, which is already done; following it would recreate a structure that is already in place.

The two files under `docs/` remain the authoritative source of truth for what to build and how:

- `docs/spec-twin-transformador.md` — the **what**: system spec (objective, scope, physics model, API contracts, fault-detection design, success metrics).
- `docs/plano-twin-transformador.md` — the **how**: execution plan (WBS by phase, technical decisions, repo layout, gates, risks, definition of done).

Both docs are in Portuguese; this file is in English — keep it that way. `CONTRIBUTING.md` is the process source of truth (branches, rebase, PR rules, phase/gate discipline); do not restate its rules here, link to it.

Work phase by phase as laid out in the plan (`## Fase 0` through `## Fase 6`), and do not start a phase until the previous phase's **Gate** criteria (stated at the end of each phase section) are met. Each gate is an objective, testable condition — treat it as a checklist, not a suggestion.

**Routine — keep this file current:** reviewing `CLAUDE.md` is part of closing a phase gate. When a gate passes, the "Project state" section above (phase completed, phase now open, the next-step pointer) and the repo layout below get updated to match reality, in a `docs/` PR of their own — the same separation `CONTRIBUTING.md` requires between measuring a gate and changing what it says. A reader who follows a stale pointer redoes finished work.

## What this project is

A digital twin of a distribution-class ONAN power transformer, modeled per **IEC 60076-7** (loading guide for oil-immersed transformers). Two independent processes run in parallel and are compared to detect incipient faults:

1. **ESP32 firmware** (Wokwi-simulated) runs a simulated thermal *plant* — the "real" transformer — with configurable sensor noise and fault injection.
2. **Python backend** (FastAPI) runs the *twin* — a nominal IEC 60076-7 model with no faults — and compares its prediction against what the plant reports.

The residual between plant and twin (oil temperature, hotspot temperature) is monitored with a bilateral CUSUM detector; sustained deviation triggers alarms and a heuristic fault classification (sensor drift, cooling loss, oil aging, cyclic overload). The twin also integrates hotspot temperature via the Arrhenius/Montsinger aging law to estimate consumed insulation life.

**Key point:** the twin is *not* in the control loop — it only observes. Communication is plant → backend over HTTP JSON (`POST /twin/step`), one-directional per sample, with retry and offline buffering on the ESP32 side.

## Planned architecture (from the spec)

```
ESP32 (Wokwi)                          FastAPI backend
 - thermal plant sim (RK4, dt=1s)  --> POST /twin/step -->  IEC 60076-7 nominal model
 - simulated sensors + noise/bias                            CUSUM + uncertainty band
 - fault injection (local only)    <-- JSON response  <--    life estimator (Arrhenius)
 - local HTML dashboard                                      structured log
                                                                   |
                                                                   v
                                                        InfluxDB + Grafana (optional)
```

## Repo layout (already exists — do not recreate it)

Created at the Fase 0 bootstrap, matching §2 of the plan. Several directories hold only a skeleton; the phase that fills each one in is noted, so an empty-looking directory is not an invitation to restructure the repo.

```
firmware/    PlatformIO project (Arduino-ESP32); src/main.cpp is still the blink from Fase 0.
             Plant ODE + RK4, HTTP client, fault injection and dashboard arrive in Fase 1.
backend/     FastAPI; src/twin/api.py serves /health only.
             model/identify/detect/life/storage modules arrive in Fases 2-4.
wokwi/       diagram.json (ESP32 devkit + SSD1306 OLED + 4 LEDs) + wokwi.toml
suite/       system test suite: README + empty scenarios/;
             F-001..F-005, N-001, run_suite.py and report_gen.py arrive in Fase 5.
docker-compose.yml   InfluxDB + Grafana (optional), with healthchecks
.github/workflows/ci.yml   jobs: backend (Python 3.11 and 3.12) + firmware (pio check/run, clang-format)
CONTRIBUTING.md   branch naming, rebase policy, PR requirements, phase/gate discipline
README.md    setup instructions + CI badge + current-phase status line
docs/        the spec and the plan
```

## Locked technical decisions (do not deviate without updating the plan)

| Area | Choice |
|---|---|
| ESP32 framework | Arduino-ESP32, built with PlatformIO |
| MCU integration | RK4, fixed dt = 1 s, no dynamic allocation |
| Backend integration | `scipy.integrate.solve_ivp` (LSODA — system is stiff: τ_o ≫ τ_w) |
| Backend framework | FastAPI + uvicorn, Python 3.11+ |
| Serialization | Pydantic v2, validated at the API boundary |
| Persistence | SQLite (single file) + Parquet dump for offline analysis |
| Parameter identification | `scipy.optimize.least_squares` (TRF), bounded, seeded with nameplate values |
| Fault detection | Bilateral CUSUM (Page), defaults k=0.5, h=5.0 |
| Uncertainty propagation | Monte Carlo (N=500), cached, invalidated on re-identification |
| Tests | pytest + hypothesis (fuzzing on noise parameters); explicit `np.random.default_rng(seed)` everywhere |
| CI | GitHub Actions, matrix {Python 3.11, 3.12} × ubuntu-latest |
| Dashboard | Plain HTML + Chart.js via CDN, served directly from the ESP32 — no frontend framework |
| Units | SI throughout the code (Kelvin, seconds); convert only at the UI layer |

## API contract (backend)

- `POST /twin/step` — plant posts a sample, twin returns prediction + residual + CUSUM state + alarm + life consumed. See §6 of the spec for the exact JSON shape — treat it as the canonical contract; bump a version and add a CHANGELOG entry on any change.
- `POST /twin/identify` — runs least-squares identification over a test-signal window (step + PRBS), returns fitted params with 95% CI.
- `GET /twin/state` — current twin params, confidence intervals, accumulated life.
- `POST /tests/run` — triggers the fault-injection test suite against the simulated plant.
- `GET /report/latest` — latest run's PDF/HTML report.

## Definition of done (global, from the plan §7)

1. Lint (`ruff` + `clang-format`) and type-check (`mypy --strict` on the backend) pass.
2. New lines have ≥ 80% test coverage.
3. Comments explain *why*, not *what*.
4. CI is green on the PR.
5. Any API contract change bumps a version and gets a CHANGELOG entry.
6. No `TODO`/`FIXME` without a linked issue.

## Explicit anti-scope for V1 (plan §9)

Do not add: auth/authz beyond the local `/fault/inject` endpoint, multi-tenancy, a frontend framework/component library, latency optimization below 100ms, electromagnetic/harmonics/inrush modeling, or managed cloud deployment. Physical hardware, LSTM-based predictive maintenance, and multi-unit federation are explicitly out of scope for V1 (spec §14).
