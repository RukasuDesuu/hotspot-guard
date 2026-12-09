#include "dashboard.h"

#include <Arduino.h>
#include <WebServer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

#include "trial_control.h"

// Token de /fault/inject. O default é vazio, e vazio desliga as duas rotas:
// um build que não configurou token não serve injeção de falha, e o repositório
// não versiona credencial nenhuma (ver dashboard.h).
#ifndef TWIN_FAULT_TOKEN
#define TWIN_FAULT_TOKEN ""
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
// Intervalo entre polls do servidor. Um fetch a cada 750 ms (tarefa 4.6) não
// precisa de menos, e a task não disputa o core com o WiFi.
constexpr uint32_t kPollMs = 10;

WebServer g_server(80);
StaticTask_t g_task_tcb;
StackType_t g_task_stack[kTaskStackWords];
char g_data[kDashboardDataMaxLen];

// Pedido vem da task HTTP (core 0), apply do loop da planta (core 1). A seção
// crítica cobre só as máquinas de estados: o Profile é tocado apenas pelo loop.
//
// **Uma trava para o ensaio e para a falha**, e não uma para cada: as duas
// decisões se consultam. Identificar uma planta degradada daria parâmetros de
// uma falha como se fossem de placa, e injetar falha no meio de uma janela de
// ensaio corromperia a identificação; com travas separadas as duas transições
// podiam ser aceitas ao mesmo tempo.
portMUX_TYPE g_control_lock = portMUX_INITIALIZER_UNLOCKED;
trial_control::Controller g_trial;
char g_trial_json[trial_control::kStatusMaxLen];
fault_inject::Controller g_fault;
char g_fault_json[fault_inject::kStatusMaxLen];

// Sinal de ensaio de fato ativo no Profile, publicado pelo loop. O Controller
// não basta: com `-DTWIN_IDENTIFICATION_TRIAL=1` o ensaio de boot é iniciado
// direto no Profile e o Controller fica em `idle`.
bool g_trial_signal_active = false;

constexpr char kFaultToken[] = TWIN_FAULT_TOKEN;
constexpr bool kFaultEnabled = sizeof(kFaultToken) > 1;
constexpr char kFaultTokenHeader[] = "X-Fault-Token";

// Chamadas com a trava tomada.
bool TrialBusyLocked() {
  return g_trial_signal_active || trial_control::is_busy(g_trial.status().state);
}
bool FaultBusyLocked() { return fault_inject::is_busy(g_fault.status().state); }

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
  // Sem cache: o GET que a página repete precisa sempre do valor de agora.
  g_server.sendHeader("Cache-Control", "no-store");
  g_server.send_P(200, "application/json", g_data, n);
}

void SendTrialStatus(int code, const trial_control::Status& st) {
  const size_t n =
      trial_control::format_status(st, kTwinSessionId, g_trial_json, sizeof(g_trial_json));
  if (n == 0) {
    g_server.send_P(500, "text/plain", "trial buffer too small");
    return;
  }
  g_server.sendHeader("Cache-Control", "no-store");
  g_server.send_P(code, "application/json", g_trial_json, n);
}

void SendTrial(int code) {
  portENTER_CRITICAL(&g_control_lock);
  const trial_control::Status st = g_trial.status();
  portEXIT_CRITICAL(&g_control_lock);
  SendTrialStatus(code, st);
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
  portENTER_CRITICAL(&g_control_lock);
  // Falha pendente, ativa ou sendo removida recusa o ensaio: o ajuste da
  // tarefa 3.5 atribui à placa o que for da falha, e a qualificação de ±10 %
  // da 3.6 aceitaria esses parâmetros.
  const bool fault_busy = FaultBusyLocked();
  const trial_control::Reply reply =
      fault_busy ? trial_control::Reply::kConflict : g_trial.request_start(trial_id, seed);
  const trial_control::Status st = g_trial.status();
  portEXIT_CRITICAL(&g_control_lock);
  SendTrialStatus(reply == trial_control::Reply::kAccepted ? 202 : 409, st);
}

void HandleTrialCancel() {
  const String& body = g_server.arg("plain");
  uint32_t trial_id = 0;
  if (!trial_control::parse_cancel(body.c_str(), body.length(), trial_id)) {
    g_server.send_P(400, "text/plain", "expected {\"trial_id\": 1..4294967295}");
    return;
  }
  portENTER_CRITICAL(&g_control_lock);
  const trial_control::Reply reply = g_trial.request_cancel(trial_id);
  const trial_control::Status st = g_trial.status();
  portEXIT_CRITICAL(&g_control_lock);
  SendTrialStatus(reply == trial_control::Reply::kAccepted ? 202 : 409, st);
}

// Responde o estado da falha com o código dado, sempre lendo status e efeito
// na mesma seção crítica: um apply() entre as duas leituras devolveria um tipo
// que não casa com os multiplicadores, que é o oposto do que esta resposta
// serve para provar.
void SendFaultStatus(int code, const fault_inject::Status& st, const fault_inject::Effect& effect) {
  const size_t n =
      fault_inject::format_status(st, effect, kTwinSessionId, g_fault_json, sizeof(g_fault_json));
  if (n == 0) {
    g_server.send_P(500, "text/plain", "fault buffer too small");
    return;
  }
  g_server.sendHeader("Cache-Control", "no-store");
  g_server.send_P(code, "application/json", g_fault_json, n);
}

void SendFault(int code) {
  portENTER_CRITICAL(&g_control_lock);
  const fault_inject::Status st = g_fault.status();
  const fault_inject::Effect effect = g_fault.effect();
  portEXIT_CRITICAL(&g_control_lock);
  SendFaultStatus(code, st, effect);
}

// As duas regras da #27, nesta ordem: quem chama é da rede local, e traz o
// token do build. A decisão em si está em fault_inject, coberta no host; aqui
// fica só a leitura do WebServer.
//
// Devolve 0 quando o pedido passa, ou o código de recusa.
int FaultRefusal() {
  const IPAddress peer = g_server.client().remoteIP();
  if (!fault_inject::is_local_ipv4(peer[0], peer[1])) return 403;
  if (!g_server.hasHeader(kFaultTokenHeader)) return 401;
  return fault_inject::token_matches(kFaultToken, g_server.header(kFaultTokenHeader).c_str()) ? 0
                                                                                              : 401;
}

bool FaultRefused() {
  const int refusal = FaultRefusal();
  if (refusal == 403) {
    g_server.send_P(403, "text/plain", "fault injection is local-network only");
    return true;
  }
  if (refusal != 0) {
    g_server.send_P(401, "text/plain", "missing or wrong X-Fault-Token");
    return true;
  }
  return false;
}

void HandleFaultStatus() {
  if (FaultRefused()) return;
  SendFault(200);
}

void HandleFaultInject() {
  if (FaultRefused()) return;
  const String& body = g_server.arg("plain");
  fault_inject::Type type = fault_inject::Type::kNone;
  if (!fault_inject::parse_inject(body.c_str(), body.length(), type)) {
    g_server.send_P(400, "text/plain",
                    "expected {\"type\": \"F-001\"|\"F-002\"|\"F-003\"|\"F-004\"|\"F-005\"|"
                    "\"none\"}");
    return;
  }
  portENTER_CRITICAL(&g_control_lock);
  // Ensaio em andamento recusa injeção, menos a remoção: limpar a planta no
  // meio de um ensaio não o corrompe mais do que ele já está.
  const bool blocked = TrialBusyLocked() && type != fault_inject::Type::kNone;
  const fault_inject::Reply reply =
      blocked ? fault_inject::Reply::kConflict : g_fault.request(type);
  // Status e efeito saem da mesma seção crítica do request: lidos depois,
  // um apply() do loop no meio podia responder 409 ao lado de um estado que
  // já era outro.
  const fault_inject::Status st = g_fault.status();
  const fault_inject::Effect effect = g_fault.effect();
  portEXIT_CRITICAL(&g_control_lock);
  SendFaultStatus(reply == fault_inject::Reply::kAccepted ? 202 : 409, st, effect);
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

fault_inject::Effect dashboard_control_tick(double t_sim_s, trial_signal::Profile& profile,
                                            bool& fault_activated,
                                            fault_inject::Status& fault_status) {
  // Os dois apply() são aritmética sobre poucos doubles e um struct de
  // valores: cabem na mesma seção crítica sem atrasar a task HTTP de forma
  // perceptível, e é ela que garante que o instante em que o ensaio encerra e
  // o instante em que uma falha entra sejam decididos juntos. O log fica com o
  // chamador, fora dela, porque Serial bloqueia.
  portENTER_CRITICAL(&g_control_lock);
  g_trial.apply(t_sim_s, profile);
  // Publica o ensaio de fato ativo no Profile, para a injeção de falha ver
  // também o ensaio de boot, que não passa pelo Controller.
  g_trial_signal_active = profile.stage(t_sim_s) != trial_signal::Stage::kNormal;
  fault_activated = g_fault.apply(t_sim_s);
  const fault_inject::Effect effect = g_fault.effect();
  fault_status = g_fault.status();
  portEXIT_CRITICAL(&g_control_lock);
  return effect;
}
