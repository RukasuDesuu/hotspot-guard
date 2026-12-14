# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project state

**The code of Fases 0–5 is on `main`, and so are tasks 6.1 to 6.4 of Fase 6; the last gate *measured* is still Gate 3 → 4.** Read that sentence twice, because the two halves pull apart: the WBS ran ahead of the gates. Gate 4 → 5 (inject F-001, the burnt fan, by hand in Wokwi and see `warning` < 30 min, `critical` < 45 min, the hypothesis right) and Gate 5 → 6 (the whole suite green in a clean environment, ROC AUC > 0.95 for F-001..F-004) have **not** been measured, and on today's numbers neither would pass. What is left of the plan, in order:

1. **Two decisions on #94 that only the project owner can take**, both carried since Fase 4 and both failing the suite today (`suite/known-failures.yaml` tolerates exactly these two, each with its issue): *when the F-001 clock starts* — `τ_o × 1.4` changes only the transient, so injected at the 06 h valley that spec §9 prescribes it leaves 1.57 σ of evidence in 30 min and `warning` comes at a 54 min median (5.2) and AUC 0.895 inside the deadline (5.3; 1.000 without it), against 22 min when injected on the 18 h ramp; and *how F-005 gets its critical alarm* — plant and twin integrate the same ODE from the same K, so an overload leaves only sensor noise in the residual and needs a load or hotspot limit rule that is not the CUSUM's. Measurements in `docs/validation/alarm-4-3.md`, `diagnosis-4-4.md`, `suite-5-2.md` and `metrics-5-3.md`.
2. **The Gate 4 → 5 measurement**, a PR of its own (the Wokwi run with a clean build and session, judged by the suite's `--driver recorded`), once the condition it is measured under is decided. The criterion text is not changed in the PR that measures it — `CONTRIBUTING.md`, "Fases e gates".
3. **Gate 5 → 6**, same rule.
4. **Fase 6 leftover:** 6.5 (tag `v1.0.0` + release notes with artifacts, #38), plus the Gate 6 → done check (`make demo` from a clean clone, suite green, < 15 min; today it runs in 10 min 22 s but is not green, for the two reasons in item 1).

Which task closed in which commit is in the CHANGELOG and `git log`, not here — a pointer that names open PRs is stale the day they merge. The decisions each task *measured* rather than chose are under "Decisões da X.Y" in `docs/plano-twin-transformador.md` §3, and the evidence behind them in `docs/validation/`. Ignore §10 of the plan ("Próximo passo imediato"): it is the Fase 0 bootstrap, long done, and following it would recreate a structure that already exists.

**Settled, do not reopen:** Gate 3 → 4 was met in #84 (`0ef064a`): 20/20 seeds recover the four thermal parameters together inside the 95 % simultaneous CIs, cond(JᵀJ) 3.79e6–4.38e6 against 10⁸ (`docs/validation/gate-3-4.md`, which keeps the earlier failing run under marginal CIs on purpose; the statistical contract is spec §7). The alarm threshold is h = 12.0, calibrated against the measured false-alarm rate (#95, closing #93), and the post-activation thermal step never reaches the alarm because the settling grace restarts on every activation (#95, closing #90). The two-rules-for-one-bar problem of the gate battery (#79) and the slow battery running on every push (#89, moved to `suite-nightly.yml` by #115) are closed.

**Other open items live on #94**, the umbrella issue, rather than here: the CI lint/format holes (`ruff format --check` absent, `firmware/tools/` outside ruff and clang-format), whether the suite should identify the plant per seed instead of activating the nameplate fit, how `detection_delay` aggregates seeds (median vs worst seed), whether the wokwi-cli end-to-end orchestration of #30's DoD is met, and the sensor σ declared to the twin that nothing checks (an 8 % underestimate spends the whole false-alarm budget of spec §12, `docs/validation/sigma-fuzz-5-4.md`). Known defects are tracked as issues and must not be re-solved inside a WBS task: **#67** (a sample gap is invisible to the detector because `dt` is in neither the response nor the log), **#71** (the plant has no per-boot run identity: it restarts at `t = 0` with a fixed sensor seed, so a reboot under the same `session_id` replays the previous run's samples and gets their stored responses back with 200, while anything at or below the old session's last `t` that is not a byte-identical replay gets 409; the Parquet sample log keeps every POST but carries no `session_id` to tell the runs apart; **#68** reports the same defect). #76 and #88 were closed by #125 and #124.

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
             shares it instead of copying it. The CUSUM/band/alarm/hypothesis overlay on the
             panel is `dashboard_view.cpp` (task 4.6).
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
             (task 4.4). The system suite's code lives here too, behind the thin scripts in
             `suite/`: `scenario.py` the YAML schema (5.1), `suite_run.py` the runner with its
             `host` and `recorded` drivers and `criteria.py` what each criterion counts (5.2),
             `host_plant.py` the firmware's C++ plant compiled and driven from Python,
             `metrics.py` delay/TPR/FPR/ROC (5.3), `sigma_fuzz.py` the σ fuzzing of N-001 (5.4),
             `known_failures.py` the nightly baseline (5.5), `report_gen.py` the per-run PDF
             (6.1) and `demo_video.py`/`demo_capture.py`/`demo_live.py` the 6.4 video and its
             live counterpart. The 20-seed battery that closed Gate 3 → 4 is
             `tests/test_gate_3_4.py`, marked `slow` and run by the nightly, not on push.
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
             tolerates is for the PR that measures it, not for these targets. `make demo-live`
             replays the video's run live for a screen recording, `make demo-video` regenerates
             the MP4
docker-compose.yml   InfluxDB + Grafana (optional), with healthchecks; the datasource and the two
             dashboards are provisioned from `grafana/` (task 6.2), and `twin.influx` is the
             optional sink that feeds them when `TWIN_INFLUX_URL` is set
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
docs/        the spec and the plan; `validation/` the measurement behind each task and gate
             (named `<topic>-<task>.md`), `demo/` the 6.4 video and its sources,
             `requisitos-entrega.md` the final deliverable (a Drive folder, not the repo) and
             `artigo/` the paper draft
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
`GET /report/latest` are served today (plus `GET /metrics`, registered by `instrumentation.py` and out of the contract); the one route below that is not served says so, so a route listed here is not necessarily one to call. The served version lives in `FastAPI(version=...)` and in the CHANGELOG, and is deliberately not repeated here.

- `POST /twin/step` — plant posts a sample, twin returns prediction + residual + CUSUM state + alarm + life consumed (the CUSUM, alarm and hypothesis fields stay quiet until Fase 4). See §6 of the spec for the exact JSON shape — treat it as the canonical contract; bump a version and add a CHANGELOG entry on any change.
- `POST /twin/identify` — runs least-squares identification over a test-signal window (step + PRBS) and returns the fitted params with both the marginal `confidence_95` and the simultaneous `confidence_simultaneous_95` (Bonferroni over the four parameters), plus `qualification` and `activated`.
- `GET /twin/state` — the active twin params with their marginal intervals, the latest `candidate`, `qualification`, `detection_eligible`, the residual σ of the uncertainty band and the accumulated life.
- `POST /tests/run` — planned in spec §6, **not served**: Fase 5 shipped the suite as a CLI
  (`suite/run_suite.py`, `make suite`) and the nightly workflow instead.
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
