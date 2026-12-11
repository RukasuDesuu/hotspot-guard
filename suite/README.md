# suite/

Suíte de testes de sistema (cenários de falha injetável F-001..F-005, N-001).

Populada na Fase 5 — ver `docs/plano-twin-transformador.md` §3, "Fase 5 — Suíte de testes automatizada".

- `scenarios/` — definições YAML dos cenários; schema e loader em `backend/src/twin/scenario.py`
  (`load_suite`), testados em `backend/tests/test_scenarios.py`.
- `run_suite.py` — runner headless (tarefa 5.2): roda os cenários, escreve um log estruturado
  JSONL e sai 0 só se todos baterem a métrica. É um ponto de entrada; o código é
  `backend/src/twin/suite_run.py` (runner) e `criteria.py` (o que cada critério conta), onde ruff,
  `mypy --strict` e o pytest alcançam. `--help` lista as opções; o que a execução obrigou a decidir
  está em `docs/validation/suite-5-2.md`.
- métricas da tarefa 5.3 — `--metrics-dir <dir>` no runner escreve atraso de detecção, TPR, FPR
  e curva ROC com AUC em três CSVs e dois PNGs (300 dpi). O código é
  `backend/src/twin/metrics.py`; o que a ROC significa para um CUSUM e os números medidos estão em
  `docs/validation/metrics-5-3.md`.
- fuzzing do σ do sensor (tarefa 5.4) — `python -m twin.sigma_fuzz` roda **a N-001** com o σ do
  sensor sorteado por semente, log-uniforme em [0,10; 0,60] K e declarado ao twin, e agrupa os
  episódios na taxa por 30 dias do próprio YAML. O código é `twin.sigma_fuzz` e a bateria de 100
  sementes é `backend/tests/test_sigma_fuzz_5_4.py` (marcada `slow`, 1 min 17 s). Números e o que
  um σ **mal declarado** custa em `docs/validation/sigma-fuzz-5-4.md`.
- `known-failures.yaml` — o baseline que o job noturno da 5.5 tolera: as falhas já medidas e em
  aberto na #94, uma a uma, com a issue que rastreia cada uma. Semântica e por que ele existe em
  `backend/src/twin/known_failures.py`; é um catraca, não um silenciador — uma falha fora da lista
  reprova, e uma da lista que volte a passar **também** reprova. Passado ao runner com
  `--known-failures`; sem a opção, o código de saída é o da 5.2, sem mudança.
- `report_gen.py` — relatório PDF por run (tarefa 6.1). Lê o log JSONL que `run_suite.py --log`
  escreveu e escreve um PDF autocontido: parâmetros ativos + IC, veredito de cada critério da
  spec §9, métricas da 5.3, vida consumida por semente e hash do commit, com as três figuras de
  300 dpi embutidas. Código em `backend/src/twin/report_gen.py`, servido por `GET /report/latest`
  (`TWIN_REPORT_DIR`). **Ele lê, não recalcula**, e não declara gate nenhum passado — o que a
  tarefa mediu, inclusive por que uma run da suíte não traz parâmetros identificados e por que a
  vida consumida é a do twin e não a da planta, está em `docs/validation/report-6-1.md`.

## Onde isso roda (tarefa 5.5)

A suíte **não** roda a cada push: `.github/workflows/suite-nightly.yml` a dispara por `schedule`
(03:17 BRT) e por `workflow_dispatch`, com o log JSONL e os CSV/PNG da 5.3 como artefatos da run,
e no mesmo workflow rodam as baterias `slow` que o job de push deixou de rodar (#89). O badge da
suíte no README é desse workflow, e o que ele afirma é "nenhuma regressão nova". Medições e
limitações em `docs/validation/ci-nightly-5-5.md`.

Precisa do ambiente do backend (o twin é importado) e de um compilador C++ (a planta é a do
firmware, compilada na hora):

```bash
R="uv run --project backend python suite/run_suite.py"
$R --log run.jsonl                                   # a suíte inteira, ~11 min
$R --scenario F-001 --seeds 2                        # um cenário, rápido
$R --driver recorded --scenario F-001 --db wokwi/.wokwi/state.db
$R --log run.jsonl --metrics-dir metrics/          # + CSV e PNG da 5.3
uv run --project backend python suite/report_gen.py run.jsonl --out suite/reports/  # PDF da run
uv run --project backend python -m twin.sigma_fuzz --jobs 4   # fuzzing de sigma na N-001, ~1 min
```

## O que os cenários medem (e o que não medem)

- **A suíte não é o Gate 4 → 5.** A F-001 codifica o prazo da spec §9 (detecção em 45 min); o gate
  pede `warning` em 30 min **e** `critical` em 45. Uma F-001 verde não demonstra o gate.
- **Critérios de frequência são medidos sobre `seeds` sementes de ruído** (TPR, acerto da
  classificação, taxa de falso alarme); os demais valem em toda semente. A N-001 é uma taxa sobre
  100 × 24 h somados, não uma contagem numa run: ver o comentário no YAML.
- **Custo de relógio.** Somadas as sementes, a suíte é ~331 dias simulados (F-001/F-002/F-004/F-005
  20 × 24 h, F-003 5 × 30 dias, N-001 100 × 24 h), mais os 150 dias do braço nominal que a ROC da
  F-003 exige — ~481 dias ao todo. Na compressão de 60× do firmware, em série, isso seria ~192 h de
  parede, e a semente do sensor é fixa em tempo de compilação, então pelo ESP32 cada semente seria
  um build. A 5.2 resolveu isso dirigindo a planta de host (o mesmo C++, compilado aqui): 0,79 ms
  por passo pela rota real, **a suíte inteira em ~11 min**, com a F-003 como caminho crítico. O
  caminho do ESP32 é o driver `recorded`, que julga uma sessão gravada pelo mesmo avaliador.
- **Cada run leva um dia simulado de condicionamento antes do cenário.** A carência do detector é
  5·τ_o ≈ 12,5 h, e a injeção às 6 h da spec §9 cairia dentro dela; o aquecimento é de 24 h para o
  "6 h" continuar sendo a mesma hora do perfil diário. Nada dele conta como evidência.
- **Hoje a suíte reprova**, em dois critérios já conhecidos: a F-001 detecta em 54 min de mediana
  contra os 45 min da spec, e a F-005 não alarma (planta e twin integram a mesma EDO a partir do
  mesmo K). Números e protocolo em `docs/validation/suite-5-2.md`; os dois itens estão na #94.
- **A taxa de falso alarme é σ-invariante — se o twin souber o σ.** A 5.4 mediu **0,30 falso
  alarme por 30 dias** sobre 100 sementes com σ sorteado entre 0,10 K e 0,60 K, contra < 1 da spec
  §12. Mas `z = resíduo/σ`: com o σ **mal declarado**, 8 % de subestimação já gasta o orçamento
  inteiro, e ao dobro a taxa vai a ~960 por 30 dias. Ver `docs/validation/sigma-fuzz-5-4.md`.
- **As métricas não decidem nada.** O código de saída é dos critérios da spec §9; a 5.3 mede o
  detector ao lado deles. O que ela não consegue medir sai nulo com o motivo — sem a N-001 na
  execução não há braço nominal, logo não há FPR nem AUC.

