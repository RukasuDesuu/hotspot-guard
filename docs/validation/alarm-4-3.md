# Alarme none/warning/critical (tarefa 4.3) — calibração do limiar

Registro das medições que escolheram `h` e a banda de liberação da histerese, e do que elas
dizem sobre o **Gate 4 → 5**. Existe pelo mesmo motivo que
[`cusum-4-2.md`](cusum-4-2.md): as constantes saíram de medição, não de escolha de projeto, e o
número que justifica cada uma não sobrevive no código.

A pergunta é a da [issue #93](https://github.com/RukasuDesuu/hotspot-guard/issues/93): o padrão
`h = 5,0` do plano cruza o limiar três vezes em 23,5 h de planta **sadia**. A spec §12 pede
**menos de um falso alarme por mês simulado** (o cenário N-001 da §9), e o Gate 4 → 5 pede
`warning` em menos de 30 min simulados depois da injeção da F-001. As duas coisas se medem contra
o mesmo `h`.

## Decisão

| Constante | Valor | Onde |
|---|---|---|
| `TWIN_CUSUM_H` | **12,0** (era 5,0) | `backend/src/twin/detect.py` |
| `TWIN_CUSUM_K` | 0,5 (inalterado) | `backend/src/twin/detect.py` |
| `TWIN_ALARM_RELEASE` | **1,0** (= 2k) | `backend/src/twin/alarm.py` |
| Decimação das amostras | **não** | — |

As faixas continuam as da spec §8: `none` abaixo de `h`, `warning` em `[h, 2h)`, `critical` em
`[2h, ∞)`, sobre o maior dos quatro acumuladores. Com `h = 12` o `critical` fica em 24.

## Protocolos

- **A — falso alarme.** A revisão do #87 mediu, na planta real e pela API, que a entrada do
  detector é N(0,1) independente (`z` com média −0,016, desvio 1,003, autocorrelação de lag 1 de
  −0,01; ver `cusum-4-2.md`). Essa é exatamente a hipótese sob a qual o ARL de Page é definido, e
  é o que permite medir a taxa de falso alarme sobre `z` sintético em vez de 30 dias simulados de
  planta: 400 fluxos independentes × 30.000 amostras = 12 milhões de amostras de 60 s,
  ou **8.333 dias simulados**, com os quatro acumuladores e `k = 0,5`.
  A tabela da seção 1 conta **subidas acima de `h`** — não amostras acima dele —, o que é um
  limite superior para os alarmes que a máquina de estados abre: a banda de liberação só pode
  juntar subidas vizinhas num episódio só, nunca separá-las. Na mesma sequência, as 31 subidas
  brutas de um fluxo viram 23 episódios com a banda. `test_false_alarm_rate_at_the_calibrated_threshold`
  mede os episódios, com `CusumState.advance` e `next_alarm`, que são as funções que a API chama.
- **B — atraso de detecção da F-001.** A planta é o `plant.cpp` do firmware, compilado no host
  sobre a tabela diária, com os parâmetros trocados em `t_falha` por `τ_o × 1,4` (a definição da
  F-001 na spec §9) — o mesmo caminho do `plant_trajectory.cpp`, com um `main` que aceita
  multiplicadores de parâmetro e o instante da falha. O twin é o `model.step` do backend com os
  parâmetros de placa, integrado com a interpolação de `api._intervals`, então o resíduo não
  carrega erro de identificação: é só a falha. Ruído de sensor σ = 0,3 K por canal, σ_r = 0,3001 K
  (o valor que a banda da 4.1 entrega), 400 sementes de ruído, mediana entre elas.

## 1. Falso alarme por 30 dias simulados (subidas brutas acima de `h`), k = 0,5

| `h` | d = 1 (por amostra) | d = 5 | d = 10 |
|---|---|---|---|
| 5,0 | **247,22** | 49,55 | 24,92 |
| 6,0 | 90,79 | 17,93 | 9,06 |
| 8,0 | 12,23 | 2,41 | 1,14 |
| 10,0 | 1,74 | 0,33 | 0,14 |
| 11,0 | 0,70 | 0,14 | 0,08 |
| **12,0** | **0,27** | 0,04 | 0,04 |
| 14,0 | 0,02 | 0,00 | 0,00 |

`d` é a decimação: a média de `d` amostras consecutivas, renormalizada para N(0,1). O limite da
spec §12 (< 1 por mês) cai entre `h = 10` (1,74, reprova) e `h = 11` (0,70). `h = 12` passa com
uma margem de 3,7×, que é o que paga a aproximação de medir sobre `z` sintético.

A recursão de Page direta dá o mesmo: ARL₀ de 176 amostras em `h = 5` contra 185.185 em `h = 12`
— 0,1 contra 128,6 dias simulados entre falsos alarmes.

## 2. Atraso da F-001 (τ_o × 1,4): mediana `warning` / `critical`, em minutos

| `h` | injeção às 06 h (K = 0,52, vale do perfil) | injeção às 18 h (K = 0,88, rampa) |
|---|---|---|
| 5,0 | 30 / 44 | 14 / 21 |
| 8,0 | 40 / 54 | 18 / 25 |
| 10,0 | 44 / 58 | 21 / 28 |
| **12,0** | **48 / 63** | **22 / 30** |
| 14,0 | 51 / 67 | 24 / 33 |

A decimação não ajuda: com `d = 5` e `h = 12` o falso alarme cai para 0,04/30 d, mas o atraso vai
a 54/79 min (06 h) e 29/44 min (18 h). Como `h` sozinho já passa a spec §12, a decimação ficou de
fora e a recursão da spec §8 segue por amostra.

## 3. O achado que não é sobre `h`: a hora da injeção decide o gate

`τ_o` **não** muda o regime permanente — só o transitório. Num patamar de carga, a F-001 é
invisível por construção, e nenhum limiar conserta isso. Mediana `warning`/`critical` com
`h = 12`, por hora de injeção:

| hora | 00 | 02 | 04 | 06 | 08 | 10 | 12 | 14 | 16 | 18 | 20 | 22 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| min | 84/104 | 54/74 | 163/181 | 48/63 | 38/54 | 54/75 | 77/337 | 213/225 | 87/100 | **22/30** | 31/47 | 30/40 |

A conta que explica a coluna das 06 h: nos 30 min seguintes à injeção o resíduo de óleo tem média
de −0,086 K, ou **0,29 σ**, e a evidência acumulada na janela inteira é `Σz/√n = 1,57 σ`, contra
5,72 σ às 18 h.

**O que esse número diz, e o que não diz.** `Σz/√n` é a projeção do resíduo de óleo sobre um viés
constante, que é a alternativa para a qual o CUSUM de Page é ótimo — por isso ele explica o atraso
do detector configurado. Ele **não** limita um detector que explore a forma temporal do resíduo
(a assinatura da F-001 é uma rampa, não um degrau) nem um que combine os dois canais, e portanto
não é uma prova de impossibilidade. O que está medido, e é o que sustenta a discussão do
Gate 4 → 5, é mais estreito: **o CUSUM desta tarefa, com `k = 0,5` e `h = 12`, perde o prazo nesse
cenário — 48 min para `warning` e 63 min para `critical`, contra os 30 e 45 do gate.** Às 18 h o
mesmo detector passa com margem (22 e 30 min).

**Consequência para o Gate 4 → 5 e para a Fase 5:** o atraso varia de 22 a 213 min conforme a
hora, e o cenário da spec §9 ("falha injetada em t = 6 h") cai num trecho onde ele é de 48/63 min.
"Cair numa rampa" **não** serve como condição: às 06 h o perfil também sobe (0,5200 → 0,5636 em
30 min) e o ensaio ainda dá 48/63 min, então a condição verificável tem de falar de quanto a carga
se move, ou fixar o instante. Definir isso — e se o relógio do gate conta da injeção ou da subida
seguinte — é item em aberto na [#94](https://github.com/RukasuDesuu/hotspot-guard/issues/94), num
PR de gate próprio como o `CONTRIBUTING.md` exige. **A 4.3 não altera o critério do gate.**

Para calibrar a expectativa da F-002 (Δθ_or × 1,15), que muda o permanente e por isso não depende
da hora: 14 / 20 min com `h = 12`, contra os 90 min da spec §9.

## 4. A banda de liberação (histerese)

Entradas em `warning` por dia na planta nominal, com `h = 12`: 0,013 sem banda nenhuma e 0,011
com `release = 1,0`. Em `h = 5` a mesma medição dá 8,17 e 6,76. O número é pequeno porque o
chattering aparece onde o escore passeia na fronteira, e com `h = 12` a planta sadia quase não
chega lá — o caso que a banda cobre é a fronteira **durante uma falha real**, onde o acumulador
oscila em torno do limiar amostra após amostra (`test_release_band_is_what_stops_the_chattering`
usa essa sequência).

O valor é `2k`: o acumulador decai `k` por amostra quieta, então a banda pede **duas** amostras
quietas antes de liberar o alarme. É a menor banda que uma amostra de ruído não desfaz.

## Limitações conhecidas

- O resíduo da F-001 foi medido com o twin nos parâmetros de placa, sem erro de identificação. Um
  twin qualificado dentro dos ±10 % acrescenta viés próprio ao resíduo, no mesmo canal.
- Ambiente fixo em 298,15 K e perfil diário atual. A tabela da seção 3 é desse perfil; outro
  perfil move as horas, não a física.
- Tudo está calibrado para σ = 0,3 K por canal (`TWIN_SENSOR_SIGMA_OIL_K` /
  `TWIN_SENSOR_SIGMA_HS_K`). `z = resíduo/σ`, então mudar σ reescala os dois eixos de uma vez e
  exige repetir os dois protocolos — a mesma dependência que `cusum-4-2.md` já registra para a
  carência de lacuna.
- A seção 1 mede `z` sintético. É válido porque a seção "A banda da tarefa 4.1 entrega a hipótese
  de Page" do `cusum-4-2.md` mediu a entrada real; se aquela medição deixar de valer, esta tabela
  cai com ela. `test_false_alarm_rate_at_the_calibrated_threshold` guarda a conta.
