#include "dashboard.h"

#include <Arduino.h>
#include <WebServer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

#include "trial_control.h"

// Token de /fault/inject. Default fixo e público: o que ele impede é acidente
// na rede local, não um atacante (ver dashboard.h). Vazio desliga as rotas.
#ifndef TWIN_FAULT_TOKEN
#define TWIN_FAULT_TOKEN "hotspot-local"
#endif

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

// Pedido vem da task HTTP (core 0), apply do loop da planta (core 1). A seção
// crítica cobre só a máquina de estados: o Profile é tocado apenas pelo loop.
portMUX_TYPE g_trial_lock = portMUX_INITIALIZER_UNLOCKED;
trial_control::Controller g_trial;
char g_trial_json[trial_control::kStatusMaxLen];

// Mesma divisão de tarefas do ensaio: a task HTTP enfileira, o loop da planta
// aplica. Trava própria para que um POST de falha não espere por um tick que
// está mexendo no ensaio, e vice-versa.
portMUX_TYPE g_fault_lock = portMUX_INITIALIZER_UNLOCKED;
fault_inject::Controller g_fault;
char g_fault_json[fault_inject::kStatusMaxLen];

constexpr char kFaultToken[] = TWIN_FAULT_TOKEN;
constexpr bool kFaultEnabled = sizeof(kFaultToken) > 1;
constexpr char kFaultTokenHeader[] = "X-Fault-Token";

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

void SendTrial(int code) {
  portENTER_CRITICAL(&g_trial_lock);
  const trial_control::Status st = g_trial.status();
  portEXIT_CRITICAL(&g_trial_lock);
  const size_t n =
      trial_control::format_status(st, kTwinSessionId, g_trial_json, sizeof(g_trial_json));
  if (n == 0) {
    g_server.send_P(500, "text/plain", "trial buffer too small");
    return;
  }
  g_server.sendHeader("Cache-Control", "no-store");
  g_server.send_P(code, "application/json", g_trial_json, n);
}

void HandleTrialStatus() { SendTrial(200); }

void HandleTrialStart() {
  // O WebServer guarda o corpo de um POST que não é formulário no arg "plain".
  const String& body = g_server.arg("plain");
  uint32_t trial_id = 0;
  uint16_t seed = 0;
  if (!trial_control::parse_start(body.c_str(), body.length(), trial_id, seed)) {
    g_server.send_P(400, "text/plain",
                    "expected {\"trial_id\": 1..4294967295, \"seed\": 1..65535}");
    return;
  }
  portENTER_CRITICAL(&g_trial_lock);
  const trial_control::Reply reply = g_trial.request_start(trial_id, seed);
  portEXIT_CRITICAL(&g_trial_lock);
  SendTrial(reply == trial_control::Reply::kAccepted ? 202 : 409);
}

void HandleTrialCancel() {
  const String& body = g_server.arg("plain");
  uint32_t trial_id = 0;
  if (!trial_control::parse_cancel(body.c_str(), body.length(), trial_id)) {
    g_server.send_P(400, "text/plain", "expected {\"trial_id\": 1..4294967295}");
    return;
  }
  portENTER_CRITICAL(&g_trial_lock);
  const trial_control::Reply reply = g_trial.request_cancel(trial_id);
  portEXIT_CRITICAL(&g_trial_lock);
  SendTrial(reply == trial_control::Reply::kAccepted ? 202 : 409);
}

// Responde o estado da falha com o código dado, sempre lendo status e efeito
// na mesma seção crítica: um apply() entre as duas leituras devolveria um tipo
// que não casa com os multiplicadores, que é o oposto do que esta resposta
// serve para provar.
void SendFault(int code) {
  portENTER_CRITICAL(&g_fault_lock);
  const fault_inject::Status st = g_fault.status();
  const fault_inject::Effect effect = g_fault.effect();
  portEXIT_CRITICAL(&g_fault_lock);
  const size_t n =
      fault_inject::format_status(st, effect, kTwinSessionId, g_fault_json, sizeof(g_fault_json));
  if (n == 0) {
    g_server.send_P(500, "text/plain", "fault buffer too small");
    return;
  }
  g_server.sendHeader("Cache-Control", "no-store");
  g_server.send_P(code, "application/json", g_fault_json, n);
}

// Autenticação do /fault/inject. Comparação em tempo constante não entra aqui
// de propósito: o segredo é público (dashboard.h) e um timing attack contra ele
// não ganharia nada que ler o build flag não dê.
bool FaultAuthorized() {
  if (!g_server.hasHeader(kFaultTokenHeader)) return false;
  return g_server.header(kFaultTokenHeader) == kFaultToken;
}

void HandleFaultStatus() {
  if (!FaultAuthorized()) {
    g_server.send_P(401, "text/plain", "missing or wrong X-Fault-Token");
    return;
  }
  SendFault(200);
}

void HandleFaultInject() {
  if (!FaultAuthorized()) {
    g_server.send_P(401, "text/plain", "missing or wrong X-Fault-Token");
    return;
  }
  const String& body = g_server.arg("plain");
  fault_inject::Type type = fault_inject::Type::kNone;
  if (!fault_inject::parse_inject(body.c_str(), body.length(), type)) {
    g_server.send_P(400, "text/plain",
                    "expected {\"type\": \"F-001\"|\"F-002\"|\"F-003\"|\"F-004\"|\"F-005\"|"
                    "\"none\"}");
    return;
  }
  portENTER_CRITICAL(&g_fault_lock);
  const fault_inject::Reply reply = g_fault.request(type);
  portEXIT_CRITICAL(&g_fault_lock);
  SendFault(reply == fault_inject::Reply::kAccepted ? 202 : 409);
}

void ServerTask(void*) {
  g_server.on("/", HTTP_GET, HandlePage);
  g_server.on("/data", HTTP_GET, HandleData);
  g_server.on("/trial", HTTP_GET, HandleTrialStatus);
  g_server.on("/trial/start", HTTP_POST, HandleTrialStart);
  g_server.on("/trial/cancel", HTTP_POST, HandleTrialCancel);
  if (kFaultEnabled) {
    // O WebServer descarta cabeçalhos não declarados, então o token precisa
    // ser coletado explicitamente — sem isto hasHeader() é sempre falso e todo
    // POST legítimo levaria 401.
    const char* headers[] = {kFaultTokenHeader};
    g_server.collectHeaders(headers, 1);
    g_server.on("/fault", HTTP_GET, HandleFaultStatus);
    g_server.on("/fault/inject", HTTP_POST, HandleFaultInject);
  }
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

void dashboard_trial_tick(double t_sim_s, trial_signal::Profile& profile) {
  // start/cancel do Profile são aritmética sobre três doubles: cabem na seção
  // crítica sem atrasar a task HTTP de forma perceptível.
  portENTER_CRITICAL(&g_trial_lock);
  g_trial.apply(t_sim_s, profile);
  portEXIT_CRITICAL(&g_trial_lock);
}

fault_inject::Effect dashboard_fault_tick(double t_sim_s, bool& activated,
                                          fault_inject::Status& status) {
  // apply() é aritmética sobre um struct de valores: cabe na seção crítica sem
  // atrasar a task HTTP. O log fica com o chamador, fora dela, porque Serial
  // bloqueia.
  portENTER_CRITICAL(&g_fault_lock);
  activated = g_fault.apply(t_sim_s);
  const fault_inject::Effect effect = g_fault.effect();
  status = g_fault.status();
  portEXIT_CRITICAL(&g_fault_lock);
  return effect;
}
