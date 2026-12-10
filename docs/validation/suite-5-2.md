# Suíte de sistema headless (tarefa 5.2) — o que ela mede e sob que condição

Registro da primeira execução da suíte da spec §9 de ponta a ponta e das três condições que a
execução obrigou a fixar. Existe pelo mesmo motivo que [`alarm-4-3.md`](alarm-4-3.md) e
[`diagnosis-4-4.md`](diagnosis-4-4.md): o veredito da suíte depende de decisões de protocolo que
não cabem no YAML dos cenários nem no código, e sem elas escritas o próximo leitor compara números
medidos sob protocolos diferentes.

O runner é `twin.suite_run`, chamado por `suite/run_suite.py`; o que cada critério conta está em
`twin.criteria`.

## Resumo

A suíte **roda inteira em 6 min 13 s de relógio** (191,25 dias simulados, 4 processos neste
contêiner) e **reprova**, em dois critérios que já eram conhecidos como reprovados antes desta
tarefa:

| Cenário | Critério | Medido | Limite | Veredito |
|---|---|---|---|---|
| F-001 | `detection_delay` `warning` | 31–69 min, **mediana 54 min** | < 45 min | **reprova** |
| F-001 | `true_positive_rate` | 20/20 (100 %) | > 95 % | passa |
| F-002 | `detection_delay` `warning` | 14–24 min, mediana 20,5 min | < 90 min | passa |
| F-002 | `true_positive_rate` | 20/20 (100 %) | > 90 % | passa |
| F-003 | `detection_delay` `warning` | 5,72 dias | ≤ 30 dias | passa |
| F-004 | `classification` `sensor_bias` | 20/20 na 1ª amostra alarmada | > 80 % | passa |
| F-005 | `alarm_reached` `critical` | 0/1 — não alarma | `critical` | **reprova** |
| F-005 | `life_ratio` | **19,96×** o nominal (51,31 h contra 2,57 h) | > 2× | passa |
| N-001 | `false_alarm_rate` | **0 episódios em 100 dias pontuados** | < 1 / 30 dias | passa |

Nenhuma das duas reprovações é novidade desta tarefa, e nenhuma delas é consertável dentro dela:

- a **F-001** reprova por mediana de 54 min contra o prazo de 45 min da spec §9. A 4.3 já havia
  medido 48 min de mediana para a injeção às 06 h (`alarm-4-3.md` §2–§3) e registrado que a hora da
  injeção manda no atraso (22 min às 18 h contra 213 min às 06 h). O número exato depende do
  protocolo — ver §2 — e qual estatística o critério deve usar (mediana ou toda semente) é item em
  aberto na [#94](https://github.com/RukasuDesuu/hotspot-guard/issues/94), herdado da revisão da
  5.1;
- a **F-005** não alarma porque planta e twin integram a mesma EDO a partir do mesmo K reportado: a
  sobrecarga não deixa resíduo (`diagnosis-4-4.md`). O alarme crítico que a spec §9 pede para ela
  precisa de uma regra de limite de carga ou de hotspot, que não é do CUSUM; item em aberto na #94.
  O `life_ratio` do mesmo cenário passa com folga enorme (19,96×), e isso é consequência da lei de
  Arrhenius, não um erro de conta: o hotspot sob K de pico 1,3 fica ~17 K acima do nominal e a vida
  dobra a cada 6 K.

## 1. As três condições que a execução obrigou a fixar

### a. Um dia simulado de condicionamento antes do cenário

A carência de assentamento do detector é de 5·τ_o ≈ 12,5 h desde a ativação do modelo
(`api.CUSUM_SETTLING_CONSTANTS`), e a spec §9 injeta a falha em t = 6 h. Numa sessão nova, portanto,
**a falha da spec cai dentro da carência e é invisível por construção** — nenhum critério de
detecção mediria detecção. Medido: com `--warmup-s 0`, a F-002 encurtada do teste
`test_without_the_warm_up_the_fault_lands_inside_the_settling_grace` tem **0 passos pontuados** e
nenhum alarme.

O runner condiciona a planta por **um dia simulado** e injeta em `warmup + inject_at_s`. Um dia
inteiro, e não só as 12,5 h: o perfil diário de carga é travado no tempo da planta e o atraso
depende fortemente da hora (`alarm-4-3.md` §3), então um aquecimento que não fosse múltiplo de 24 h
mudaria o significado do "6 h" do cenário. Nada do aquecimento é evidência — nem alarme dele conta
como detecção, nem o silêncio dele entra no denominador da taxa de falso alarme.

### b. O twin é a placa com covariância zero, não um ensaio por semente

`activate_nominal_fit` ativa os parâmetros de placa com covariância nula, em vez de rodar
`POST /twin/identify` por semente. É exatamente a convenção sob a qual toda medição publicada da
Fase 4 foi feita (`alarm-4-3.md` protocolo B, `diagnosis-4-4.md`): a banda fica sendo o σ do sensor
sozinho, σ_r = 0,3001 K, e o resíduo carrega a falha sem erro de identificação em cima. A direção do
viés é conhecida e registrada: **um ajuste real dá banda mais larga, logo um sistema real alarma
não antes** do que esta suíte diz. Rodar o ensaio por semente é item em aberto na #94.

### c. A planta é o C++ do firmware no host, não o ESP32

O ESP32 não pode substituir o driver de host, e isso é medição, não preferência:

- a suíte são **191 dias simulados** (`suite/README.md`); na compressão de 60× do firmware isso é
  ~76 h de relógio em série;
- a semente do sensor é fixa em tempo de compilação (`sensors::kDefaultSeed`), então as 20 e 100
  sementes que os cenários pedem exigiriam igual número de builds.

Pelo driver de host, o passo pela rota real custa **0,79 ms** (1.200 passos pela
`api.twin_step` com modelo ativo e pontuando, medido neste contêiner), e a suíte inteira sai em
minutos. O que o ESP32 continua sendo é o caminho do Gate 4 → 5, e o driver `recorded` existe para
julgá-lo: a planta posta num backend com `TWIN_STATE_DB`, e a sessão gravada é lida depois e passa
pelo mesmo avaliador. O teste
`test_a_recorded_run_is_judged_as_the_run_that_made_it` é a verificação de que os dois caminhos dão
o mesmo veredito.

## 2. Por que a mediana da F-001 é 54 min aqui e 48 min na 4.3

As duas medições são do mesmo fenômeno sob protocolos que diferem em três pontos, e nenhum deles
muda o veredito (o prazo de 45 min é perdido nos dois):

| | 4.3 (`alarm-4-3.md` §2) | 5.2 (esta suíte) |
|---|---|---|
| Sementes | 400 | 20 (o que o YAML pede) |
| Twin | `model.step` com `api._intervals`, sem carência | rota `POST /twin/step` inteira, com carência |
| Planta antes da injeção | trajetória desde t = 0 | um dia de condicionamento antes |
| Mediana | 48 min | 54 min |
| Faixa | — | 31–69 min |

Com 20 sementes a mediana tem incerteza amostral da ordem de alguns minutos, o que já cobre a
diferença; não há aqui evidência de que o protocolo da suíte seja mais lento que o da 4.3, só de que
os dois medem a mesma reprovação.

## 3. O que a suíte custou

Medido neste contêiner, 6 cenários em paralelo (`--jobs 6` é o default até o número de CPUs):

| Cenário | Dias simulados | Passos | Relógio |
|---|---|---|---|
| F-001 | 20,0 | 2.880 × 20 sementes | 91 s |
| F-002 | 20,0 | 2.880 × 20 | 92 s |
| F-003 | 30,25 | 87.120 × 1 | 101 s |
| F-004 | 20,0 | 2.880 × 20 | 92 s |
| F-005 | 1,0 | 2.880 × 1 (+ a baseline nominal) | 5,5 s |
| N-001 | 100,0 | 2.880 × 100 | 281 s |

"Passos" conta os passos integrados, aquecimento incluído: cada run são 2.880 passos de 60 s
(2 dias) e só os 1.441 do dia do cenário entram na medição. A N-001 é o cenário mais caro da
suíte (100 sementes), e o relógio total é dominado por ela.

A conta das 76 h do `suite/README.md` continua válida para o que ela descrevia (a planta no
ESP32 a 60×); o que esta tarefa mede é que pela planta de host o mesmo tempo simulado sai em
minutos, e por isso a 5.5 pode rodar a suíte num job nightly sem recorrer a decimação de cenários.

## 4. N-001 — taxa de falso alarme

**0 episódios de alarme em 100,0 dias pontuados** (100 sementes × 24 h de janela, todas as amostras
da janela pontuadas), isto é 0,00 por 30 dias contra o limite de 1,0 do cenário.

É o que a calibração da 4.3 prevê e não mais do que isso: com 0,27 episódios por 30 dias, 100 dias
têm esperança de 0,9 episódio, então observar zero tem probabilidade e^(−0,9) ≈ 41 %. A medição
**não** aperta o número da 4.3; o que ela mostra é que a taxa medida na planta real, pela rota real,
é compatível com a que foi medida sobre `z` sintético — que era a hipótese do protocolo A da 4.3.
Quem estreita esse intervalo é a 5.4 (fuzzing de σ sobre as mesmas 100 sementes).

A F-001 abriu 23 episódios em 20 sementes e a F-003 29 em 30 dias: o alarme fecha de madrugada e
reabre na rampa seguinte, que é o comportamento que a 4.4 já havia medido e para o qual existe a
regra de "episódio único a menos de 24 h" da hipótese.

## 5. O que esta tarefa não mede

- **Não é o Gate 4 → 5.** A F-001 codifica o prazo da spec §9 (45 min para `warning`); o gate pede
  `warning` em 30 min **e** `critical` em 45, num ensaio manual no Wokwi. Uma F-001 verde não
  demonstra o gate, e a F-001 não está verde.
- **Não roda o wokwi-cli.** O DoD da #30 pede run headless pelo wokwi-cli de ponta a ponta; o que
  esta tarefa entrega é o driver `recorded`, que julga o run do ESP32 com o mesmo avaliador, e a
  constatação de que a suíte **inteira** não é executável por esse caminho (§1c). A orquestração do
  wokwi-cli em si é o ensaio do Gate 4 → 5, que `CONTRIBUTING.md` já exige em PR próprio.
- **Não decide como agregar as sementes.** `detection_delay` vale em toda semente, porque é o que
  o YAML da 5.1 diz; a mediana é reportada ao lado para comparação. A escolha é da 5.3 (#94).
- **Não mede a curva ROC nem salva CSV/PNG** — é a 5.3.
