// Stub mínimo de <Arduino.h> para compilar lógica de src/ sob `platform =
// native` (roda no runner do CI, sem hardware). Cobre exatamente o que
// load_profile.cpp usa — PROGMEM vira no-op e pgm_read_word vira uma leitura
// direta, já que num host não há flash separada de RAM. Não é, e não
// pretende ser, um substituto geral do framework Arduino.
#ifndef TEST_NATIVE_STUBS_ARDUINO_H_
#define TEST_NATIVE_STUBS_ARDUINO_H_

#include <cstdint>
#include <cstring>

#define PROGMEM

inline uint16_t pgm_read_word(const void* addr) {
  uint16_t value;
  std::memcpy(&value, addr, sizeof(value));
  return value;
}

#endif  // TEST_NATIVE_STUBS_ARDUINO_H_
