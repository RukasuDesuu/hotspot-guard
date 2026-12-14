# Twin Trafo — Digital Twin de Transformador de Potência

[![CI](https://github.com/RukasuDesuu/hotspot-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/RukasuDesuu/hotspot-guard/actions/workflows/ci.yml)
[![Suíte (nightly)](https://github.com/RukasuDesuu/hotspot-guard/actions/workflows/suite-nightly.yml/badge.svg?event=schedule)](https://github.com/RukasuDesuu/hotspot-guard/actions/workflows/suite-nightly.yml)

O badge **CI** é o de todo push: lint, `mypy --strict`, testes rápidos e firmware.
O badge **Suíte (nightly)** é o da execução agendada da suíte de sistema (`suite/`) e das
baterias longas, e o que ele afirma é **"nenhuma regressão nova"**, não "a suíte está verde":
as duas falhas já medidas e em aberto na [#94](https://github.com/RukasuDesuu/hotspot-guard/issues/94)
estão listadas em [`suite/known-failures.yaml`](suite/known-failures.yaml) e são toleradas uma a
uma — qualquer outra falha, **ou uma dessas que volte a passar**, deixa o badge vermelho. Ver
[`docs/validation/ci-nightly-5-5.md`](docs/validation/ci-nightly-5-5.md).

Digital twin de um transformador de média potência (definição 3.2 da
IEC 60076-7:2018), resfriamento ONAN/ONAF, rodando em paralelo a uma planta térmica
simulada num ESP32 (Wokwi), com detecção de falhas incipientes via CUSUM sobre o
resíduo térmico e estimativa de perda de vida útil da isolação. O modelo é a forma
reduzida das equações (5) a (8) da norma, com k11 = k21 = k22 = 1; a §4.1 da
[spec](docs/spec-twin-transformador.md) declara essa redução e os demais pontos de
conformidade com a IEC 60076-7:2018, incluindo o que vem da IEC 60076-1:2011 e da
IEC 60076-2:2011 (a IEC 60076-11, de transformadores a seco, não se aplica).

**Status:** o código das Fases 0 a 5 está na `main` — detecção, diagnóstico, suíte de sistema,
métricas e relatório por run (ver [`CHANGELOG.md`](CHANGELOG.md) para o que cada tarefa entregou).
O **último gate medido** continua sendo o Gate 3 → 4 (recuperação conjunta dos quatro parâmetros
nos IC simultâneos de 95 % em 20/20 sementes, cond(JᵀJ) < 10⁸ — evidência em
[`docs/validation/gate-3-4.md`](docs/validation/gate-3-4.md)); o Gate 4 → 5 e o Gate 5 → 6 ainda
não foram medidos, e o que falta para cada um está na
[#94](https://github.com/RukasuDesuu/hotspot-guard/issues/94).

Documentação completa:
- [`docs/spec-twin-transformador.md`](docs/spec-twin-transformador.md) — especificação do sistema.
- [`docs/plano-twin-transformador.md`](docs/plano-twin-transformador.md) — plano de execução (WBS, gates, decisões técnicas).
- [`CONTRIBUTING.md`](CONTRIBUTING.md) — fluxo de trabalho: branches, rebase, PR, definition of done.
- **Vídeo demo (~3 min):** [`docs/demo/hotspot-guard-demo.mp4`](docs/demo/hotspot-guard-demo.mp4) — simulação, painel embarcado real e detecção da falha `F-001` (`warning` → `critical`, hipótese `cooling_loss`); roteiro e protocolo em [`docs/validation/demo-6-4.md`](docs/validation/demo-6-4.md).

## Do clone ao relatório

Precisa de três coisas: **Python 3.11+**, [**uv**](https://docs.astral.sh/uv/) e um
**compilador C++** (a suíte roda a planta do próprio firmware nesta máquina). Nada de
Docker, nada de ESP32 físico, nada de conta em serviço nenhum.

```bash
git clone https://github.com/RukasuDesuu/hotspot-guard && cd hotspot-guard
make            # lista o que existe
make demo       # dependências + suíte de sistema + métricas + relatório PDF
```

`make demo` vai do clone ao PDF: instala as dependências, roda os seis cenários da spec §9
contra a planta C++ real, escreve as métricas do detector (ROC, TPR, FPR, atraso) em CSV e
PNG de 300 dpi, e gera o relatório da run. Medido neste container: **a instalação leva segundos
e o `make demo` inteiro, 10 min 22 s**, dentro dos 15 min que o Gate 6 pede — o caminho crítico é
a suíte, não o setup. Números e condições em
[`docs/validation/setup-6-3.md`](docs/validation/setup-6-3.md).

Para ver o caminho inteiro em meio minuto, sem esperar a suíte:

```bash
make demo-quick   # 2 cenários, 2 sementes, 28 s medidos — reprova de propósito (veja abaixo)
```

> **O que "verde" quer dizer aqui.** `make demo` dá o veredito cru: a suíte **não passa hoje**, em
> dois critérios que estão medidos, escritos e abertos na
> [#94](https://github.com/RukasuDesuu/hotspot-guard/issues/94) — a F-001 detecta em 54 min de
> mediana contra os 45 min da spec §9, e a F-005 (sobrecarga) nunca alarma, porque planta e twin
> integram a mesma EDO a partir do mesmo K. Quanto disso o Gate 6 tolera é assunto do PR que medir
> o gate, não deste alvo.
>
> `make suite` é a catraca de regressão: julga a run contra
> [`suite/known-failures.yaml`](suite/known-failures.yaml), que tolera **exatamente esses dois**,
> nomeados um a um, com a issue que rastreia cada um e com o número medido de cada um. Uma terceira
> falha reprova; uma dessas voltando a passar reprova (a linha tem de ser apagada); e uma dessas
> **piorando** além do número registrado também reprova. O `make demo-quick` reprova por outro
> motivo, de propósito: um critério de frequência medido sobre menos sementes do que o cenário
> declara falha como **não medido**.

Depois do demo, o PDF da run fica em `suite/reports/` e o backend o serve:

```bash
TWIN_REPORT_DIR=suite/reports make serve   # http://localhost:8000/report/latest
```

Os outros alvos (`make test`, `make lint`, `make firmware`) rodam o que a CI roda em cada push —
`make test` deixa de fora as baterias marcadas `slow`, exatamente como o `ci.yml`, e quem as roda é
o [job noturno](.github/workflows/suite-nightly.yml). O resto deste README é referência: o que cada
parte faz, como rodar o firmware no Wokwi e como injetar falhas.

## Estrutura do repositório

```
firmware/    Projeto PlatformIO (ESP32/Arduino) — planta simulada, cliente HTTP, dashboard local
backend/     FastAPI — modelo IEC 60076-7, identificação, detecção CUSUM, vida útil
wokwi/       Diagrama de simulação Wokwi
suite/       Suíte de testes de sistema (cenários F-001..F-005 e N-001), runner e relatório
Makefile     Ponto de entrada: `make demo` vai do clone ao relatório
docker-compose.yml   InfluxDB + Grafana (opcional)
docs/        Especificação e plano de execução
```

## Setup local

O caminho curto é o `make demo` acima; esta seção é para mexer em cada parte separadamente.

Pré-requisitos: Python 3.11+, [`uv`](https://docs.astral.sh/uv/), um compilador C++ (a suíte
compila a planta do firmware na hora), [PlatformIO Core](https://platformio.org/install/cli)
(só para o firmware), Docker (opcional, para InfluxDB/Grafana).
O backend usa [SQLite 3.25 ou superior](https://sqlite.org/releaselog/3_25_0.html)
para recuperar a carência a partir da telemetria em bancos antigos.

### Backend

```bash
cd backend
uv sync
uv run uvicorn twin.api:app --reload
# GET http://localhost:8000/health -> {"status": "ok"}
```

Para ajustar uma janela de ensaio em memória, use
`twin.identify.fit(IdentificationWindow(t_s, k_load, theta_amb_k, theta_oil_k, theta_hs_k))`.
Todos os vetores usam SI (segundos/Kelvin), têm o mesmo comprimento e tempos
estritamente crescentes. K e ambiente valem em `[t[i], t[i+1])`: não interpole
degraus nem preencha bits perdidos. O TRF ajusta as duas constantes de tempo
e as duas elevações térmicas, mantendo R/x/y nos valores de placa, com o modelo
LSODA. Também estima dois estados iniciais de incômodo, sem supor equilíbrio:
óleo e gradiente hotspot − óleo. A primeira leitura apenas inicia a busca;
seu ruído não fica fixado como condição inicial de toda a janela.

Os limites de busca térmica para esta unidade ONAN/ONAF de referência são τ_o =
1.800–21.600 s, τ_w = 60–1.800 s, Δθ_or = 10–100 K e Δθ_hr = 5–60 K. São
exclusão dura: um ótimo a menos de 1e-6 da faixa de um limite é recusado com
`InvalidFit`, que lista todos os limites atingidos. São limites de engenharia
que cercam os valores de placa e evitam ajustes absurdos; não são limites
universais da IEC nem o critério posterior de qualificação de ±10%. Duas notas de
conformidade sobre esses limites estão na §7 da spec: a Tabela 4 da norma não lista
τ_w fora de 4–10 min, e um τ̂_w abaixo de 120 s deixaria a cadência de 60 s fora da
regra de passo das cláusulas 6.4 e 8.2.3. R/x/y
seguem fixos na placa, e os dois estados iniciais permanecem sem limites. A
API não muda. A tarefa #21 trata separadamente da aceitação em ±10% da placa.

`FitResult.params` contém os parâmetros térmicos; `initial_state_k` contém
`[θ_o0, Δθ_h0]`. Os resíduos incluem todas as N amostras, na ordem óleo e
depois hotspot, e o RMS cobre as duas temperaturas, inclusive a primeira.
O Jacobiano tem dimensão `(2*N, 6)` nas unidades físicas, com colunas
`[τ_o, τ_w, Δθ_or, Δθ_hr, θ_o0, Δθ_h0]`.

`FitResult.covariance` é o bloco térmico 4×4 de `s² (JᵀJ)⁻¹`, invertido com as
seis colunas, com `s² = RSS / (2*N - 6)`: os estados de incômodo são
marginalizados, não fixados no valor ajustado. `ci95_half_width` dá o IC 95 %
de cada parâmetro (t de Student, `params ± meia-largura`), supondo resíduos
independentes com a mesma variância nos dois sensores. `condition_number` é
`cond(JᵀJ)` das seis colunas, em SI. `fit` levanta
`InsufficientExcitation` (subclasse de `InvalidFit`) para uma janela singular
ou com `cond(JᵀJ) ≥ 10⁸`.

A identificação usa toda a janela do firmware, com 17,5 h no patamar baixo,
17,5 h após o degrau e 6 h de PRBS. A janela soma 147.600 s simulados
(2.461 amostras e 41 min a 60×). Com τ_o = 21.000 s, demais parâmetros de
placa e ruído de 0,3 K (seed 0), a planta C++ deu `cond(JᵀJ) ≈ 2,04×10⁷`
e o ajuste recuperou 20.968 s. A janela sintética de 6 h **totais**, com
patamares abreviados, deu `cond(JᵀJ) ≈ 5,21×10⁸` para o mesmo τ_o.
Ao usar apenas as amostras da PRBS da mesma trajetória C++, o ajuste
atingiu o limite de busca de 21.600 s e foi recusado. A #80 mantém as
6 h de PRBS e documenta a janela completa como entrada do ajuste.
Reproduza o caso da planta C++ com
`uv run pytest tests/test_identify.py -k full_firmware_trial` em `backend/`.

#### Identificação pela API (`POST /twin/identify`)

Uma chamada dispara o ensaio no ESP32, espera a janela chegar pelo
`/twin/step` e devolve o ajuste. O backend precisa saber onde está o painel da
planta — o destino é configuração, nunca vem no request:

```bash
TWIN_PLANT_URL=http://localhost:8180 TWIN_STATE_DB=data/twin.db \
  uv run uvicorn twin.api:app
curl -X POST localhost:8000/twin/identify -H 'Content-Type: application/json' \
  -d '{"session_id": "default", "seed": 44257}' --max-time 3100
```

`seed` (1–65535, default `0xACE1`) é a semente da PRBS; `session_id` tem de
ser a sessão que a planta posta (`TWIN_SESSION_ID` do firmware). A resposta
traz `trial_id`, a janela no relógio simulado da planta (`t_start_s`,
`t_end_s`, `n_samples`), `params`, `confidence_95` (`[low, high]` de cada
parâmetro), `rms_k` e `condition_jtj`.

**A chamada dura o ensaio inteiro:** 147.600 s simulados, ~41 min de relógio a
60×, mais a drenagem das últimas amostras e 20–35 s de ajuste (mais longo com
τ_o alto). O prazo total é
`TWIN_IDENTIFY_DEADLINE_S` (3000 s por default); cliente e proxy na frente da
rota precisam de timeout maior. O `/twin/step` continua sendo atendido durante
a espera, e o ajuste roda num processo separado para não disputar o
interpretador com os passos online.

Recusas trazem `{"detail": {"code", "message", "trial_id"}}`, e o motivo fica
gravado na tabela `trials` do SQLite antes da resposta:

| HTTP | `code` | Quando |
|---|---|---|
| 409 | `trial_in_progress` | a sessão já tem um ensaio ativo (inclusive em outro processo no mesmo arquivo) |
| 409 | `session_mismatch` | a planta posta em outra sessão; nada é iniciado |
| 409 | `plant_busy` | a planta roda outro ensaio |
| 409 | `trial_cancelled`, `trial_rejected`, `trial_lost` | cancelado no painel, recusado pela planta, ou a planta reiniciou |
| 409 | `window_in_the_past` | o twin já tem a sessão além do início do ensaio: a planta reiniciou na mesma sessão (#71) e a janela seria da execução anterior; recompile o firmware com outro `TWIN_SESSION_ID` e informe essa sessão no request |
| 409 | `trial_superseded` | a execução perdeu a sessão para um ensaio mais recente; o resultado antigo não pode sobrescrever o modelo |
| 422 | `incomplete_window` | falta amostra ou metadado `I_load_before` na janela — bit perdido não é interpolado (#67) |
| 422 | `insufficient_excitation` | `cond(JᵀJ) ≥ 1e8` |
| 422 | `invalid_fit` | ótimo na fronteira de busca ou TRF sem convergência |
| 502 | `plant_unreachable` | o painel não respondeu ao início (3 tentativas de 5 s), ou a consulta de estado ficou 120 s sem resposta |
| 502 | `plant_protocol` | o painel recusou o comando (4xx) ou terminou sem informar a janela |
| 503 | `plant_not_configured`, `store_busy`, `fit_worker_failed` | sem `TWIN_PLANT_URL`; SQLite travado; o processo do ajuste morreu (o próximo pedido usa outro) |
| 504 | `deadline_exceeded` | prazo esgotado, ou o ritmo medido da planta não alcança `t_end` dentro dele (verificado após 120 s); o ensaio é cancelado na planta |

**Qualificação (API 0.9.0, #21):** os quatro parâmetros são comparados com
`[0,9 × placa, 1,1 × placa]`, inclusive, sem arredondamento. Dentro da faixa,
o candidato e seus IC são ativados em uma transação (`qualified`); fora dela,
o candidato fica `rejected`, com os parâmetros reprovados e seus limites,
e o modelo ativo anterior é preservado. R/x/y continuam fixos na placa.
A troca preserva tempo, estado térmico e vida acumulada.

`POST /twin/identify` traz `qualification` (estado, revisão, ensaio e parâmetros
reprovados) e `activated`. `GET /twin/state` mantém `params`/`confidence_95`
como o modelo **ativo**, expõe em `candidate` o candidato da tentativa mais
recente se ela concluiu o ajuste (null enquanto executa ou se falhou), e
a qualificação atual em `qualification`. Esses dados sobrevivem ao reinício.
Uma sessão nova ou uma identificação iniciada fica `unidentified`: falha ou
interrupção do ensaio não significa reprovação dos parâmetros.

A medição do transitório após ativar um novo modelo chegou a 5,5 K no óleo
e 7,8 K no ponto quente ([issue #90](https://github.com/RukasuDesuu/hotspot-guard/issues/90)).
Esse transitório **não** é lido como falha: a carência de `5 × max(τ_o, τ_w)`
descrita abaixo recomeça a cada ativação, então nenhuma amostra é pontuada
enquanto o estado térmico preservado acomoda ao modelo novo. O teste
`test_activation_step_is_not_an_alarm` cobre a ativação na borda dos ±10 %
com K = 1,0.

O CUSUM bilateral acumula os resíduos do óleo e do hotspot, cada um dividido
pelo σ do seu canal. Configure `TWIN_CUSUM_K` (padrão `0.5`) e `TWIN_CUSUM_H`
(padrão `12.0`) antes de iniciar o backend.

**Alarme (API 0.13.0, #25):** `alarm` em `/twin/step` segue a spec §8 sobre o
maior dos quatro acumuladores: `none` abaixo de `h`, `warning` em `[h, 2h)` e
`critical` a partir de `2h`. Cada estado só é deixado quando o escore cai uma
banda de liberação abaixo do limiar que o ativou (`TWIN_ALARM_RELEASE`, padrão
`1.0` com os padrões, isto é `2k`), o que evita oscilação na fronteira. Um passo que o detector não pontuou — ensaio, carência, banda
ausente — volta a `none`, e cada transição vai para o log estruturado como
`alarm_transition`, inclusive o fechamento de um alarme que uma lacuna
descartou. Esse registro sai depois do commit da amostra, fora da seção
crítica, então duas amostras da mesma sessão em voo ao mesmo tempo podem ser
registradas fora de ordem: cada linha traz `session_id` e o `t` simulado, e é
por esse `t` que um consumidor ordena as transições, não pela ordem de
chegada. Um replay devolve o alarme gravado enquanto os limiares e o `k` que
o produziram continuarem valendo, que é o único replay que o firmware provoca.
Se os limiares mudaram, o escore gravado continua válido e o alarme é derivado
dele outra vez, sem histerese, de modo que a resposta nunca traz `none` ao lado
de um escore acima de `h`; se o `k` ou os σ de sensor mudaram, não há escore
válido e o alarme, os escores e a elegibilidade dizem juntos que não há
evidência — o mesmo vale para um banco anterior à 0.13.0, que não grava σ
nenhum. A banda padrão é
`2k` — duas amostras quietas de decaimento ao `k` configurado, e não ao 0,5
travado —, reduzida a `h / 2` só quando `2k` alcançaria o próprio limiar,
porque aí ela deixaria de ser banda. Entre `h / 2` e `h` as duas amostras
valem: com `h = 12` e `k = 4` a banda é 8, e não 6. O padrão
`h = 12,0` substitui o `5,0` do plano e saiu de medição: 0,27 episódios de
falso alarme por 30 dias simulados contra 247,22. No único cenário de F-001
medido dentro da janela do Gate 4 → 5, com a falha injetada às 18 h (o pico do
perfil diário), o `warning` sai em 22 min e o `critical` em 30; às 06 h, o
instante que a spec §9 prescreve para a suíte, o mesmo detector leva 48 e
63 min. Os números por hora de injeção estão em
[`docs/validation/alarm-4-3.md`](docs/validation/alarm-4-3.md).

**Hipótese de falha (API 0.14.0, #26):** `fault_hypothesis` em `/twin/step`
nomeia o padrão do desvio quando há alarme — `cooling_loss`, `sensor_bias`,
`aging` ou `overload` — e é `null` enquanto o alarme for `none`. A árvore, na
ordem em que decide: pico de `I_load` da última hora ≥ 1,05 → `overload`; nas
amostras desde a última queda do score do CUSUM, um canal com viés ≥ 2 σ e ao
menos 3× o outro → `sensor_bias` (nenhuma falha térmica move um canal sem o
outro, porque o hotspot é o óleo mais um gradiente); viés ≥ 0,10 σ nas 24 h
antes do episódio de alarme → `aging`, a deriva já estava lá antes de o
detector a aceitar; o resto → `cooling_loss`. A hipótese é gravada junto da amostra, então um replay
devolve a mesma, e aparece na linha `alarm_transition` do log. Os limiares
saíram de medição contra os cenários da spec §9, 20 sementes cada (117/120 de
acerto na primeira amostra alarmada); a F-005 não chega a alarmar, porque
planta e twin recebem o mesmo `K`. Números e limitações em
[`docs/validation/diagnosis-4-4.md`](docs/validation/diagnosis-4-4.md).

`detection_eligible` em `/twin/step` e `/twin/state` indica que a revisão
qualificada tem os dois σ e uma amostra gravada após a carência de
`5 × max(τ_o, τ_w)` em tempo simulado. A contagem começa na primeira amostra
gravada da revisão. Uma lacuna acima de 120 s zera os acumuladores. Acima de
30 min, a primeira amostra após a lacuna também reinicia a carência para dar
tempo ao estado térmico de se recuperar. Durante a carência, os escores
ficam zerados. Com os parâmetros nominais, são 12 h 30 min simulados.
Alterar `k` reinicia os acumuladores e preserva a contagem da carência, e
alterar `TWIN_SENSOR_SIGMA_OIL_K` ou `TWIN_SENSOR_SIGMA_HS_K` faz o mesmo,
porque `z = resíduo/σ_r` e σ_r é construído a partir deles.
Replays devolvem a predição, os resíduos e a vida do passo original. Os
escores gravados exigem a revisão ativa, o mesmo valor de `k` e os mesmos σ de
sensor; um passo sem σ gravado — todo banco anterior à 0.13.0, que não tem a
coluna — não é evidência, e o replay devolve zeros com `alarm="none"` e
`detection_eligible=false`.

Se o banco continuar ocupado ao gravar o ajuste final, o resultado ainda é
devolvido e registrado no log: `activated=false`, revisão null. A sessão
permanece inelegível; um registro `interrupted` não significa `rejected`.
Um ensaio cujo
orquestrador morreu (backend reiniciado no meio) fica sem heartbeat; após
120 s o próximo pedido o marca `interrupted`, cancela-o na planta, espera o
cancelamento valer e começa outro. Um ensaio de execução já recusada que a
planta ainda roda (cancelamento não entregue) também é cancelado pelo pedido
seguinte, em vez de responder `plant_busy`. Se o cliente desistir antes do
fim, o resultado continua gravado na tabela `trials`, mas nenhuma rota o
expõe ainda.
Ao observar que foi substituído, o orquestrador antigo responde 409
`trial_superseded` e registra um warning com esse motivo. A linha terminal
mantém `interrupted`/`orchestrator_lost`, gravado por quem reaproveitou a sessão.

### Firmware

```bash
cd firmware
pio run           # build
pio run -t upload # flash (hardware físico — fora do escopo V1)
```

Simulação: abra `wokwi/diagram.json` na extensão Wokwi do VS Code, ou via `wokwi-cli`.
Com a simulação rodando, o painel do ESP32 (curvas medido vs. previsto, resíduo
com a banda ±1,96 σ e o CUSUM, e o card de alarme com a hipótese ativa)
fica em <http://localhost:8180/>. O navegador precisa de internet para carregar o Chart.js do CDN.

O painel v1 mostra uma visão parcial: busca somente a última resposta a cada 0,75 s,
enquanto a planta envia uma amostra por segundo de relógio. Amostras intermediárias
podem não aparecer, sobretudo durante a drenagem do backlog; uma excursão curta do
resíduo pode ficar fora do gráfico. As linhas apenas ligam os pontos recebidos.
Para analisar todas as amostras aceitas, use o log Parquet do backend
(`TWIN_SAMPLE_LOG`). O painel indica dados desatualizados após 6 s sem nova resposta
e mostra RTT “—” até existir uma medição. Números grandes são serializados em
notação científica; valores não finitos, inclusive na reconstrução do medido,
deixam a resposta indisponível no painel, preservando o estado do link.

No overlay de detecção, buraco é ausência de medida, não zero: um passo que o
detector não pontuou (ensaio, carência ou banda ausente) não desenha CUSUM, e um
canal sem σ não desenha banda — e o card diz "detecção indisponível" em vez de
mostrar a cor do último alarme. Passados os 6 s de desatualização, o card perde a
cor e passa a dizer "último estado", para não ficar congelado num crítico que já
não é de agora.

Para iniciar o ensaio de identificação no boot, compile com
`PLATFORMIO_BUILD_FLAGS=-DTWIN_IDENTIFICATION_TRIAL=1 pio run` em `firmware/`.
O perfil ativo mantém K = 0,3 por 7 τ_o nominais (17,5 h simuladas), aplica
o degrau para K = 1,0 por mais 7 τ_o e sobrepõe PRBS de ±0,15 por 6 h,
com bits de 300 s e seed explícita `0xACE1` registrada na serial. Os dois
patamares permitem assentar o óleo também se o ensaio começar durante uma
run. Ao fim, volta ao perfil diário no tempo corrente, sem zerar o relógio
ou o estado da planta. Sem a flag, o perfil diário continua sendo o default.
O firmware informa `I_load_before` (API 0.7.0), o K imediatamente anterior
à fronteira de amostragem, para o twin não antecipar os degraus como rampas.
Isso cobre também a entrada e a saída do modo de ensaio.
Atualize o backend para API **0.7.0 ou superior antes de ativar o ensaio**.
Versões anteriores recusam `I_load_before` com HTTP 422. O firmware registra
o corpo do primeiro 422 por boot (até 511 bytes) na task de envio, junto de
um aviso sobre a versão mínima; a amostra continua sendo descartada pela
política de erros 4xx. O aviso diagnostica a recusa, sem converter o ensaio
para o contrato antigo e alterar sua interpretação física.
Com a planta rodando, o ensaio é pedido pelo backend (`POST /twin/identify`)
nas rotas `GET /trial`, `POST /trial/start` e `POST /trial/cancel` do painel.
A task HTTP só registra o pedido; o loop da planta o aplica na próxima
fronteira de 60 s, antes de publicar a amostra, sem reiniciar relógio nem
estado. Repetir o pedido do ensaio ativo não o reinicia. O firmware envia
`session_id` em toda amostra, fixo por build (`-DTWIN_SESSION_ID=\"bancada-1\"`,
1–64 caracteres; default `"default"`, a mesma sessão que o backend assumia).
Início e cancelamento pela API C++ devem ocorrer na grade de 60 s,
antes de publicar a amostra dessa fronteira. Lacunas por perda de amostras
continuam sujeitas à aproximação já documentada na #67.

### Injetar falha na planta (tarefa 4.5)

As rotas de injeção **não existem no build padrão**: o token é vazio por
default, e sem token `GET /fault` e `POST /fault/inject` não são registradas
(404). Para habilitá-las, compile com um token seu — o repositório não versiona
nenhum:

```bash
PLATFORMIO_BUILD_FLAGS='-DTWIN_FAULT_TOKEN=\"bancada-1\"' pio run -e esp32dev
```

Com a simulação rodando, a planta aceita as falhas da spec §9 pelo próprio
painel:

```bash
curl -X POST localhost:8180/fault/inject -H 'X-Fault-Token: bancada-1' \
  -H 'Content-Type: application/json' -d '{"type": "F-001"}'
curl localhost:8180/fault -H 'X-Fault-Token: bancada-1'        # estado atual
curl -X POST localhost:8180/fault/inject -H 'X-Fault-Token: bancada-1' \
  -H 'Content-Type: application/json' -d '{"type": "none"}'     # volta ao nominal
```

Os tipos aceitos são `F-001` (τ_o × 1,4), `F-002` (Δθ_or × 1,15), `F-003`
(Δθ_or +0,02 K/dia), `F-004` (+2 K no sensor de hotspot), `F-005` (K × 1,3) e
`none`. Nada fora dessa lista é aceito, e o corpo não leva multiplicadores: eles
vêm da tabela da spec §9.

As duas rotas exigem as duas condições da #27:

- **Rede local.** Fora de `127/8`, `10/8`, `172.16/12`, `192.168/16` e
  `169.254/16` a resposta é **403**. É a segunda linha de defesa, não a
  primeira: a regra da spec §5 de não expor a porta à internet continua
  valendo.
- **Token** no cabeçalho `X-Fault-Token`, comparado em tempo constante; sem ele
  ou errado, **401**.

As demais respostas são 202 quando o pedido é aceito, **409** se já houver outra
falha pendente/ativa (limpe com `none` antes de trocar) **ou um ensaio de
identificação em andamento**, e 400 para tipo fora da lista. Injeção e ensaio são
mutuamente exclusivos nos dois sentidos: `POST /trial/start` também responde 409
enquanto houver falha pendente ou ativa, porque identificar uma planta degradada
atribuiria à placa o que é da falha.

Como o ensaio, o pedido entra na próxima fronteira de 60 s simulados, e repetir
o mesmo tipo não desloca o instante da injeção. No 202 imediato o `state` é
`pending` (ou `clear_pending`) e os campos de efeito descrevem o que está **em
vigor na planta** naquele momento, não o que vai entrar — depois da fronteira,
`GET /fault` mostra o efeito novo com `since_s` preenchido. A ativação sai no
log serial como uma linha `fault:` com `session_id`, tipo, tempo simulado e
efeito.

### Stack opcional (InfluxDB + Grafana)

```bash
docker compose up -d
```

O `docker-compose.yml` sobe o InfluxDB 2.7 (porta `8086`, org `twin-trafo`, bucket `twin`) e o
Grafana 11.2.0 (porta `3000`) já provisionados por arquivo (`grafana/provisioning/` e
`grafana/dashboards/`), sem passos manuais no navegador:

- **Datasource:** `InfluxDB` (Flux, `uid: twin-influxdb`, padrão) apontando para
  `http://influxdb:8086`.
- **Painéis versionados em JSON:**
  - `grafana/dashboards/twin-overview.json` — página inicial do Grafana (`http://localhost:3000`),
    com KPIs de alarme/hipótese/temperaturas/carga/vida, curvas medido vs. previsto, resíduo com
    banda `±1,96 σ`, CUSUM bilateral com limiares `h`/`2h`, linha do tempo de alarme e vida útil.
  - `grafana/dashboards/twin-diagnostics.json` — resíduo normalizado `z = r / σ_r`, incerteza
    preditiva `σ_r`, gradiente hotspot–óleo `Δθ_h` e tabela de eventos de alarme.

Para enviar as amostras confirmadas de `POST /twin/step` ao InfluxDB, suba o backend com
`TWIN_INFLUX_URL`:

```bash
TWIN_INFLUX_URL=http://localhost:8086 uv run --project backend uvicorn twin.api:app --reload
```

Variáveis opcionais (os padrões já coincidem com o `docker-compose.yml`): `TWIN_INFLUX_TOKEN`
(`dev-only-token`), `TWIN_INFLUX_ORG` (`twin-trafo`), `TWIN_INFLUX_BUCKET` (`twin`) e
`TWIN_INFLUX_TIMEOUT_S` (`2.0`). A escrita corre numa thread de fundo sem bloquear `/twin/step`;
com `TWIN_INFLUX_URL` ausente, o sink fica desligado.

## Testes

```bash
cd backend && uv run pytest                 # tudo
cd backend && uv run pytest -m "not slow"   # sem as baterias de minutos (o que o CI faz por push)
cd backend && uv run pytest -m slow         # só elas (Gate 3 -> 4 e fuzzing de sigma)
```

## Suíte de sistema e CI (tarefa 5.5)

A suíte de sistema (`suite/`, cenários F-001..F-005 e N-001 da spec §9) **não roda a cada push**:
são 10 min 22 s de simulação medidos neste container (o caminho crítico é a F-003, com cinco
sementes de 30 dias simulados), e as baterias marcadas `slow` somam outros ~17 min. Tudo isso está
no workflow `suite-nightly.yml`, que dispara por `schedule` (03:17 BRT), por `workflow_dispatch` e
— desde a revisão do #115 — por `pull_request` quando o PR toca os arquivos que as baterias medem
(identificação, planta, sensores, detector, cenários), para que o Gate 3 → 4 não dependa de alguém
lembrar de disparar o job. O job de push (`ci.yml`) roda `-m "not slow"`.

A execução noturna publica como artefatos o log JSONL da run, os CSV/PNG de 300 dpi das métricas
da 5.3 e o **relatório PDF da run** (tarefa 6.1), inclusive quando falha. O veredito é comparado com
[`suite/known-failures.yaml`](suite/known-failures.yaml): a F-001 (54 min de mediana contra os 45
da spec) e a F-005 (sobrecarga invisível ao resíduo) são toleradas **nominalmente, uma a uma, com
a issue que as rastreia e com o número medido de cada uma**; qualquer outra falha reprova, uma
tolerada que volte a passar também reprova (com "tire do baseline" na mensagem), e uma tolerada que
**piore** além do número registrado reprova como regressão. Localmente:

```bash
uv run --project backend python suite/run_suite.py --known-failures suite/known-failures.yaml
```

Sem `--known-failures` o código de saída é o da 5.2 (0 tudo verde, 1 reprovou, 2 não rodou), e
nenhuma falha é escondida em caso nenhum: o relatório e o log imprimem todas, toleradas
inclusive. **O Gate 5 → 6 não passa hoje** — a AUC da F-001 é 0,895 contra a barra de 0,95, e
1,000 com o prazo levantado — o que é a mesma medição da F-001 acima, em outra unidade.

## Relatório por run (tarefa 6.1)

Cada run da suíte vira um PDF autocontido — parâmetros ativos com IC, veredito de cada critério
da spec §9, métricas do detector, vida consumida e o hash do commit, com as figuras de 300 dpi
embutidas:

```bash
uv run --project backend python suite/run_suite.py --log run.jsonl --metrics-dir metrics/
uv run --project backend python suite/report_gen.py run.jsonl --out suite/reports/
```

Com `TWIN_REPORT_DIR=suite/reports/`, `GET /report/latest` serve o mais recente deles. O relatório lê o
que a run produziu e não recalcula veredito nenhum; o que ele deliberadamente não afirma está em
[`docs/validation/report-6-1.md`](docs/validation/report-6-1.md).


## Licença

MIT — ver [`LICENSE`](LICENSE). O trabalho é acadêmico, do grupo de pesquisa do IFSP, Câmpus São
José dos Campos, e a licença permissiva é deliberada: o artigo que descreve este repositório afirma,
na disponibilidade dos dados, que o código está disponível, e sem licença explícita "disponível"
significaria apenas legível.
