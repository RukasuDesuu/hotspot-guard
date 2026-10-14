#include "twin_client.h"

#include <Arduino.h>
#include <HTTPClient.h>
#include <WiFi.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

#include "sample_ring.h"

namespace {

// Espera entre rodadas de retry quando a rede está fora. A amostra continua na
// cabeça do buffer; sem esta pausa a task giraria em falso a cada 700 ms de
// backoff, disputando o core com a pilha WiFi que tenta reconectar.
constexpr uint32_t kOutageBackoffMs = 1000;

// Overflow é logado na primeira perda e depois a cada minuto de perdas, para
// não afogar a serial durante uma queda longa.
constexpr uint32_t kOverflowLogEvery = 60;

// HTTPClient + WiFiClient + lwIP consomem ~5 KB de pilha num POST; 8 KB deixa
// margem para o log de erro.
constexpr uint32_t kTaskStackWords = 8192 / sizeof(StackType_t);
// Core 0 é onde roda a pilha WiFi; o loop() do Arduino (e a planta) fica no 1.
constexpr BaseType_t kTaskCore = 0;
constexpr UBaseType_t kTaskPriority = 1;

constexpr size_t kReplyMaxLen = 512;

// ~12 KB em .bss. Protegido por g_lock: push vem do loop (core 1), peek/pop da
// task de envio (core 0).
SampleRing g_ring;
TaskHandle_t g_task = nullptr;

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

enum class Outcome : uint8_t {
  kDelivered,  // 2xx: sai do buffer
  kRejected,   // Recusa permanente (4xx, corpo inválido): sai do buffer, contada
  kTransient,  // Rede/servidor fora: fica na cabeça do buffer para a próxima rodada
};

Outcome SendWithRetry(HTTPClient& http, WiFiClient& tcp, const TwinSample& sample) {
  static char body[kTwinRequestMaxLen];
  static char reply[kReplyMaxLen];

  const size_t body_len = twin_wire_encode(sample, body, sizeof(body));
  if (body_len == 0) {
    portENTER_CRITICAL(&g_lock);
    ++g_stats.encode_failed;
    portEXIT_CRITICAL(&g_lock);
    return Outcome::kRejected;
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
      // Mesmo com resposta ilegível o backend aceitou a amostra (2xx): reenviar
      // só geraria uma duplicata no log dele.
      return Outcome::kDelivered;
    }
    if (!twin_should_retry(code)) {
      Serial.printf("twin: HTTP %d, amostra t=%.0f descartada\n", code, sample.t_sim_s);
      portENTER_CRITICAL(&g_lock);
      ++g_stats.rejected;
      portEXIT_CRITICAL(&g_lock);
      return Outcome::kRejected;
    }
  }
  portENTER_CRITICAL(&g_lock);
  ++g_stats.gave_up;
  portEXIT_CRITICAL(&g_lock);
  return Outcome::kTransient;
}

void SenderTask(void*) {
  WiFiClient tcp;
  HTTPClient http;
  // Keep-alive: sem ele cada amostra paga um handshake TCP, que sozinho come boa
  // parte do orçamento de 200 ms de round-trip do Gate 1 → 2.
  http.setReuse(true);
  http.setConnectTimeout(kTwinAttemptTimeoutMs);
  http.setTimeout(kTwinAttemptTimeoutMs);

  // Envia sempre a cabeça do buffer e só a remove depois de entregue: é isso
  // que garante que o backlog chega inteiro e em ordem após uma queda.
  TwinSample sample;
  uint32_t seq = 0;
  for (;;) {
    portENTER_CRITICAL(&g_lock);
    const bool has = g_ring.peek(sample, seq);
    portEXIT_CRITICAL(&g_lock);
    if (!has) {
      ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
      continue;
    }
    const Outcome outcome = SendWithRetry(http, tcp, sample);
    if (outcome == Outcome::kTransient) {
      vTaskDelay(pdMS_TO_TICKS(kOutageBackoffMs));
      continue;
    }
    // pop_if e não pop: se o buffer encheu durante o POST, a amostra enviada
    // já foi descartada por overflow e a cabeça atual ainda não foi enviada.
    portENTER_CRITICAL(&g_lock);
    g_ring.pop_if(seq);
    portEXIT_CRITICAL(&g_lock);
  }
}

}  // namespace

void twin_client_begin(const char* ssid, const char* password, const char* url) {
  g_url = url;
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(ssid, password);

  g_task = xTaskCreateStaticPinnedToCore(SenderTask, "twin_tx", kTaskStackWords, nullptr,
                                         kTaskPriority, g_task_stack, &g_task_tcb, kTaskCore);
}

bool twin_client_submit(const TwinSample& sample) {
  // O lock só cobre uma cópia de 40 bytes: o loop da planta nunca espera rede.
  portENTER_CRITICAL(&g_lock);
  const bool kept_all = g_ring.push(sample);
  const uint32_t dropped = g_ring.dropped();
  portEXIT_CRITICAL(&g_lock);

  if (g_task != nullptr) {
    xTaskNotifyGive(g_task);
  }
  if (!kept_all && (dropped == 1U || dropped % kOverflowLogEvery == 0U)) {
    Serial.printf("twin: buffer offline cheio, %u amostras antigas descartadas\n", dropped);
  }
  return kept_all;
}

TwinClientStats twin_client_stats() {
  portENTER_CRITICAL(&g_lock);
  TwinClientStats s = g_stats;
  s.dropped_overflow = g_ring.dropped();
  s.backlog = static_cast<uint32_t>(g_ring.size());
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
