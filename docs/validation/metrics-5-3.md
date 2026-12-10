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
   negativos são construídos com a duração da janela positiva, a partir do
   cenário de controle (N-001): em **blocos disjuntos** quando a janela cabe num
   run nominal, e por **reamostragem** (`pooled_runs`: o máximo de
   `ceil(exposição / run)` runs nominais sorteados sem reposição, 200 sorteios,
   semente fixa) quando não cabe — é o caso só da F-003, que decide em
   30 dias sobre runs nominais de 24 h.
4. **Número não medível é reportado, nunca chutado.** Sem N-001 na execução não
   há negativos: AUC, FPR e agregados saem nulos com o motivo, a mesma regra do
   `twin.criteria`. A AUC é a estatística de postos (Mann-Whitney, empates
   contando meio), não a área do polígono desenhado.

O FPR daqui é **probabilidade por exposição**, que não é o critério da N-001
(episódios por 30 dias simulados). Os dois aparecem lado a lado:
`fpr_per_30_days` extrapola o primeiro para a unidade do segundo.

## 2. A medição

Execução completa da suíte em `76ddd1d` + a 5.2, driver `host`, 191,25 dias
simulados, **4 min 58 s** de parede, `h = 12`, aquecimento de 1 dia:

| Cenário | Sementes | Janela | Negativos | TPR @ h=12 | FPR @ h=12 | **AUC** | AUC sem prazo | Atraso mediano |
|---|---|---|---|---|---|---|---|---|
| F-001 Ventilador queimado | 20 | 45 min (prazo) | 3 200 blocos | 15 % | 0 % | **0,895** | 1,000 (18 h) | 54 min |
| F-002 Radiador obstruído | 20 | 90 min (prazo) | 1 600 blocos | 100 % | 0 % | **1,000** | 1,000 (18 h) | 20 min |
| F-003 Envelhecimento do óleo | 1 | 30 dias (prazo) | 200 sorteios | 100 % | 0 % | **1,000** | — | 5,72 dias |
| F-004 Bias no sensor | 20 | 18 h (run) | 100 blocos | 100 % | 0 % | **1,000** | — | 1 min |
| F-005 Sobrecarga cíclica | 1 | 18 h (run) | 100 blocos | 0 % | 0 % | 0,950 | — | — |
| **Agregado (62 sementes com falha)** | | | | **71 %** | **0 %** | | | |

FPR agregado medido sobre 100 dias nominais pontuados, na menor janela da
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

**A F-005 não é invisível, é insuficiente.** A 4.4 concluiu que a sobrecarga
não aparece no resíduo porque planta e twin integram a mesma EDO com o mesmo K.
A AUC de 0,950 (uma semente contra 100 exposições nominais de 18 h) mostra que o
pico fica acima de 95 das 100 — há sinal, vindo da não linearidade do hotspot —
mas ele morre ordens de grandeza abaixo de `h`: TPR 0 % em `h = 12`. A conclusão
da 4.4 não muda (o alarme crítico que a spec §9 pede precisa de uma regra de
limite de carga/hotspot, que não é do CUSUM); o que muda é a precisão da frase.
Com uma semente só, o intervalo dessa AUC é largo — leia como "há sinal", não
como 0,950 ± nada.

**F-003 e F-005 rodam com uma semente.** É o que os YAMLs declaram (`seeds`
ausente ⇒ 1). Para a F-003 isso dá uma AUC de um positivo contra 200 exposições
nominais reamostradas: mede, mas com intervalo largo. Subir `seeds` nesses dois
cenários é mudança de YAML (5.1), não da 5.3 — anotado na #94.

## 4. O que esta medição não cobre

- **A reamostragem de 30 dias é uma reamostragem.** Para a F-003 os negativos
  são máximos de grupos de 30 runs nominais de 24 h sorteados entre 100, não 30
  dias nominais corridos. Vale sob independência entre sementes sobre o mesmo
  perfil determinístico, que é o que o braço nominal da suíte é; um run nominal
  de 30 dias corridos mediria sem a hipótese.
- **O twin é a placa com covariância zero**, a convenção de toda medição
  publicada da Fase 4 (`suite-5-2.md` §3): a banda é só o σ do sensor, e um
  ajuste real daria banda mais larga, logo TPR não maior e AUC não maior. O
  viés tem direção conhecida.
- **A ROC é da estatística, não da máquina de alarme.** Histerese e carência de
  acomodação ficam de fora da varredura (as amostras não pontuadas, não). O
  ponto de operação marcado nas figuras é o que a máquina entrega hoje, e nas
  cinco medições ele coincide com o `TPR` lido da estatística.
