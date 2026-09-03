# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project state

This repository currently contains **only planning documents** — no firmware, backend, or infrastructure code has been written yet. The two files under `docs/` are the authoritative source of truth for what to build and how:

- `docs/spec-twin-transformador.md` — the **what**: system spec (objective, scope, physics model, API contracts, fault-detection design, success metrics).
- `docs/plano-twin-transformador.md` — the **how**: execution plan (WBS by phase, technical decisions, repo layout to create, gates, risks, definition of done).

Both docs are in Portuguese. Read `plano-twin-transformador.md` §10 ("Próximo passo imediato") before starting any work — it lists the exact bootstrap steps for Phase 0 (repo layout, PlatformIO init, backend init, CI workflow). Do not invent a different repo structure; follow §2 of the plan.

When implementing, work phase by phase as laid out in the plan (`## Fase 0` through `## Fase 6`), and do not start a phase until the previous phase's **Gate** criteria (stated at the end of each phase section) are met. Each phase's DoD/gate is an objective, testable condition — treat it as a checklist, not a suggestion.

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

Planned repo layout (create per `plano-twin-transformador.md` §2 when bootstrapping):

```
firmware/    PlatformIO project (Arduino-ESP32), plant ODE + RK4, HTTP client, dashboard
backend/     FastAPI, src/twin/{api,model,identify,detect,life,storage}.py
wokwi/       diagram.json + wokwi.toml
suite/       system test suite: scenarios/ (YAML fault definitions F-001..F-005, N-001), run_suite.py, report_gen.py
docker-compose.yml   InfluxDB + Grafana (optional)
.github/workflows/ci.yml
docs/        copies of the two spec files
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
