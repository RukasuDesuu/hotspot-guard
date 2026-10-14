#include "twin_client.h"

#include <Arduino.h>
#include <HTTPClient.h>
#include <WiFi.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/task.h>

namespace {

// Folga de alguns segundos de amostras para absorver um soluço de rede sem
// perda. O buffer de 300 amostras para queda longa de WiFi é a issue #5.
constexpr UBaseType_t kQueueDepth = 8;

// HTTPClient + WiFiClient + lwIP consomem ~5 KB de pilha num POST; 8 KB deixa
// margem para o log de erro.
constexpr uint32_t kTaskStackWords = 8192 / sizeof(StackType_t);
// Core 0 é onde roda a pilha WiFi; o loop() do Arduino (e a planta) fica no 1.
constexpr BaseType_t kTaskCore = 0;
constexpr UBaseType_t kTaskPriority = 1;

constexpr size_t kReplyMaxLen = 512;

StaticQueue_t g_queue_storage;
uint8_t g_queue_buffer[kQueueDepth * sizeof(TwinSample)];
QueueHandle_t g_queue = nullptr;

StaticTask_t g_task_tcb;
StackType_t g_task_stack[kTaskStackWords];

const char* g_url = nullptr;

// Stats e última resposta são escritos pela task de envio e lidos pelo loop.
portMUX_TYPE g_lock = portMUX_INITIALIZER_UNLOCKED;
TwinClientStats g_stats = {};
TwinReply g_last_reply = {};
bool g_has_reply = false;

// Uma tentativa de POST. Devolve o status HTTP, ou negativo para erro de
// transporte (convenção do HTTPClient).
int PostOnce(HTTPClient& http, WiFiClient& tcp, const char* body, size_t body_len, char* reply,
             size_t& reply_len) {
  reply_len = 0;
  if (WiFi.status() != WL_CONNECTED) {
    // Sem WiFi o HTTPClient gastaria o timeout inteiro para descobrir o óbvio.
    return HTTPC_ERROR_NOT_CONNECTED;
  }
  // begin() a cada tentativa zera os cabeçalhos da anterior; com setReuse(true)
  // e o WiFiClient externo, a conexão TCP aberta é mantida.
  if (!http.begin(tcp, g_url)) {
    return HTTPC_ERROR_CONNECTION_REFUSED;
  }
  http.addHeader("Content-Type", "application/json");
  const int code = http.POST(reinterpret_cast<uint8_t*>(const_cast<char*>(body)), body_len);
  if (code >= 200 && code < 300) {
    // Leitura direta do stream para o buffer estático: getString() alocaria.
    // Sem Content-Length (chunked, getSize() == -1) lê até o buffer encher ou o
    // timeout do stream; corpo maior que o buffer fica truncado e cai em
    // bad_reply no decode, separado de uma recusa do backend.
    const int content_len = http.getSize();
    WiFiClient* stream = http.getStreamPtr();
    if (stream != nullptr) {
      const size_t want = content_len >= 0 && static_cast<size_t>(content_len) < kReplyMaxLen
                              ? static_cast<size_t>(content_len)
                              : kReplyMaxLen - 1;
      reply_len = stream->readBytes(reply, want);
    }
  }
  // Sem http.end() no 2xx/4xx: o corpo não lido fica no socket, e é o próprio
  // HTTPClient::connect() que o drena (while available() read()) antes de
  // reusar a conexão. Não é vazamento de estado.
  if (code < 0) {
    // Conexão em estado desconhecido depois de timeout: começa limpa na próxima.
    http.end();
  }
  return code;
}

void SendWithRetry(HTTPClient& http, WiFiClient& tcp, const TwinSample& sample) {
  static char body[kTwinRequestMaxLen];
  static char reply[kReplyMaxLen];

  const size_t body_len = twin_wire_encode(sample, body, sizeof(body));
  if (body_len == 0) {
    portENTER_CRITICAL(&g_lock);
    ++g_stats.encode_failed;
    portEXIT_CRITICAL(&g_lock);
    return;
  }

  for (uint8_t retry = 0; retry <= kTwinMaxRetries; ++retry) {
    if (retry > 0) {
      vTaskDelay(pdMS_TO_TICKS(twin_backoff_ms(retry)));
      portENTER_CRITICAL(&g_lock);
      ++g_stats.retries;
      portEXIT_CRITICAL(&g_lock);
    }
    const uint32_t t0 = millis();
    size_t reply_len = 0;
    const int code = PostOnce(http, tcp, body, body_len, reply, reply_len);
    const uint32_t rtt = millis() - t0;

    if (code >= 200 && code < 300) {
      TwinReply parsed;
      const bool ok = twin_wire_decode(reply, reply_len, parsed);
      portENTER_CRITICAL(&g_lock);
      if (ok) {
        ++g_stats.sent_ok;
        g_stats.last_rtt_ms = rtt;
        g_last_reply = parsed;
        g_has_reply = true;
      } else {
        ++g_stats.bad_reply;
      }
      portEXIT_CRITICAL(&g_lock);
      return;
    }
    if (!twin_should_retry(code)) {
      Serial.printf("twin: HTTP %d, amostra t=%.0f descartada\n", code, sample.t_sim_s);
      portENTER_CRITICAL(&g_lock);
      ++g_stats.rejected;
      portEXIT_CRITICAL(&g_lock);
      return;
    }
  }
  portENTER_CRITICAL(&g_lock);
  ++g_stats.gave_up;
  portEXIT_CRITICAL(&g_lock);
}

void SenderTask(void*) {
  WiFiClient tcp;
  HTTPClient http;
  // Keep-alive: sem ele cada amostra paga um handshake TCP, que sozinho come boa
  // parte do orçamento de 200 ms de round-trip do Gate 1 → 2.
  http.setReuse(true);
  http.setConnectTimeout(kTwinAttemptTimeoutMs);
  http.setTimeout(kTwinAttemptTimeoutMs);

  TwinSample sample;
  for (;;) {
    if (xQueueReceive(g_queue, &sample, portMAX_DELAY) == pdTRUE) {
      SendWithRetry(http, tcp, sample);
    }
  }
}

}  // namespace

void twin_client_begin(const char* ssid, const char* password, const char* url) {
  g_url = url;
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(ssid, password);

  g_queue = xQueueCreateStatic(kQueueDepth, sizeof(TwinSample), g_queue_buffer, &g_queue_storage);
  xTaskCreateStaticPinnedToCore(SenderTask, "twin_tx", kTaskStackWords, nullptr, kTaskPriority,
                                g_task_stack, &g_task_tcb, kTaskCore);
}

bool twin_client_submit(const TwinSample& sample) {
  // Timeout zero: se a fila está cheia, o loop da planta segue sem esperar.
  if (g_queue != nullptr && xQueueSend(g_queue, &sample, 0) == pdTRUE) {
    return true;
  }
  portENTER_CRITICAL(&g_lock);
  ++g_stats.dropped_queue_full;
  portEXIT_CRITICAL(&g_lock);
  return false;
}

TwinClientStats twin_client_stats() {
  portENTER_CRITICAL(&g_lock);
  const TwinClientStats s = g_stats;
  portEXIT_CRITICAL(&g_lock);
  return s;
}

bool twin_client_last_reply(TwinReply& out) {
  portENTER_CRITICAL(&g_lock);
  const bool has = g_has_reply;
  if (has) {
    out = g_last_reply;
  }
  portEXIT_CRITICAL(&g_lock);
  return has;
}
