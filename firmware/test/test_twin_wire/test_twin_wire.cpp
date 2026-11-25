// Testes do formato de fio e da política de retry (twin_wire.cpp) no host.
//
// O que importa aqui é o contrato com o backend: nomes de campo e unidades
// idênticos aos de StepRequest/StepResponse em backend/src/twin/api.py. Um
// campo trocado não quebra nada no firmware — só faz toda amostra voltar 422.
#include <math.h>
#include <string.h>
#include <unity.h>

#include "twin_wire.h"

namespace {

const TwinSample kSample = {1234.5, 0.82, 298.15, 341.55, 357.35};

const char kReply[] =
    "{\"theta_oil_pred\":67.9,\"theta_hs_pred\":83.7,\"residual_oil\":0.5,"
    "\"residual_hs\":0.5,\"cusum_pos\":2.1,\"cusum_neg\":0.0,\"alarm\":\"none\","
    "\"fault_hypothesis\":null,\"life_consumed_h\":0.0142,\"detection_eligible\":true,"
    "\"sigma_residual_oil_k\":0.32,\"sigma_residual_hs_k\":0.36}";

}  // namespace

void setUp() {}
void tearDown() {}

void test_encode_uses_contract_field_names_and_celsius() {
  char buf[kTwinRequestMaxLen];
  const size_t n = twin_wire_encode(kSample, buf, sizeof(buf));
  TEST_ASSERT_GREATER_THAN(0, n);
  TEST_ASSERT_EQUAL(strlen(buf), n);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"t\":1234.5"));
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"I_load\":0.82"));
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"theta_amb\":25"));
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"theta_oil_meas\":68.4"));
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"theta_hs_meas\":84.2"));
}

void test_encode_refuses_non_finite() {
  char buf[kTwinRequestMaxLen];
  TwinSample s = kSample;
  s.theta_hs_meas_k = NAN;
  TEST_ASSERT_EQUAL(0, twin_wire_encode(s, buf, sizeof(buf)));
  s = kSample;
  s.t_sim_s = INFINITY;
  TEST_ASSERT_EQUAL(0, twin_wire_encode(s, buf, sizeof(buf)));
}

void test_encode_marks_held_load_intervals_without_changing_normal_requests() {
  char buf[kTwinRequestMaxLen];
  TwinSample s = kSample;
  TEST_ASSERT_GREATER_THAN(0, twin_wire_encode(s, buf, sizeof(buf)));
  TEST_ASSERT_NULL(strstr(buf, "\"I_load_before\""));
  s.has_load_before = true;
  s.k_load_before = 0.82;
  TEST_ASSERT_GREATER_THAN(0, twin_wire_encode(s, buf, sizeof(buf)));
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"I_load_before\":0.82"));
  s.k_load_before = NAN;
  TEST_ASSERT_EQUAL(0, twin_wire_encode(s, buf, sizeof(buf)));
}

void test_encode_names_the_session_the_plant_posts_to() {
  char buf[kTwinRequestMaxLen];
  TEST_ASSERT_GREATER_THAN(0, twin_wire_encode(kSample, buf, sizeof(buf)));
  // Default do build: a mesma sessão que o backend assumia sem o campo.
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"session_id\":\"default\""));
}

void test_encode_fits_the_worst_case_in_the_request_buffer() {
  // Tempo de décadas simuladas, todos os campos e I_load_before presente.
  const TwinSample worst = {9.87654321e10, 1.234567, 1273.15, 1273.15, 1273.15, 1.234567, true};
  char buf[kTwinRequestMaxLen];
  const size_t n = twin_wire_encode(worst, buf, sizeof(buf));
  TEST_ASSERT_GREATER_THAN(0, n);
  // A sessão default tem 7 caracteres; o teto aceita 64.
  TEST_ASSERT_LESS_THAN(kTwinRequestMaxLen, n + 64 - 7);
}

void test_encode_refuses_short_buffer() {
  char buf[16];
  TEST_ASSERT_EQUAL(0, twin_wire_encode(kSample, buf, sizeof(buf)));
}

void test_decode_contract_example() {
  TwinReply r;
  TEST_ASSERT_TRUE(twin_wire_decode(kReply, strlen(kReply), r));
  TEST_ASSERT_EQUAL_DOUBLE(67.9, r.theta_oil_pred_c);
  TEST_ASSERT_EQUAL_DOUBLE(83.7, r.theta_hs_pred_c);
  TEST_ASSERT_EQUAL_DOUBLE(2.1, r.cusum_pos);
  TEST_ASSERT_EQUAL_DOUBLE(0.0142, r.life_consumed_h);
  TEST_ASSERT_EQUAL_STRING("none", r.alarm);
  TEST_ASSERT_EQUAL_STRING("", r.fault_hypothesis);
}

void test_decode_fault_hypothesis_string() {
  char body[sizeof(kReply) + 16];
  strcpy(body, kReply);
  const char* null_lit = "null";
  char* p = strstr(body, null_lit);
  // Troca `null` por `"aging"` mantendo o resto do corpo.
  char tail[sizeof(body)];
  strcpy(tail, p + strlen(null_lit));
  strcpy(p, "\"aging\"");
  strcat(body, tail);
  TwinReply r;
  TEST_ASSERT_TRUE(twin_wire_decode(body, strlen(body), r));
  TEST_ASSERT_EQUAL_STRING("aging", r.fault_hypothesis);
}

void test_decode_rejects_missing_field_and_garbage() {
  const char missing[] = "{\"theta_oil_pred\":67.9,\"alarm\":\"none\"}";
  TwinReply r;
  TEST_ASSERT_FALSE(twin_wire_decode(missing, strlen(missing), r));
  const char garbage[] = "<html>502</html>";
  TEST_ASSERT_FALSE(twin_wire_decode(garbage, strlen(garbage), r));
  TEST_ASSERT_FALSE(twin_wire_decode("", 0, r));
}

void test_backoff_doubles_from_base() {
  TEST_ASSERT_EQUAL_UINT32(0, twin_backoff_ms(0));
  TEST_ASSERT_EQUAL_UINT32(100, twin_backoff_ms(1));
  TEST_ASSERT_EQUAL_UINT32(200, twin_backoff_ms(2));
  TEST_ASSERT_EQUAL_UINT32(400, twin_backoff_ms(3));
}

void test_retry_only_transient_errors() {
  TEST_ASSERT_TRUE(twin_should_retry(-1));  // timeout / conexão recusada
  TEST_ASSERT_TRUE(twin_should_retry(-4));  // não conectado
  TEST_ASSERT_TRUE(twin_should_retry(500));
  TEST_ASSERT_TRUE(twin_should_retry(503));
  TEST_ASSERT_TRUE(twin_should_retry(429));
  TEST_ASSERT_TRUE(twin_should_retry(408));
  TEST_ASSERT_FALSE(twin_should_retry(200));
  TEST_ASSERT_FALSE(twin_should_retry(422));
  TEST_ASSERT_FALSE(twin_should_retry(404));
}

void test_rtt_histogram_median() {
  RttHistogram h;
  TEST_ASSERT_EQUAL_UINT32(0, h.p50_ms());
  // 3 rápidos e 2 lentos: a mediana (48 ms) cai no balde [45, 50) ms.
  h.record(42);
  h.record(45);
  h.record(48);
  h.record(180);
  h.record(5000);  // Satura no último balde em vez de estourar o índice.
  TEST_ASSERT_EQUAL_UINT32(5, h.count());
  TEST_ASSERT_EQUAL_UINT32(50, h.p50_ms());
  // Mais dois lentos: a mediana passa a ser 180 ms, balde [180, 185).
  h.record(300);
  h.record(300);
  TEST_ASSERT_EQUAL_UINT32(185, h.p50_ms());
}

// O gate exige p50 < 200 ms com comparação estrita. Uma mediana real de 194 ms
// tem de reportar menos que 200 (com baldes de 10 ms reportava 200 e reprovava
// um link que passa); 196 ms reporta 200 e reprova — a quantização aceita.
void test_rtt_histogram_gate_boundary() {
  RttHistogram ok;
  for (int i = 0; i < 11; ++i) {
    ok.record(194);
  }
  TEST_ASSERT_LESS_THAN_UINT32(200, ok.p50_ms());
  RttHistogram edge;
  edge.record(196);
  TEST_ASSERT_EQUAL_UINT32(200, edge.p50_ms());
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_encode_uses_contract_field_names_and_celsius);
  RUN_TEST(test_encode_refuses_non_finite);
  RUN_TEST(test_encode_marks_held_load_intervals_without_changing_normal_requests);
  RUN_TEST(test_encode_names_the_session_the_plant_posts_to);
  RUN_TEST(test_encode_fits_the_worst_case_in_the_request_buffer);
  RUN_TEST(test_encode_refuses_short_buffer);
  RUN_TEST(test_decode_contract_example);
  RUN_TEST(test_decode_fault_hypothesis_string);
  RUN_TEST(test_decode_rejects_missing_field_and_garbage);
  RUN_TEST(test_backoff_doubles_from_base);
  RUN_TEST(test_retry_only_transient_errors);
  RUN_TEST(test_rtt_histogram_median);
  RUN_TEST(test_rtt_histogram_gate_boundary);
  return UNITY_END();
}
