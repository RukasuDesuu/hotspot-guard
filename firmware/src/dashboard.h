// Painel local v0 (tarefa 2.7, spec §5): servido pelo próprio ESP32.
//
// `/` devolve uma página estática (HTML cru + Chart.js via CDN, sem framework,
// plano §9), e a página busca `/data` a cada 2 s. O histórico das curvas fica
// no navegador: o ESP32 só expõe o último par medido/previsto, então o painel
// não custa RAM proporcional à janela plotada.
//
// A página e o JSON de `/data` ficam em dashboard_view.cpp, sem Arduino.h, para
// serem testados no ambiente `native`; o servidor HTTP fica em dashboard.cpp.
#ifndef DASHBOARD_H_
#define DASHBOARD_H_

#include <stddef.h>

#include "twin_client.h"
#include "twin_wire.h"

// Página servida em `/`. Teto de 20 KB (plano §1), conferido em test_dashboard.
extern const char kDashboardPage[];
extern const size_t kDashboardPageLen;

// ArduinoJson usa notação científica para números grandes; o teste cobre
// doubles extremos e contadores de 10 dígitos sem truncamento.
constexpr size_t kDashboardDataMaxLen = 384;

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
void dashboard_begin();

#endif  // DASHBOARD_H_
