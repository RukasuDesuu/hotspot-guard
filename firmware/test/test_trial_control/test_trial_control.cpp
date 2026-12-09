// Comando do ensaio (trial_control) no host, com o trial_signal::Profile real.
//
// O contrato que importa: a task HTTP só enfileira; o Profile muda só em
// apply(), na fronteira de amostra; repetir o pedido não reinicia o ensaio; e
// o JSON tem os nomes de PlantStatus em backend/src/twin/identification_trial.py.
#include <math.h>
#include <string.h>
#include <unity.h>

#include "trial_control.h"
#include "trial_signal.h"

using trial_control::Controller;
using trial_control::Reply;
using trial_control::State;

namespace {

constexpr double kStep = trial_signal::kSamplePeriodS;

Controller ctl;
trial_signal::Profile profile;

}  // namespace

void setUp() {
  ctl = Controller();
  profile = trial_signal::Profile();
}
void tearDown() {}

void test_starts_only_at_the_next_apply() {
  ctl.apply(600.0, profile);
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request_start(7, 0x1234));
  TEST_ASSERT_EQUAL(State::kPending, ctl.status().state);
  // Até o loop aplicar, a planta segue no perfil diário.
  TEST_ASSERT_EQUAL(trial_signal::Stage::kNormal, profile.stage(660.0));
  ctl.apply(660.0, profile);
  const trial_control::Status st = ctl.status();
  TEST_ASSERT_EQUAL(State::kRunning, st.state);
  TEST_ASSERT_EQUAL_DOUBLE(660.0, st.t_start_s);
  TEST_ASSERT_EQUAL_DOUBLE(660.0 + trial_signal::kDurationS, st.t_end_s);
  TEST_ASSERT_EQUAL(trial_signal::Stage::kBaseline, profile.stage(660.0));
  TEST_ASSERT_EQUAL_FLOAT(0.3f, profile.KAt(660.0));
}

void test_repeating_the_start_does_not_restart_the_trial() {
  ctl.request_start(7, 0x1234);
  ctl.apply(60.0, profile);
  ctl.apply(120.0, profile);
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request_start(7, 0x1234));
  ctl.apply(180.0, profile);
  TEST_ASSERT_EQUAL(State::kRunning, ctl.status().state);
  TEST_ASSERT_EQUAL_DOUBLE(60.0, ctl.status().t_start_s);
}

void test_a_different_trial_or_seed_conflicts_while_one_is_active() {
  ctl.request_start(7, 0x1234);
  TEST_ASSERT_EQUAL(Reply::kConflict, ctl.request_start(8, 0x1234));
  TEST_ASSERT_EQUAL(Reply::kConflict, ctl.request_start(7, 0x4321));
  ctl.apply(60.0, profile);
  TEST_ASSERT_EQUAL(Reply::kConflict, ctl.request_start(8, 0x1234));
  TEST_ASSERT_EQUAL_UINT32(7, ctl.status().trial_id);
}

void test_done_at_t_end_and_a_finished_id_is_not_rerun() {
  ctl.request_start(7, 0x1234);
  ctl.apply(0.0, profile);
  const double t_end = ctl.status().t_end_s;
  ctl.apply(t_end - kStep, profile);
  TEST_ASSERT_EQUAL(State::kRunning, ctl.status().state);
  ctl.apply(t_end, profile);
  TEST_ASSERT_EQUAL(State::kDone, ctl.status().state);
  // A amostra de t_end ainda carrega o último bit como I_load_before.
  double before = 0.0;
  TEST_ASSERT_TRUE(profile.interval_end_load(t_end, before));
  TEST_ASSERT_EQUAL_FLOAT(profile.KAt(t_end - kStep), static_cast<float>(before));
  TEST_ASSERT_EQUAL(Reply::kConflict, ctl.request_start(7, 0x1234));
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request_start(8, 0x1234));
  ctl.apply(t_end + kStep, profile);
  TEST_ASSERT_EQUAL(State::kRunning, ctl.status().state);
  TEST_ASSERT_EQUAL_DOUBLE(t_end + kStep, ctl.status().t_start_s);
}

void test_cancel_of_a_running_trial_lands_at_the_next_boundary() {
  ctl.request_start(7, 0x1234);
  ctl.apply(60.0, profile);
  TEST_ASSERT_EQUAL(Reply::kConflict, ctl.request_cancel(8));
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request_cancel(7));
  TEST_ASSERT_EQUAL(State::kCancelPending, ctl.status().state);
  TEST_ASSERT_EQUAL(trial_signal::Stage::kBaseline, profile.stage(120.0));
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request_cancel(7));  // idempotente
  ctl.apply(120.0, profile);
  TEST_ASSERT_EQUAL(State::kCancelled, ctl.status().state);
  TEST_ASSERT_EQUAL_DOUBLE(120.0, ctl.status().t_end_s);
  TEST_ASSERT_EQUAL(trial_signal::Stage::kNormal, profile.stage(120.0));
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request_cancel(7));
  TEST_ASSERT_EQUAL(Reply::kConflict, ctl.request_start(7, 0x1234));
}

void test_cancel_before_the_plant_applied_never_touches_the_profile() {
  ctl.request_start(7, 0x1234);
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request_cancel(7));
  TEST_ASSERT_EQUAL(State::kCancelled, ctl.status().state);
  ctl.apply(60.0, profile);
  TEST_ASSERT_EQUAL(trial_signal::Stage::kNormal, profile.stage(60.0));
  TEST_ASSERT_TRUE(isnan(ctl.status().t_start_s));
}

void test_late_cancel_at_t_end_reports_the_window_complete() {
  ctl.request_start(7, 0x1234);
  ctl.apply(0.0, profile);
  const double t_end = ctl.status().t_end_s;
  ctl.apply(t_end - kStep, profile);
  ctl.request_cancel(7);
  ctl.apply(t_end, profile);
  TEST_ASSERT_EQUAL(State::kDone, ctl.status().state);
  TEST_ASSERT_EQUAL_DOUBLE(t_end, ctl.status().t_end_s);
}

void test_a_start_the_profile_refuses_is_reported_rejected() {
  // Fora da grade de amostragem o Profile recusa: a fronteira é obrigatória.
  ctl.request_start(7, 0x1234);
  ctl.apply(90.0, profile);
  TEST_ASSERT_EQUAL(State::kRejected, ctl.status().state);
  TEST_ASSERT_EQUAL(trial_signal::Stage::kNormal, profile.stage(90.0));
  TEST_ASSERT_EQUAL(Reply::kConflict, ctl.request_cancel(7));
}

void test_parse_start_accepts_only_the_contract() {
  uint32_t id = 0;
  uint16_t seed = 0;
  const char ok[] = "{\"trial_id\":4000000000,\"seed\":65535}";
  TEST_ASSERT_TRUE(trial_control::parse_start(ok, strlen(ok), id, seed));
  TEST_ASSERT_EQUAL_UINT32(4000000000u, id);
  TEST_ASSERT_EQUAL_UINT16(65535, seed);
  const char* bad[] = {
      "{\"trial_id\":1,\"seed\":0}",
      "{\"trial_id\":1,\"seed\":65536}",
      "{\"trial_id\":0,\"seed\":1}",
      "{\"trial_id\":-1,\"seed\":1}",
      "{\"trial_id\":1.5,\"seed\":1}",
      "{\"trial_id\":4294967296,\"seed\":1}",
      "{\"trial_id\":\"1\",\"seed\":1}",
      "{\"trial_id\":1}",
      "{\"trial_id\":1,\"seed\":1,\"url\":\"x\"}",
      "[1,1]",
      "{",
      "",
  };
  for (const char* body : bad) {
    id = 9;
    TEST_ASSERT_FALSE_MESSAGE(trial_control::parse_start(body, strlen(body), id, seed), body);
    TEST_ASSERT_EQUAL_UINT32(9, id);
  }
  TEST_ASSERT_FALSE(trial_control::parse_start(nullptr, 0, id, seed));
}

void test_parse_cancel_accepts_only_the_contract() {
  uint32_t id = 0;
  const char ok[] = "{\"trial_id\":12}";
  TEST_ASSERT_TRUE(trial_control::parse_cancel(ok, strlen(ok), id));
  TEST_ASSERT_EQUAL_UINT32(12, id);
  const char* bad[] = {"{\"trial_id\":0}", "{\"trial_id\":1,\"seed\":1}", "{}", "null"};
  for (const char* body : bad) {
    TEST_ASSERT_FALSE_MESSAGE(trial_control::parse_cancel(body, strlen(body), id), body);
  }
}

void test_status_json_uses_backend_names_and_nulls() {
  char buf[trial_control::kStatusMaxLen];
  size_t n = trial_control::format_status(ctl.status(), "default", buf, sizeof(buf));
  TEST_ASSERT_EQUAL(strlen(buf), n);
  TEST_ASSERT_EQUAL_STRING(
      "{\"session_id\":\"default\",\"trial_id\":null,\"seed\":null,\"state\":\"idle\","
      "\"t_s\":0,\"t_start_s\":null,\"t_end_s\":null}",
      buf);
  ctl.request_start(4000000000u, 44257);
  ctl.apply(660.0, profile);
  n = trial_control::format_status(ctl.status(), "bench-2", buf, sizeof(buf));
  TEST_ASSERT_GREATER_THAN(0, n);
  TEST_ASSERT_EQUAL_STRING(
      "{\"session_id\":\"bench-2\",\"trial_id\":4000000000,\"seed\":44257,\"state\":\"running\","
      "\"t_s\":660,\"t_start_s\":660,\"t_end_s\":148260}",
      buf);
}

void test_status_json_fits_the_worst_case_and_refuses_a_short_buffer() {
  char session[65];
  memset(session, 'x', 64);
  session[64] = '\0';
  ctl.request_start(4294967295u, 65535);
  ctl.apply(1e12, profile);
  ctl.request_cancel(4294967295u);
  ctl.apply(1e12 + kStep, profile);
  char buf[trial_control::kStatusMaxLen];
  TEST_ASSERT_GREATER_THAN(0,
                           trial_control::format_status(ctl.status(), session, buf, sizeof(buf)));
  char small[32];
  TEST_ASSERT_EQUAL(0, trial_control::format_status(ctl.status(), session, small, sizeof(small)));
}

void test_is_busy_marks_every_state_that_owns_the_profile() {
  // Predicado que a injeção de falha da 4.5 consulta: enquanto ele for
  // verdadeiro, degradar a planta corromperia a janela de identificação.
  TEST_ASSERT_FALSE(trial_control::is_busy(State::kIdle));
  TEST_ASSERT_TRUE(trial_control::is_busy(State::kPending));
  TEST_ASSERT_TRUE(trial_control::is_busy(State::kRunning));
  TEST_ASSERT_TRUE(trial_control::is_busy(State::kCancelPending));
  TEST_ASSERT_FALSE(trial_control::is_busy(State::kDone));
  TEST_ASSERT_FALSE(trial_control::is_busy(State::kCancelled));
  TEST_ASSERT_FALSE(trial_control::is_busy(State::kRejected));
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_starts_only_at_the_next_apply);
  RUN_TEST(test_repeating_the_start_does_not_restart_the_trial);
  RUN_TEST(test_a_different_trial_or_seed_conflicts_while_one_is_active);
  RUN_TEST(test_done_at_t_end_and_a_finished_id_is_not_rerun);
  RUN_TEST(test_cancel_of_a_running_trial_lands_at_the_next_boundary);
  RUN_TEST(test_cancel_before_the_plant_applied_never_touches_the_profile);
  RUN_TEST(test_late_cancel_at_t_end_reports_the_window_complete);
  RUN_TEST(test_a_start_the_profile_refuses_is_reported_rejected);
  RUN_TEST(test_parse_start_accepts_only_the_contract);
  RUN_TEST(test_parse_cancel_accepts_only_the_contract);
  RUN_TEST(test_status_json_uses_backend_names_and_nulls);
  RUN_TEST(test_status_json_fits_the_worst_case_and_refuses_a_short_buffer);
  RUN_TEST(test_is_busy_marks_every_state_that_owns_the_profile);
  return UNITY_END();
}
