# suite/

Suíte de testes de sistema (cenários de falha injetável F-001..F-005, N-001).

Populada na Fase 5 — ver `docs/plano-twin-transformador.md` §3, "Fase 5 — Suíte de testes automatizada".

- `scenarios/` — definições YAML dos cenários; schema e loader em `backend/src/twin/scenario.py`
  (`load_suite`), testados em `backend/tests/test_scenarios.py`.
- `run_suite.py` — orquestra o ESP32 via `/fault/inject`, roda headless.
- `report_gen.py` — métricas (TPR/FPR, curva ROC), CSV + plots.
