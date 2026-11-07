# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project state

**Fases 0, 1 and 2 are complete.** The latest gate met is **Gate 2 → 3**, measured in PR #70 (`51c6ce0`): with identical parameters on both sides the noiseless residual peaks at 7.34e-4 K, the worst |μ| over 200 series is 0.0293 K, KS rejections are 11/200 at α = 0.05 (the test's own limit is 22/200), the p-values are uniform (p = 0.13) and the pooled σ is 0.2993 K against the 0.3 K injected. The thermal plant, the HTTP link with offline buffering, the nominal twin, the residual, the life estimator and the embedded panel all exist and are exercised by tests.

**Fase 3 — Identificação com incerteza is the phase currently open.** Before starting work, read `docs/plano-twin-transformador.md` §3, section "Fase 3": tasks 3.1–3.7 and the **Gate 3 → 4** criteria (a synthetic plant with known parameters recovered inside the 95 % CI in ≥ 95 % of 20 seeded runs, and cond(JᵀJ) < 10⁸ — a worse condition number means the test signal needs more excitation). Tasks 3.1 (test signal) and 3.2 (the least-squares fit) are merged; 3.3 onwards are open. Which task a given commit closed is in the CHANGELOG and in `git log`, not here — a pointer that names open PRs is stale the day they merge. Ignore §10 ("Próximo passo imediato") — it describes the Fase 0 bootstrap, which is already done; following it would recreate a structure that is already in place.

Two known gaps are tracked as issues rather than fixed inline, so do not re-solve them inside a WBS task: **#67** (a sample gap is invisible to the detector because `dt` is in neither the response nor the log) and **#71** (the plant has no per-boot run identity: it restarts at `t = 0` with a fixed sensor seed, so a reboot under the same `session_id` replays the previous run's samples and gets their stored responses back with 200. What stalls is the twin's own history in SQLite: it does not advance until plant time passes the old session's last `t`, and anything at or below that which is not a byte-identical replay gets 409 — a `t` the first run never recorded as much as a different reading at one it did. The Parquet sample log is written before that check, so it keeps every POST, replays and refusals included, but carries no `session_id` to tell the runs apart; **#68** reports the same defect).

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

Created at the Fase 0 bootstrap, matching §2 of the plan, and filled in phase by phase since. Where a module is still missing, the phase that adds it is noted, so an empty-looking directory is not an invitation to restructure the repo.

```
firmware/    PlatformIO project (Arduino-ESP32). Thermal plant ODE + RK4 (`plant.cpp`), sensor layer
             with gaussian noise and bias (`sensors.cpp`), daily load profile in PROGMEM
             (`load_profile.cpp`), HTTP client with timeout/retry (`twin_client.cpp`, `twin_wire.cpp`),
             300-sample offline ring and backlog drain (`sample_ring.cpp`, `twin_drain.cpp`) and the
             embedded HTML panel (`dashboard.cpp`, `dashboard_view.cpp`). Unit tests live in `test/`
             and run on the `native` env against the Arduino stubs in `test/native_stubs/`; `tools/`
             holds host-side helpers (profile generation, the plant trajectory used by the backend
             tests, link and panel harnesses). The test signal of task 3.1 (step + PRBS) is
             `trial_signal.cpp`, built in with `-DTWIN_IDENTIFICATION_TRIAL=1`;
             `POST /fault/inject` arrives in Fase 4.
backend/     FastAPI. `src/twin/api.py` serves `/health`, `POST /twin/step` (prediction, residual and
             consumed life) and `GET /twin/state`; `model.py` is the IEC ODE on LSODA, `life.py` the
             Arrhenius integration, `storage.py` the SQLite state plus the Parquet dump,
             `link_report.py` the Gate 1 → 2 report and `instrumentation.py` the JSON log + `/metrics`.
             `identify.py` fits the four thermal parameters by least squares (task 3.2); the physical
             bounds, the 95 % intervals from JᵀJ, the `POST /twin/identify` route, the acceptance
             criterion and the 20-seed recovery test that closes the gate are the rest of Fase 3
             (tasks 3.3-3.7), and `detect.py` plus the
             alarm/diagnosis modules arrive in Fase 4.
wokwi/       diagram.json (ESP32 devkit + SSD1306 OLED + 4 LEDs), wokwi.toml, run_gate_1_2.sh
suite/       system test suite: README + empty scenarios/;
             F-001..F-005, N-001 and run_suite.py arrive in Fase 5, report_gen.py in Fase 6.
docker-compose.yml   InfluxDB + Grafana (optional), with healthchecks
.github/workflows/ci.yml   jobs: backend (Python 3.11 and 3.12) + firmware (pio check/run, clang-format)
CHANGELOG.md   Keep a Changelog; it carries the backend API version, which is the `/twin/*`
             contract version — a contract change bumps it and adds an entry here. The number
             itself lives in `FastAPI(version=...)` and in this file, not in a third place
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

The planned surface, from §6 of the spec. Only `GET /health`, `POST /twin/step` and `GET /twin/state` are served today (plus `GET /metrics`, registered by `instrumentation.py` and out of the contract); the phase that adds each of the others is marked, so a route listed here is not a route to call yet.

- `POST /twin/step` — plant posts a sample, twin returns prediction + residual + CUSUM state + alarm + life consumed (the CUSUM, alarm and hypothesis fields stay quiet until Fase 4). See §6 of the spec for the exact JSON shape — treat it as the canonical contract; bump a version and add a CHANGELOG entry on any change.
- `POST /twin/identify` *(Fase 3, task 3.5)* — runs least-squares identification over a test-signal window (step + PRBS), returns fitted params with 95% CI.
- `GET /twin/state` — current twin params, confidence intervals, accumulated life. The interval keys exist and are null until the identification of Fase 3 fills them in.
- `POST /tests/run` *(Fase 5)* — triggers the fault-injection test suite against the simulated plant.
- `GET /report/latest` *(Fase 6)* — latest run's PDF/HTML report.

## Definition of done (global, from the plan §7)

1. Lint (`ruff` + `clang-format`) and type-check (`mypy --strict` on the backend) pass.
2. New lines have ≥ 80% test coverage.
3. Comments explain *why*, not *what*.
4. CI is green on the PR.
5. Any API contract change bumps a version and gets a CHANGELOG entry.
6. No `TODO`/`FIXME` without a linked issue.

## Explicit anti-scope for V1 (plan §9)

Do not add: auth/authz beyond the local `/fault/inject` endpoint, multi-tenancy, a frontend framework/component library, latency optimization below 100ms, electromagnetic/harmonics/inrush modeling, or managed cloud deployment. Physical hardware, LSTM-based predictive maintenance, and multi-unit federation are explicitly out of scope for V1 (spec §14).
