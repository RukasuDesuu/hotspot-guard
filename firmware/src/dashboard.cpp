#include "dashboard.h"

#include <Arduino.h>
#include <WebServer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

namespace {

// Task própria, e não handleClient() no loop(): o WebServer espera até 5 s
// (HTTP_MAX_DATA_WAIT) por um cliente lento, e no loop isso atrasaria a planta.
// Core 0, junto com o WiFi e a task do twin_client, longe do loop no core 1.
// O WebServer usa String internamente nos cabeçalhos, como o HTTPClient do
// twin_client: fora do nosso controle, e restrito a esta task.
// Mesma pilha da task do twin_client: o parse do request em String é o pico.
constexpr uint32_t kTaskStackWords = 8192 / sizeof(StackType_t);
constexpr BaseType_t kTaskCore = 0;
constexpr UBaseType_t kTaskPriority = 1;
// Intervalo entre polls do servidor. Um fetch a cada 2 s não precisa de mais, e
// a task não disputa o core com o WiFi.
constexpr uint32_t kPollMs = 10;

WebServer g_server(80);
StaticTask_t g_task_tcb;
StackType_t g_task_stack[kTaskStackWords];
char g_data[kDashboardDataMaxLen];

void HandlePage() {
  g_server.send_P(200, "text/html; charset=utf-8", kDashboardPage, kDashboardPageLen);
}

void HandleData() {
  TwinReply reply;
  double t_sim_s = 0.0;
  uint32_t reply_age_ms = 0;
  const bool has_reply = twin_client_last_reply(reply, t_sim_s, reply_age_ms);
  const size_t n = dashboard_format_data(has_reply ? &reply : nullptr, t_sim_s, twin_client_stats(),
                                         g_data, sizeof(g_data), reply_age_ms);
  if (n == 0) {
    g_server.send_P(500, "text/plain", "data buffer too small");
    return;
  }
  // Sem cache: o mesmo GET a cada 2 s precisa sempre do valor de agora.
  g_server.sendHeader("Cache-Control", "no-store");
  g_server.send_P(200, "application/json", g_data, n);
}

void ServerTask(void*) {
  g_server.on("/", HTTP_GET, HandlePage);
  g_server.on("/data", HTTP_GET, HandleData);
  g_server.begin();
  for (;;) {
    g_server.handleClient();
    vTaskDelay(pdMS_TO_TICKS(kPollMs));
  }
}

}  // namespace

void dashboard_begin() {
  xTaskCreateStaticPinnedToCore(ServerTask, "dashboard", kTaskStackWords, nullptr, kTaskPriority,
                                g_task_stack, &g_task_tcb, kTaskCore);
}
