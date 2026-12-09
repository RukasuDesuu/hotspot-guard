#include "trial_control.h"

#include <ArduinoJson.h>
#include <math.h>

namespace trial_control {

namespace {

// Pedidos têm até 2 membros; a chave chega por const char* e é copiada no pool.
constexpr size_t kRequestDocCapacity = JSON_OBJECT_SIZE(2) + 64;
constexpr size_t kStatusDocCapacity = JSON_OBJECT_SIZE(7);

bool IsActive(State s) {
  return s == State::kPending || s == State::kRunning || s == State::kCancelPending;
}

bool ReadId(JsonObjectConst obj, uint32_t& trial_id) {
  JsonVariantConst v = obj["trial_id"];
  // is<uint32_t>() confere tipo inteiro e faixa: 1.5 ou -1 não passam.
  if (!v.is<uint32_t>() || v.as<uint32_t>() == 0) return false;
  trial_id = v.as<uint32_t>();
  return true;
}

// Um const char* nulo é como o ArduinoJson 6 grava null.
constexpr const char* kNull = nullptr;

void PutTime(JsonDocument& doc, const char* key, double value) {
  if (isfinite(value)) {
    doc[key] = value;
  } else {
    doc[key] = kNull;
  }
}

}  // namespace

Controller::Controller() : status_{0, 0, State::kIdle, NAN, NAN, NAN} {}

Reply Controller::request_start(uint32_t trial_id, uint16_t seed) {
  if (trial_id == status_.trial_id) {
    // Mesmo ensaio: idempotente enquanto não foi cancelado nem encerrado.
    const bool same = seed == status_.seed &&
                      (status_.state == State::kPending || status_.state == State::kRunning);
    return same ? Reply::kAccepted : Reply::kConflict;
  }
  if (IsActive(status_.state)) return Reply::kConflict;
  status_ = {trial_id, seed, State::kPending, status_.t_s, NAN, NAN};
  return Reply::kAccepted;
}

Reply Controller::request_cancel(uint32_t trial_id) {
  if (trial_id == 0 || trial_id != status_.trial_id) return Reply::kConflict;
  switch (status_.state) {
    case State::kPending:
      // Nunca chegou à planta: nada a desfazer no Profile.
      status_.state = State::kCancelled;
      return Reply::kAccepted;
    case State::kRunning:
      status_.state = State::kCancelPending;
      return Reply::kAccepted;
    case State::kCancelPending:
    case State::kCancelled:
      return Reply::kAccepted;
    default:
      return Reply::kConflict;
  }
}

void Controller::apply(double t_s, trial_signal::Profile& profile) {
  status_.t_s = t_s;
  switch (status_.state) {
    case State::kPending:
      if (profile.start(t_s, status_.seed)) {
        status_.state = State::kRunning;
        status_.t_start_s = t_s;
        status_.t_end_s = t_s + trial_signal::kDurationS;
      } else {
        status_.state = State::kRejected;
      }
      break;
    case State::kCancelPending:
      if (profile.cancel(t_s)) {
        status_.state = State::kCancelled;
        status_.t_end_s = t_s;
      } else {
        // O Profile só recusa quando o ensaio já acabou neste instante: o
        // cancelamento chegou tarde e a janela está completa.
        status_.state = State::kDone;
      }
      break;
    case State::kRunning:
      // A amostra de t_end ainda é do ensaio (I_load_before = último bit), e
      // é enviada logo depois deste apply: done já vale para ela.
      if (t_s >= status_.t_end_s) status_.state = State::kDone;
      break;
    default:
      break;
  }
}

const char* state_name(State state) {
  switch (state) {
    case State::kIdle:
      return "idle";
    case State::kPending:
      return "pending";
    case State::kRunning:
      return "running";
    case State::kCancelPending:
      return "cancel_pending";
    case State::kDone:
      return "done";
    case State::kCancelled:
      return "cancelled";
    case State::kRejected:
      return "rejected";
  }
  return "idle";
}

bool is_busy(State state) { return IsActive(state); }

bool parse_start(const char* body, size_t len, uint32_t& trial_id, uint16_t& seed) {
  StaticJsonDocument<kRequestDocCapacity> doc;
  if (body == nullptr || deserializeJson(doc, body, len) != DeserializationError::Ok) return false;
  JsonObjectConst obj = doc.as<JsonObjectConst>();
  if (obj.isNull() || obj.size() != 2) return false;
  JsonVariantConst s = obj["seed"];
  // Zero é o estado travado do LFSR: a PRBS ficaria constante.
  if (!s.is<uint16_t>() || s.as<uint16_t>() == 0) return false;
  uint32_t id = 0;
  if (!ReadId(obj, id)) return false;
  trial_id = id;
  seed = s.as<uint16_t>();
  return true;
}

bool parse_cancel(const char* body, size_t len, uint32_t& trial_id) {
  StaticJsonDocument<kRequestDocCapacity> doc;
  if (body == nullptr || deserializeJson(doc, body, len) != DeserializationError::Ok) return false;
  JsonObjectConst obj = doc.as<JsonObjectConst>();
  if (obj.isNull() || obj.size() != 1) return false;
  return ReadId(obj, trial_id);
}

size_t format_status(const Status& status, const char* session_id, char* out, size_t out_len) {
  StaticJsonDocument<kStatusDocCapacity> doc;
  doc["session_id"] = session_id;  // Ponteiro, sem cópia: string constante
  if (status.trial_id == 0) {
    doc["trial_id"] = kNull;
    doc["seed"] = kNull;
  } else {
    doc["trial_id"] = status.trial_id;
    doc["seed"] = status.seed;
  }
  doc["state"] = state_name(status.state);
  // Antes do primeiro tick não há tempo de planta; 0 é o instante do boot.
  doc["t_s"] = isfinite(status.t_s) ? status.t_s : 0.0;
  PutTime(doc, "t_start_s", status.t_start_s);
  PutTime(doc, "t_end_s", status.t_end_s);
  if (doc.overflowed() || measureJson(doc) >= out_len) return 0;
  return serializeJson(doc, out, out_len);
}

}  // namespace trial_control
