#include "fault_inject.h"

#include <ArduinoJson.h>
#include <math.h>
#include <string.h>

namespace fault_inject {

namespace {

// O pedido tem 1 membro; a chave e o valor chegam por const char* e são
// copiados no pool do documento.
constexpr size_t kRequestDocCapacity = JSON_OBJECT_SIZE(1) + 64;
constexpr size_t kStatusDocCapacity = JSON_OBJECT_SIZE(11);

// Um const char* nulo é como o ArduinoJson 6 grava null.
constexpr const char* kNull = nullptr;

bool IsActive(State s) {
  return s == State::kPending || s == State::kActive || s == State::kClearPending;
}

void PutTime(JsonDocument& doc, const char* key, double value) {
  if (isfinite(value)) {
    doc[key] = value;
  } else {
    doc[key] = kNull;
  }
}

}  // namespace

bool type_from_id(const char* id, Type& type) {
  if (id == nullptr) return false;
  struct Entry {
    const char* id;
    Type type;
  };
  // A whitelist em forma de tabela, com os identificadores da spec §9.
  static const Entry kTable[] = {
      {"none", Type::kNone},      {"F-001", Type::kFanFailure},  {"F-002", Type::kRadiatorFouling},
      {"F-003", Type::kOilAging}, {"F-004", Type::kHotspotBias}, {"F-005", Type::kCyclicOverload},
  };
  for (const Entry& entry : kTable) {
    if (strcmp(id, entry.id) == 0) {
      type = entry.type;
      return true;
    }
  }
  return false;
}

const char* type_id(Type type) {
  switch (type) {
    case Type::kNone:
      return "none";
    case Type::kFanFailure:
      return "F-001";
    case Type::kRadiatorFouling:
      return "F-002";
    case Type::kOilAging:
      return "F-003";
    case Type::kHotspotBias:
      return "F-004";
    case Type::kCyclicOverload:
      return "F-005";
  }
  return "none";
}

Controller::Controller() : status_{Type::kNone, State::kIdle, NAN, NAN}, effect_(kNoFault) {}

Reply Controller::request(Type type) {
  if (type == Type::kNone) {
    // Limpar é sempre aceito, e é o único caminho para trocar de falha.
    switch (status_.state) {
      case State::kPending:
        // Nunca chegou à planta: nada a desfazer, e nenhum apply a esperar.
        status_ = {Type::kNone, State::kIdle, status_.t_s, NAN};
        break;
      case State::kActive:
        status_.state = State::kClearPending;
        break;
      default:
        break;
    }
    return Reply::kAccepted;
  }
  if (type == status_.type &&
      (status_.state == State::kPending || status_.state == State::kActive)) {
    return Reply::kAccepted;  // Idempotente: não desloca since_s
  }
  if (IsActive(status_.state)) return Reply::kConflict;
  status_ = {type, State::kPending, status_.t_s, NAN};
  return Reply::kAccepted;
}

bool Controller::apply(double t_s) {
  status_.t_s = t_s;
  switch (status_.state) {
    case State::kPending:
      effect_ = effect_of(status_.type);
      effect_.since_s = t_s;
      status_.state = State::kActive;
      status_.since_s = t_s;
      return true;
    case State::kClearPending:
      effect_ = kNoFault;
      status_ = {Type::kNone, State::kCleared, t_s, NAN};
      return true;
    default:
      return false;
  }
}

const char* state_name(State state) {
  switch (state) {
    case State::kIdle:
      return "idle";
    case State::kPending:
      return "pending";
    case State::kActive:
      return "active";
    case State::kClearPending:
      return "clear_pending";
    case State::kCleared:
      return "cleared";
  }
  return "idle";
}

bool is_busy(State state) { return IsActive(state); }

bool token_matches(const char* expected, const char* received) {
  if (expected == nullptr || received == nullptr || *expected == '\0') return false;
  const size_t n = strlen(expected);
  if (strlen(received) != n) return false;
  unsigned diff = 0;
  for (size_t i = 0; i < n; ++i) {
    diff |= static_cast<unsigned>(static_cast<unsigned char>(expected[i])) ^
            static_cast<unsigned>(static_cast<unsigned char>(received[i]));
  }
  return diff == 0;
}

bool is_local_ipv4(uint8_t first_octet, uint8_t second_octet) {
  switch (first_octet) {
    case 127:  // loopback
    case 10:   // 10/8
      return true;
    case 172:  // 172.16/12
      return second_octet >= 16 && second_octet <= 31;
    case 192:  // 192.168/16
      return second_octet == 168;
    case 169:  // 169.254/16 link-local (gateway do Wokwi)
      return second_octet == 254;
    default:
      return false;
  }
}

bool parse_inject(const char* body, size_t len, Type& type) {
  StaticJsonDocument<kRequestDocCapacity> doc;
  if (body == nullptr || deserializeJson(doc, body, len) != DeserializationError::Ok) return false;
  JsonObjectConst obj = doc.as<JsonObjectConst>();
  if (obj.isNull() || obj.size() != 1) return false;
  JsonVariantConst v = obj["type"];
  if (!v.is<const char*>()) return false;
  return type_from_id(v.as<const char*>(), type);
}

size_t format_status(const Status& status, const Effect& effect, const char* session_id, char* out,
                     size_t out_len) {
  StaticJsonDocument<kStatusDocCapacity> doc;
  doc["session_id"] = session_id;  // Ponteiro, sem cópia: string constante
  doc["type"] = type_id(status.type);
  doc["state"] = state_name(status.state);
  // Antes do primeiro tick não há tempo de planta; 0 é o instante do boot.
  doc["t_s"] = isfinite(status.t_s) ? status.t_s : 0.0;
  PutTime(doc, "since_s", status.since_s);
  doc["mul_tau_o"] = effect.mul_tau_o;
  doc["mul_dtheta_or"] = effect.mul_dtheta_or;
  doc["mul_dtheta_hr"] = effect.mul_dtheta_hr;
  doc["drift_dtheta_or_k_per_day"] = effect.drift_dtheta_or_k_per_day;
  doc["k_scale"] = effect.k_scale;
  doc["bias_hotspot_k"] = effect.bias_hotspot_k;
  if (doc.overflowed() || measureJson(doc) >= out_len) return 0;
  return serializeJson(doc, out, out_len);
}

}  // namespace fault_inject
