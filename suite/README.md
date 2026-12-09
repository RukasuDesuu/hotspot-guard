# suite/

Suíte de testes de sistema (cenários de falha injetável F-001..F-005, N-001).

Populada na Fase 5 — ver `docs/plano-twin-transformador.md` §3, "Fase 5 — Suíte de testes automatizada".

- `scenarios/` — definições YAML dos cenários; schema e loader em `backend/src/twin/scenario.py`
  (`load_suite`), testados em `backend/tests/test_scenarios.py`.
- `run_suite.py` — orquestra o ESP32 via `/fault/inject`, roda headless.
- `report_gen.py` — métricas (TPR/FPR, curva ROC), CSV + plots.

## O que os cenários medem (e o que não medem)

- **A suíte não é o Gate 4 → 5.** A F-001 codifica o prazo da spec §9 (detecção em 45 min); o gate
  pede `warning` em 30 min **e** `critical` em 45. Uma F-001 verde não demonstra o gate.
- **Critérios de frequência são medidos sobre `seeds` sementes de ruído** (TPR, acerto da
  classificação, taxa de falso alarme); os demais valem em toda semente. A N-001 é uma taxa sobre
  100 × 24 h somados, não uma contagem numa run: ver o comentário no YAML.
- **Custo de relógio.** Somadas as sementes, a suíte é ~191 dias simulados (F-001/F-002/F-004
  20 × 24 h, F-003 30 dias, F-005 24 h, N-001 100 × 24 h). Na compressão de 60× do firmware, em
  série, isso é ~76 h de parede; a 5.2 precisa paralelizar sementes ou dirigir a planta de host, e a
  5.5 já prevê job nightly. Registrado na #94.

