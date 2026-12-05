// Exercita o main real; só a fronteira Arduino/rede é substituída no host.
#include <Arduino.h>
#include <math.h>
#include <string.h>
#include <unity.h>

#include "fault_inject.h"
#include "trial_control.h"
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
  uint32_t fault_logs = 0;
  void begin(unsigned) {}
  void println(const char*) {}
  // Conta o log de ativação da 4.5 (DoD da #27): é a única linha com este
  // prefixo, e sem contá-la o stub engoliria a falta dela.
  template <typename... Args>
  void printf(const char* format, Args...) {
    if (format != nullptr && strncmp(format, "fault:", 6) == 0) ++fault_logs;
  }
} Serial;
void pinMode(int, int) {}
void digitalWrite(int, int) {}
uint32_t millis() { return clock_ms; }
}  // namespace

void twin_client_begin(const char*, const char*, const char*) {}
void dashboard_begin() {}
// A trava FreeRTOS fica em dashboard.cpp; aqui o Controller real é chamado
// direto, do mesmo ponto do loop.
trial_control::Controller g_test_trial;
void dashboard_trial_tick(double t_sim_s, trial_signal::Profile& profile) {
  g_test_trial.apply(t_sim_s, profile);
}
// Idem para a injeção de falha: o Controller real, chamado do ponto do loop
// onde a task HTTP publicaria o efeito.
fault_inject::Controller g_test_fault;
fault_inject::Effect dashboard_fault_tick(double t_sim_s, bool& activated,
                                          fault_inject::Status& status) {
  activated = g_test_fault.apply(t_sim_s);
  status = g_test_fault.status();
  return g_test_fault.effect();
}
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
  g_test_trial = trial_control::Controller();
  g_test_fault = fault_inject::Controller();
  g_fault_effect = fault_inject::kNoFault;
  g_fault_prev_effect = fault_inject::kNoFault;
  Serial.fault_logs = 0;
  TEST_ASSERT_TRUE(g_sensors.setBias(sensors::kHotspot, sensors::kDefaultBiasK));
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

void test_backend_request_starts_the_trial_at_the_next_sample_without_reset() {
  setup();
  g_profile = trial_signal::Profile();  // Sem o ensaio de boot deste teste
  for (unsigned tick = 1; tick <= 10; ++tick) {
    clock_ms = tick * 1000U;
    loop();
  }
  TEST_ASSERT_EQUAL_DOUBLE(600.0, last_sample.t_sim_s);
  const double daily = last_sample.k_load;
  TEST_ASSERT_EQUAL(trial_control::Reply::kAccepted, g_test_trial.request_start(3, 0xBEEF));
  clock_ms = 11000U;
  loop();
  // O relógio da planta segue: o ensaio começa em 660 s, não em 0.
  TEST_ASSERT_EQUAL_DOUBLE(660.0, last_sample.t_sim_s);
  TEST_ASSERT_EQUAL_DOUBLE(660.0, g_test_trial.status().t_start_s);
  TEST_ASSERT_DOUBLE_WITHIN(1e-6, 0.3, last_sample.k_load);
  // O intervalo [600, 660) foi integrado no perfil diário e é o que o
  // metadado informa; o degrau para 0.3 só vale a partir de 660 s.
  TEST_ASSERT_TRUE(last_sample.has_load_before);
  TEST_ASSERT_DOUBLE_WITHIN(0.02, daily, last_sample.k_load_before);
  TEST_ASSERT_EQUAL(trial_control::Reply::kAccepted, g_test_trial.request_start(3, 0xBEEF));
  clock_ms = 12000U;
  loop();
  TEST_ASSERT_EQUAL_DOUBLE(660.0, g_test_trial.status().t_start_s);
  TEST_ASSERT_DOUBLE_WITHIN(1e-6, 0.3, last_sample.k_load_before);
}

void test_injected_overload_reaches_the_plant_and_the_published_sample() {
  setup();
  g_profile = trial_signal::Profile();  // Perfil diário, sem o ensaio de boot
  for (unsigned tick = 1; tick <= 10; ++tick) {
    clock_ms = tick * 1000U;
    loop();
  }
  const double daily = last_sample.k_load;
  TEST_ASSERT_EQUAL(fault_inject::Reply::kAccepted,
                    g_test_fault.request(fault_inject::Type::kCyclicOverload));
  clock_ms = 11000U;
  loop();
  // A sobrecarga vale do instante da ativação em diante: a planta puxa 1.3× o
  // perfil e a amostra reporta o mesmo 1.3×, senão o twin veria a temperatura
  // da sobrecarga ao lado de uma carga nominal.
  TEST_ASSERT_EQUAL_DOUBLE(660.0, last_sample.t_sim_s);
  TEST_ASSERT_DOUBLE_WITHIN(1e-9, 1.3 * load_profile::KAt(660.0), last_sample.k_load);
  TEST_ASSERT_GREATER_THAN_DOUBLE(daily, last_sample.k_load);
  // O perfil diário não tem transição, mas a entrada da falha é uma: sem o
  // limite à esquerda o backend integraria [600, 660) rampando até 1.3×, e ele
  // foi integrado nominal.
  TEST_ASSERT_TRUE(last_sample.has_load_before);
  TEST_ASSERT_DOUBLE_WITHIN(1e-9, load_profile::KAt(660.0), last_sample.k_load_before);
  TEST_ASSERT_EQUAL_UINT32(1, Serial.fault_logs);
  clock_ms = 12000U;
  loop();
  TEST_ASSERT_DOUBLE_WITHIN(1e-9, 1.3 * load_profile::KAt(720.0), last_sample.k_load);
  // Já em regime de falha não há transição alguma a reportar.
  TEST_ASSERT_FALSE(last_sample.has_load_before);
  TEST_ASSERT_EQUAL_UINT32(1, Serial.fault_logs);
}

void test_removing_the_overload_reports_the_interval_it_was_integrated_under() {
  setup();
  g_profile = trial_signal::Profile();  // Perfil diário
  TEST_ASSERT_EQUAL(fault_inject::Reply::kAccepted,
                    g_test_fault.request(fault_inject::Type::kCyclicOverload));
  for (unsigned tick = 1; tick <= 5; ++tick) {
    clock_ms = tick * 1000U;
    loop();
  }
  TEST_ASSERT_DOUBLE_WITHIN(1e-9, 1.3 * load_profile::KAt(300.0), last_sample.k_load);
  TEST_ASSERT_EQUAL(fault_inject::Reply::kAccepted,
                    g_test_fault.request(fault_inject::Type::kNone));
  clock_ms = 6000U;
  loop();
  // A amostra de 360 s já reporta carga nominal, e o intervalo [300, 360) foi
  // integrado em 1.3×: é esse valor que o metadado tem de levar. Ler o efeito
  // novo aqui dava 1.0 e o twin integrava o intervalo errado.
  TEST_ASSERT_DOUBLE_WITHIN(1e-9, load_profile::KAt(360.0), last_sample.k_load);
  TEST_ASSERT_TRUE(last_sample.has_load_before);
  TEST_ASSERT_DOUBLE_WITHIN(1e-9, 1.3 * load_profile::KAt(360.0), last_sample.k_load_before);
  // Uma linha de log na entrada e outra na remoção.
  TEST_ASSERT_EQUAL_UINT32(2, Serial.fault_logs);
}

void test_the_interval_metadata_is_scaled_by_the_fault_that_produced_it() {
  setup();  // Ensaio de identificação ligado neste arquivo: há transição em 0
  TEST_ASSERT_EQUAL(fault_inject::Reply::kAccepted,
                    g_test_fault.request(fault_inject::Type::kCyclicOverload));
  clock_ms = 1000U;
  loop();
  // A falha entra em 60 s, depois de o intervalo [0, 60) ter sido integrado
  // nominal: o metadado desse intervalo tem de continuar nominal, senão a
  // primeira amostra sob F-005 diz ao twin que a sobrecarga já valia antes.
  TEST_ASSERT_TRUE(last_sample.has_load_before);
  TEST_ASSERT_DOUBLE_WITHIN(1e-6, 0.3, last_sample.k_load_before);
  TEST_ASSERT_DOUBLE_WITHIN(1e-6, 1.3 * 0.3, last_sample.k_load);
  clock_ms = 2000U;
  loop();
  // Já sob a falha, o intervalo [60, 120) foi integrado em 1.3× e o metadado
  // acompanha.
  TEST_ASSERT_TRUE(last_sample.has_load_before);
  TEST_ASSERT_DOUBLE_WITHIN(1e-6, 1.3 * 0.3, last_sample.k_load_before);
}

void test_injected_sensor_bias_goes_to_the_sensor_and_not_to_the_ode() {
  setup();
  g_profile = trial_signal::Profile();
  clock_ms = 1000U;
  loop();
  const double hotspot = static_cast<double>(last_sample.theta_hs_meas_k);
  TEST_ASSERT_EQUAL(fault_inject::Reply::kAccepted,
                    g_test_fault.request(fault_inject::Type::kHotspotBias));
  clock_ms = 2000U;
  loop();
  // O bias entra na leitura — +2 K sobre a verdade, a menos do ruído de
  // σ = 0.3 K — enquanto a carga publicada e os parâmetros seguem nominais.
  TEST_ASSERT_EQUAL_FLOAT(2.0f, g_sensors.config(sensors::kHotspot).bias_k);
  TEST_ASSERT_DOUBLE_WITHIN(1.5, hotspot + 2.0, static_cast<double>(last_sample.theta_hs_meas_k));
  TEST_ASSERT_DOUBLE_WITHIN(1e-9, load_profile::KAt(120.0), last_sample.k_load);
  TEST_ASSERT_EQUAL_FLOAT(sensors::kDefaultBiasK, g_sensors.config(sensors::kOil).bias_k);
  // E sai quando a falha é removida: a suíte roda o cenário seguinte na mesma
  // sessão, sem reiniciar o ESP32.
  TEST_ASSERT_EQUAL(fault_inject::Reply::kAccepted,
                    g_test_fault.request(fault_inject::Type::kNone));
  clock_ms = 3000U;
  loop();
  TEST_ASSERT_EQUAL_FLOAT(sensors::kDefaultBiasK, g_sensors.config(sensors::kHotspot).bias_k);
}

void test_the_fan_failure_slows_the_oil_down_without_moving_the_load() {
  setup();
  g_profile = trial_signal::Profile();
  TEST_ASSERT_EQUAL(fault_inject::Reply::kAccepted,
                    g_test_fault.request(fault_inject::Type::kFanFailure));
  for (unsigned tick = 1; tick <= 120; ++tick) {
    clock_ms = tick * 1000U;
    loop();
  }
  const double faulty_oil = plant_state().theta_oil_k;
  // Mesmo trecho de perfil, planta nominal: τ_o × 1.4 atrasa o óleo, então as
  // duas trajetórias não podem coincidir. É o efeito que o CUSUM persegue.
  clock_ms = 0;
  g_tick_count = 0;
  g_test_fault = fault_inject::Controller();
  g_fault_effect = fault_inject::kNoFault;
  g_fault_prev_effect = fault_inject::kNoFault;
  Serial.fault_logs = 0;
  setup();
  g_profile = trial_signal::Profile();
  for (unsigned tick = 1; tick <= 120; ++tick) {
    clock_ms = tick * 1000U;
    loop();
  }
  TEST_ASSERT_DOUBLE_WITHIN(1e-9, load_profile::KAt(7200.0), last_sample.k_load);
  TEST_ASSERT_TRUE(fabs(faulty_oil - plant_state().theta_oil_k) > 0.05);
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_backend_request_starts_the_trial_at_the_next_sample_without_reset);
  RUN_TEST(test_injected_overload_reaches_the_plant_and_the_published_sample);
  RUN_TEST(test_the_interval_metadata_is_scaled_by_the_fault_that_produced_it);
  RUN_TEST(test_removing_the_overload_reports_the_interval_it_was_integrated_under);
  RUN_TEST(test_injected_sensor_bias_goes_to_the_sensor_and_not_to_the_ode);
  RUN_TEST(test_the_fan_failure_slows_the_oil_down_without_moving_the_load);
  RUN_TEST(test_boot_and_loop_publish_the_active_profile_and_left_limit);
  RUN_TEST(test_main_preserves_input_and_metadata_at_every_trial_transition);
  return UNITY_END();
}
