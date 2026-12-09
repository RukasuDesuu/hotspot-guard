// Painel local v0 (tarefa 2.7, spec §5): servido pelo próprio ESP32.
//
// `/` devolve uma página estática (HTML cru + Chart.js via CDN, sem framework,
// plano §9), e a página busca `/data` a cada 750 ms — o período saiu da
// medição da tarefa 4.6 (`docs/validation/panel-4-6.md`), e a página reagenda
// cada busca ao fim da anterior em vez de usar um intervalo fixo. O histórico das curvas fica
// no navegador: o ESP32 só expõe o último par medido/previsto, então o painel
// não custa RAM proporcional à janela plotada.
//
// A página e o JSON de `/data` ficam em dashboard_view.cpp, sem Arduino.h, para
// serem testados no ambiente `native`; o servidor HTTP fica em dashboard.cpp.
#ifndef DASHBOARD_H_
#define DASHBOARD_H_

#include <stddef.h>

#include "fault_inject.h"
#include "trial_signal.h"
#include "twin_client.h"
#include "twin_wire.h"

// Página servida em `/`. Teto de 20 KB (plano §1), conferido em test_dashboard.
extern const char kDashboardPage[];
extern const size_t kDashboardPageLen;

// ArduinoJson usa notação científica para números grandes; o teste cobre
// doubles extremos e contadores de 10 dígitos sem truncamento. O pior caso
// medido com o overlay da 4.6 (os onze doubles com a mantissa de um dígito e 9
// decimais e expoente de três casas que ArduinoJson escreve, os quatro
// contadores saturados, `critical` e `cooling_loss`) dá 505 bytes; o teto
// deixa folga para um nome de hipótese novo no enum do contrato.
constexpr size_t kDashboardDataMaxLen = 544;

// Serializa o JSON de `/data` no buffer do chamador. `reply` é a última
// resposta do twin (nullptr se ainda não houve) e `t_sim_s` o tempo da amostra
// que ela respondeu; `reply_age_ms` conta tempo real desde a recepção.
// Devolve os bytes escritos, ou 0 se não couber.
//
// O medido sai da própria resposta (previsto + resíduo, já que resíduo =
// medido − previsto), e não da leitura mais recente do sensor: com backlog, a
// planta está à frente da amostra que o twin respondeu, e as curvas medida e
// prevista têm de ser da mesma amostra para o resíduo plotado bater com elas.
size_t dashboard_format_data(const TwinReply* reply, double t_sim_s, const TwinClientStats& link,
                             char* out, size_t out_len, uint32_t reply_age_ms);

// Sobe o servidor HTTP na porta 80, numa task própria. Chamar depois de
// twin_client_begin, que liga o WiFi.
//
// Além do painel, serve o comando do ensaio de identificação (tarefa 3.5),
// usado por POST /twin/identify no backend:
//   GET  /trial          estado atual (trial_control::format_status)
//   POST /trial/start    {"trial_id", "seed"}: 202 aceito, 409 outro ensaio ativo
//   POST /trial/cancel   {"trial_id"}: 202 aceito, 409 não é o ensaio ativo
// Corpo inválido devolve 400. Sem autenticação: como o painel, é rede local
// (anti-escopo do plano §9 reserva autenticação para /fault/inject).
//
// E a injeção de falha da tarefa 4.5, esta sim autenticada:
//   GET  /fault          estado atual (fault_inject::format_status)
//   POST /fault/inject   {"type": "F-001".."F-005"|"none"}: 202 aceito,
//                        409 outra falha ativa ou ensaio em andamento,
//                        400 tipo fora da whitelist
// As duas pedem as duas condições da #27: cliente na rede local (403 fora de
// 127/8, 10/8, 172.16/12, 192.168/16 e 169.254/16) e o token do build no
// cabeçalho `X-Fault-Token` (401 sem ele ou com valor errado). O token vem de
// -DTWIN_FAULT_TOKEN e **o default é vazio**, que não registra as duas rotas:
// elas respondem 404 até o build definir um token, de modo que nenhum firmware
// padrão serve injeção de falha e o repositório não versiona credencial. A
// restrição de rede não substitui a regra da spec §5 de não expor a porta à
// internet; ela é a segunda linha, para o caso de a porta vazar.
//
// Injeção e ensaio de identificação são mutuamente exclusivos, sob a mesma
// trava: identificar uma planta degradada atribuiria à placa o que é da falha,
// e degradar a planta no meio de uma janela de ensaio corromperia o ajuste.
void dashboard_begin();

// Aplica no loop da planta os comandos pendentes da task HTTP — o do ensaio e
// o da injeção de falha. Chamar a cada amostra, com t na grade de 60 s, depois
// de integrar e antes de SubmitSample.
//
// Os dois numa chamada, e não em duas, porque os dois `apply()` precisam da
// mesma seção crítica: aplicados em travas separadas, um pedido de falha que
// chegasse entre as duas entraria no tick em que o ensaio encerra, e a última
// amostra da janela de identificação sairia já degradada.
//
// Devolve o efeito de falha que vale a partir de `t_sim_s` — o loop integra o
// tick seguinte com ele e lê os sensores com o seu bias. `fault_activated` sai
// true no único tick em que o efeito mudou, para o chamador emitir o log de
// ativação (DoD da 4.5) fora da seção crítica.
fault_inject::Effect dashboard_control_tick(double t_sim_s, trial_signal::Profile& profile,
                                            bool& fault_activated,
                                            fault_inject::Status& fault_status);

#endif  // DASHBOARD_H_
