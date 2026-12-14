# Fuzzing do σ do sensor na N-001 (tarefa 5.4) — taxa de falso alarme

Registro da medição que fecha a limitação declarada no fim de
[`alarm-4-3.md`](alarm-4-3.md): *tudo está calibrado para σ = 0,3 K por canal; `z = resíduo/σ`,
então mudar σ reescala os dois eixos de uma vez e exige repetir os dois protocolos.* Aqui os
protocolos são repetidos com o σ do sensor **sorteado por semente**, e não fixo na placa.

A pergunta da [issue #32](https://github.com/RukasuDesuu/hotspot-guard/issues/32) é a do cenário de
controle: o detector dispara sozinho? A spec §12 pede **menos de um falso alarme por mês simulado**
e a `suite/scenarios/N-001.yaml` já codifica isso como `false_alarm_rate` com
`max_per_30_days: 1.0` sobre 100 sementes × 24 h. A 5.4 não cria barra nova: roda **a N-001**, pela
mesma rota e pelo mesmo avaliador, variando o que a 4.3 teve de fixar.

Código: `backend/src/twin/sigma_fuzz.py`. Bateria: `backend/tests/test_sigma_fuzz_5_4.py`.
Reprodução direta:

```bash
uv run --project backend python -m twin.sigma_fuzz --jobs 4 --json sigma-fuzz.json   # 1 min 13 s
uv run --project backend pytest tests/test_sigma_fuzz_5_4.py -m slow                 # 1 min 17 s
```

## Protocolos

- **A — casado (é o critério).** Planta: o `plant.cpp` do firmware compilado no host
  (`twin.host_plant`), 24 h simuladas de janela depois de **um dia de condicionamento**, como em
  toda a suíte (a carência do detector é 5·τ_o ≈ 12,5 h). Twin: parâmetros de placa com covariância
  zero, a convenção de 4.3/4.4 e da 5.2. Sensores: `np.random.default_rng(semente)`, uma corrente
  por canal, **σ sorteado por semente**, log-uniforme em **[0,15; 0,60] K** — um fator de dois para
  cada lado da placa de 0,3 K da spec §5. O σ sorteado é **declarado ao twin**
  (`api.observation_sigmas`, o que `TWIN_SENSOR_SIGMA_OIL_K`/`_HS_K` configuram), que é a situação
  de um sistema instalado com o sensor que ele tem. 100 sementes = 100 dias pontuados somados;
  o veredito é `twin.criteria.evaluate` contra o critério do próprio YAML. Uma perna com menos
  sementes do que o YAML declara reprova e **diz qual é a razão** (`seeds_run`, desde a revisão do
  #111): é o que o protocolo B faz, com 4 sementes.
- **B — σ mal declarado.** O mesmo, com a planta em σ e o twin em σ/`mismatch`. É o modo de falha
  real de um sistema que deixou a variável de ambiente na placa, e é o **controle positivo** da
  bateria: "zero episódios" só é evidência se um episódio era alcançável.
- **C — `z` sintético, varrendo o desencaixe.** Como no protocolo A de `alarm-4-3.md` §1 e pelo
  mesmo motivo: a entrada real do detector foi medida N(0,1) e independente
  ([`cusum-4-2.md`](cusum-4-2.md)), que é a hipótese sob a qual o ARL de Page é definido, então uma
  taxa tão rara custa 2 milhões de amostras em vez de milhares de dias simulados de planta. Caminha
  `CusumState.advance` + `next_alarm`, as funções que a rota chama, e conta **entradas em alarme**,
  que é o que a suíte conta.

As sementes de ruído são o bloco 7 400–7 499 e o sorteio de σ usa a corrente 5 400, disjuntos dos
blocos da suíte (5 200 do cenário, 6 200 do braço nominal casado), então nenhuma corrente já
julgada é reaproveitada. Como o sorteio é um `default_rng` único, `--seeds 8` mede os oito
primeiros σ dos cem, e não oito outros.

## 1. Resultado — protocolo A (o DoD da 5.4)

> **Remedido** depois dos consertos da revisão pós-merge: `SIGMA_LOW_K` passou de 0,10 K a 0,15 K
> (a faixa agora é de fato simétrica por um fator de dois em torno da placa) e os dias pontuados
> passam por `scored_exposure_s`, a mesma função que o veredito da spec §9 divide por. A taxa não
> se moveu: **0,2998 contra 0,30 por 30 dias**, com o mesmo episódio na mesma semente.

| | |
|---|---|
| Sementes | **100** (σ de 0,153 K a 0,596 K) |
| Dias pontuados somados | **100,069** |
| Episódios de alarme | **1** (semente 7402, σ = 0,465 K) |
| **Taxa** | **0,2998 por 30 dias**, contra < 1,00 → **passa** |
| `z` por semente | média em [−0,038; +0,044], desvio em **[0,961; 1,025]** |
| Pico da estatística do CUSUM | mediana 7,22 · p90 9,05 · máximo 12,17 (h = 12) |

A taxa medida na planta real, com σ variando por um fator de quatro entre as sementes, é **0,30 por
30 dias** contra os **0,27** que o protocolo A da 4.3 previu sobre `z` sintético em 8 333 dias
simulados. As duas medições são independentes — uma é o CUSUM sobre ruído gaussiano sintético, a
outra é a rota `POST /twin/step` inteira sobre a planta em C++ — e concordam. É essa concordância
que sustenta usar `z` sintético para as varreduras caras.

**Não há tendência com σ.** Por terços do intervalo sorteado:

| Terço | σ (K) | Sementes | Episódios | `z` desvio médio | Pico máximo |
|---|---|---|---|---|---|
| baixo | 0,153–0,258 | 33 | 0 | 0,9971 | 11,71 |
| médio | 0,258–0,370 | 33 | 0 | 0,9991 | 9,76 |
| alto  | 0,387–0,596 | 34 | **1** | 1,0043 | 12,17 |

É o que a física manda: planta e twin partem dos mesmos parâmetros, logo o resíduo é **só** ruído
de sensor, e `z = r/σ_r` com σ_r ≈ σ declarado. O σ sai da conta antes de o CUSUM ver qualquer
coisa. O único episódio está no terço alto por sorteio de ruído, não por σ: o pico máximo dos três
terços (11,68 / 9,76 / 12,17) não ordena com σ.

**Margem, não folga.** O pico diário da estatística tem mediana 7,22 e p90 9,05 contra h = 12: um
dia em cem chega perto do limiar e um deles passou. Isso não é um defeito — é o que uma taxa de
0,30 por 30 dias significa. Consequência prática: **a barra admite até 3 episódios** nos 100 dias
somados, e **um detector correto reprova esta bateria em ~1,9 % das execuções** (Poisson com
λ ≈ 1: P(X ≥ 4) = 1,9 %). O número está declarado aqui de propósito, que é o tratamento que a #79
pede e que a 5.2 já aplicou aos outros critérios. Não é *flake*: a bateria é determinística
(`BASE_SEED` e `SIGMA_RNG_SEED` fixos) e dá o mesmo resultado a cada execução — a probabilidade é
sobre o sorteio que *produziu* esta bateria, não sobre rodá-la de novo. A revisão pós-merge do
Polol8 corrigiu as duas coisas: o "~1 %" e a palavra "flake".

## 2. Resultado — o que um σ mal declarado custa (protocolos B e C)

`z` escala por `f = σ_planta / σ_twin`, e o ARL de Page é exponencial no limiar. Protocolo C,
2 milhões de amostras por ponto — 4 milhões nos dois pontos que decidem onde a barra é cruzada,
`f` = 1,05 e 1,08 — com k = 0,5, h = 12 e as quatro acumulações:

| `f` | Falsos alarmes / 30 dias | spec §12 (< 1) |
|---|---|---|
| 0,80 | 0,00 | passa (e cego: adia a detecção) |
| **1,00** | **0,26** | passa |
| 1,05 | 0,55 | passa |
| **1,08** | **1,08** | **reprova** |
| 1,10 | 1,43 | reprova |
| 1,20 | 6,80 | reprova |
| 1,33 | 32,10 | reprova |
| 1,50 | 119,53 | reprova (protocolo B mede 119,9 na rota real) |
| 2,00 | 960,72 | reprova |

**Subestimar o σ do sensor em 8 % já gasta o orçamento inteiro da spec §12.** O limiar h = 12 não é
robusto a erro de escala na entrada — não porque esteja mal calibrado, mas porque é a natureza do
CUSUM: a taxa de falso alarme é exponencial no limiar e o limiar é lido em unidades de σ.

Protocolo B confirma na rota real, com 4 sementes a `f = 1,5`: `z` com desvio medido em
[1,494; 1,518] (a planta é 50 % mais ruidosa do que o twin foi informado, e aparece exatamente
assim na entrada do detector), **16 episódios em 4,003 dias pontuados = 119,9 por 30 dias**, contra
os 119,53 do sintético — os dois **concordam**, dentro do ruído de Poisson de 16 episódios (±25 %).

> **Correção (revisão pós-merge do #114).** A versão anterior deste parágrafo dizia "23 episódios em
> 4 dias pontuados = 86 por 30 dias" e concluía que "o sintético é o limite superior". A conta não
> fechava — 23/4 × 30 são 172,5 e não 86 — e o Polol8 achou isso lendo o texto. Remedido aqui depois
> dos consertos da revisão: com `SIGMA_LOW_K` em 0,15 K e com `scored_exposure_s` (a mesma regra do
> veredito) o protocolo B dá 119,9 por 30 dias. O sintético **não** é um limite superior sobre este
> ponto: é a mesma taxa, o que é o resultado mais forte, não o mais fraco.

Isso é um achado operacional, não um defeito do detector: **σ é uma entrada de configuração que
hoje ninguém confere.** O twin já mede o número que trairia o erro — o `rms_k` do ensaio de
identificação é a RMS do resíduo do ajuste, que sob planta sadia é o próprio σ do sensor — e não o
compara com o σ declarado. A verificação (avisar quando `rms_k` e σ declarado discordam por mais
de alguns por cento) é uma mudança de contrato e fica como item na
[#94](https://github.com/RukasuDesuu/hotspot-guard/issues/94), fora da 5.4.

## 3. O que esta medição não cobre

- **Só o cenário de controle.** O que um σ diferente faz com o *atraso de detecção* (protocolo B da
  4.3, e o prazo da F-001 que o Gate 5 → 6 não bate) não é medido aqui: um σ maior achata o resíduo
  da falha em unidades de σ e **atrasa** a detecção, no mesmo fator. A tabela da seção 2 lida ao
  contrário (`f` < 1) é o lado barato dessa troca.
- **σ igual nos dois canais.** O sorteio dá um σ por semente, aplicado ao óleo e ao hotspot, como o
  firmware (`sensors::kDefaultSigmaK`). Dois canais com σ diferentes ficam fora.
- **Ruído branco gaussiano.** É o que o firmware simula e o que `cusum-4-2.md` mediu na entrada do
  detector. Deriva lenta de sensor é a F-004 e tem cenário próprio; ruído correlacionado no tempo
  violaria a hipótese de Page e não está no escopo da V1.
- **Twin na placa com covariância zero**, como toda medição publicada da Fase 4 e da 5.2. Um ajuste
  real dá banda mais larga, logo σ_r maior, logo **menos** falso alarme — a direção do viés é
  conhecida e favorável a este critério (e desfavorável ao atraso).
- **Um dia por semente.** A taxa é por 30 dias sobre 100 dias somados de 100 corridas de 24 h, não
  sobre uma corrida de 100 dias. O acumulador de Page não zera na virada do dia, mas zera entre
  sementes — e **não** em zero: cada semente roda um dia de condicionamento antes da janela, e o
  detector já pontua desde ~12,5 h, então o acumulador que abre a janela é o que o aquecimento
  deixou. A ressalva vale (o estado é independente entre sementes), mas a frase "100 partidas do
  zero" que estava aqui não descrevia o código, como a revisão pós-merge do Polol8 apontou. A 5.3
  registra a mesma ressalva para o braço nominal da ROC.
