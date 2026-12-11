#include "twin_client.h"

#include <Arduino.h>
#include <HTTPClient.h>
#include <WiFi.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

#include "sample_ring.h"
#include "twin_drain.h"

namespace {

// Espera entre rodadas de envio que terminaram em erro transitório. A amostra
// continua na cabeça do buffer. Com o WiFi desconectado o PostOnce volta na
// hora e uma rodada inteira dura só os 700 ms de backoff — sem esta pausa a
// task giraria quase em falso, disputando o core com a pilha WiFi que tenta
// reconectar. Com WiFi ligado e backend fora, a rodada já leva ~6,7 s de
// timeouts (conta em twin_wire.h) e a pausa pesa pouco.
constexpr uint32_t kOutageBackoffMs = 1000;

// Overflow é logado na primeira perda e depois a cada 60 perdas, para não
// afogar a serial durante uma queda longa. Quem loga é a task de envio, nunca
// o twin_client_submit: Serial.printf bloqueia com o FIFO da UART cheio, e o
// submit roda no loop da planta.
constexpr uint32_t kOverflowLogEvery = 60;

// Teto do trecho de corpo que o diagnóstico do primeiro 422 escreve na serial.
constexpr size_t kReplyLogMaxLen = 511;

// HTTPClient + WiFiClient + lwIP consomem ~5 KB de pilha num POST; 8 KB deixa
// margem para o log de erro.
constexpr uint32_t kTaskStackWords = 8192 / sizeof(StackType_t);
// Core 0 é onde roda a pilha WiFi; o loop() do Arduino (e a planta) fica no 1.
constexpr BaseType_t kTaskCore = 0;
constexpr UBaseType_t kTaskPriority = 1;

// 300 * sizeof(TwinSample) em .bss. Protegido por g_lock: push vem do loop (core 1), peek/pop da
// task de envio (core 0).
SampleRing g_ring;
TaskHandle_t g_task = nullptr;

StaticTask_t g_task_tcb;
StackType_t g_task_stack[kTaskStackWords];

const char* g_url = nullptr;

// Stats e última resposta são escritos pela task de envio e lidos pelo loop.
portMUX_TYPE g_lock = portMUX_INITIALIZER_UNLOCKED;
TwinClientStats g_stats = {};
RttHistogram g_rtt;
TwinReply g_last_reply = {};
double g_last_reply_t_s = 0.0;
uint32_t g_last_reply_ms = 0;
bool g_has_reply = false;
// Só a task de envio acessa este aviso; não repetir um corpo por amostra.
bool g_logged_first_422 = false;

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
  const bool report_422 = code == 422 && !g_logged_first_422;
  if ((code >= 200 && code < 300) || report_422) {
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
  if (report_422) {
    g_logged_first_422 = true;
    // O trecho logado tem teto próprio, e não o do buffer de leitura: quando
    // kReplyMaxLen cresceu para caber campos novos da resposta (revisão do
    // #110), o diagnóstico não tem motivo para despejar mais serial.
    const size_t logged = reply_len < kReplyLogMaxLen ? reply_len : kReplyLogMaxLen;
    Serial.printf(
        "twin: primeiro HTTP 422; ensaio requer backend API >= 0.7.0; corpo (ate %u bytes): %.*s\n",
        static_cast<unsigned>(kReplyLogMaxLen), static_cast<int>(logged), reply);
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

TwinOutcome SendWithRetry(HTTPClient& http, WiFiClient& tcp, const TwinSample& sample) {
  static char body[kTwinRequestMaxLen];
  static char reply[kReplyMaxLen];

  const size_t body_len = twin_wire_encode(sample, body, sizeof(body));
  if (body_len == 0) {
    portENTER_CRITICAL(&g_lock);
    ++g_stats.encode_failed;
    portEXIT_CRITICAL(&g_lock);
    return TwinOutcome::kRejected;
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
        g_rtt.record(rtt);
        g_last_reply = parsed;
        g_last_reply_t_s = sample.t_sim_s;
        g_last_reply_ms = millis();
        g_has_reply = true;
      } else {
        ++g_stats.bad_reply;
      }
      portEXIT_CRITICAL(&g_lock);
      // Mesmo com resposta ilegível o backend aceitou a amostra (2xx): reenviar
      // só geraria uma duplicata no log dele.
      return TwinOutcome::kDelivered;
    }
    if (!twin_should_retry(code)) {
      Serial.printf("twin: HTTP %d, amostra t=%.0f descartada\n", code, sample.t_sim_s);
      portENTER_CRITICAL(&g_lock);
      ++g_stats.rejected;
      portEXIT_CRITICAL(&g_lock);
      return TwinOutcome::kRejected;
    }
  }
  portENTER_CRITICAL(&g_lock);
  ++g_stats.gave_up;
  portEXIT_CRITICAL(&g_lock);
  return TwinOutcome::kTransient;
}

// Diagnóstico do buffer, sempre a partir da task de envio (ver
// kOverflowLogEvery). Roda a cada rodada de envio; com o buffer vazio a task
// dorme, e aí não há o que avisar.
void LogBufferHealth(uint32_t dropped, size_t backlog, BacklogWatch& watch,
                     uint32_t& logged_dropped) {
  if (dropped != logged_dropped) {
    // Vários descartes podem acontecer durante um único POST.
    const bool first = logged_dropped == 0U;
    const bool crossed = dropped / kOverflowLogEvery != logged_dropped / kOverflowLogEvery;
    if (first || crossed) {
      Serial.printf("twin: buffer offline cheio, %u amostras antigas descartadas\n", dropped);
    }
    logged_dropped = dropped;
  }
  if (watch.update(backlog, millis())) {
    Serial.printf(
        "twin: backlog acima de %u ha mais de %u s - envio mais lento que 1 amostra/s, "
        "o buffer nao drena\n",
        static_cast<unsigned>(kBacklogWarnThreshold),
        static_cast<unsigned>(kBacklogWarnAfterMs / 1000U));
  }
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
  BacklogWatch watch;
  uint32_t logged_dropped = 0;
  for (;;) {
    portENTER_CRITICAL(&g_lock);
    const bool has = g_ring.peek(sample, seq);
    portEXIT_CRITICAL(&g_lock);
    if (!has) {
      ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
      continue;
    }
    // A decisão de remover ou manter a cabeça é de twin_drain_step (testada no
    // host); aqui só se aplica o resultado.
    const TwinOutcome outcome = SendWithRetry(http, tcp, sample);
    portENTER_CRITICAL(&g_lock);
    const TwinDrainAction action = twin_drain_step(g_ring, seq, outcome);
    const uint32_t dropped = g_ring.dropped();
    const size_t backlog = g_ring.size();
    portEXIT_CRITICAL(&g_lock);

    LogBufferHealth(dropped, backlog, watch, logged_dropped);
    if (action == TwinDrainAction::kBackoff) {
      vTaskDelay(pdMS_TO_TICKS(kOutageBackoffMs));
    }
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
  // O lock só cobre a cópia de um TwinSample e nada aqui escreve na serial: o
  // loop da planta nunca espera rede nem UART. O overflow é logado pela task.
  portENTER_CRITICAL(&g_lock);
  const bool kept_all = g_ring.push(sample);
  ++g_stats.submitted;
  portEXIT_CRITICAL(&g_lock);

  if (g_task != nullptr) {
    xTaskNotifyGive(g_task);
  }
  return kept_all;
}

TwinClientStats twin_client_stats() {
  portENTER_CRITICAL(&g_lock);
  TwinClientStats s = g_stats;
  s.dropped_overflow = g_ring.dropped();
  s.backlog = static_cast<uint32_t>(g_ring.size());
  s.rtt_p50_ms = g_rtt.p50_ms();
  // Exposto porque o p50 descreve só os round-trips que fecharam o ciclo
  // (bad_reply e falhas não entram): o link_report mostra sobre quantas
  // amostras a mediana foi calculada.
  s.rtt_count = g_rtt.count();
  portEXIT_CRITICAL(&g_lock);
  return s;
}

bool twin_client_last_reply(TwinReply& out, double& t_sim_s, uint32_t& age_ms) {
  portENTER_CRITICAL(&g_lock);
  const bool has = g_has_reply;
  if (has) {
    out = g_last_reply;
    t_sim_s = g_last_reply_t_s;
    // Subtração unsigned também cobre uma virada de millis() (49,7 dias).
    age_ms = millis() - g_last_reply_ms;
  }
  portEXIT_CRITICAL(&g_lock);
  return has;
}
