---
title: Plano de Execução — Digital Twin de Transformador
projeto: spec-twin-transformador.md v0.1
versão: 0.1
formato: WBS + decisões técnicas + gates
---

# 0. Como ler este documento

Este plano opera sobre a spec do sistema (`spec-twin-transformador.md`). Aqui está **como construir**, não o que construir. Cada fase termina com um *gate*: critério objetivo que precisa passar antes de abrir a próxima. Se um gate não passa, corrige na fase atual — não empilha débito técnico pra frente.

# 1. Decisões técnicas globais (lock-in antes da fase 1)

| Decisão               | Escolha                              | Justificativa                                                         |
|-----------------------|--------------------------------------|-----------------------------------------------------------------------|
| Framework ESP32       | Arduino-ESP32                        | Wokwi suporta bem; ciclo de build rápido; libs HTTP/JSON prontas      |
| Build system firmware | PlatformIO                           | Reprodutível, lock de versões, integra com Wokwi CLI                  |
| Integração numérica MCU | RK4 passo fixo (dt = 1 s)          | Determinístico, sem alocação dinâmica, cabe em stack pequeno          |
| Integração backend    | `scipy.integrate.solve_ivp` (LSODA)  | Rigidez do sistema (τ_o >> τ_w) exige stiff solver                    |
| Transporte planta→twin| HTTP POST JSON                       | Simples, debugável, latência aceitável (twin não está no laço)        |
| Backend               | FastAPI + uvicorn (Python 3.11+)     | Async, tipagem forte, OpenAPI grátis                                  |
| Serialização          | Pydantic v2                          | Validação no boundary, contratos versionados                          |
| Persistência log      | SQLite (arquivo único) + Parquet dump| Zero-config; Parquet pra análise offline                              |
| Time-series (opc.)    | InfluxDB 2.x via docker-compose      | Só liga se quiser Grafana                                             |
| Otimização (ident.)   | `scipy.optimize.least_squares` (TRF) | Robusto a mal-condicionamento, aceita bounds                          |
| Detecção              | CUSUM bilateral (Page)               | Ótimo pra detecção rápida de mudança em média; parâmetros conhecidos  |
| Propagação incerteza  | Monte Carlo (N=500) cacheado         | Simples, sem linearização; roda 1x pós-identificação                  |
| Testes                | pytest + hypothesis                  | Fuzzing pra ruído; snapshot pra regressão de curvas                   |
| CI                    | GitHub Actions                       | Grátis; matriz Python + build PlatformIO                              |
| Dashboard local       | HTML estático + Chart.js via CDN     | Sem framework, servido do próprio ESP32 em <20 KB                     |

**Convenção de unidades:** SI em todo o código (Kelvin internamente, converter só na UI). Tempo em segundos, temperatura em K, corrente normalizada K = I/I_r.

# 2. Estrutura do repositório

```
twin-trafo/
├── firmware/                  # PlatformIO project
│   ├── platformio.ini
│   ├── src/
│   │   ├── main.cpp
│   │   ├── plant.{h,cpp}      # EDO da planta + RK4
│   │   ├── load_profile.h     # curva embarcada (PROGMEM)
│   │   ├── twin_client.{h,cpp}# HTTP + retry + buffer
│   │   ├── fault_inject.{h,cpp}
│   │   └── dashboard.{h,cpp}  # HTTP server + HTML
│   └── test/                  # unity tests offline
├── backend/                   # FastAPI
│   ├── pyproject.toml
│   ├── src/twin/
│   │   ├── api.py             # endpoints
│   │   ├── model.py           # EDO IEC (Python)
│   │   ├── identify.py        # LS + IC
│   │   ├── detect.py          # CUSUM + classificação
│   │   ├── life.py            # Arrhenius/Montsinger
│   │   └── storage.py         # SQLite
│   └── tests/
├── wokwi/
│   ├── diagram.json
│   └── wokwi.toml
├── suite/                     # suíte de testes de sistema
│   ├── scenarios/             # F-001…F-005, N-001 (YAML)
│   ├── run_suite.py
│   └── report_gen.py
├── docker-compose.yml         # InfluxDB + Grafana (opcional)
├── .github/workflows/
│   └── ci.yml
└── docs/
    ├── spec-twin-transformador.md
    └── plano-twin-transformador.md   # este arquivo
```

# 3. WBS por fase

Cada tarefa tem: entrada (o que precisa existir antes), saída (o que produz), DoD, estimativa em horas focadas.

---

## Fase 0 — Fundação (12 h)

| ID    | Tarefa                                            | h  | DoD                                                    |
|-------|---------------------------------------------------|----|--------------------------------------------------------|
| 0.1   | Repo + estrutura de pastas + README stub          | 1  | `tree` bate com seção 2                                |
| 0.2   | PlatformIO project que builda hello-world no Wokwi| 2  | `pio run` verde; LED pisca no diagrama                 |
| 0.3   | FastAPI skeleton com `/health` + Pydantic         | 2  | `uvicorn` sobe; `GET /health` retorna 200              |
| 0.4   | docker-compose (InfluxDB + Grafana), opcional     | 2  | `docker compose up` sobe os dois; healthchecks OK      |
| 0.5   | GitHub Actions: lint + build firmware + pytest    | 3  | Push dispara pipeline; badge verde no README           |
| 0.6   | Diagrama Wokwi inicial (ESP32 + 4 LEDs + OLED)    | 2  | Simula sem erros; LEDs endereçáveis por GPIO           |

**Gate 0 → 1:** CI verde end-to-end num commit trivial.

---

## Fase 1 — Planta simulada + link (16 h)

| ID    | Tarefa                                                    | h  | DoD                                             |
|-------|-----------------------------------------------------------|----|-------------------------------------------------|
| 1.1   | `plant.cpp`: EDO IEC + RK4 dt=1s, tempo comprimido 60×    | 4  | Rodar 24 h sim em 24 min; θ_o estabiliza sob K constante |
| 1.2   | Perfil de carga embarcado em PROGMEM (1440 pts / 24 h)    | 2  | Interpolação linear entre pontos; wrap diário   |
| 1.3   | Ruído gaussiano + bias configurável nos "sensores"        | 1  | Distribuição verificável em log offline         |
| 1.4   | `twin_client.cpp`: POST JSON, timeout 500 ms, retry 3×    | 3  | ArduinoJson + HTTPClient; sem alloc em runtime  |
| 1.5   | Buffer circular offline (300 amostras)                    | 2  | Drop WiFi 60 s, envia backlog ao voltar         |
| 1.6   | Endpoint `/twin/step` (ecoa entrada, sem lógica ainda)    | 1  | Contrato Pydantic valida request/response       |
| 1.7   | Teste de integração: 3600 amostras sem perda              | 3  | 0 drops; drift temporal < 1 %                   |

**Gate 1 → 2:**
- Round-trip mediano < 200 ms.
- 3600 amostras consecutivas sem perda.
- Log Parquet gerado no backend com todas as amostras.

---

## Fase 2 — Twin nominal (14 h)

| ID    | Tarefa                                                    | h  | DoD                                              |
|-------|-----------------------------------------------------------|----|--------------------------------------------------|
| 2.1   | `model.py`: EDO IEC vetorizada, `solve_ivp` LSODA         | 3  | Reproduz curva analítica pra K constante ±0.01 K |
| 2.2   | Estado do twin persistente por `session_id`               | 2  | Reboot backend: retomar via SQLite               |
| 2.3   | Cálculo de resíduo (θ_oil, θ_hs) na resposta              | 1  | Campo `residual_*` populado                      |
| 2.4   | Cálculo de vida útil por integração de V(θ_h)             | 2  | Sob carga nominal 24 h, L ≈ 24 h                 |
| 2.5   | Rota `/twin/state` (params, IC placeholder, vida)         | 1  | JSON estável                                     |
| 2.6   | Teste: planta==twin (params iguais) → resíduo < 3σ_ruído  | 3  | pytest passa 100 runs com seeds diferentes      |
| 2.7   | Painel HTML embarcado v0 (2 curvas + resíduo)             | 2  | Atualiza a cada 2 s via fetch; sem framework     |

**Gate 2 → 3:** Com params nominais, resíduo tem média |μ| < 0.1 K e σ compatível com ruído injetado (teste de Kolmogorov-Smirnov, p > 0.05).

---

## Fase 3 — Identificação com incerteza (18 h)

| ID    | Tarefa                                                       | h  | DoD                                              |
|-------|--------------------------------------------------------------|----|--------------------------------------------------|
| 3.1   | Gerador de sinal de ensaio: degrau + PRBS ±0.15 sobreposto   | 3  | Escrita direta no perfil ativo do ESP32          |
| 3.2   | `identify.py`: LS não-linear sobre {τ_o, τ_w, Δθ_or, Δθ_hr} | 5  | Convergência < 30 s pra 6 h de dados             |
| 3.3   | Bounds físicos + valores iniciais de placa                   | 1  | Rejeita ótimos absurdos                          |
| 3.4   | Matriz de covariância via `J^T J` no ótimo, IC 95 %          | 3  | IC coerente em Monte Carlo com ground-truth      |
| 3.5   | Rota `/twin/identify` orquestrando ensaio + fit              | 2  | Uma chamada → JSON com params, IC, resíduo RMS   |
| 3.6   | Critério de aceitação (±10 % vs placa) + estado do twin      | 1  | Twin marca-se como `qualified` ou `rejected`     |
| 3.7   | Teste: planta com params off-nominal → recuperar dentro IC   | 3  | 20 seeds, taxa de recuperação ≥ 95 %             |

O teste 3.7 usa a janela completa do sinal embarcado (dois patamares
seguidos de 6 h de PRBS, conforme a spec §7). O protocolo off-nominal da
[issue #22](https://github.com/RukasuDesuu/hotspot-guard/issues/22) fixa
τ_o em 9.720 s e varia as sementes do ruído. O caso de τ_o = 21.000 s
da [issue #80](https://github.com/RukasuDesuu/hotspot-guard/issues/80)
verifica separadamente o condicionamento para uma resposta lenta do óleo.

Revisão estatística do protocolo 3.7: a recuperação conjunta deve usar os
ICs simultâneos de 95% por Bonferroni da spec §7, retornados em
`confidence_simultaneous_95`. Exigir os quatro ICs marginais de 95% na mesma
run não representa cobertura conjunta de 95%; a medição original obteve
17/20 e permanece registrada no PR #84. Esta revisão muda a família de
intervalos avaliada pelo gate e requer revisão em PR docs separado da
implementação, conforme `CONTRIBUTING.md`.

Permanecem fixos: seeds 0–19, σ = 0,3 K, dt = 1 s, janela completa,
recuperação dos quatro valores na mesma run em pelo menos 19/20 e
cond(JᵀJ) < 10⁸ em todas. Reportar separadamente cobertura marginal por
parâmetro, cobertura conjunta dos marginais e cobertura conjunta simultânea.
A bateria independente de 40 seeds (1000–1039) da tarefa 3.4 mantém suas
asserções marginais e verifica também a cobertura conjunta dos ICs simultâneos
com o mesmo teste binomial unilateral de nível 5% já usado nessa bateria
(≥36/40). Nenhuma
dessas amostras finitas demonstra cobertura universal de 95%.

**Gate 3 → 4:**
- Planta sintética com params conhecidos: os quatro valores verdadeiros
  dentro dos ICs simultâneos de 95% em ≥ 95% das 20 runs (≥19/20).
- Condicionamento de `J^T J` < 10⁸ (senão o ensaio precisa mais excitação).

---

## Fase 4 — Detecção e diagnóstico (16 h)

| ID    | Tarefa                                                       | h  | DoD                                              |
|-------|--------------------------------------------------------------|----|--------------------------------------------------|
| 4.1   | Monte Carlo (N=500) → banda de incerteza no resíduo, cache   | 3  | Cache invalidado ao re-identificar               |
| 4.2   | `detect.py`: CUSUM bilateral, params (k=0.5, h) config       | 3  | Testes unitários com sequências canônicas Page  |
| 4.3   | Máquina de estados de alarme (none/warning/critical)         | 2  | Histerese pra evitar chattering; `h` calibrado   |
| 4.4   | Classificação heurística de hipótese de falha                | 3  | Árvore de decisão simples; ≥ 80 % de acerto      |
| 4.5   | Endpoint POST `/fault/inject` no ESP32 (local, autenticado)  | 2  | Whitelist de tipos; log de ativação              |
| 4.6   | Painel: overlay do CUSUM + banda + hipótese ativa            | 3  | Alarme muda cor do card em < 2 s da detecção     |

### Decisões da 4.4 (medidas, não escolhidas)

Medições, protocolos e limitações em [`docs/validation/diagnosis-4-4.md`](validation/diagnosis-4-4.md).

- **A árvore decide em quatro ramos, nesta ordem, e só sob alarme:** pico de carga da última hora
  ≥ 1,05 → `overload`; janela de subida com menos de 10 amostras → a hipótese que o episódio já
  tem; na janela de subida do CUSUM, um canal com viés ≥ 2 σ, 3× o outro em σ e em kelvin e
  separado dele por 3 erros-padrão → `sensor_bias`; viés ≥ 0,10 σ nas 24 h **antes** do episódio
  de alarme → `aging`; o resto → `cooling_loss`. Sem alarme a resposta é `null`, que é o terceiro
  item do DoD da #26. Acerto medido na **primeira** amostra alarmada, 20 sementes por cenário da
  spec §9: 20/20 para F-001, F-002 (também injetada dentro da carência) e F-004, 19/20 para F-004
  injetada às 30 h, 18/20 para F-003, **117/120** no total, contra a barra de 80 % do DoD; ao
  longo do episódio inteiro, ≥ 98,4 % em todos os cenários, contra uma barra de 95 %.
- **As janelas são ancoradas no detector, não em larguras fixas** (revisão do #96). Uma janela
  fixa dilui um viés que chegou no meio dela (+2 K às 30 h saía `cooling_loss` em 20/20) ou
  alcança a própria falha que deveria anteceder (25,7 % das amostras do episódio da F-001 saíam
  `aging`). As duas origens — última queda do score e último passo sem alarme — são levadas
  adiante passo a passo em `step_cusum`, sem varredura; o intervalo que descarta os acumuladores
  zera a da subida, e as datas do episódio o atravessam. As janelas só contam passos que o detector pontuou: a carência tem
  banda, mas não escore, e uma F-002 injetada nela saía `aging` em 20/20 enquanto contava.
- **Alarmes a menos de 24 h um do outro são um episódio só** (terceira revisão do #96). Uma
  F-001 com um terço do tamanho (`τ_o × 1,1`) fecha de madrugada e reabre na rampa seguinte, e o
  episódio reaberto lia o primeiro como "o dia antes" e saía `aging` (95,9 % de uma semente). Com
  o começo do episódio mantido durante silêncios de menos de 24 h: 100 %, sem mudar nenhum outro
  cenário. Tirar os passos alarmados da janela anterior também resolvia, mas derrubava a F-003
  para 23,2 %. `cooling_loss` segue como o resto sob alarme: exigir viés de mesmo sinal nos dois
  canais derruba a F-001 para 50 %.
- **Uma janela curta não desfaz a hipótese do episódio** (segunda revisão do #96). Toda queda do
  score recomeça a janela de subida, e um viés de sensor de 0,7 K saía `cooling_loss` em 16,5 %
  das amostras alarmadas, logo depois de cada queda. Com menos de 10 amostras na janela a
  resposta repete a do passo anterior: 98,4 %. Tolerar quedas pequenas no score foi medido e
  descartado, porque a janela passa a alcançar as horas sadias antes de um degrau.
- **Duas janelas, não uma inclinação.** A spec §8 fala de "rampa positiva no hotspot", e a
  inclinação do resíduo foi a primeira tentativa: numa janela fixa de 3 h ela dilui (acerto de
  8/20 na F-002) e na janela curta do episódio o ruído da própria inclinação domina (11 de 20
  sementes da F-003 viram `cooling_loss`). O que separa uma falha nova de uma deriva antiga é a
  média das 24 h anteriores ao episódio, um período do perfil de carga.
- **A F-005 não passa pelo CUSUM.** Planta e twin recebem o mesmo `K` e integram a mesma EDO,
  então com parâmetros nominais o resíduo de uma sobrecarga é ruído de sensor puro: medido, 19 de
  20 sementes sem nenhum alarme em 24 h com `K × 1,3` (a vigésima alarma onde o controle N-001
  também alarma). O ramo `overload` nomeia a sobrecarga que **também** deixou evidência no
  resíduo, o que um twin apenas qualificado (±10 %) deixa. O "alarme crítico" que a spec §9 pede
  para a F-005 precisa de uma regra de limite de carga ou de hotspot, que não é do detector —
  item em aberto na #94, decisão da Fase 5.
- **A injeção de falha no harness de host.** `firmware/tools/plant_trajectory.cpp` ganhou a forma
  `--fault`, que degrada `kPlantNominal` a partir de um instante (multiplicadores, deriva de
  Δθ_or e escala de carga). A bateria tem de ver a planta que o ESP32 roda, pelo mesmo motivo do
  Gate 2 → 3; o `POST /fault/inject` da 4.5 é o outro caminho para o mesmo efeito, no firmware
  embarcado.

**Gate 4 → 5:** Injetar F-001 (ventilador queimado) manualmente e observar: alarme `warning` < 30 min sim, `critical` < 45 min sim, hipótese classificada corretamente.

### Decisões da 4.5

- **A whitelist é o enum, não uma validação de faixa.** `POST /fault/inject` aceita
  `{"type": "F-001".."F-005"|"none"}` e nada mais: os multiplicadores saem de uma tabela que é a
  transcrição da spec §9, e nenhum caminho leva número da rede até a EDO. Um corpo com
  `mul_tau_o` é recusado inteiro, mesmo trazendo um tipo válido ao lado. Uma planta degradada por
  números arbitrários produziria um resíduo que nenhum cenário descreve, e as medições de
  `docs/validation/` deixariam de servir de comparação.
- **Uma falha por vez.** Trocar de tipo com uma falha pendente ou ativa é 409; para trocar,
  limpe com `"none"`, que é sempre aceito e devolve a planta ao nominal na fronteira seguinte.
  A suíte da spec §9 injeta uma falha por run, e somar duas não é cenário de ninguém. Repetir o
  mesmo tipo é idempotente e **não** desloca `since_s`: é desse instante que sai o atraso de
  detecção do Gate 4 → 5, e um cliente que perdeu a resposta e reenvia não pode reiniciar a
  contagem.
- **A injeção entra na fronteira de 60 s, pelo caminho do ensaio da 3.5.** A task HTTP só
  enfileira; quem troca os parâmetros é o loop da planta, depois de integrar e antes de montar a
  amostra. Assim nenhum intervalo reportado mistura duas plantas, e a rede nunca entra no RK4. O
  metadado `I_load_before`, que descreve o intervalo recém-integrado, é escalado pela falha que
  valia *nele*, não pela que acabou de entrar.
- **A F-004 vai ao sensor, não à EDO.** O bias de +2 K é aplicado em
  `sensors::SensorArray::setBias`, com a planta nominal. É essa diferença — resíduo num canal só,
  sem assinatura térmica — que o ramo `sensor_bias` da árvore da 4.4 procura; injetá-lo na EDO
  faria a F-004 virar uma falha térmica de verdade e o teste de classificação medir outra coisa.
- **As duas condições da #27 ficam em código, não no README: rede local e token.** Fora de
  `127/8`, `10/8`, `172.16/12`, `192.168/16` e `169.254/16` (a última é o gateway do Wokwi) a
  resposta é 403; sem o cabeçalho `X-Fault-Token`, ou com valor errado, 401. A comparação do token
  é em tempo constante no comprimento do esperado. As duas decisões são funções puras em
  `fault_inject` (`is_local_ipv4`, `token_matches`), e não predicados dentro do handler, porque o
  handler depende de WebServer e FreeRTOS e não roda no `pio test -e native`: é a única forma de a
  autenticação ter cobertura automatizada. A restrição de rede é a segunda linha; a primeira segue
  sendo a regra da spec §5 de não expor a porta.
- **O default do token é vazio, e vazio desliga as rotas (404).** Um default público versionado
  deixaria todo build padrão servindo injeção de falha com credencial conhecida, que é o oposto do
  "autenticado" da #27. Quem precisa injetar compila com `-DTWIN_FAULT_TOKEN="..."`; o repositório
  não carrega credencial nenhuma.
- **Injeção e ensaio de identificação são mutuamente exclusivos, sob a mesma trava.** Identificar
  uma planta degradada atribuiria à placa o que é da falha, e a qualificação de ±10 % da 3.6
  aceitaria esses parâmetros; injetar no meio de uma janela de ensaio corromperia o ajuste, e com
  uma F-005 ativa a carga do ensaio inteiro — degrau e PRBS — sairia multiplicada por 1,3. Então
  `/fault/inject` (menos `"none"`) responde 409
  durante ensaio pendente ou ativo, e `/trial/start` responde 409 com falha pendente, ativa ou
  sendo removida. O ensaio ativado no boot por `-DTWIN_IDENTIFICATION_TRIAL=1` não passa pelo
  controlador do ensaio, então o loop publica o estágio do próprio `Profile` para a task HTTP ver
  também esse caso. Os dois `apply()` ficam na mesma seção crítica: em travas separadas, um pedido
  de falha que chegasse entre elas entrava no tick em que o ensaio encerra, e a última amostra da
  janela saía degradada.
- **`I_load_before` é escalado pelo efeito que valia no intervalo, não pelo que acabou de entrar.**
  A amostra da fronteira descreve um intervalo integrado na planta anterior, e entrar ou sair de
  uma F-005 é uma descontinuidade de carga como as do ensaio — mas o perfil diário não tem
  transição para reportar, então nessas duas fronteiras o firmware informa o limite à esquerda
  mesmo assim. Sem isso o backend integra o intervalo anterior rampando até a carga nova
  (`_intervals`), e a remoção reportava carga nominal para um intervalo integrado em 1,3×.
- **A degradação é uma só, compartilhada com o harness de host.** `fault_inject.h` tem a
  aritmética inline, e `tools/plant_trajectory.cpp --fault` passou a usá-la em vez da cópia que
  tinha. As trajetórias dos cenários medidos nas 4.3 e 4.4 seguem byte a byte idênticas à versão
  anterior, o que é a verificação de que a troca não mexeu em nenhuma medição já registrada.

### Decisões da 4.3 (medidas, não escolhidas)

Medições, protocolos e limitações em [`docs/validation/alarm-4-3.md`](validation/alarm-4-3.md).

- **`h = 12,0`, não `5,0`** (issue #93). O padrão original dá ~247 episódios de falso alarme por
  30 dias simulados na planta sadia — são quatro acumuladores a 60 s, e o ARL₀ de Page em
  `k = 0,5`, `h = 5` é de 176 amostras. A spec §12 e o cenário N-001 pedem menos de **um** por mês
  simulado, o que começa em `h = 11` (0,70) e fica com margem em `h = 12` (0,27). `k` segue 0,5.
- **Sem decimação de amostras.** Medida junto: a média de 5 ou 10 amostras reduz o falso alarme
  por mais um fator de 7 a 17, mas custa de 30 % a 60 % de atraso. Como `h` sozinho cumpre a
  §12, a recursão da spec §8 segue por amostra.
- **Banda de liberação de `2k` = 1,0** (`TWIN_ALARM_RELEASE`). O acumulador decai `k` por amostra
  quieta, então a banda exige duas amostras quietas antes de liberar o alarme — a menor banda que
  uma amostra de ruído não desfaz.
- **O degrau da ativação não vira alarme** (issue #90). A carência de `5 × max(τ_o, τ_w)` que a
  4.2 criou já recomeça a cada ativação, e nenhuma amostra é pontuada enquanto o estado térmico
  preservado acomoda ao modelo novo. É a segunda das duas saídas da #90 — manter a elegibilidade
  fechada — e não exige resemear o estado, que custaria uma descontinuidade declarada. Coberto por
  `test_activation_step_is_not_an_alarm`, com os quatro parâmetros na borda dos ±10 % e K = 1,0.
- **A hora da injeção da F-001 muda o atraso por um fator de dez, e isso não é calibrável.**
  `τ_o` não muda o regime permanente, só o transitório, então a amplitude do resíduo depende de
  quanto a carga se move depois da falha. Injetada às 06 h — o instante que a spec §9 prescreve
  para a suíte — a evidência acumulada nos 30 min seguintes vale 1,57 σ, contra 5,72 σ às 18 h; o
  `warning` sai em 48 min no primeiro caso e em 22 min no segundo, com `h = 12`. A tabela por hora
  de injeção está em `docs/validation/alarm-4-3.md` §3, e varia de 22 a 213 min.
  **O critério do Gate 4 → 5 não é alterado aqui**, porque `CONTRIBUTING.md` reserva mudança de
  gate para um PR próprio, e porque "numa rampa" não é condição verificável: às 06 h o perfil
  também sobe (0,5200 → 0,5636 em 30 min) e ainda assim o ensaio dá 48/63 min. Definir a condição
  exata — instante do cenário, ou de onde conta o relógio do gate — é item em aberto na #94, num
  PR de gate próprio, antes de medir o Gate 4 → 5.

### Decisões da 4.6 (medidas, não escolhidas)

Medições e protocolo em [`docs/validation/panel-4-6.md`](validation/panel-4-6.md).

- **Polling de 750 ms, reagendado em cadeia, e `STALE` desacoplado dele.** Medida, em Chromium
  pelo Playwright contra a página servida, a latência entre a resposta que muda o estado de
  detecção e a mudança da classe do card: mediana de 337 ms e **máximo de 751 ms** em 60
  transições de fase aleatória dentro do período, com o histórico dos dois gráficos cheio nos 300
  pontos. Com os 2 s da tarefa 2.7 o máximo é 1 970 ms — isto é, **30 ms** do requisito de 2 s da
  DoD, antes de somar o round-trip planta → backend, que sozinho tem 200 ms de orçamento no
  Gate 1 → 2. O teto é um período mais o round-trip de `/data` porque o card é atualizado no
  primeiro retorno novo, **antes** de qualquer `chart.update()`: o render dos gráficos não entra
  no caminho crítico, e por isso o histórico cheio não muda o máximo. A página reagenda cada busca
  ao fim da anterior (`setTimeout` em cadeia) em vez de usar `setInterval`: com intervalo fixo, um
  `/data` mais longo que o resto do período cai no guarda de um fetch em voo e perde um tick
  inteiro, e o pior caso seria `2 × PERIOD`. Medido com um `/data` artificialmente lento de
  600 ms: máximo de 1 326 ms, isto é `PERIOD + atraso`, contra os 2 100 ms do intervalo fixo.
  `STALE` fica fixo em 6 s em vez de `3 × PERIOD`: o que marca a resposta como velha é a idade do
  dado do twin, não a cadência com que a página pergunta.
- **Ausência de medida é lacuna, não zero.** Um passo inelegível tem acumuladores zerados *no
  contrato*, e um canal sem σ não tem banda. Os dois saem de `/data` como `null`, e a página
  deixa buraco na curva em vez de desenhar zero: zero no eixo do CUSUM afirmaria ausência de
  desvio onde não houve medida. O card, pelo mesmo motivo, mostra "detecção indisponível" em vez
  da cor do último alarme — e quando a resposta passa de `STALE` ele perde a cor e passa a dizer
  "último estado", porque um card congelado no crítico é indistinguível de um crítico vivo.
- **Seis razões para o estado não ser o de agora, e um texto para cada** (revisão do #100, mais a
  #102 e a #104). O navegador sem o ESP32 (`link`), o ESP32 respondendo com erro HTTP ou corpo
  inválido (`esp`, acrescentado pelo #107), esta página falhando ao desenhar (`panel`), o ESP32
  respondendo sem resposta utilizável do twin (`reply`), a resposta que envelheceu (`stale`) e o
  dreno do backlog (`backlog`) mandam o operador para componentes diferentes; um texto só para
  todos mandava para o errado. O dreno é o caso que
  `reply_age_ms` não pega: a resposta chega nova e pontua uma amostra de minutos atrás. O limite é
  **atraso acima de duas cadências no envio**, o mesmo que a spec §8 usa para uma lacuna e a mesma
  desigualdade estrita que o detector aplica (`gap_s <= CUSUM_RESET_GAP_S` preserva a evidência):
  até duas cadências, inclusive, a amostra respondida é a de agora (#103). Quando dois motivos
  valem ao mesmo tempo, **`stale` vence `backlog`**: numa queda do backend os dois crescem juntos, e
  culpar o dreno mandaria o operador drenar um buffer que está cheio porque o destino caiu (#101).
  O `backlog` publicado em `/data` é o atraso em cadências porque o ring guarda a amostra em voo até
  a resposta chegar — igualdade que vale até o estouro do ring, quando o descarte do mais antigo
  satura a contagem em 300.
- **O painel sobrevive a si mesmo, e sem cor** (#104, revisão do #109). O laço de polling trata a
  própria exceção e segue reagendando, e o que falha depois de o corpo ter sido lido e validado —
  render do card, Chart.js morto — é erro do painel, não do ESP32: sobe para o laço, que diz "Erro
  no painel" **sem apagar a causa primária** que o `poll` já tinha escrito, e passa pelo
  `renderAlarm` com o motivo `panel`, de modo que caem juntos a cor **e** o rótulo ("Último
  estado: …"). Um painel que não consegue desenhar não pode afirmar que a tarja vermelha é de
  agora, pelo mesmo motivo que `STALE` tira a cor — e quem não distingue cores lê o rótulo. O
  estado "painel quebrado" é **pegajoso** até um render completo: a página pergunta a cada 750 ms e
  a planta posta a cada segundo, então um poll em cada quatro repete `t` e volta antes de desenhar,
  e sem isso a cor voltaria por 750 ms a cada ciclo com o gráfico quebrado.
- **O par de uma banda liga e desliga junto** (revisão do #100). Cada banda são dois datasets, e o
  limite de baixo entra sem rótulo, fora da legenda e do tooltip. Sem um `onClick` que alterne o
  par, um clique em "±1,96 σ óleo" escondia metade da banda e deixava a linha de baixo no gráfico
  com cara de limiar sem rótulo, impossível de esconder.
- **Os dois σ são independentes na decodificação, e os três campos de detecção são opcionais.** O
  contrato declara `sigma_residual_oil_k` e `sigma_residual_hs_k` como `float | null` separados,
  então um canal sem banda não apaga a do outro. E uma resposta sem os três campos é decodificada
  como passo inelegível e sem banda, em vez de recusada: recusá-la custaria também as curvas
  térmicas, que não dependem da detecção.
- **O teto do corpo de `/data` subiu de 384 B para 544 B, por medição.** Com todo double na
  largura máxima que o ArduinoJson escreve (mantissa de um dígito com nove decimais e expoente de
  três casas), os contadores e a idade saturados e os nomes mais longos do enum (`critical`,
  `cooling_loss`), o pior caso é **505 B** — os sete campos novos do overlay estouram o teto da
  2.7. Na outra ponta o pior caso de `/twin/step` é 447 B, e a #105 mexeu nos dois tetos que ele
  enfrenta. O decode usa `DeserializationOption::Filter` com as 12 chaves que o firmware lê, então o
  **valor** de um campo desconhecido é percorrido por `skipVariant`, sem custo de pool — mas a
  **chave** não: `parseObject` chama `parseKey`, que copia a chave na zona livre do pool, antes de
  consultar o filtro (ArduinoJson 6.21.5). Com 256 B de string sobravam ~61 B depois dos campos
  conhecidos, e uma chave nova maior que isso, emitida depois deles, dava `NoMemory` e devolvia a
  #105 pela outra porta; por isso o pool ganhou `kUnknownKeyBudget = 128 B`, medido em
  `test_twin_wire` nas duas posições possíveis da chave (achado do Polol8 na revisão da
  integração dos #106–#110). O outro teto é o buffer de leitura: `kReplyMaxLen` **subiu de 512 B
  para 768 B**, porque com 512 sobravam 64 B sobre o pior caso e um campo novo mais verboso que
  isso truncaria o corpo e custaria a resposta inteira. O teste assere ≥ 256 B de folga sobre um
  pior caso que **já carrega** um 13º campo, e não a folga nominal.
- **A carga do polling no ESP32 não foi medida** (revisão do #100). A taxa de `GET /data` por aba
  aberta sobe ~2,7×, numa task que divide o core 0 com o WiFi e com o envio de `/twin/step`, e não
  há medição no dispositivo do efeito no round-trip do Gate 1 → 2; o harness do painel substitui o
  ESP32, então não pode produzi-la. Fica para o ensaio do Gate 4 → 5, que já emite o relatório de
  link com o RTT p50. O que mitiga: o handler serializa 505 B no pior caso de um buffer estático,
  e o reagendamento em cadeia faz um `/data` lento reduzir a taxa de pedidos em vez de empilhá-los.
- **O Gate 4 → 5 não é medido aqui.** O ensaio manual no Wokwi com a F-001, com build e sessão
  limpos, é PR próprio, pela mesma separação que a 4.3 respeitou; e a condição sob a qual ele é
  medido segue item em aberto na #94 (ver a última decisão da 4.3).

---

## Fase 5 — Suíte de testes automatizada (14 h)

| ID    | Tarefa                                                       | h  | DoD                                              |
|-------|--------------------------------------------------------------|----|--------------------------------------------------|
| 5.1   | Cenários F-001…F-005, N-001 em YAML (params + timeline)      | 2  | Schema validado por Pydantic                     |
| 5.2   | `run_suite.py`: orquestra ESP32 (via API `/fault/inject`)    | 3  | Run headless, log estruturado, exit code útil    |
| 5.3   | Métricas: atraso de detecção, TPR, FPR, curva ROC            | 3  | Salva CSV + plots PNG                            |
| 5.4   | pytest + hypothesis: fuzzing de σ_ruído em N-001             | 3  | 100 seeds, FPR < 1/mês simulado                  |
| 5.5   | Integração no CI (job separado, roda em nightly)             | 3  | Badge de saúde da suíte no README                |

**Gate 5 → 6:** Suíte completa verde em ambiente limpo; ROC AUC > 0.95 para F-001..F-004.

### Decisões da 5.2 (medidas, não escolhidas)

Medições, protocolos e limitações em [`docs/validation/suite-5-2.md`](validation/suite-5-2.md).
O runner é `twin.suite_run`, chamado por `suite/run_suite.py`; o que cada critério conta é
`twin.criteria`.

- **A planta da suíte é o C++ do firmware no host, não o ESP32**, e isso é medição. A suíte são
  191 dias simulados; a 60× do firmware, 76 h de relógio em série — e a semente do sensor é fixa
  em tempo de compilação (`sensors::kDefaultSeed`), então as 20 e 100 sementes dos cenários
  exigiriam igual número de builds. Pelo driver de host o passo pela rota real custa 0,79 ms e a
  suíte inteira sai em **~6 min** (373 s medidos; **~11 min** depois que a 5.3 subiu as sementes
  de F-003 e F-005 e acrescentou o braço nominal casado). O caminho do ESP32 continua existindo no driver `recorded`, que
  julga uma sessão gravada num backend com `TWIN_STATE_DB` pelo mesmo avaliador — é assim que o
  ensaio do Gate 4 → 5 é medido, e um teste exige que os dois caminhos deem o mesmo veredito.
- **Um dia simulado de condicionamento antes do cenário.** A carência do detector é 5·τ_o ≈ 12,5 h
  desde a ativação e a spec §9 injeta às 6 h: numa sessão nova a falha da spec cai **dentro** da
  carência e é invisível por construção (medido: zero passos pontuados, nenhum alarme). O
  aquecimento é de um dia inteiro, e não de 12,5 h, porque o perfil diário é travado no tempo da
  planta e o atraso depende da hora da injeção (22 min às 18 h contra 213 min às 06 h, 4.3) — um
  aquecimento que não fosse múltiplo de 24 h mudaria o significado do "6 h" do cenário. Nada do
  aquecimento é evidência: nem alarme dele conta como detecção, nem o silêncio dele entra no
  denominador da taxa de falso alarme.
- **O twin da suíte é a placa com covariância zero**, a mesma convenção das medições publicadas da
  4.3 e da 4.4: a banda fica sendo σ_r = 0,3001 K (o sensor sozinho) e o resíduo carrega a falha sem
  erro de identificação em cima, o que torna os números da suíte comparáveis com
  `docs/validation/`. A direção do viés é conhecida: um ajuste real dá banda mais larga, logo um
  sistema real alarma **não antes** do que a suíte diz. Rodar o ensaio por semente é item da #94.
- **Critério sem evidência reprova, nunca passa em silêncio.** Uma frequência medida sobre menos
  sementes do que o cenário define (`--seeds 2` numa F-001 de 20) é reportada como não medida e
  reprova; o mesmo para um `life_ratio` sem baseline e para uma taxa por 30 dias com menos de 30
  dias pontuados somados. É o defeito da #79 — uma barra que uma amostra pequena satisfaz — e ele
  não se repete aqui.
- **Nada antes da injeção é detecção**, e os denominadores são tempo **pontuado**, não tempo
  simulado: um alarme aberto antes de a falha existir é falso alarme, e um passo dentro da carência
  não pode alarmar, então contá-lo faria a taxa melhorar quanto maior a carência.
- **Exit code 0 só com tudo verde; 1 reprovou, 2 não rodou.** A diferença existe para o job
  nightly da 5.5 poder distinguir detector vermelho de checkout quebrado. **Hoje a suíte reprova
  em dois critérios**, os dois já conhecidos: a F-001 leva 54 min de mediana (31–69 min) contra os
  45 min da spec §9, e a F-005 não alarma porque planta e twin integram a mesma EDO a partir do
  mesmo K reportado. Os dois são itens em aberto na #94 e nenhum é consertável dentro da 5.2.
- **O harness da planta saiu de `tests/` para `src/`** (`twin.host_plant`, era
  `tests/plant_mirror.py`): o runner precisa dele e não é teste. Nenhum comportamento muda, e as
  baterias das 2.6, 3.4 e 4.4 seguem lendo a mesma trajetória.

### Decisões da 5.3 (medidas, não escolhidas)

Medições, figuras e limitações em [`docs/validation/metrics-5-3.md`](validation/metrics-5-3.md).
O código é `twin.metrics`, acionado por `suite/run_suite.py --metrics-dir <dir>`.

- **As métricas não decidem nada.** O código de saída continua sendo dos critérios da spec §9
  (`twin.criteria`); a 5.3 quantifica o detector ao lado deles. Separado de propósito: medir e
  julgar na mesma função é como se perde a liberdade de medir o que reprova.
- **A ROC é uma varredura de `h` sobre a estatística do CUSUM** — o maior dos quatro acumuladores,
  que é exatamente o número que a máquina de alarme compara com `h`. Uma curva sobre `alarm` teria
  um ponto só, o de operação. **Uma decisão por run, não por amostra:** a estatística de um run é o
  pico dentro da janela de decisão, porque uma ROC por amostra contaria como erro as amostras logo
  depois da injeção, onde um detector correto ainda não acumulou nada — isso é o atraso de
  acumulação de Page, que já é medido exatamente como atraso de detecção.
- **A janela de decisão é o prazo do próprio cenário** (`detection_delay.max_delay_s`), ou todo o
  trecho após a injeção quando o cenário não tem prazo. As duas leituras são reportadas quando
  diferem, e a diferença é o diagnóstico: separa "a falha é invisível para a estatística" de "a
  falha é visível, mas não dentro do prazo".
- **O braço nominal recebe a mesma exposição.** O pico de Page passeia para cima com a exposição
  (é do que trata o ARL₀), então comparar 45 min de falha com 24 h de planta sadia mediria duração
  de janela, não detecção. Os negativos saem da N-001 em blocos disjuntos do tamanho da janela; e
  quando a janela é maior que um run nominal (F-003, 30 dias) o runner roda um **braço casado** —
  planta sadia por exatamente a janela, com sementes próprias. Reamostrar runs curtos no lugar
  dele favoreceria o detector, porque o acumulador de Page não zera na virada do dia; a
  reamostragem fica ao lado como conferência.
- **Uma semente não mede uma AUC.** F-003 e F-005 rodavam com uma só (o YAML não declarava
  `seeds`): passaram a 5 e a 20. A F-005 saiu de AUC 0,950 — que parecia sinal de sobrecarga no
  resíduo — para 0,574, perto do acaso, **confirmando** a conclusão da 4.4. A F-003 não vai às 20
  por custo: cada semente são 30 dias simulados a ~2,6 s por dia, e o braço casado dobra isso.
- **A TPR da ROC não é o `true_positive_rate` da spec §9.** O critério conta qualquer alarme após
  a injeção, sem prazo; a ROC só conta dentro da janela. Na F-001 um lê 100 % e o outro 15 %, então
  as colunas do CSV se chamam `tpr_window`/`fpr_window`. Qual das duas leituras a spec §9 quer é
  item em aberto na #94.
- **Número não medível sai nulo com o motivo**, como na 5.2: sem a N-001 na execução não há braço
  nominal, logo não há FPR nem AUC. A AUC é a estatística de postos (Mann-Whitney, empates
  contando meio), não a área do polígono desenhado, para não depender de como a curva foi
  amostrada.
- **O Gate 5 → 6 não passa hoje, e só pela F-001.** F-002, F-003 e F-004 dão AUC 1,000; a F-001 dá
  0,895 contra a barra de 0,95 — e **1,000** com o prazo levantado. Não é uma quarta evidência: é
  a mesma coisa que os 54 min de mediana da 5.2 e os 1,57 σ em 30 min da 4.3, em outra unidade.
  O detector enxerga a F-001; o prazo de 45 min é que não combina com a injeção às 06 h. Baixar o
  limiar para levar a TPR de 45 min a 85 % custaria ~141 falsos alarmes por 30 dias contra o < 1 da
  spec §12. Definir a condição sob a qual esse prazo é medido segue item em aberto na #94.

### Decisões da 5.4 (medidas, não escolhidas)

Medições, tabelas e limitações em [`docs/validation/sigma-fuzz-5-4.md`](validation/sigma-fuzz-5-4.md).
O código é `twin.sigma_fuzz` (`python -m twin.sigma_fuzz`), e a bateria é
`backend/tests/test_sigma_fuzz_5_4.py`.

- **A 5.4 não cria barra nova: ela roda a N-001.** As 100 sementes, as 24 h e o
  `max_per_30_days: 1.0` saem de `suite/scenarios/N-001.yaml` e o veredito é o
  `twin.criteria.evaluate` da 5.2, com o σ do sensor sorteado por semente no lugar do valor de
  placa. A #79 é uma barra escrita em dois lugares, e ela não se repete aqui.
- **σ é sorteado log-uniforme em [0,15; 0,60] K**, um fator de dois para cada lado da placa de
  0,3 K da spec §5. O que um σ faz ao detector é a sua **razão** para o σ declarado, não a
  diferença — por isso um fator, e não um intervalo linear. Um `default_rng` único sorteia o vetor,
  então o σ da semente *i* se reproduz do número da semente (DoD da 5.4) e `--seeds 8` mede oito
  dos cem.
- **A taxa é σ-invariante, e isso é medido e não suposto.** Planta e twin partem dos mesmos
  parâmetros, logo o resíduo é só ruído de sensor e `z = r/σ_r` com σ_r ≈ σ declarado: **0,30 falso
  alarme por 30 dias** sobre as 100 sementes (100 dias pontuados, 1 episódio), contra os 0,27 que o
  protocolo A da 4.3 previu sobre `z` sintético — duas medições independentes que concordam. O
  desvio de `z` fica em [0,961; 1,025] por semente e não ordena com σ.
- **Um controle positivo faz parte da bateria.** "Zero episódios" só é evidência se um episódio era
  alcançável; a perna de σ mal declarado (planta em σ, twin em σ/1,5) produz 23 episódios em 4 dias
  pela mesma rota, o que prova que a varredura vê um falso alarme quando ele existe.
- **O que a invariância não cobre é o σ mal declarado**, e aí não há folga: `z` escala por
  `f = σ_planta/σ_twin` e a taxa é exponencial no limiar, então **8 % de subestimação de σ já gasta
  o < 1 por mês da spec §12** (1,08 por 30 dias em `f` = 1,08; 6,80 em 1,20; 960 em 2,00). O σ é
  uma entrada de configuração que hoje ninguém confere, e o twin já mede o número que trairia o
  erro (o `rms_k` do ensaio, que sob planta sadia é o próprio σ do sensor). Comparar os dois é
  mudança de contrato e fica como item na #94.
- **A bateria declara a sua própria taxa de reprovação.** A 0,30 por 30 dias, a barra admite até 3
  episódios nos 100 dias somados e um detector correto reprova em ~1,9 % dos sorteios. Declarado, e
  não escondido, como a 5.2 fez com os outros critérios.

### Decisões da 5.5 (medidas, não escolhidas)

Medições, custos de runner e limitações em [`docs/validation/ci-nightly-5-5.md`](validation/ci-nightly-5-5.md).
O workflow é `.github/workflows/suite-nightly.yml` e o baseline é `suite/known-failures.yaml`
(código em `twin.known_failures`).

- **A suíte sai do caminho de todo push, e junto com ela as baterias `slow`.** São ~11 min de
  simulação mais ~17 min de baterias; o job de push passou a rodar `-m "not slow"`, que é a opção 1
  da [#89](https://github.com/RukasuDesuu/hotspot-guard/issues/89) (a bateria do Gate 3 → 4 rodava
  nas **duas** pernas da matriz a cada push, levando o job de ~6 min a 12–16 min, para um resultado
  que só muda quando a identificação, a planta ou os sensores mudam). O `workflow_dispatch` do
  workflow noturno é o que devolve a bateria a um branch, sob demanda, antes de mesclar.
- **O badge afirma "nenhuma regressão nova", não "a suíte está verde".** A suíte reprova hoje em
  dois critérios já medidos e em aberto na #94 (F-001 em 54 min de mediana contra os 45 min da spec
  §9; F-005 sem alarme porque planta e twin integram a mesma EDO), então um job que só soubesse
  dizer "reprovou" nasceria vermelho e ficaria vermelho: a próxima regressão seria
  indistinguível da noite anterior. O veredito noturno é comparado com um baseline nominal
  (`suite/known-failures.yaml`), e isso é uma **catraca, não um silenciador**: uma falha fora da
  lista reprova; uma falha **da** lista que volte a passar também reprova, com "tire do baseline"
  na mensagem, para que a linha seja apagada em vez de virar permissão permanente; e nada é
  escondido em caso nenhum — o relatório e o log imprimem toda falha, tolerada inclusive, e o
  código de saída de uma execução **sem** `--known-failures` não mudou. Cada entrada tem de nomear
  a issue que a rastreia, que é o defeito da #79 lido ao contrário: uma tolerância sem rastreio é
  só uma barra mais baixa.
- **O baseline é conferido pelo `pytest`, não pela madrugada.** Um critério renomeado ou removido de
  um YAML de cenário deixa a entrada órfã, e uma entrada órfã é tratada como falha corrigida (ou
  seja, reprova). O teste que compara o baseline com os cenários do repositório roda no job de push,
  onde o custo de descobrir isso é de segundos.
- **O que a 5.5 não consegue demonstrar antes do merge.** O GitHub só expõe `workflow_dispatch` de
  workflow que já esteja no branch default, então o workflow noturno não pode ser disparado do
  branch do próprio PR; o que foi exercitado aqui é a execução completa da suíte com o baseline na
  mão (e os testes que leem os dois YAMLs de workflow). A primeira execução agendada de verdade é a
  prova que falta, e ela acontece na noite seguinte ao merge.
- **O Gate 5 → 6 continua não passando, e o nightly não muda isso.** A barra do gate é AUC > 0,95
  em F-001..F-004 e a F-001 dá 0,895 dentro do prazo (1,000 sem ele). O baseline é o registro de
  que isso é dívida conhecida, não o seu pagamento.

---

## Fase 6 — Entrega (12 h)

| ID    | Tarefa                                                       | h  | DoD                                              |
|-------|--------------------------------------------------------------|----|--------------------------------------------------|
| 6.1   | `report_gen.py`: relatório PDF (weasyprint) por run          | 4  | Params + IC + testes + ROC + vida + commit hash  |
| 6.2   | Dashboards Grafana provisionados via JSON                    | 3  | `docker compose up` já sobe com painéis prontos  |
| 6.3   | README completo: setup < 10 min do zero                      | 2  | Testado em VM limpa                              |
| 6.4   | Vídeo demo 3 min (screencast Wokwi + painel)                 | 2  | Upload; link no README                           |
| 6.5   | Tag `v1.0.0` + release notes                                 | 1  | GitHub release com artefatos                     |

**Gate 6 → done:** Avaliador externo clona o repo, roda `make demo`, vê a suíte verde em < 15 min.

---

**Total estimado:** ~102 h focadas ≈ 6 semanas a 17 h/sem.

# 4. Dependências entre fases

```
[F0] ── [F1] ── [F2] ── [F3] ── [F4] ── [F5] ── [F6]
                  │       │
                  └──── [F4] (detecção independe da qualidade da identificação;
                              mas classificação heurística precisa da banda)
```

Paralelizável se houver mais de uma pessoa: F5.1 (YAML dos cenários) e F6.1 (relatório) podem começar durante F4.

# 5. Riscos técnicos mapeados

| Risco                                              | Prob | Impacto | Mitigação                                                   | Fase de detecção |
|----------------------------------------------------|------|---------|-------------------------------------------------------------|------------------|
| RK4 no ESP32 diverge com dt=1 s (rigidez)          | Baixa| Alto    | Verificar autovalor mais rápido; se |λ_max·dt|>2, reduzir dt| F1               |
| `J^T J` mal-condicionado (parâmetros correlatos)   | Média| Médio   | PRBS + degrau; fixar R,x,y; verificar cond() no gate 3      | F3               |
| Latência HTTP prejudicando controle                | Baixa| Baixo   | Twin não está no laço; controle é local no ESP32            | F1               |
| Falso alarme alto em F-003 (envelhecimento lento)  | Alta | Médio   | Janela adaptativa no CUSUM; k menor pra deriva lenta        | F5               |
| Wokwi não roda backend local (CORS/rede)           | Média| Alto    | Wokwi gateway + túnel (ngrok) ou rodar backend público      | F1               |
| Perfil de carga não excita τ_o (só regime perm.)   | Média| Alto    | Ensaio dedicado 3.1 tem degrau grande + PRBS de baixa freq. | F3               |
| Divergência de "clock" ESP32 vs backend            | Baixa| Baixo   | ESP32 é fonte de verdade do tempo; backend usa `t` da msg   | F2               |

# 6. Ambientes e reprodutibilidade

- **Dev local:** Python 3.11+, uv (ou poetry), PlatformIO Core, Wokwi CLI, Docker.
- **Simulação:** Wokwi via CLI headless nos testes (`wokwi-cli run --scenario ...`).
- **CI:** matriz {Python 3.11, 3.12} × {ubuntu-latest}. Cache de venv e PlatformIO.
- **Versões locked:** `pyproject.toml` com `>=` mas `uv.lock`/`poetry.lock` commitado. `platformio.ini` com `platform = espressif32@^6.5.0`.
- **Seeds:** todos os testes com ruído usam `np.random.default_rng(seed)` explícito.

# 7. Definição de pronto (global)

Qualquer entregável só é considerado pronto se:

1. Código passa lint (`ruff` + `clang-format`) e type-check (`mypy --strict` no backend).
2. Cobertura de testes ≥ 80 % nas linhas novas.
3. Docstring/comentário explica **por que**, não o quê.
4. CI verde no PR.
5. Mudança em contrato de API bump de versão + entrada no CHANGELOG.
6. Nenhum `TODO` ou `FIXME` sem issue vinculada.

# 8. Instrumentação mínima desde a fase 1

- Log estruturado JSON (nível INFO no happy path, DEBUG só com flag).
- Métricas: contadores de requests, histograma de latência, gauge de resíduo atual, gauge de vida acumulada.
- Endpoint `/metrics` em formato Prometheus (10 linhas com `prometheus-client`).
- Se algo quebra e não tem log/metric, adicionar **antes** de consertar.

# 9. Anti-escopo (não fazer na V1)

- Autenticação/autorização além do `/fault/inject` local.
- Multi-tenancy no backend.
- UI web bonita (framework, componentes, tema): HTML cru resolve.
- Otimização prematura de latência abaixo de 100 ms.
- Modelagem eletromagnética, harmônicos, correntes de inrush.
- Deploy em cloud gerenciada (roda local + docker basta).

# 10. Próximo passo imediato

Fechar Fase 0. Concretamente:

1. `git init twin-trafo && cd twin-trafo`
2. Criar `firmware/`, `backend/`, `wokwi/` conforme seção 2.
3. `pio project init --board esp32dev` dentro de `firmware/`.
4. `uv init` (ou `poetry init`) dentro de `backend/`.
5. Commit inicial com README stub + `.gitignore` (Python + PlatformIO + macOS + IDE).
6. Diagrama Wokwi mínimo: ESP32 + 4 LEDs + OLED SSD1306.
7. GitHub Actions: workflow com `pio check`, `pio run`, `pytest`.

Quando o CI ficar verde nesse commit inicial, abre-se a Fase 1.
