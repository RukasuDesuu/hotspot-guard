# CUSUM bilateral (tarefa 4.2) — medições e origem das constantes

Registro do que a revisão do [PR #87](https://github.com/RukasuDesuu/hotspot-guard/pull/87)
mudou entre o primeiro e o último commit, e por quê. As constantes do detector saíram de
medições, não de escolha de projeto, e o número que justifica cada uma não sobrevive no código:
sem este arquivo, uma leitura futura veria `30 * 60.0` sem saber que 60 min reprova e 30 min
passa, e poderia "arredondar" o valor.

## Os três commits

| Commit | O que ajustou | Por quê |
|---|---|---|
| `21540c5` | Recursão bilateral de Page sobre o resíduo normalizado por canal, os quatro acumuladores persistidos no mesmo commit SQLite da amostra, e a carência de `5 × max(τ_o, τ_w)` a partir da primeira amostra da revisão qualificada | Tarefa 4.2 (issue #24). A carência existe por causa do #90: ativar um ajuste novo preserva o estado térmico instantâneo e troca os parâmetros, então o resíduo dá um degrau e decai |
| `33a32e4` | Uma lacuna de amostras passa a reiniciar a carência, e a evidência persistida passa a ser vinculada ao `k` que a gerou (coluna nova em `step_cusum`, com migração) | A primeira versão só zerava os acumuladores depois da lacuna. O problema não era o histórico do CUSUM: era o **estado do twin**, integrado com o teto de `MAX_SUBSTEPS` e com K suposto linear ao longo da lacuna. Medições abaixo |
| `cb604f4` | Separa os dois efeitos em dois limites (`CUSUM_RESET_GAP_S` e `CUSUM_SETTLING_GAP_S`), valida os quatro acumuladores individualmente, e documenta o SQLite mínimo e o novo significado de `detection_eligible` | Um limite único de 120 s para as duas coisas custava 12,5 h simuladas de cegueira por três amostras perdidas, o que torna um cenário da Fase 5 immensurável. Medições abaixo |

Este arquivo entra no mesmo PR, no commit seguinte: as medições que justificam as três
linhas acima não cabem num comentário de código e não estavam em lugar nenhum do
repositório.

## Protocolos

As duas medições usam a planta real, não uma reimplementação:

- **A — ponta a ponta pela API.** `tests/plant_mirror.plant_run` roda o `plant.cpp` do firmware
  sobre a tabela diária, com `sensors.cpp` (σ = 0,3 K). Um ajuste real de
  `identify.fit` sobre o ensaio embarcado completo (seed 0, cond(JᵀJ) = 3,9·10⁶) é ativado como
  modelo da sessão, e as amostras são postadas em `POST /twin/step`. Mede o que o detector faz.
- **B — erro sistemático puro.** Mesma planta, sem ruído, twin com `kPlantNominal` nos quatro
  parâmetros, integrando com `api._intervals` + `model.step`. O resíduo na amostra que fecha a
  lacuna é então só o erro de interpolação de K sobre ela. Varrido nos 1.440 horários de início
  de um dia. Mede de onde vem o limite.

## Por que a lacuna precisa reiniciar a carência

Protocolo A, removendo N amostras consecutivas depois da carência, com a retomada imediata de
`21540c5`:

| lacuna | r_óleo na volta | r_hs na volta | z_óleo | CUSUM 4 amostras depois |
|---|---|---|---|---|
| 1 h | −0,70 K | +0,15 K | −2,3 | 0,75 (recupera) |
| 3 h | +3,56 K | +9,81 K | +11,9 | 105 |
| 6 h | +14,85 K | +22,84 K | +49,5 | 280 |

O ponto não é o pico de uma amostra: com 3 h de lacuna o resíduo fica em +3,2…+3,6 K amostra
após amostra, porque é o estado do twin que saiu do lugar, e ele só reconverge com τ_o ≈ 2,5 h.
Zerar os acumuladores não ajuda — eles sobem de novo imediatamente, agora alimentados por um z
de dois dígitos. Com os defaults da #24 isso é um alarme crítico falso garantido numa planta
saudável.

O anel offline do firmware guarda 300 amostras (5 h) e é drenado com os `t` originais na cadência
nominal, caso em que não há lacuna nenhuma. A lacuna real aparece quando o anel transborda, isto
é numa interrupção acima de 5 h — exatamente a pior faixa da tabela.

Com `cb604f4`, nenhuma dessas amostras é pontuada, e quando o detector volta (12,5 h simuladas
depois, com os parâmetros nominais) o twin já reconvergiu: resíduo de óleo de +0,06 K a +0,21 K
nos três casos.

## Por que os limites são 120 s e 30 min

`CUSUM_RESET_GAP_S = 2 * PROFILE_STEP_S` tolera **uma** leitura perdida na cadência de 60 s antes
de descartar a evidência. É o menor valor que não pune uma falha de transmissão isolada.

`CUSUM_SETTLING_GAP_S = 30 min` é o maior intervalo cuja interpolação ainda cabe no deadband.
Protocolo B, 1.440 horários de início:

| lacuna | erro bruto óleo / hotspot | max \|z\| com σ = 0,3 K |
|---|---|---|
| 30 min | 0,052 K / 0,146 K | 0,17 / **0,49** |
| 60 min | 0,327 K / 0,538 K | 1,09 / **1,79** |

Com k = 0,5, um z sustentado de 0,49 não acumula nada e um de 1,79 acumula. A medição
independente do autor do PR chegou ao mesmo lugar por outro caminho: com lacuna de 60 min a
retomada imediata cruzaria h = 5 em 110 dos 1.440 horários.

**Limitação conhecida:** a margem são 2 % (0,49 contra 0,50) e `z = erro/σ`, com σ vindo de
`TWIN_SENSOR_SIGMA_OIL_K` e `TWIN_SENSOR_SIGMA_HS_K`. Com σ = 0,1 K a mesma lacuna de 30 min dá
`max|z| = 1,46` e volta a acumular de forma sustentada. O limite está calibrado para o σ padrão
de 0,3 K e para o perfil diário atual; mudar qualquer um dos dois exige repetir o protocolo B.

## As três faixas, conferidas pela API

Protocolo A, bordas incluídas:

| lacuna | elegível na volta | acumuladores |
|---|---|---|
| 60 s (cadência) | sim | continuam (0,970 → 1,530) |
| 120 s (borda, inclusive) | sim | continuam |
| 180 s | sim | reiniciam do zero |
| 30 min (borda, inclusive) | sim | reiniciam do zero |
| 31 min | não | carência recomeça |
| 61 min | não | carência recomeça |

## A banda da tarefa 4.1 entrega a hipótese de Page

Protocolo A, 1.410 amostras pontuadas (23,5 h simuladas) com planta nominal e sem falha:
σ_óleo = σ_hs = 0,3001 K; resíduo com média −0,005 K e desvio 0,301 K; **z com média −0,016,
desvio 1,003 e autocorrelação de lag 1 de −0,01**. A entrada do CUSUM é N(0,1) independente, que
é a hipótese sob a qual o ARL de Page é calculado. Antes de atribuir um falso alarme à banda,
repetir esta medição.

## Em aberto para a tarefa 4.3 (issue #25)

Na mesma corrida acima, **sem falha nenhuma**, o CUSUM cruza h = 5,0 em 3 episódios
(46 das 1.410 amostras), com `max(cusum_pos) = 12,16` e `max(cusum_neg) = 5,12`. Isso é a
aritmética dos defaults, não defeito da implementação: a DoD da #24 fixa k = 0,5 e h = 5,0, o ARL₀
de Page nesse ponto é da ordem de 465 amostras por acumulador, e são **quatro** acumuladores a
60 s — da ordem de um cruzamento falso a cada 8 h simuladas. O **Gate 4 → 5** pede `warning` em
menos de 30 min simulados após a injeção da F-001, então a escolha de h (ou a decimação das
amostras) na 4.3 precisa ser feita contra esse número. Histerese não resolve: o problema é a taxa,
não o chattering.

## Nota para o dimensionamento da Fase 5

A carência usa o τ_o da revisão qualificada, não o teto de 21.600 s da faixa de busca do ajuste
(issue #80). A qualificação de ±10 % sobre 9.000 s permite τ_o de 8.100 a 9.900 s, ou seja
**11 h 15 min a 13 h 45 min simulados** de carência antes de qualquer pontuação. Essa janela entra
no planejamento de cada cenário, antes da injeção da falha, para que o atraso de alarme seja
medido a partir da falha.
