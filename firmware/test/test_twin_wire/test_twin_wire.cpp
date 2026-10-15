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
    "\"fault_hypothesis\":null,\"life_consumed_h\":0.0142}";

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

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_encode_uses_contract_field_names_and_celsius);
  RUN_TEST(test_encode_refuses_non_finite);
  RUN_TEST(test_encode_refuses_short_buffer);
  RUN_TEST(test_decode_contract_example);
  RUN_TEST(test_decode_fault_hypothesis_string);
  RUN_TEST(test_decode_rejects_missing_field_and_garbage);
  RUN_TEST(test_backoff_doubles_from_base);
  RUN_TEST(test_retry_only_transient_errors);
  return UNITY_END();
}
