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

Protocolo: 60 transições por configuração, cada uma disparada numa fase aleatória **dentro do
período medido** (a fase importa: o pior caso é a transição que chega logo depois de um pedido ter
saído, e uma janela de fase mais estreita que o período subamostra justamente a cauda —
ver "Correção" abaixo), Chromium headless em aba visível, histórico dos dois gráficos cheio nos
300 pontos do teto da página (`--prefill`), e o Chart.js 4.4.1 de verdade — a biblioteca que a
página fixa, servida de um arquivo local porque o CDN não é alcançável do CI, e não um stub, para
que o custo de desenhar os dois gráficos esteja dentro da medição.

```
node tools/panel_latency.mjs --chart <chart.umd.js> --trials 60 --prefill
```

## Resultados

| `PERIOD` | atraso de `/data` | mín | p50 | p95 | máx |
|---|---|---|---|---|---|
| **750 ms** (servido) | — | 14 ms | 337 ms | 729 ms | **751 ms** |
| 2000 ms (o da tarefa 2.7) | — | 25 ms | 1131 ms | 1893 ms | 1970 ms |
| 750 ms | 600 ms | 604 ms | 1076 ms | 1326 ms | 1326 ms |

O teto é um período mais o round-trip de `/data`, como o desenho prevê: o card é atualizado no
primeiro retorno novo, antes de qualquer `chart.update()`, então o render dos gráficos não entra
no caminho crítico — com o histórico cheio o p50 praticamente não muda, e o máximo segue preso ao
período. Corridas repetidas deram máximos entre 741 ms e 759 ms: o teto é o período mais alguns
milissegundos de jitter, não um número exato.

A terceira linha é o que justifica a página **reagendar cada busca ao fim da anterior**
(`setTimeout` em cadeia) em vez de usar `setInterval`: com intervalo fixo, um `/data` mais longo
que o resto do período cai no guarda de "um fetch em voo" e perde um tick inteiro, e o pior caso
seria `2 × PERIOD + atraso`. Com um `/data` artificialmente lento de 600 ms, o máximo medido é
1 326 ms — isto é, `PERIOD + atraso`, e não os 2 100 ms do intervalo fixo. Isso importa porque o
WebServer do ESP32 atrás do gateway do Wokwi não responde em 1 ms como este localhost.

Com 2000 ms a página fica a **30 ms** do requisito de 2 s, antes de somar qualquer coisa: o
round-trip planta → backend tem sozinho 200 ms de orçamento no Gate 1 → 2. Com 750 ms sobram
1,25 s, mais que todo o orçamento do link, e o `/data` do ESP32 teria de passar de ~1,2 s para
ameaçar o requisito.

### Correção (revisão do Polol8 no PR #100)

A primeira versão deste documento reportou 1 838 ms de máximo com `PERIOD = 2000` e concluiu
"162 ms de margem". O número vinha do harness, não da página: a fase da transição era sorteada
numa janela fixa de 150–900 ms, que não acompanha `--period` e portanto não alcança a cauda de um
período de 2 s. Com a fase escalada pelo período (`Math.random() * period`), o máximo é 1 970 ms.
A conclusão — 750 ms, e não 2 000 — não muda; a margem que ela tinha, sim.

## Histórico cheio e custo no ESP32

O que a mudança de período custa no ESP32 é um `GET /data` a cada 750 ms em vez de 2 s: o mesmo
handler, que serializa 494 B no pior caso medido (ver abaixo) de um buffer estático, na task HTTP
do core 0, longe do loop da planta. A task do servidor já faz `handleClient()` a cada 10 ms.

O pior caso do corpo de `/data` foi medido, não estimado: com todo double na largura máxima que o
ArduinoJson escreve (mantissa de um dígito com nove decimais e expoente de três casas, 17
caracteres com o sinal), os quatro contadores e a idade saturados, e o alarme e a hipótese mais
longos do enum do contrato (`critical`, `cooling_loss`), o corpo sai com **505 B** — contra os
384 B que o teto da tarefa 2.7 reservava, que os sete campos novos do overlay estouram. O teto
novo é 544 B, e o teste `test_data_fits_its_buffer_at_the_extremes` compara contra o teto, não
contra o número medido, para não quebrar numa mudança inofensiva de serialização. (A primeira
versão usava uma mantissa de 9 dígitos e chamava 494 B de pior caso — achado do Polol8 na revisão
do PR #100.)

Na outra ponta, a resposta de `/twin/step` que o firmware decodifica tem pior caso de **447 B**
(medida com o próprio `StepResponse` do backend). Na 4.6 isso cabia nos 511 B utilizáveis de
`kReplyMaxLen` e no pool do documento ArduinoJson, que não precisou crescer: os doze membros do
contrato já estavam declarados. O teste `test_decode_worst_case_response_fits_the_document_pool`
fixa isso. **Os dois números mudaram depois**, ao fechar a #105: `kReplyMaxLen` subiu para 768 B
(767 úteis), porque com 511 sobravam 64 B e um campo novo da resposta truncaria o corpo inteiro, e
o pool ganhou um orçamento explícito de 128 B para a chave de um campo desconhecido — o filtro de
desserialização descarta o *valor* sem custo, mas a chave passa pelo pool antes de o filtro
decidir. Ver o PR de integração dos #106–#110.

## Carga no ESP32: não medida aqui

Ir de 2 s para 750 ms multiplica por ~2,7 a taxa de `GET /data` por aba aberta, numa task de
WebServer que divide o core 0 com o WiFi e com a task que posta `/twin/step` — inclusive a seção
crítica de `twin_client_last_reply`. **Não há medição no dispositivo que mostre o efeito disso no
round-trip do Gate 1 → 2** (mediana < 200 ms), e este harness não pode produzi-la: ele substitui
o ESP32. O que se pode dizer sem medir: o handler serializa 505 B no pior caso de um buffer
estático, sem alocação, e o laço em cadeia faz a página esperar `PERIOD` **depois** de cada
resposta, de modo que um `/data` lento reduz a taxa de pedidos em vez de empilhá-los. A medição
pertence ao ensaio do Gate 4 → 5, que já produz o relatório de link com o RTT p50 — levantada na
revisão do Polol8 no PR #100 e registrada aqui para não se perder.

## O que esta medição não decide

O **Gate 4 → 5** (F-001 injetada à mão, `warning` < 30 min simulados, `critical` < 45 min,
hipótese correta) continua pendente de um ensaio no Wokwi, com build e sessão limpos, e é PR
próprio — `CONTRIBUTING.md` separa medir um gate de mudar o que ele diz. O que
[`alarm-4-3.md`](alarm-4-3.md) já mediu e que o gate vai encontrar: injetada às 06 h, como a
spec §9 prescreve, a F-001 deixa 1,57 σ de evidência nos 30 min que o gate concede, contra
5,72 σ às 18 h, e o `warning` leva 48 min contra 22. Definir a condição sob a qual o gate é
medido é item em aberto na [#94](https://github.com/RukasuDesuu/hotspot-guard/issues/94).
