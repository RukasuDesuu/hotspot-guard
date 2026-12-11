#include "twin_wire.h"

#include <ArduinoJson.h>
#include <math.h>
#include <string.h>

namespace {

constexpr double kZeroCelsiusK = 273.15;

// Capacidades fixas dos documentos ArduinoJson. StaticJsonDocument vive na
// pilha de quem chama, sem heap: a DoD da issue #4 proíbe alocação em runtime.
// 7 membros no request (I_load_before opcional). Como o corpo chega como
// const char*, o parser duplica no pool toda string, chaves inclusive.
constexpr size_t kRequestDocCapacity = JSON_OBJECT_SIZE(7);

// Só as chaves que o decoder lê entram no documento (#105): o valor de um campo
// desconhecido é percorrido por skipVariant, sem custo de pool.
const char* const kReplyKeys[] = {"theta_oil_pred",      "theta_hs_pred",
                                  "residual_oil",        "residual_hs",
                                  "cusum_pos",           "cusum_neg",
                                  "life_consumed_h",     "alarm",
                                  "fault_hypothesis",    "sigma_residual_oil_k",
                                  "sigma_residual_hs_k", "detection_eligible"};
constexpr size_t kReplyKeyCount = sizeof(kReplyKeys) / sizeof(kReplyKeys[0]);
// Chaves como const char* literais ficam por ponteiro, sem cópia no pool.
constexpr size_t kReplyFilterCapacity = JSON_OBJECT_SIZE(kReplyKeyCount);

// As 12 chaves lidas mais `critical` e `cooling_loss` medem 195 B copiados.
constexpr size_t kReplyStringBytes = 256;
// A chave de um campo desconhecido NÃO é de graça, ao contrário do que o #110
// afirmava (achado do Polol8): JsonDeserializer::parseObject chama parseKey
// antes de consultar o filtro, e parseKey copia a chave na zona livre do pool
// (StringCopier) — só o `save()` é que o filtro evita. Se a zona livre não
// couber a chave, o pool é marcado como estourado e a resposta inteira volta
// como NoMemory, que é a #105 de novo. Com 256 B sobravam ~61 B depois dos
// campos conhecidos, e um campo novo de chave mais longa que isso, serializado
// *depois* deles (o Pydantic emite na ordem do modelo, então campo novo tende
// a ir no fim), derrubava tudo. Medido em test_twin_wire: este orçamento é a
// maior chave desconhecida tolerada, em qualquer posição do corpo.
constexpr size_t kUnknownKeyBudget = 128;
constexpr size_t kReplyDocCapacity =
    JSON_OBJECT_SIZE(kReplyKeyCount) + kReplyStringBytes + kUnknownKeyBudget;

double ToCelsius(double kelvin) { return kelvin - kZeroCelsiusK; }

bool CopyString(JsonVariantConst v, char* dst, size_t dst_len) {
  const char* s = v.as<const char*>();
  if (s == nullptr) {
    dst[0] = '\0';
    return v.isNull();
  }
  if (strlen(s) >= dst_len) {
    return false;
  }
  strcpy(dst, s);
  return true;
}

bool ReadNumber(JsonObjectConst obj, const char* key, double& out) {
  JsonVariantConst v = obj[key];
  if (!v.is<double>()) {
    return false;
  }
  out = v.as<double>();
  return true;
}

// Um σ do contrato: `float | null`, e quando vem é > 0 e finito. Devolve false
// para null, ausente, não-numérico ou fora dessa faixa — o canal fica sem banda
// e o resto da resposta segue valendo (ver twin_wire.h).
bool ReadSigma(JsonObjectConst obj, const char* key, double& out) {
  double value = 0.0;
  if (!ReadNumber(obj, key, value) || !isfinite(value) || value <= 0.0) {
    out = 0.0;  // Nunca deixa o σ do chamador indefinido, mesmo sem banda.
    return false;
  }
  out = value;
  return true;
}

}  // namespace

size_t twin_wire_encode(const TwinSample& s, char* out, size_t out_len) {
  if (!isfinite(s.t_sim_s) || !isfinite(s.k_load) || !isfinite(s.theta_amb_k) ||
      !isfinite(s.theta_oil_meas_k) || !isfinite(s.theta_hs_meas_k) ||
      (s.has_load_before && !isfinite(s.k_load_before))) {
    return 0;
  }
  StaticJsonDocument<kRequestDocCapacity> doc;
  doc["t"] = s.t_sim_s;
  doc["I_load"] = s.k_load;
  doc["theta_amb"] = ToCelsius(s.theta_amb_k);
  doc["theta_oil_meas"] = ToCelsius(s.theta_oil_meas_k);
  doc["theta_hs_meas"] = ToCelsius(s.theta_hs_meas_k);
  if (s.has_load_before) {
    doc["I_load_before"] = s.k_load_before;
  }
  doc["session_id"] = kTwinSessionId;  // Ponteiro para a constante: sem cópia no pool
  if (doc.overflowed() || measureJson(doc) >= out_len) {
    return 0;
  }
  return serializeJson(doc, out, out_len);
}

bool twin_wire_decode(const char* body, size_t len, TwinReply& out) {
  // Montado uma vez: o filtro é o mesmo em toda resposta, e só a task de envio
  // decodifica. Fica em .bss, não na pilha dela.
  static StaticJsonDocument<kReplyFilterCapacity> filter;
  if (filter.isNull()) {
    for (const char* key : kReplyKeys) {
      filter[key] = true;
    }
  }
  StaticJsonDocument<kReplyDocCapacity> doc;
  if (deserializeJson(doc, body, len, DeserializationOption::Filter(filter)) !=
      DeserializationError::Ok) {
    return false;
  }
  JsonObjectConst obj = doc.as<JsonObjectConst>();
  if (obj.isNull()) {
    return false;
  }
  if (!(ReadNumber(obj, "theta_oil_pred", out.theta_oil_pred_c) &&
        ReadNumber(obj, "theta_hs_pred", out.theta_hs_pred_c) &&
        ReadNumber(obj, "residual_oil", out.residual_oil_k) &&
        ReadNumber(obj, "residual_hs", out.residual_hs_k) &&
        ReadNumber(obj, "cusum_pos", out.cusum_pos) &&
        ReadNumber(obj, "cusum_neg", out.cusum_neg) &&
        ReadNumber(obj, "life_consumed_h", out.life_consumed_h) && obj["alarm"].is<const char*>() &&
        CopyString(obj["alarm"], out.alarm, sizeof(out.alarm)) &&
        CopyString(obj["fault_hypothesis"], out.fault_hypothesis, sizeof(out.fault_hypothesis)))) {
    return false;
  }
  // Os três campos abaixo são opcionais na decodificação, e só aqui: uma
  // resposta sem eles descreve um passo que o detector não pontuou, e recusá-la
  // custaria também as curvas térmicas, que não dependem da detecção.
  out.has_sigma_oil = ReadSigma(obj, "sigma_residual_oil_k", out.sigma_residual_oil_k);
  out.has_sigma_hs = ReadSigma(obj, "sigma_residual_hs_k", out.sigma_residual_hs_k);
  out.detection_eligible =
      obj["detection_eligible"].is<bool>() && obj["detection_eligible"].as<bool>();
  return true;
}

uint32_t twin_backoff_ms(uint8_t retry) {
  if (retry == 0) {
    return 0;
  }
  return kTwinBackoffBaseMs << (retry - 1U);
}

bool twin_should_retry(int code) {
  // 429 e 5xx são do lado do servidor e passageiros; 408 é timeout de leitura.
  return code < 0 || code == 408 || code == 429 || code >= 500;
}

void RttHistogram::record(uint32_t rtt_ms) {
  size_t i = rtt_ms / kBucketMs;
  if (i >= kBuckets) {
    i = kBuckets - 1;
  }
  ++buckets_[i];
  ++count_;
}

uint32_t RttHistogram::p50_ms() const {
  if (count_ == 0) {
    return 0;
  }
  // Primeiro balde em que a contagem acumulada alcança metade (arredondada
  // para cima) das amostras.
  const uint32_t half = (count_ + 1U) / 2U;
  uint32_t acc = 0;
  for (size_t i = 0; i < kBuckets; ++i) {
    acc += buckets_[i];
    if (acc >= half) {
      return static_cast<uint32_t>((i + 1) * kBucketMs);
    }
  }
  return static_cast<uint32_t>(kBuckets * kBucketMs);
}
