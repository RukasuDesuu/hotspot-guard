// Exercita o main real; só a fronteira Arduino/rede é substituída no host.
#include <Arduino.h>
#include <math.h>
#include <unity.h>

#include "twin_client.h"

#define HIGH 1
#define LOW 0
#define OUTPUT 1
#define F(text) text
#define TWIN_IDENTIFICATION_TRIAL 1

namespace {
uint32_t clock_ms = 0;
uint32_t submitted = 0;
TwinSample last_sample = {};
struct SerialStub {
  void begin(unsigned) {}
  void println(const char*) {}
  template <typename... Args>
  void printf(const char*, Args...) {}
} Serial;
void pinMode(int, int) {}
void digitalWrite(int, int) {}
uint32_t millis() { return clock_ms; }
}  // namespace

void twin_client_begin(const char*, const char*, const char*) {}
void dashboard_begin() {}
bool twin_client_submit(const TwinSample& sample) {
  ++submitted;
  last_sample = sample;
  return true;
}
TwinClientStats twin_client_stats() { return {}; }

#ifndef HOTSPOT_MAIN_SOURCE
#define HOTSPOT_MAIN_SOURCE "../../src/main.cpp"
#endif
#include HOTSPOT_MAIN_SOURCE

void setUp() {
  clock_ms = 0;
  submitted = 0;
  g_profile = trial_signal::Profile();
  g_tick_count = 0;
  g_next_tick_ms = 0;
}
void tearDown() {}

void test_boot_and_loop_publish_the_active_profile_and_left_limit() {
  setup();
  TEST_ASSERT_EQUAL_UINT32(1, submitted);
  TEST_ASSERT_EQUAL_DOUBLE(0.0, last_sample.t_sim_s);
  TEST_ASSERT_DOUBLE_WITHIN(1e-6, 0.3, last_sample.k_load);
  loop();
  TEST_ASSERT_EQUAL_UINT32(2, submitted);
  TEST_ASSERT_EQUAL_DOUBLE(60.0, last_sample.t_sim_s);
  TEST_ASSERT_TRUE(last_sample.has_load_before);
  TEST_ASSERT_DOUBLE_WITHIN(1e-6, 0.3, last_sample.k_load_before);
  loop();  // Ainda não chegou outro tick de relógio: não duplica a amostra.
  TEST_ASSERT_EQUAL_UINT32(2, submitted);
}

void test_main_preserves_input_and_metadata_at_every_trial_transition() {
  setup();
  for (unsigned tick = 0; tick < 2460; ++tick) {
    clock_ms = tick * 1000U;
    const TwinSample previous = last_sample;
    loop();
    if (last_sample.t_sim_s == 63000.0) {
      TEST_ASSERT_DOUBLE_WITHIN(1e-6, 0.3, last_sample.k_load_before);
      TEST_ASSERT_EQUAL_DOUBLE(1.0, last_sample.k_load);
    }
    if (last_sample.t_sim_s >= 126000.0) {
      TEST_ASSERT_TRUE(last_sample.has_load_before);
      TEST_ASSERT_EQUAL_DOUBLE(previous.k_load, last_sample.k_load_before);
    }
  }
  TEST_ASSERT_EQUAL_DOUBLE(147600.0, last_sample.t_sim_s);
  TEST_ASSERT_EQUAL_DOUBLE(load_profile::KAt(147600.0), last_sample.k_load);
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_boot_and_loop_publish_the_active_profile_and_left_limit);
  RUN_TEST(test_main_preserves_input_and_metadata_at_every_trial_transition);
  return UNITY_END();
}
