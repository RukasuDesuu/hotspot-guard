# Gate 3 → 4 — protocolo da issue #22

## Revisão: intervalos simultâneos

O contrato estatístico revisado está no
[PR #85](https://github.com/RukasuDesuu/hotspot-guard/pull/85), separado da
implementação. A API 0.10.0 acrescenta `confidence_simultaneous_95` em
`POST /twin/identify`: ICs simultâneos aproximados de 95% por Bonferroni,
com meia-largura `t.ppf(1-0.05/(2*4), 2*N-6)*sqrt(diag(covariance))`.
O nível da família vem da fórmula, sem calibração nas 20 seeds
([NIST](https://itl.nist.gov/div898/handbook/prc/section4/prc473.htm)).
Os ICs marginais existentes, a covariância, o ajuste, o SQLite e a
qualificação permanecem inalterados. O cálculo simultâneo conserva as
hipóteses residuais e a aproximação por linearização da covariância.

O gate usa os quatro ICs simultâneos e mantém ≥19/20, cond(JᵀJ) <10⁸,
seeds 0–19, ruído, dt e janela. O JSON registra `ci95`/`covered` marginais,
`ci95_simultaneous`/`simultaneous_covered` simultâneos,
`marginal_joint_recoveries` e `joint_recoveries` separadamente.
A MC independente da tarefa 3.4 também verifica os intervalos simultâneos
nas seeds 1000–1039 (≥36/40), mantendo todas as verificações marginais.
Os resultados finitos não demonstram cobertura universal; a aprovação do
gate depende também da revisão separada do contrato.

## Protocolo original: intervalos marginais

Protocolo fixado antes da primeira bateria, conforme o plano de execução da
[issue #22](https://github.com/RukasuDesuu/hotspot-guard/issues/22#issuecomment-6666732323).

- Planta: `plant.cpp` real, RK4 com dt = 1 s; sensores `sensors.cpp` reais
  (PCG32/Box–Muller, σ = 0,3 K e bias zero, inclusive na primeira leitura).
- Ground truth: τ_o = 9.720 s, τ_w = 394,8 s, Δθ_or = 57,2 K,
  Δθ_hr = 21,85 K. R = 6, x = 0,8, y = 1,3 permanecem na placa.
- Seeds dos sensores: 0–19, sem seleção posterior. Seed do sinal: 0xACE1,
  separada das seeds dos sensores porque zero trava o LFSR.
- Janela: sinal embarcado completo, t = 0–147.600 s, sem recorte,
  2.461 amostras a cada 60 s; K = 0,3 por 63.000 s, K = 1 por
  63.000 s, depois 21.600 s de PRBS ±0,15, bits de 300 s.
- Condição inicial: `plant_reset` no equilíbrio de K(0), como no driver de
  ensaio existente; o estimador ajusta os dois estados iniciais como nuisance
  parameters, usando as primeiras leituras ruidosas como chute.
- Coleta: metadados `I_load_before` emitidos por `trial_signal::Profile`,
  validados com `window_from_samples`, a mesma função da orquestração.
- Inferência: `fit` real (TRF/LSODA, chute de placa, ICs atuais), seguida
  de `qualify` real, sem mocks nem alterações nos limites ou no modelo.
- Recuperação por run: os **quatro** valores verdadeiros pertencem aos
  respectivos ICs 95%; exigir ≥19/20. Reportar também cobertura marginal.
- Exigir convergência, intervalos finitos/ordenados, qualificação e
  cond(JᵀJ) < 10⁸ nas seis colunas em SI em todas as runs.

Quatro ICs **marginais** de 95% não garantem cobertura **conjunta** de 95%.
Uma falha do critério conjunto permanece falha do gate; não trocar seeds,
ampliar intervalos nem redefinir recuperação depois de observar os resultados.

O driver existente `firmware/tools/plant_trajectory.cpp` será estendido, em
vez de duplicar compilação/integração em outro executável. A forma curta
`--trial tau_o_s`, usada pelo teste lento da issue #80, permanece disponível.

## Reprodução e evidências

```bash
cd backend
uv run pytest tests/test_gate_3_4.py -q -s --basetemp=/tmp/hotspot-gate-3-4
```

A bateria grava `/tmp/hotspot-gate-3-4/gate-3-4.json` antes das asserções,
com protocolo, commit, árvore suja, versões numéricas, parâmetros, ICs, RMS,
condicionamento, qualificação, tempo e motivo de falha por seed, além do
agregado. No CI o JSON é preservado mesmo em falha. Os dados gerados não
entram no Git. Atualizações de fase em CLAUDE/README ficam em PR docs separado.

## Medição original — 19/11/2026

**Gate reprovado:** 17/20 recuperações conjuntas (85%), abaixo de 19/20.
Convergência e qualificação: 20/20. cond(JᵀJ) ficou entre
3.789.283 e 4.381.481, abaixo de 10⁸ em todas as runs.
RMS entre 0,29558 K e 0,30500 K, compatível com o ruído de 0,3 K.

Coberturas marginais: τ_o 19/20, τ_w 20/20, Δθ_or 18/20 e Δθ_hr 19/20.
A distinção marginal/conjunta não autoriza reinterpretar os resultados:
nem o critério conjunto nem uma regra de ≥19/20 por parâmetro passam.
Os ICs e o estimador permanecem inalterados. Fase 4 não está liberada.

Medição no checkout baseado em `f49ddc8` com as alterações deste PR
(`tracked_changes=true` no JSON), Python 3.11 e driver host compilado com
Zig/Clang. O CI repete a bateria com GCC no Linux e Python 3.11/3.12.

| Seed | Quatro ICs recuperados | cond(JᵀJ) | RMS (K) | Parâmetros fora do IC |
|---|---|---|---|---|
| 0 | sim | 4198697 | 0.29558 | — |
| 1 | sim | 4147603 | 0.30476 | — |
| 2 | sim | 4150552 | 0.30155 | — |
| 3 | sim | 3902016 | 0.29858 | — |
| 4 | sim | 4072556 | 0.30258 | — |
| 5 | não | 3990281 | 0.30039 | dtheta_hr_k |
| 6 | sim | 4097436 | 0.29805 | — |
| 7 | sim | 4065378 | 0.29855 | — |
| 8 | sim | 4066430 | 0.29663 | — |
| 9 | sim | 4073274 | 0.29886 | — |
| 10 | não | 4078980 | 0.29907 | tau_o_s, dtheta_or_k |
| 11 | sim | 4034585 | 0.29930 | — |
| 12 | sim | 4141345 | 0.29689 | — |
| 13 | sim | 4059740 | 0.29823 | — |
| 14 | sim | 4042802 | 0.29843 | — |
| 15 | sim | 4060022 | 0.29713 | — |
| 16 | sim | 4250662 | 0.30250 | — |
| 17 | não | 4054020 | 0.30500 | dtheta_or_k |
| 18 | sim | 3789283 | 0.29978 | — |
| 19 | sim | 4381481 | 0.29866 | — |

## Revisão independente das falhas

Nas seeds 5, 10 e 17, uma auditoria sem repetir o ajuste comparou a trajetória
C++ à solução exponencial exata por intervalo: diferença máxima de
2,79 × 10⁻¹² K. ICs recalculados com o Jacobiano da solução exata diferiram
até 1,68% em largura; a correção local do ótimo foi inferior a 0,006
meia-largura de IC. Nenhuma das falhas desapareceu nessa verificação.

Não foi identificado defeito concreto de alinhamento, integração ou inferência
que justificasse alterar o código para aprovar a bateria. O resultado é
estatisticamente plausível para ICs marginais e não demonstra a recuperação
conjunta exigida. Qualquer revisão do protocolo/critério requer discussão e
PR docs separado, conforme `CONTRIBUTING.md`. Essa revisão está no PR #85;
a medição original acima permanece registrada como reprovada.
