# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project state

**Fases 0, 1, 2 and 3 are complete.** The latest gate met is **Gate 3 → 4**, measured in PR #84 (`0ef064a`): over the 20 fixed seeds of the gate battery, driven by the real C++ plant, sensors and test signal with four off-nominal parameters, the four thermal parameters are recovered *together* inside the 95 % simultaneous CIs in 20/20 runs, cond(JᵀJ) stays between 3.79e6 and 4.38e6 against the 10⁸ ceiling, convergence and the ±10 % qualification are 20/20, and the RMS of 0.29558–0.30500 K matches the 0.3 K injected. The identification by least squares, the physical bounds, the intervals from JᵀJ, `POST /twin/identify`, the per-session qualification/activation and the Monte Carlo band on the residual all exist and are exercised by tests. `docs/validation/gate-3-4.md` keeps the evidence, including the earlier run that failed under marginal CIs and was deliberately not erased; the statistical contract (simultaneous vs marginal coverage) is §7 of the spec.

**Fase 4 — Detecção e diagnóstico is the phase currently open.** Before starting work, read `docs/plano-twin-transformador.md` §3, section "Fase 4": tasks 4.1–4.6 and the **Gate 4 → 5** criteria (inject F-001, the burnt fan, by hand and observe `warning` inside 30 min, `critical` inside 45 min, and the hypothesis classified correctly). Which tasks are already closed, and by which commit, is in the CHANGELOG and in `git log`, not here — a pointer that names open PRs is stale the day they merge. Ignore §10 ("Próximo passo imediato") — it describes the Fase 0 bootstrap, which is already done; following it would recreate a structure that is already in place.

**The two decisions Fase 4 inherited, #90 and #93, were settled in task 4.3** and are written down in `docs/plano-twin-transformador.md` §3, Fase 4, under "Decisões da 4.3": the alarm threshold is h = 12.0, calibrated against the measured false-alarm rate, and the post-activation thermal step (up to 5.5 K in oil, 7.8 K in the hotspot, decaying with τ̂_o ≈ 9,000 s) is covered by the settling grace the detector already restarts on every activation, so it never reaches the alarm. `docs/validation/cusum-4-2.md` keeps the measurements behind the detector's gap and settling constants — a sample gap corrupts the twin's own state, not just the accumulated evidence — and `docs/validation/alarm-4-3.md` the threshold calibration, including the one thing the threshold cannot fix: how much load moves after the fault decides the delay, so F-001 (τ_o × 1.4) injected at the 06 h the suite prescribes leaves 1.57 σ of evidence in the 30 min the Gate 4 → 5 allows against 5.72 σ at 18 h, and `warning` takes 48 min against 22. The gate's criterion is deliberately unchanged by that PR; defining the condition to measure it under is an open item on #94 and belongs to a gate PR of its own, as `CONTRIBUTING.md` requires.

**Task 4.4 measured a second thing the detector cannot do:** an overload is invisible to it. Plant and twin integrate the same ODE from the same K, so F-005 (K peak 1.0 → 1.3) leaves nothing but sensor noise in the residual and never alarms — spec §9 asks that scenario for a *critical alarm*, which needs a load or hotspot limit rule that is not the CUSUM's and not Fase 4's. The hypothesis tree, its measured thresholds and the accuracy they buy (117/120 at the first alarmed sample over the scenarios the detector does see, and ≥ 98.4 % over every alarmed sample of an episode; both windows are anchored on origins the detector carries per step, not on fixed spans, and count only steps the detector scored) are in `docs/validation/diagnosis-4-4.md`.

Other known gaps are tracked as issues rather than fixed inline, so do not re-solve them inside a WBS task: **#67** (a sample gap is invisible to the detector because `dt` is in neither the response nor the log), **#71** (the plant has no per-boot run identity: it restarts at `t = 0` with a fixed sensor seed, so a reboot under the same `session_id` replays the previous run's samples and gets their stored responses back with 200. What stalls is the twin's own history in SQLite: it does not advance until plant time passes the old session's last `t`, and anything at or below that which is not a byte-identical replay gets 409 — a `t` the first run never recorded as much as a different reading at one it did. The Parquet sample log is written before that check, so it keeps every POST, replays and refusals included, but carries no `session_id` to tell the runs apart; **#68** reports the same defect), **#76** (the OpenAPI of `POST /twin/step` declares neither 409 nor 503) and three left over from closing Fase 3: **#79** (the gate's bar is the literal `>= 19` in `backend/tests/test_gate_3_4.py` while the 3.4 battery computes its own with `stats.binom.ppf`, so the repo holds two rules for one question; the probability of a correct estimator failing a 20-seed battery against 19/20 measures ~8.8 %), **#88** (`test_under_excited_window_is_refused` no longer asserts *why* an under-excited window was refused). **#89** (the gate battery running unmarked in both matrix legs) was closed by #115, which moved the `slow` batteries to `suite-nightly.yml`; since the post-merge review of that PR they also run on a `pull_request` that touches the files they measure, so the Gate 3 → 4 evidence no longer depends on somebody remembering to dispatch the job.

The two files under `docs/` remain the authoritative source of truth for what to build and how:

- `docs/spec-twin-transformador.md` — the **what**: system spec (objective, scope, physics model, API contracts, fault-detection design, success metrics).
- `docs/plano-twin-transformador.md` — the **how**: execution plan (WBS by phase, technical decisions, repo layout, gates, risks, definition of done).

Both docs are in Portuguese; this file is in English — keep it that way. `CONTRIBUTING.md` is the process source of truth (branches, rebase, PR rules, phase/gate discipline); do not restate its rules here, link to it.

Work phase by phase as laid out in the plan (`## Fase 0` through `## Fase 6`), and do not start a phase until the previous phase's **Gate** criteria (stated at the end of each phase section) are met. Each gate is an objective, testable condition — treat it as a checklist, not a suggestion.

**Routine — keep this file current:** reviewing `CLAUDE.md` is part of closing a phase gate. When a gate passes, the "Project state" section above (phase completed, phase now open, the next-step pointer) and the repo layout below get updated to match reality, in a `docs/` PR of their own — the same separation `CONTRIBUTING.md` requires between measuring a gate and changing what it says. A reader who follows a stale pointer redoes finished work.

## What this project is

A digital twin of a medium-power ONAN/ONAF transformer (25 MVA; "medium power" is definition 3.2 of the
standard, and the dual designation is the alternative-cooling example of IEC 60076-2:2011 clause 4.2),
modeled per **IEC 60076-7:2018** (loading guide for oil-immersed transformers). The model is
the standard's **reduced form**: Equations (5) to (8) with the three thermal constants at
k11 = k21 = k22 = 1, which Table 4 does not recommend for ONAN/ONAF and which costs the hot-spot
overshoot of Figure 14. `docs/spec-twin-transformador.md` §4.1 declares that reduction and the other
eleven conformance points, four of which invoke **IEC 60076-1:2011** or **IEC 60076-2:2011** rather than
-7 (paper type, fixed ambient, the Clause 7 limits that are *not* evaluated, the integration-step rule of
6.4/8.2.3, the cooling-code designation, why x and y are -7's and not -2's, Δθ_hr = H·g from a mandatory
heat-run study, and the insulation system). IEC 60076-11 is the dry-type part and does not apply. Do not
restate those points here, and do not "fix" one of them inside an unrelated task. Two independent processes run in parallel and are compared to detect incipient faults:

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
             tests, link and panel harnesses). The identification test signal (step + PRBS) is
             `trial_signal.cpp`, built in with `-DTWIN_IDENTIFICATION_TRIAL=1`. `fault_inject.cpp`
             is the injectable-fault whitelist of spec §9 plus the controller behind
             `POST /fault/inject` (task 4.5); the degradation itself is inline in
             `fault_inject.h` so that the host harness `tools/plant_trajectory.cpp --fault`
             shares it instead of copying it. The CUSUM/band/hypothesis overlay on the panel is
             `dashboard_view.cpp` (task 4.6, merged in #100).
backend/     FastAPI. `src/twin/api.py` serves `/health`, `POST /twin/step` (prediction, residual,
             consumed life and the residual σ), `GET /twin/state`, `POST /twin/identify` and
             `GET /report/latest` (the newest report of `TWIN_REPORT_DIR`, a PDF preferred over an
             HTML of the same run);
             `model.py` is the IEC ODE on LSODA, `life.py` the
             Arrhenius integration, `storage.py` the SQLite state plus the Parquet dump,
             `link_report.py` the Gate 1 → 2 report and `instrumentation.py` the JSON log + `/metrics`.
             `identify.py` fits the four thermal parameters by least squares inside physical bounds
             and derives the marginal and simultaneous 95 % intervals from JᵀJ, with the ±10 %
             qualification against the nameplate; `identification_trial.py` is the trial window
             orchestrated by `POST /twin/identify`, and `uncertainty.py` the Monte Carlo (N = 500)
             band on the residual (task 4.1). `detect.py` is the bilateral CUSUM (task 4.2),
             `alarm.py` the none/warning/critical state machine with hysteresis (task 4.3) and
             `diagnose.py` the heuristic hypothesis from the residual pattern and the load
             (task 4.4). The panel overlay of 4.6 merged in #100, so the code of Fase 4 is
             complete and what remains of the phase is the Gate 4 → 5 measurement.
             The 20-seed battery that closed
             Gate 3 → 4 is `tests/test_gate_3_4.py`, marked `slow`.
wokwi/       diagram.json (ESP32 devkit + SSD1306 OLED + 4 LEDs), wokwi.toml, run_gate_1_2.sh
suite/       system test suite: the F-001..F-005 and N-001 scenarios in YAML (5.1), the headless
             runner `run_suite.py` (5.2, code in `twin.suite_run`/`twin.criteria`) and
             `report_gen.py` (6.1, code in `twin.report_gen`): the per-run PDF, built from a run's
             JSONL log with weasyprint, served by `GET /report/latest`. `known-failures.yaml` is
             the nightly baseline (5.5).
Makefile     the repository's entry point (task 6.3): `make` lists the targets and `make demo`
             goes from a fresh clone to the PDF report — dependencies, the six scenarios against
             the C++ plant, the 5.3 metrics and the 6.1 report. `make demo` prints the raw verdict
             (exit 1 today, on the two failures of #94, which it names while it runs); `make suite`
             is the regression ratchet, judged against `suite/known-failures.yaml`. What the Gate 6
             tolerates is for the PR that measures it, not for these targets
docker-compose.yml   InfluxDB + Grafana (optional), with healthchecks
.github/workflows/ci.yml   per push: backend (Python 3.11 and 3.12, `-m "not slow"`) + firmware
             (pio check/run, clang-format)
.github/workflows/suite-nightly.yml   schedule + workflow_dispatch: the whole system suite with
             the 5.3 metrics as artifacts, judged against `suite/known-failures.yaml`, and the
             `slow` batteries the push job deselects (task 5.5). It also runs on a `pull_request`
             that touches what those batteries measure, and then runs the batteries alone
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
| Fault detection | Bilateral CUSUM (Page), k=0.5; alarm threshold h=12.0, calibrated in task 4.3 against the measured false-alarm rate (`docs/validation/alarm-4-3.md`) — the plan's original 5.0 gave ~247 false episodes per 30 simulated days |
| Uncertainty propagation | Monte Carlo (N=500), cached, invalidated on re-identification |
| Tests | pytest + hypothesis (fuzzing on noise parameters); explicit `np.random.default_rng(seed)` everywhere |
| CI | GitHub Actions, matrix {Python 3.11, 3.12} × ubuntu-latest |
| Dashboard | Plain HTML + Chart.js via CDN, served directly from the ESP32 — no frontend framework |
| Units | SI throughout the code (Kelvin, seconds); convert only at the UI layer |

## API contract (backend)

The planned surface, from §6 of the spec. `GET /health`, `POST /twin/step`, `GET /twin/state`, `POST /twin/identify` and
`GET /report/latest` are served today (plus `GET /metrics`, registered by `instrumentation.py` and out of the contract); the phase that adds each of the others is marked, so a route listed here is not a route to call yet. The served version lives in `FastAPI(version=...)` and in the CHANGELOG, and is deliberately not repeated here.

- `POST /twin/step` — plant posts a sample, twin returns prediction + residual + CUSUM state + alarm + life consumed (the CUSUM, alarm and hypothesis fields stay quiet until Fase 4). See §6 of the spec for the exact JSON shape — treat it as the canonical contract; bump a version and add a CHANGELOG entry on any change.
- `POST /twin/identify` — runs least-squares identification over a test-signal window (step + PRBS) and returns the fitted params with both the marginal `confidence_95` and the simultaneous `confidence_simultaneous_95` (Bonferroni over the four parameters), plus `qualification` and `activated`.
- `GET /twin/state` — the active twin params with their marginal intervals, the latest `candidate`, `qualification`, `detection_eligible`, the residual σ of the uncertainty band and the accumulated life.
- `POST /tests/run` *(Fase 5)* — triggers the fault-injection test suite against the simulated plant.
- `GET /report/latest` — serves the newest report in `TWIN_REPORT_DIR` (`.pdf` or `.html`, newest by
  mtime, a PDF preferred over an HTML of the same run), 404 when there is none. The backend does not
  generate it: a report is of a *suite run*, and `suite/report_gen.py` writes it.

## Definition of done (global, from the plan §7)

1. Lint (`ruff` + `clang-format`) and type-check (`mypy --strict` on the backend) pass.
2. New lines have ≥ 80% test coverage.
3. Comments explain *why*, not *what*.
4. CI is green on the PR.
5. Any API contract change bumps a version and gets a CHANGELOG entry.
6. No `TODO`/`FIXME` without a linked issue.

## Explicit anti-scope for V1 (plan §9)

Do not add: auth/authz beyond the local `/fault/inject` endpoint, multi-tenancy, a frontend framework/component library, latency optimization below 100ms, electromagnetic/harmonics/inrush modeling, or managed cloud deployment. Physical hardware, LSTM-based predictive maintenance, and multi-unit federation are explicitly out of scope for V1 (spec §14).
