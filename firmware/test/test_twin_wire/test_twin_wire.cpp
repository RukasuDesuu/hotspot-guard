// Testes do formato de fio e da política de retry (twin_wire.cpp) no host.
//
// O que importa aqui é o contrato com o backend: nomes de campo e unidades
// idênticos aos de StepRequest/StepResponse em backend/src/twin/api.py. Um
// campo trocado não quebra nada no firmware — só faz toda amostra voltar 422.
#include <math.h>
#include <stdio.h>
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
  // Campos de detecção que o painel da 4.6 consome, da mesma resposta.
  TEST_ASSERT_TRUE(r.detection_eligible);
  TEST_ASSERT_TRUE(r.has_sigma_oil);
  TEST_ASSERT_TRUE(r.has_sigma_hs);
  TEST_ASSERT_EQUAL_DOUBLE(0.32, r.sigma_residual_oil_k);
  TEST_ASSERT_EQUAL_DOUBLE(0.36, r.sigma_residual_hs_k);
}

// Os três campos de detecção são os únicos opcionais na decodificação: sem
// eles o passo é inelegível e sem banda, e as curvas térmicas seguem valendo.
void test_decode_without_detection_fields_keeps_the_thermal_reply() {
  const char body[] =
      "{\"theta_oil_pred\":67.9,\"theta_hs_pred\":83.7,\"residual_oil\":0.5,"
      "\"residual_hs\":0.5,\"cusum_pos\":0.0,\"cusum_neg\":0.0,\"alarm\":\"none\","
      "\"fault_hypothesis\":null,\"life_consumed_h\":0.0142}";
  TwinReply r;
  r.detection_eligible = true;
  r.has_sigma_oil = r.has_sigma_hs = true;
  r.sigma_residual_oil_k = r.sigma_residual_hs_k = 9.0;
  TEST_ASSERT_TRUE(twin_wire_decode(body, strlen(body), r));
  TEST_ASSERT_EQUAL_DOUBLE(67.9, r.theta_oil_pred_c);
  TEST_ASSERT_FALSE(r.detection_eligible);
  TEST_ASSERT_FALSE(r.has_sigma_oil);
  TEST_ASSERT_FALSE(r.has_sigma_hs);
  // Sem banda, o σ não fica com o valor da resposta anterior.
  TEST_ASSERT_EQUAL_DOUBLE(0.0, r.sigma_residual_oil_k);
  TEST_ASSERT_EQUAL_DOUBLE(0.0, r.sigma_residual_hs_k);
}

// `null`, zero e negativo são os três jeitos de o contrato não entregar σ > 0.
void test_decode_rejects_sigma_outside_the_contract_range() {
  // +8: trocar `0.32` por `-0.32` acrescenta um caractere, e um buffer do
  // tamanho exato da resposta deixaria o NUL do strcat fora dele.
  char body[sizeof(kReply) + 8];
  TwinReply r;
  const char* bad_sigmas[] = {"null", "0", "-0.32"};
  for (const char* bad : bad_sigmas) {
    strcpy(body, kReply);
    char* p = strstr(body, "0.32");
    char tail[sizeof(body)];
    strcpy(tail, p + strlen("0.32"));
    strcpy(p, bad);
    strcat(body, tail);
    TEST_ASSERT_TRUE(twin_wire_decode(body, strlen(body), r));
    TEST_ASSERT_FALSE(r.has_sigma_oil);
    // Um canal sem banda não tira a do outro: os dois σ são independentes.
    TEST_ASSERT_TRUE(r.has_sigma_hs);
  }
}

void test_decode_reads_detection_ineligible() {
  char body[sizeof(kReply) + 8];
  strcpy(body, kReply);
  char* p = strstr(body, "true");
  char tail[sizeof(body)];
  strcpy(tail, p + strlen("true"));
  strcpy(p, "false");
  strcat(body, tail);
  TwinReply r;
  TEST_ASSERT_TRUE(twin_wire_decode(body, strlen(body), r));
  TEST_ASSERT_FALSE(r.detection_eligible);
  // O valor numérico dos acumuladores segue vindo: quem decide não desenhar é
  // o painel, com o sinalizador, e não um zero que não se distingue de medida.
  TEST_ASSERT_EQUAL_DOUBLE(2.1, r.cusum_pos);
}

// Campos que o decoder não lê não podem custar a resposta: o backend pode
// acrescentar um campo compatível sem que o firmware perca as curvas (#105).
void test_decode_ignores_unknown_fields() {
  // Dimensionado pelo prefixo, e não por uma folga mágica: um campo novo em
  // kReply amanhã estouraria um buffer de pilha em silêncio.
  const char kUnknown[] =
      "{\"model_version\":\"0.9.0-extra-field-with-a-long-string-value\","
      "\"extra_a\":1,\"extra_b\":[1,2,3],\"extra_c\":{\"x\":1},";
  char body[sizeof(kReply) + sizeof(kUnknown)];
  strcpy(body, kUnknown);
  strcat(body, kReply + 1);
  TwinReply r;
  TEST_ASSERT_TRUE(twin_wire_decode(body, strlen(body), r));
  TEST_ASSERT_EQUAL_DOUBLE(67.9, r.theta_oil_pred_c);
  TEST_ASSERT_TRUE(r.detection_eligible);
}

// A chave de um campo desconhecido passa pelo pool mesmo sendo descartada
// (parseKey copia antes de o filtro decidir), e o pior caso é ela vir *depois*
// dos campos conhecidos, com a zona livre já gasta: com os 256 B de string de
// antes sobravam ~61 B e uma chave maior derrubava a resposta inteira — a #105
// de novo (achado do Polol8 na revisão desta integração). kUnknownKeyBudget
// existe para isso, e é aqui que ele é medido, nas duas posições.
void test_decode_tolerates_a_long_unknown_key_in_any_position() {
  const char kKnown[] =
      "\"sigma_residual_oil_k\":1.2345678901234567e+100,"
      "\"sigma_residual_hs_k\":1.2345678901234567e+100,"
      "\"theta_oil_pred\":-1.2345678901234567e+100,"
      "\"theta_hs_pred\":1.2345678901234567e+100,"
      "\"residual_oil\":-1.2345678901234567e+100,"
      "\"residual_hs\":1.2345678901234567e+100,"
      "\"cusum_pos\":1.2345678901234567e+100,\"cusum_neg\":1.2345678901234567e+100,"
      "\"alarm\":\"critical\",\"fault_hypothesis\":\"cooling_loss\","
      "\"life_consumed_h\":1.2345678901234567e+100,\"detection_eligible\":true";
  // 120 B de chave: dentro do orçamento, e muito além de qualquer nome de campo
  // que o contrato use hoje (o mais longo tem 20 B).
  char key[121];
  memset(key, 'k', sizeof(key) - 1);
  key[sizeof(key) - 1] = '\0';

  char tail[sizeof(kKnown) + sizeof(key) + 32];
  snprintf(tail, sizeof(tail), "{%s,\"%s\":123}", kKnown, key);
  TwinReply r;
  TEST_ASSERT_TRUE(twin_wire_decode(tail, strlen(tail), r));
  TEST_ASSERT_EQUAL_STRING("critical", r.alarm);

  char head[sizeof(tail)];
  snprintf(head, sizeof(head), "{\"%s\":123,%s}", key, kKnown);
  TwinReply r2;
  TEST_ASSERT_TRUE(twin_wire_decode(head, strlen(head), r2));
  TEST_ASSERT_EQUAL_STRING("critical", r2.alarm);
}

// O corpo mais longo que o backend pode emitir (floats de 17 dígitos
// significativos com expoente, `critical` e `cooling_loss`) tem de caber no
// buffer de leitura do twin_client e no pool do ArduinoJson: medido em
// 447 bytes, contra os 767 utilizáveis de kReplyMaxLen desde a revisão desta
// integração (eram 511, e a folga de 64 B não cabia um campo novo).
void test_decode_worst_case_response_fits_the_document_pool() {
  const char worst[] =
      "{\"sigma_residual_oil_k\":1.2345678901234567e+100,"
      "\"sigma_residual_hs_k\":1.2345678901234567e+100,"
      "\"theta_oil_pred\":-1.2345678901234567e+100,"
      "\"theta_hs_pred\":1.2345678901234567e+100,"
      "\"residual_oil\":-1.2345678901234567e+100,"
      "\"residual_hs\":1.2345678901234567e+100,"
      "\"cusum_pos\":1.2345678901234567e+100,\"cusum_neg\":1.2345678901234567e+100,"
      "\"alarm\":\"critical\",\"fault_hypothesis\":\"cooling_loss\","
      "\"life_consumed_h\":1.2345678901234567e+100,\"detection_eligible\":true}";
  TEST_ASSERT_LESS_THAN(kReplyMaxLen, sizeof(worst));
  TwinReply r;
  TEST_ASSERT_TRUE(twin_wire_decode(worst, strlen(worst), r));
  TEST_ASSERT_EQUAL_STRING("critical", r.alarm);
  TEST_ASSERT_EQUAL_STRING("cooling_loss", r.fault_hypothesis);
  TEST_ASSERT_TRUE(r.detection_eligible);
}

// A folga do buffer de leitura é o teto que sobrou depois do filtro (#105): o
// pool não cresce mais com os campos que o firmware ignora, mas um corpo acima
// de kReplyMaxLen - 1 é truncado pelo twin_client e perde a resposta inteira.
// Aqui o pior caso carrega um 13º campo verboso e ainda tem de caber.
void test_worst_case_with_a_new_field_still_fits_the_read_buffer() {
  const char worst_with_extra[] =
      "{\"model_version\":\"0.15.0-rc1+build.20261210\","
      "\"sigma_residual_oil_k\":1.2345678901234567e+100,"
      "\"sigma_residual_hs_k\":1.2345678901234567e+100,"
      "\"theta_oil_pred\":-1.2345678901234567e+100,"
      "\"theta_hs_pred\":1.2345678901234567e+100,"
      "\"residual_oil\":-1.2345678901234567e+100,"
      "\"residual_hs\":1.2345678901234567e+100,"
      "\"cusum_pos\":1.2345678901234567e+100,\"cusum_neg\":1.2345678901234567e+100,"
      "\"alarm\":\"critical\",\"fault_hypothesis\":\"cooling_loss\","
      "\"life_consumed_h\":1.2345678901234567e+100,\"detection_eligible\":true}";
  TEST_ASSERT_LESS_THAN(kReplyMaxLen, sizeof(worst_with_extra));
  // E a folga que sobra é orçamento declarado, não sorte: pelo menos 256 B
  // acima do pior caso de hoje. Com os 512 B de antes sobravam 64 B, e um
  // campo novo um pouco mais verboso truncava o corpo inteiro.
  TEST_ASSERT_GREATER_OR_EQUAL(256u, kReplyMaxLen - sizeof(worst_with_extra));
  TwinReply r;
  TEST_ASSERT_TRUE(twin_wire_decode(worst_with_extra, strlen(worst_with_extra), r));
  TEST_ASSERT_EQUAL_STRING("critical", r.alarm);
  TEST_ASSERT_TRUE(r.detection_eligible);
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
  RUN_TEST(test_decode_without_detection_fields_keeps_the_thermal_reply);
  RUN_TEST(test_decode_rejects_sigma_outside_the_contract_range);
  RUN_TEST(test_decode_reads_detection_ineligible);
  RUN_TEST(test_decode_worst_case_response_fits_the_document_pool);
  RUN_TEST(test_decode_ignores_unknown_fields);
  RUN_TEST(test_worst_case_with_a_new_field_still_fits_the_read_buffer);
  RUN_TEST(test_decode_tolerates_a_long_unknown_key_in_any_position);
  RUN_TEST(test_decode_fault_hypothesis_string);
  RUN_TEST(test_decode_rejects_missing_field_and_garbage);
  RUN_TEST(test_backoff_doubles_from_base);
  RUN_TEST(test_retry_only_transient_errors);
  RUN_TEST(test_rtt_histogram_median);
  RUN_TEST(test_rtt_histogram_gate_boundary);
  return UNITY_END();
}
