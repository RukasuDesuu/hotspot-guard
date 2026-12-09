# Painel v1 (tarefa 4.6) — latência do card de alarme

Registro da medição que sustenta o item **"alarme muda cor do card em < 2 s da detecção"** da
DoD da tarefa 4.6 ([issue #28](https://github.com/RukasuDesuu/hotspot-guard/issues/28)) e a
escolha do período de polling da página. Existe pelo mesmo motivo que
[`alarm-4-3.md`](alarm-4-3.md): o número que justifica a constante não sobrevive no código.

## Decisão

| Constante | Valor | Onde |
|---|---|---|
| `PERIOD` (polling de `/data`) | **750 ms** (era 2000 ms, tarefa 2.7) | `firmware/src/dashboard_view.cpp` |
| `STALE` (marca de resposta velha) | **6000 ms** | `firmware/src/dashboard_view.cpp` |
| `kDashboardDataMaxLen` | **544 B** (era 384 B) | `firmware/src/dashboard.h` |

`STALE` deixa de ser `3 × PERIOD`: o que marca a resposta como velha é a idade do dado do twin
(`reply_age_ms`), não a cadência com que a página pergunta. Mantê-lo acoplado ao período faria a
margem de "desatualizado" cair de 6 s para 2,25 s junto com esta mudança, sem que nada no link
tivesse mudado.

## O que foi medido, e o que não

O harness é `firmware/tools/panel_latency.mjs`: serve a página lida de `dashboard_view.cpp` (sem
cópia, como `tools/test_dashboard.cjs`) e um `/data` cujo estado de detecção muda num instante
registrado, abre a página no Chromium pelo Playwright, e cronometra até a classe do card mudar,
por um `MutationObserver`. Os dois instantes saem de `Date.now()` na mesma máquina.

O número é o **termo do painel**: espera por um poll + round-trip de `/data` + render. O termo que
falta até a transição registrada pelo *backend* é o round-trip planta → backend, que o relatório
do Gate 1 → 2 mede com mediana abaixo de 200 ms e que o ensaio do Gate 4 → 5 registra junto dos
alarmes. A soma real, com o ESP32 e o Wokwi na malha, é do ensaio do gate — este harness não a
substitui.

Protocolo: 60 transições por configuração, cada uma disparada numa fase aleatória dentro do
período (a fase importa: o pior caso é a transição que chega logo depois de um pedido ter saído),
Chromium headless em aba visível, histórico dos dois gráficos cheio nos 300 pontos do teto da
página (`--prefill`), e o Chart.js 4.4.1 de verdade — a biblioteca que a página fixa, servida de
um arquivo local porque o CDN não é alcançável do CI, e não um stub, para que o custo de desenhar
os dois gráficos esteja dentro da medição.

```
node tools/panel_latency.mjs --chart <chart.umd.js> --trials 60 --prefill
```

## Resultados

| `PERIOD` | mín | p50 | p95 | máx |
|---|---|---|---|---|
| **750 ms** (servido) | 7 ms | 336 ms | 719 ms | **750 ms** |
| 2000 ms (o da tarefa 2.7) | 1093 ms | 1458 ms | 1826 ms | 1838 ms |

Corridas repetidas da mesma configuração deram máximos entre 741 ms e 759 ms: o teto é o período
mais alguns milissegundos de jitter do servidor e do quadro de render, e não um número exato.

O teto é um período inteiro, como o desenho prevê: o card é atualizado no primeiro retorno novo,
antes de qualquer `chart.update()`, então o render dos gráficos não entra no caminho crítico — com
o histórico cheio o p50 vai de 336 ms para 367 ms numa corrida separada, e o máximo segue preso
ao período.

Com 2000 ms a página ainda ficaria abaixo de 2 s, mas com 162 ms de margem antes de somar o
round-trip da planta, que sozinho tem orçamento de 200 ms no Gate 1 → 2. Isto é, o requisito da
DoD falharia no sistema inteiro medindo-se só o painel como aprovado. Com 750 ms a margem é de
1,25 s, maior que todo o orçamento do link.

## Histórico cheio e custo no ESP32

O que a mudança de período custa no ESP32 é um `GET /data` a cada 750 ms em vez de 2 s: o mesmo
handler, que serializa 494 B no pior caso medido (ver abaixo) de um buffer estático, na task HTTP
do core 0, longe do loop da planta. A task do servidor já faz `handleClient()` a cada 10 ms.

O pior caso do corpo de `/data` foi medido, não estimado: com todo double na largura máxima que o
ArduinoJson escreve (9 dígitos significativos e expoente de três casas), os quatro contadores e a
idade saturados, e o alarme e a hipótese mais longos do enum do contrato (`critical`,
`cooling_loss`), o corpo sai com **494 B** — contra os 384 B que o teto da tarefa 2.7 reservava,
que os sete campos novos do overlay estouram. O teto novo é 544 B, e o teste
`test_data_fits_its_buffer_at_the_extremes` fixa os 494 B.

Na outra ponta, a resposta de `/twin/step` que o firmware decodifica tem pior caso de **447 B**
(medida com o próprio `StepResponse` do backend), dentro dos 511 B utilizáveis de `kReplyMaxLen`
e do pool do documento ArduinoJson, que não precisou crescer: os doze membros do contrato já
estavam declarados. O teste `test_decode_worst_case_response_fits_the_document_pool` fixa isso.

## O que esta medição não decide

O **Gate 4 → 5** (F-001 injetada à mão, `warning` < 30 min simulados, `critical` < 45 min,
hipótese correta) continua pendente de um ensaio no Wokwi, com build e sessão limpos, e é PR
próprio — `CONTRIBUTING.md` separa medir um gate de mudar o que ele diz. O que
[`alarm-4-3.md`](alarm-4-3.md) já mediu e que o gate vai encontrar: injetada às 06 h, como a
spec §9 prescreve, a F-001 deixa 1,57 σ de evidência nos 30 min que o gate concede, contra
5,72 σ às 18 h, e o `warning` leva 48 min contra 22. Definir a condição sob a qual o gate é
medido é item em aberto na [#94](https://github.com/RukasuDesuu/hotspot-guard/issues/94).
