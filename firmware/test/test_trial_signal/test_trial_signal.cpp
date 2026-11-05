#include <math.h>
#include <unity.h>

#include "load_profile.h"
#include "plant.h"
#include "trial_signal.h"

namespace {
constexpr double kStart = 1200.0;
constexpr double kPrbsStart = kStart + 126000.0;
constexpr double kEnd = kPrbsStart + 21600.0;
constexpr double kTol = 1e-6;
}  // namespace

void setUp() {}
void tearDown() {}

void test_normal_profile_is_used_before_a_trial() {
  trial_signal::Profile profile;
  TEST_ASSERT_EQUAL(trial_signal::Stage::kNormal, profile.stage(1234.0));
  TEST_ASSERT_EQUAL_FLOAT(load_profile::KAt(1234.0), profile.KAt(1234.0));
}

void test_step_and_prbs_have_exact_boundaries() {
  trial_signal::Profile profile;
  TEST_ASSERT_TRUE(profile.start(kStart));
  TEST_ASSERT_EQUAL_FLOAT(load_profile::KAt(kStart - 1.0), profile.KAt(kStart - 1.0));
  TEST_ASSERT_EQUAL(trial_signal::Stage::kBaseline, profile.stage(kStart));
  TEST_ASSERT_FLOAT_WITHIN(kTol, 0.3, profile.KAt(kStart));
  TEST_ASSERT_FLOAT_WITHIN(kTol, 0.3, profile.KAt(kStart + 62999.0));
  TEST_ASSERT_EQUAL(trial_signal::Stage::kStep, profile.stage(kStart + 63000.0));
  TEST_ASSERT_EQUAL_FLOAT(1.0, profile.KAt(kStart + 63000.0));
  TEST_ASSERT_EQUAL_FLOAT(1.0, profile.KAt(kPrbsStart - 1.0));
  TEST_ASSERT_EQUAL(trial_signal::Stage::kPrbs, profile.stage(kPrbsStart));
  TEST_ASSERT_EQUAL(trial_signal::Stage::kPrbs, profile.stage(kEnd - 1.0));
  double before = 0.0;
  TEST_ASSERT_TRUE(profile.interval_end_load(kPrbsStart, before));
  TEST_ASSERT_EQUAL_DOUBLE(1.0, before);
  TEST_ASSERT_TRUE(profile.interval_end_load(kEnd, before));
  TEST_ASSERT_DOUBLE_WITHIN(kTol, profile.KAt(kEnd - 1.0), before);
  TEST_ASSERT_TRUE(profile.interval_end_load(kStart, before));
  TEST_ASSERT_DOUBLE_WITHIN(kTol, load_profile::KAt(kStart), before);
  TEST_ASSERT_FALSE(profile.interval_end_load(kEnd + 60.0, before));
  TEST_ASSERT_EQUAL(trial_signal::Stage::kNormal, profile.stage(kEnd));
  TEST_ASSERT_EQUAL_FLOAT(load_profile::KAt(kEnd), profile.KAt(kEnd));
  TEST_ASSERT_EQUAL_FLOAT(load_profile::KAt(kEnd + 90000.0), profile.KAt(kEnd + 90000.0));
}

void test_prbs_is_binary_with_300_second_bits_and_both_polarities() {
  trial_signal::Profile profile;
  TEST_ASSERT_TRUE(profile.start(kStart, 0xACE1));
  bool low = false;
  bool high = false;
  for (unsigned bit = 0; bit < 72; ++bit) {
    const double t = kPrbsStart + 300.0 * bit;
    const float k = profile.KAt(t);
    TEST_ASSERT_TRUE(fabs(k - 0.85) < kTol || fabs(k - 1.15) < kTol);
    TEST_ASSERT_EQUAL_FLOAT(k, profile.KAt(t + 299.0));
    low = low || k < 1.0;
    high = high || k > 1.0;
  }
  TEST_ASSERT_TRUE(low);
  TEST_ASSERT_TRUE(high);
  // Seed ACE1 tem LSB 1; um passo do LFSR dá E270, LSB 0.
  TEST_ASSERT_FLOAT_WITHIN(kTol, 1.15, profile.KAt(kPrbsStart));
  TEST_ASSERT_FLOAT_WITHIN(kTol, 0.85, profile.KAt(kPrbsStart + 300.0));
}

void test_seed_and_time_determine_the_signal_without_query_side_effects() {
  trial_signal::Profile first;
  trial_signal::Profile second;
  trial_signal::Profile other;
  TEST_ASSERT_TRUE(first.start(kStart, 1));
  TEST_ASSERT_TRUE(second.start(kStart, 1));
  TEST_ASSERT_TRUE(other.start(kStart, 2));
  TEST_ASSERT_TRUE(first.KAt(kPrbsStart) != other.KAt(kPrbsStart));
  for (int bit = 71; bit >= 0; --bit) {
    const double t = kPrbsStart + 300.0 * bit;
    TEST_ASSERT_EQUAL_FLOAT(first.KAt(t), second.KAt(t));
    TEST_ASSERT_EQUAL_FLOAT(first.KAt(t), first.KAt(t));
  }
  TEST_ASSERT_FLOAT_WITHIN(kTol, 1.15, first.KAt(kPrbsStart));
}

void test_invalid_or_overlapping_start_preserves_the_active_trial() {
  trial_signal::Profile profile;
  TEST_ASSERT_FALSE(profile.start(-1.0));
  TEST_ASSERT_FALSE(profile.start(NAN));
  TEST_ASSERT_FALSE(profile.start(INFINITY));
  TEST_ASSERT_FALSE(profile.start(kStart, 0));
  TEST_ASSERT_FALSE(profile.start(1234.0));  // Start must be a sample boundary.
  TEST_ASSERT_EQUAL(trial_signal::Stage::kNormal, profile.stage(kStart));
  TEST_ASSERT_TRUE(profile.start(kStart, 1));
  TEST_ASSERT_FALSE(profile.start(kStart + 60.0, 2));
  TEST_ASSERT_FALSE(profile.start(kStart - 60.0, 2));
  TEST_ASSERT_FLOAT_WITHIN(kTol, 1.15, profile.KAt(kPrbsStart));
  TEST_ASSERT_EQUAL(trial_signal::Stage::kNormal, profile.stage(NAN));
  TEST_ASSERT_EQUAL_FLOAT(0.0, profile.KAt(INFINITY));
}

void test_cancel_and_completed_trial_allow_restart() {
  trial_signal::Profile profile;
  TEST_ASSERT_TRUE(profile.start(kStart));
  TEST_ASSERT_FALSE(profile.cancel(NAN));
  TEST_ASSERT_FALSE(profile.cancel(kStart + 1.0));
  TEST_ASSERT_TRUE(profile.cancel(kStart + 60.0));
  TEST_ASSERT_EQUAL_FLOAT(load_profile::KAt(kStart + 60.0), profile.KAt(kStart + 60.0));
  double before = 0.0;
  TEST_ASSERT_TRUE(profile.interval_end_load(kStart + 60.0, before));
  TEST_ASSERT_DOUBLE_WITHIN(kTol, 0.3, before);
  TEST_ASSERT_FALSE(profile.interval_end_load(kStart + 120.0, before));
  TEST_ASSERT_FALSE(profile.start(kStart + 60.0));
  TEST_ASSERT_TRUE(profile.start(kStart + 120.0));
  TEST_ASSERT_TRUE(profile.start(kEnd + 180.0));
  TEST_ASSERT_EQUAL(trial_signal::Stage::kBaseline, profile.stage(kEnd + 180.0));
}

void test_step_settles_the_actual_plant_before_prbs() {
  trial_signal::Profile profile;
  TEST_ASSERT_TRUE(profile.start(0.0));
  constexpr double kAmbient = 298.15;
  plant_reset(kPlantNominal, {profile.KAt(0.0), kAmbient});
  // O baseline já parte em equilíbrio. Integra o degrau com a mesma função
  // que o main usa para a entrada e o campo I_load enviado ao backend.
  for (unsigned step = 0; step < 63000; ++step) {
    const double t = 63000.0 + step;
    plant_step(kPlantNominal, {profile.KAt(t), kAmbient}, 1.0);
  }
  TEST_ASSERT_DOUBLE_WITHIN(0.05, 353.15, plant_state().theta_oil_k);
  TEST_ASSERT_DOUBLE_WITHIN(0.05, 376.15, plant_theta_hotspot_k(plant_state()));
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_normal_profile_is_used_before_a_trial);
  RUN_TEST(test_step_and_prbs_have_exact_boundaries);
  RUN_TEST(test_prbs_is_binary_with_300_second_bits_and_both_polarities);
  RUN_TEST(test_seed_and_time_determine_the_signal_without_query_side_effects);
  RUN_TEST(test_invalid_or_overlapping_start_preserves_the_active_trial);
  RUN_TEST(test_cancel_and_completed_trial_allow_restart);
  RUN_TEST(test_step_settles_the_actual_plant_before_prbs);
  return UNITY_END();
}
