# Métricas do detector — atraso, TPR, FPR e ROC (tarefa 5.3)

Quantificação do detector sobre uma execução completa da suíte de cenários
(spec §9). O veredito de cada cenário é da 5.2 (`twin.criteria`); aqui estão os
números que a DoD da 5.3 pede e que o **Gate 5 → 6** lê: "ROC AUC > 0,95 para
F-001..F-004".

Código: `backend/src/twin/metrics.py`, acionado por
`python suite/run_suite.py --metrics-dir <dir>`. As saídas desta medição estão
em `docs/validation/metrics-5-3/`.

## 1. Como a ROC é definida (e por que não é a óbvia)

O detector tem **uma** estatística — o maior dos quatro acumuladores do CUSUM
(`CusumState.score`, servido por amostra em `cusum_pos`/`cusum_neg`) — e **um**
limiar, `h`. Varrer `h` sobre essa estatística é a única ROC honesta: a máquina
de alarme da 4.3 é uma vista limiarizada do mesmo número, então uma curva sobre
`alarm` teria um ponto só, que é justamente o ponto de operação.

Quatro escolhas, todas registradas no docstring do módulo:

1. **Uma decisão por run, não por amostra.** A estatística de um run é o
   **pico** da pontuação dentro de uma janela de decisão. Uma ROC por amostra
   contaria como erro as amostras logo após a injeção, onde um detector correto
   ainda não acumulou nada: mediria o atraso de acumulação de Page, que já é
   medido exatamente como atraso de detecção. Só entram amostras que o detector
   pontuou (`detection_eligible`).
2. **A janela de decisão é o prazo do próprio cenário.** Com critério
   `detection_delay`, a janela é `[injeção, injeção + max_delay_s]` — a ROC
   responde "dá para separar esta falha de uma planta sadia **a tempo**". Sem
   prazo (F-004, F-005), é todo o trecho após a injeção.
3. **O braço nominal recebe a mesma exposição.** O pico sobre 24 h de planta
   sadia é maior que o pico sobre 45 min da mesma planta — a estatística de
   Page passeia para cima com a exposição, que é do que trata o ARL₀. Então os
   negativos têm a duração da janela positiva:
   - **blocos disjuntos** da N-001 quando a janela cabe num run nominal;
   - **braço casado** (`matched`) quando não cabe: o runner roda a planta sadia
     por exatamente a janela, com sementes próprias — é o caso só da F-003, que
     decide em 30 dias contra os runs de 24 h da N-001. Custa um run de 30 dias
     por semente e é o que uma reamostragem **não** pode ser: o acumulador de
     Page não zera na virada do dia, então o maior pico de 30 dias nominais
     separados é um limite inferior do pico de 30 dias seguidos — reamostrar
     favorece o detector;
   - **reamostragem** (`pooled_runs`: máximo de `ceil(exposição / run)` runs
     nominais sorteados sem reposição, 200 sorteios, semente fixa) quando não
     há braço casado. Fica ao lado do casado como conferência (`auc_resampled`):
     o casado tem poucas exposições honestas e a reamostragem muitas e
     otimistas, então os dois cercam a resposta.
4. **Número não medível é reportado, nunca chutado.** Sem N-001 na execução não
   há negativos: AUC, FPR e agregados saem nulos com o motivo, a mesma regra do
   `twin.criteria`. A AUC é a estatística de postos (Mann-Whitney, empates
   contando meio), não a área do polígono desenhado.

O FPR daqui é **probabilidade por exposição**, que não é o critério da N-001
(episódios por 30 dias simulados). Os dois aparecem lado a lado:
`fpr_per_30_days` extrapola o primeiro para a unidade do segundo.

## 2. A medição

Execução completa da suíte em `76ddd1d` + a 5.2, driver `host`, 331,25 dias
simulados nos cenários mais 150 dias do braço casado da F-003, **11 min 4 s** de
parede (a F-003 sozinha são 11 min e é o caminho crítico), `h = 12`, aquecimento
de 1 dia.

> **Reexecutada depois dos consertos da revisão pós-merge** (os achados 1, 3, 5
> e 9 do #112 e o 1 do #114): **nenhum número desta tabela se moveu** — as AUC,
> as TPR/FPR na janela e os atrasos medianos são os mesmos, e o veredito segue
> F-001 e F-005 reprovando. O que mudou foi o denominador do FPR, que agora é a
> mesma função que o veredito da spec §9 usa (`criteria.scored_exposure_s`): os
> 100 dias nominais passaram a 100,069 dias pontuados, 0,07 % de diferença,
> porque uma amostra vale o intervalo que ela abre. **Tempo de parede**, medido
> agora nesta máquina: **12 min 33 s com `--metrics-dir`** e **8 min 34 s sem**,
> porque o braço casado da F-003 — 5 runs de 30 dias simulados, que só a ROC lê —
> deixou de rodar quando ninguém pediu as métricas (achado 2 do #112).

| Cenário | Sementes | Janela | Negativos | TPR na janela | FPR na janela | **AUC** | AUC sem prazo | Atraso mediano |
|---|---|---|---|---|---|---|---|---|
| F-001 Ventilador queimado | 20 | 45 min (prazo) | 3 200 blocos | 15 % | 0 % | **0,895** | 1,000 (18 h) | 54 min |
| F-002 Radiador obstruído | 20 | 90 min (prazo) | 1 600 blocos | 100 % | 0 % | **1,000** | 1,000 (18 h) | 20 min |
| F-003 Envelhecimento do óleo | 5 | 30 dias (prazo) | 5 casados | 100 % | 0 % | **1,000** | — | 5,72 dias (pior: 7,6) |
| F-004 Bias no sensor | 20 | 18 h (run) | 100 blocos | 100 % | 0 % | **1,000** | — | 1 min |
| F-005 Sobrecarga cíclica | 20 | 18 h (run) | 100 blocos | 0 % | 0 % | 0,574 | — | — |
| **Agregado (85 sementes com falha)** | | | | **56 %** | **0 %** | | | |

A F-003 dá AUC 1,000 tanto no braço casado (5 contra 5) quanto na reamostragem
de conferência (`auc_resampled`, 5 contra 200): aqui as duas concordam.

**TPR na janela não é o `true_positive_rate` da spec §9**, e por isso as colunas
do CSV se chamam `tpr_window`/`fpr_window`. O critério da suíte conta qualquer
alarme depois da injeção, sem prazo — na F-001 ele lê 20/20 (100 %) enquanto a
TPR da ROC, que só conta alarme dentro dos 45 min, lê 15 %. São duas perguntas,
não uma contradição; qual delas a spec §9 quer é item da #94.

FPR agregado medido sobre 100,069 dias nominais pontuados, na menor janela da
execução (45 min): **0 de 3 200 exposições**, coerente com os 0,27 falsos
alarmes por 30 dias que calibraram `h = 12` (`alarm-4-3.md` §1) — 45 min é
1/960 de 30 dias, então o esperado é ~0,0003 por exposição.

Figuras (300 dpi): `metrics-5-3/roc.png` (uma curva por cenário, tracejada a
versão sem prazo, bolinha no ponto de operação `h = 12`) e
`metrics-5-3/detection-delay.png` (atraso por semente, linha vermelha no prazo
da spec §9). CSVs: `metrics-5-3/metrics-summary.csv` e
`metrics-5-3/detection-delay.csv`; o `roc.csv` (5 329 linhas) é regenerável e
não foi versionado.

## 3. O que estes números dizem

**O Gate 5 → 6 não passa hoje, e por um motivo só.** Três dos quatro cenários
que ele cobre dão AUC 1,000. A F-001 dá **0,895 < 0,95** — mas a mesma F-001,
com o prazo levantado, dá **1,000**: toda semente é separável da planta sadia,
só não dentro dos 45 min que a spec §9 escreve. É a mesma causa já medida duas
vezes: injetada às 06 h, a F-001 deixa 1,57 σ de evidência em 30 min contra
5,72 σ às 18 h (`alarm-4-3.md` §3), e a 5.2 mediu 54 min de mediana contra os
45 do prazo. A AUC não é uma quarta evidência independente, é a mesma em outra
unidade: **o detector enxerga a F-001; o prazo é que não combina com a hora da
injeção.** Mover o limiar não resolve o prazo: o ponto de operação está em TPR 15 % com
FPR 0, e para chegar a TPR 85 % em 45 min seria preciso descer o limiar a 5,21,
que é FPR de 14,7 % por exposição de 45 min — ~141 falsos alarmes por 30 dias,
contra o < 1 da spec §12.

**A F-005 confirma a conclusão da 4.4, e uma semente quase a desmentiu.** Com
uma semente só, a AUC dava 0,950 e parecia haver sinal da sobrecarga no
resíduo; com as 20 sementes que o YAML passou a declarar, dá **0,574** — perto
do 0,5 do acaso. Era variação de uma amostra, não sinal. A conclusão da 4.4
fica como estava: planta e twin integram a mesma EDO com o mesmo K, a
sobrecarga não aparece no resíduo, e o alarme crítico que a spec §9 pede precisa
de uma regra de limite de carga/hotspot que não é do CUSUM. Fica também a
lição: **uma semente não mede uma AUC.**

**Sementes dos cenários.** F-003 passou de 1 para 5 e F-005 de 1 para 20 nos
YAMLs. A F-003 não vai às 20 dos outros por custo de relógio: cada semente são
30 dias simulados a ~2,6 s por dia, e a ROC ainda roda o braço casado da mesma
duração — 5 + 5 runs põem a F-003 em ~12 min, 20 + 20 seriam ~45. A AUC da F-003
é, portanto, 5 positivos contra 5 negativos: 25 pares, intervalo largo, e é o
que diz a linha `positives`/`negatives` do CSV.

## 4. O que esta medição não cobre

- **O braço casado da F-003 tem 5 exposições.** São 30 dias nominais corridos
  cada uma, sem hipótese nenhuma em cima, mas 5 negativos dão resolução de 20 %
  em FPR. A reamostragem de conferência (200 exposições) cobre a resolução e é
  otimista pelo motivo do §1; as duas concordam em AUC 1,000 nesta execução.
- **O twin é a placa com covariância zero**, a convenção de toda medição
  publicada da Fase 4 (`suite-5-2.md` §3): a banda é só o σ do sensor, e um
  ajuste real daria banda mais larga, logo TPR não maior e AUC não maior. O
  viés tem direção conhecida.
- **A ROC é da estatística, não da máquina de alarme.** Histerese e carência de
  acomodação ficam de fora da varredura (as amostras não pontuadas, não). O
  ponto de operação marcado nas figuras é o que a máquina entrega hoje, e nas
  cinco medições ele coincide com o `TPR` lido da estatística.
