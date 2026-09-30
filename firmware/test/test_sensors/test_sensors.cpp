// Testes da camada de sensores (sensors.cpp) no host.
//
// Cobrem os dois contratos que o resto da suíte assume sem checar: que repetir
// uma run (mesma seed) reproduz exatamente as leituras *com a falha injetada*,
// e que nenhuma configuração aceita pelos setters pode fazer uma leitura ou a
// linha de log deixar de ser um número finito.
#include <math.h>
#include <string.h>
#include <unity.h>

#include "sensors.h"

using sensors::ChannelConfig;
using sensors::kDefaultBiasK;
using sensors::kDefaultSigmaK;
using sensors::kHotspot;
using sensors::kMaxBiasK;
using sensors::kMaxSigmaK;
using sensors::kOil;
using sensors::SensorArray;

namespace {

constexpr uint64_t kSeed = 42;
constexpr float kTrueK = 350.0f;
constexpr int kSamples = 100;

// F-004 da suíte: +2 K de bias no hotspot.
constexpr float kInjectedBiasK = 2.0f;

void AssertReadsFinite(SensorArray& s) {
  for (int i = 0; i < kSamples; ++i) {
    TEST_ASSERT_TRUE(isfinite(s.read(kOil, kTrueK)));
    TEST_ASSERT_TRUE(isfinite(s.read(kHotspot, kTrueK)));
  }
}

}  // namespace

void setUp() {}
void tearDown() {}

void test_defaults_after_construction() {
  const SensorArray s(kSeed);
  TEST_ASSERT_EQUAL_FLOAT(kDefaultSigmaK, s.config(kOil).sigma_k);
  TEST_ASSERT_EQUAL_FLOAT(kDefaultBiasK, s.config(kHotspot).bias_k);
}

// Repetir uma run com falha é injetar a falha e voltar a seed para o início. Se
// o reseed apagasse o bias, a repetição rodaria sem a falha, em silêncio.
void test_reseed_preserves_injected_config() {
  SensorArray s(kSeed);
  TEST_ASSERT_TRUE(s.setBias(kHotspot, kInjectedBiasK));
  TEST_ASSERT_TRUE(s.setSigma(kOil, 0.5f));
  s.reseed(kSeed);
  TEST_ASSERT_EQUAL_FLOAT(kInjectedBiasK, s.config(kHotspot).bias_k);
  TEST_ASSERT_EQUAL_FLOAT(0.5f, s.config(kOil).sigma_k);
}

// A ordem entre configurar e reseedar não pode mudar as leituras.
void test_replay_is_independent_of_call_order() {
  SensorArray first(kSeed);
  TEST_ASSERT_TRUE(first.setBias(kHotspot, kInjectedBiasK));

  SensorArray replay(kSeed);
  replay.read(kHotspot, kTrueK);  // desloca o stream, como uma run em andamento
  TEST_ASSERT_TRUE(replay.setBias(kHotspot, kInjectedBiasK));
  replay.reseed(kSeed);

  for (int i = 0; i < kSamples; ++i) {
    // Leituras em variáveis: as macros FLOAT do Unity avaliam `expected` duas
    // vezes, e cada read() avança o stream.
    const float expected = first.read(kHotspot, kTrueK);
    const float actual = replay.read(kHotspot, kTrueK);
    TEST_ASSERT_EQUAL_FLOAT(expected, actual);
  }
}

void test_set_sigma_rejects_non_finite() {
  SensorArray s(kSeed);
  TEST_ASSERT_TRUE(s.setSigma(kOil, 0.5f));
  TEST_ASSERT_FALSE(s.setSigma(kOil, NAN));
  TEST_ASSERT_FALSE(s.setSigma(kOil, INFINITY));
  TEST_ASSERT_EQUAL_FLOAT(0.5f, s.config(kOil).sigma_k);
}

void test_set_bias_rejects_non_finite() {
  SensorArray s(kSeed);
  TEST_ASSERT_TRUE(s.setBias(kHotspot, kInjectedBiasK));
  TEST_ASSERT_FALSE(s.setBias(kHotspot, NAN));
  TEST_ASSERT_FALSE(s.setBias(kHotspot, INFINITY));
  TEST_ASSERT_FALSE(s.setBias(kHotspot, -INFINITY));
  TEST_ASSERT_EQUAL_FLOAT(kInjectedBiasK, s.config(kHotspot).bias_k);
  AssertReadsFinite(s);
}

// Aplicar só metade de uma config deixaria o canal num estado que ninguém pediu.
void test_set_config_is_all_or_nothing() {
  SensorArray s(kSeed);
  const ChannelConfig bad = {0.9f, NAN};
  TEST_ASSERT_FALSE(s.setConfig(kOil, bad));
  TEST_ASSERT_EQUAL_FLOAT(kDefaultSigmaK, s.config(kOil).sigma_k);
  TEST_ASSERT_EQUAL_FLOAT(kDefaultBiasK, s.config(kOil).bias_k);

  const ChannelConfig good = {0.9f, 1.0f};
  TEST_ASSERT_TRUE(s.setConfig(kOil, good));
  TEST_ASSERT_EQUAL_FLOAT(0.9f, s.config(kOil).sigma_k);
  TEST_ASSERT_EQUAL_FLOAT(1.0f, s.config(kOil).bias_k);
}

void test_negative_sigma_saturates_to_zero() {
  SensorArray s(kSeed);
  TEST_ASSERT_TRUE(s.setSigma(kOil, -1.0f));
  TEST_ASSERT_EQUAL_FLOAT(0.0f, s.config(kOil).sigma_k);
}

// Finito não basta: sigma perto de FLT_MAX estoura em sigma·z, e um número de
// 39 dígitos trunca a linha do describe().
void test_setters_reject_values_outside_physical_range() {
  SensorArray s(kSeed);
  TEST_ASSERT_TRUE(s.setSigma(kOil, kMaxSigmaK));
  TEST_ASSERT_FALSE(s.setSigma(kOil, kMaxSigmaK * 1.01f));
  TEST_ASSERT_FALSE(s.setSigma(kOil, 3.4e38f));
  TEST_ASSERT_TRUE(s.setBias(kHotspot, -kMaxBiasK));
  TEST_ASSERT_TRUE(s.setBias(kHotspot, kMaxBiasK));
  TEST_ASSERT_FALSE(s.setBias(kHotspot, kMaxBiasK * 1.01f));
  TEST_ASSERT_FALSE(s.setBias(kHotspot, -3.4e38f));
  TEST_ASSERT_FALSE(s.setConfig(kOil, ChannelConfig{1e30f, 0.0f}));
  AssertReadsFinite(s);
}

void test_set_config_rejects_invalid_channel() {
  SensorArray s(kSeed);
  const ChannelConfig good = {0.9f, 1.0f};
  TEST_ASSERT_FALSE(s.setConfig(sensors::kChannelCount, good));
  TEST_ASSERT_EQUAL_FLOAT(kDefaultSigmaK, s.config(kOil).sigma_k);
}

// A linha do describe() é lida por parser JSON na análise offline. No pior caso
// aceito pelos setters (extremos da faixa nos dois canais) ela tem que caber
// inteira no buffer e não pode conter nan/inf, que JSON não representa.
void test_describe_fits_and_is_finite_at_range_extremes() {
  SensorArray s(kSeed);
  const ChannelConfig worst = {kMaxSigmaK, -kMaxBiasK};
  TEST_ASSERT_TRUE(s.setConfig(kOil, worst));
  TEST_ASSERT_TRUE(s.setConfig(kHotspot, worst));
  char line[256];
  const size_t len = s.describe(line, sizeof(line));
  TEST_ASSERT_GREATER_THAN(0, len);
  TEST_ASSERT_LESS_THAN(sizeof(line) - 1, len);  // == sizeof-1 seria truncamento
  TEST_ASSERT_EQUAL_CHAR('}', line[len - 1]);
  TEST_ASSERT_NULL(strstr(line, "nan"));
  TEST_ASSERT_NULL(strstr(line, "inf"));
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_defaults_after_construction);
  RUN_TEST(test_reseed_preserves_injected_config);
  RUN_TEST(test_replay_is_independent_of_call_order);
  RUN_TEST(test_set_sigma_rejects_non_finite);
  RUN_TEST(test_set_bias_rejects_non_finite);
  RUN_TEST(test_set_config_is_all_or_nothing);
  RUN_TEST(test_negative_sigma_saturates_to_zero);
  RUN_TEST(test_setters_reject_values_outside_physical_range);
  RUN_TEST(test_set_config_rejects_invalid_channel);
  RUN_TEST(test_describe_fits_and_is_finite_at_range_extremes);
  return UNITY_END();
}
