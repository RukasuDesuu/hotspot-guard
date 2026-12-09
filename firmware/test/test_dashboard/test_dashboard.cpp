// Testes da página e do JSON de /data (dashboard_view.cpp) no host.
//
// O JSON é o contrato entre o ESP32 e a página: um campo trocado não quebra
// nada no firmware, só deixa uma curva vazia. Por isso o teste lê a saída com
// um parser JSON de verdade, e não procurando substrings.
#include <ArduinoJson.h>
#include <math.h>
#include <string.h>
#include <unity.h>

#include "dashboard.h"

namespace {

// Resposta elegível com banda nos dois canais: o caso normal depois da carência.
const TwinReply kReply = {67.9,   83.7, 0.5,  -0.25, 2.1,  0.0,  0.0142,
                          "none", "",   0.32, 0.36,  true, true, true};
const TwinClientStats kLink = {120, 118, 0, 1, 0, 0, 0, 2, 3, 45, 118, 40};

StaticJsonDocument<1024> Parse(const char* body, size_t len) {
  StaticJsonDocument<1024> doc;
  const DeserializationError error = deserializeJson(doc, body, len);
  TEST_ASSERT_EQUAL_MESSAGE(DeserializationError::Ok, error.code(), error.c_str());
  return doc;
}

}  // namespace

void setUp() {}
void tearDown() {}

void test_page_fits_the_20_kb_budget() {
  TEST_ASSERT_LESS_THAN(20 * 1024, kDashboardPageLen);
  TEST_ASSERT_EQUAL(strlen(kDashboardPage), kDashboardPageLen);
}

// 750 ms, e não os 2 s da 2.7: o DoD da 4.6 cronometra a cor do card contra a
// detecção, e a espera por um poll é o termo que a página controla.
void test_page_polls_data_under_a_second() {
  TEST_ASSERT_NOT_NULL(strstr(kDashboardPage, "fetch('/data'"));
  // As duas juntas, como estão na linha de constantes: `PERIOD=750` sozinho
  // também casa com o comentário que explica a escolha, e um comentário não
  // muda a cadência da página.
  TEST_ASSERT_NOT_NULL(strstr(kDashboardPage, "PERIOD=750,STALE=6000,"));
}

// Os quatro nomes do enum do contrato (backend/src/twin/diagnose.py) têm de
// estar na tabela de tradução: um nome fora dela apareceria cru no card.
void test_page_translates_every_hypothesis_of_the_contract() {
  TEST_ASSERT_NOT_NULL(strstr(kDashboardPage, "cooling_loss:"));
  TEST_ASSERT_NOT_NULL(strstr(kDashboardPage, "sensor_bias:"));
  TEST_ASSERT_NOT_NULL(strstr(kDashboardPage, "aging:"));
  TEST_ASSERT_NOT_NULL(strstr(kDashboardPage, "overload:"));
  // E os três estados de alarme da spec §8, cada um com a sua classe de cor.
  TEST_ASSERT_NOT_NULL(strstr(kDashboardPage, "a-none"));
  TEST_ASSERT_NOT_NULL(strstr(kDashboardPage, "a-warn"));
  TEST_ASSERT_NOT_NULL(strstr(kDashboardPage, "a-crit"));
}

void test_data_carries_the_detection_state_of_the_same_sample() {
  char buf[kDashboardDataMaxLen];
  const size_t n = dashboard_format_data(&kReply, 7200.0, kLink, buf, sizeof(buf), 0);
  StaticJsonDocument<1024> doc = Parse(buf, n);
  JsonObject twin = doc["twin"];
  TEST_ASSERT_EQUAL_STRING("none", twin["alarm"].as<const char*>());
  TEST_ASSERT_TRUE(twin["hypothesis"].isNull());
  TEST_ASSERT_TRUE(twin["eligible"].as<bool>());
  TEST_ASSERT_EQUAL_DOUBLE(2.1, twin["cusum_pos"].as<double>());
  TEST_ASSERT_EQUAL_DOUBLE(0.0, twin["cusum_neg"].as<double>());
  TEST_ASSERT_EQUAL_DOUBLE(0.32, twin["sigma_oil"].as<double>());
  TEST_ASSERT_EQUAL_DOUBLE(0.36, twin["sigma_hs"].as<double>());
}

void test_data_names_the_active_hypothesis() {
  char buf[kDashboardDataMaxLen];
  TwinReply r = kReply;
  strcpy(r.alarm, "critical");
  strcpy(r.fault_hypothesis, "cooling_loss");
  StaticJsonDocument<1024> doc =
      Parse(buf, dashboard_format_data(&r, 60.0, kLink, buf, sizeof(buf), 0));
  TEST_ASSERT_EQUAL_STRING("critical", doc["twin"]["alarm"].as<const char*>());
  TEST_ASSERT_EQUAL_STRING("cooling_loss", doc["twin"]["hypothesis"].as<const char*>());
}

// Passo inelegível: os acumuladores do contrato valem zero, e um zero plotado
// afirmaria ausência de desvio onde não houve medida. Saem como null.
void test_ineligible_step_publishes_no_cusum() {
  char buf[kDashboardDataMaxLen];
  TwinReply r = kReply;
  r.detection_eligible = false;
  r.cusum_pos = r.cusum_neg = 0.0;
  StaticJsonDocument<1024> doc =
      Parse(buf, dashboard_format_data(&r, 60.0, kLink, buf, sizeof(buf), 0));
  JsonObject twin = doc["twin"];
  TEST_ASSERT_FALSE(twin["eligible"].as<bool>());
  TEST_ASSERT_TRUE(twin["cusum_pos"].isNull());
  TEST_ASSERT_TRUE(twin["cusum_neg"].isNull());
  // As curvas térmicas da amostra continuam lá: a detecção é um overlay.
  TEST_ASSERT_EQUAL_DOUBLE(67.9, twin["oil_pred"].as<double>());
}

// Os dois σ são campos independentes no contrato: um canal sem banda não pode
// apagar a do outro.
void test_missing_sigma_only_drops_its_own_channel() {
  char buf[kDashboardDataMaxLen];
  TwinReply r = kReply;
  r.has_sigma_oil = false;
  r.sigma_residual_oil_k = 0.0;
  StaticJsonDocument<1024> doc =
      Parse(buf, dashboard_format_data(&r, 60.0, kLink, buf, sizeof(buf), 0));
  TEST_ASSERT_TRUE(doc["twin"]["sigma_oil"].isNull());
  TEST_ASSERT_EQUAL_DOUBLE(0.36, doc["twin"]["sigma_hs"].as<double>());
}

// Um σ ou acumulador não-finito viraria literal que JSON.parse recusa, e o
// painel perderia a página inteira por causa de um overlay.
void test_non_finite_detection_values_do_not_break_the_document() {
  char buf[kDashboardDataMaxLen];
  TwinReply r = kReply;
  r.cusum_pos = INFINITY;
  r.sigma_residual_hs_k = NAN;
  StaticJsonDocument<1024> doc =
      Parse(buf, dashboard_format_data(&r, 60.0, kLink, buf, sizeof(buf), 0));
  JsonObject twin = doc["twin"];
  TEST_ASSERT_FALSE(twin.isNull());
  TEST_ASSERT_TRUE(twin["cusum_pos"].isNull());
  TEST_ASSERT_TRUE(twin["sigma_hs"].isNull());
  TEST_ASSERT_EQUAL_DOUBLE(0.32, twin["sigma_oil"].as<double>());
}

void test_data_pairs_measured_and_predicted_from_the_same_reply() {
  char buf[kDashboardDataMaxLen];
  const size_t n = dashboard_format_data(&kReply, 7200.0, kLink, buf, sizeof(buf), 0);
  TEST_ASSERT_GREATER_THAN(0, n);
  TEST_ASSERT_EQUAL(strlen(buf), n);
  StaticJsonDocument<1024> doc = Parse(buf, n);
  JsonObject twin = doc["twin"];
  TEST_ASSERT_EQUAL_DOUBLE(7200.0, twin["t"].as<double>());
  TEST_ASSERT_EQUAL_DOUBLE(67.9, twin["oil_pred"].as<double>());
  // Medido = previsto + resíduo, da mesma resposta.
  TEST_ASSERT_DOUBLE_WITHIN(1e-9, 68.4, twin["oil_meas"].as<double>());
  TEST_ASSERT_DOUBLE_WITHIN(1e-9, 83.45, twin["hs_meas"].as<double>());
  TEST_ASSERT_EQUAL_DOUBLE(-0.25, twin["res_hs"].as<double>());
  TEST_ASSERT_EQUAL(118, doc["link"]["sent_ok"].as<int>());
  TEST_ASSERT_EQUAL(2, doc["link"]["backlog"].as<int>());
  TEST_ASSERT_EQUAL(45, doc["link"]["rtt_p50_ms"].as<int>());
}

void test_data_without_reply_still_reports_the_link() {
  char buf[kDashboardDataMaxLen];
  const size_t n = dashboard_format_data(nullptr, 0.0, kLink, buf, sizeof(buf), 0);
  StaticJsonDocument<1024> doc = Parse(buf, n);
  TEST_ASSERT_TRUE(doc["twin"].isNull());
  TEST_ASSERT_EQUAL(2, doc["link"]["backlog"].as<int>());
  TEST_ASSERT_EQUAL(118, doc["link"]["rtt_count"].as<int>());
  TEST_ASSERT_TRUE(doc["reply_age_ms"].isNull());
}

void test_data_reports_age_and_rtt_sample_count() {
  char buf[kDashboardDataMaxLen];
  StaticJsonDocument<1024> doc =
      Parse(buf, dashboard_format_data(&kReply, 60.0, kLink, buf, sizeof(buf), 7000));
  TEST_ASSERT_EQUAL(7000, doc["reply_age_ms"].as<uint32_t>());
  TEST_ASSERT_EQUAL(118, doc["link"]["rtt_count"].as<int>());
}

void test_large_finite_values_keep_data_and_link_readable() {
  char buf[kDashboardDataMaxLen];
  TwinReply r = kReply;
  r.theta_hs_pred_c = 1e150;
  const size_t n = dashboard_format_data(&r, 60.0, kLink, buf, sizeof(buf), 0);
  TEST_ASSERT_GREATER_THAN(0, n);
  StaticJsonDocument<1024> doc = Parse(buf, n);
  TEST_ASSERT_FALSE(doc["twin"].isNull());
  TEST_ASSERT_DOUBLE_WITHIN(1e140, 1e150, doc["twin"]["hs_pred"].as<double>());
  TEST_ASSERT_EQUAL(118, doc["link"]["sent_ok"].as<int>());
}

void test_overflow_in_reconstructed_measurement_keeps_link_readable() {
  char buf[kDashboardDataMaxLen];
  TwinReply r = kReply;
  r.theta_oil_pred_c = r.residual_oil_k = 1e308;
  StaticJsonDocument<1024> doc =
      Parse(buf, dashboard_format_data(&r, 60.0, kLink, buf, sizeof(buf), 0));
  TEST_ASSERT_TRUE(doc["twin"].isNull());
  TEST_ASSERT_EQUAL(118, doc["link"]["sent_ok"].as<int>());
}

void test_non_finite_reply_is_reported_as_no_reply() {
  // JSON.parse recusa NaN, e a página perderia o status do link junto.
  char buf[kDashboardDataMaxLen];
  TwinReply r = kReply;
  r.residual_oil_k = NAN;
  StaticJsonDocument<1024> doc =
      Parse(buf, dashboard_format_data(&r, 60.0, kLink, buf, sizeof(buf), 0));
  TEST_ASSERT_TRUE(doc["twin"].isNull());
}

void test_data_fits_its_buffer_at_the_extremes() {
  // Contadores de 10 dígitos e temperaturas/tempo grandes: o teto declarado
  // tem de bastar sem truncar.
  char buf[kDashboardDataMaxLen];
  // Pior caso com o overlay: todo double na largura máxima que ArduinoJson
  // escreve (mantissa de um dígito com nove decimais e expoente de três
  // casas, 17 caracteres com o sinal), os quatro contadores saturados, a idade
  // saturada, e o alarme e a hipótese mais longos do enum do contrato. Medido
  // em 505 bytes contra o teto de 544; a asserção é o teto, e não o número
  // medido, para que uma mudança inofensiva de serialização não quebre o teste
  // (achado do Polol8 — a versão anterior usava uma mantissa de 9 dígitos e
  // chamava 494 bytes de pior caso).
  const double w = -1.234567891e-308;
  TwinReply r = {w, w, w, w, w, w, w, "critical", "cooling_loss", -w, -w, true, true, true};
  TwinClientStats link = kLink;
  link.sent_ok = link.backlog = link.rtt_p50_ms = link.rtt_count = 4294967295U;
  const size_t n = dashboard_format_data(&r, w, link, buf, sizeof(buf), 4294967295U);
  TEST_ASSERT_GREATER_THAN(0, n);
  TEST_ASSERT_LESS_THAN(kDashboardDataMaxLen, n);
  Parse(buf, n);
}

void test_data_refuses_short_buffer() {
  char buf[64];
  TEST_ASSERT_EQUAL(0, dashboard_format_data(&kReply, 60.0, kLink, buf, sizeof(buf), 0));
  char tiny[8];
  TEST_ASSERT_EQUAL(0, dashboard_format_data(nullptr, 0.0, kLink, tiny, sizeof(tiny), 0));
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_page_fits_the_20_kb_budget);
  RUN_TEST(test_page_polls_data_under_a_second);
  RUN_TEST(test_page_translates_every_hypothesis_of_the_contract);
  RUN_TEST(test_data_carries_the_detection_state_of_the_same_sample);
  RUN_TEST(test_data_names_the_active_hypothesis);
  RUN_TEST(test_ineligible_step_publishes_no_cusum);
  RUN_TEST(test_missing_sigma_only_drops_its_own_channel);
  RUN_TEST(test_non_finite_detection_values_do_not_break_the_document);
  RUN_TEST(test_data_pairs_measured_and_predicted_from_the_same_reply);
  RUN_TEST(test_data_without_reply_still_reports_the_link);
  RUN_TEST(test_data_reports_age_and_rtt_sample_count);
  RUN_TEST(test_large_finite_values_keep_data_and_link_readable);
  RUN_TEST(test_overflow_in_reconstructed_measurement_keeps_link_readable);
  RUN_TEST(test_non_finite_reply_is_reported_as_no_reply);
  RUN_TEST(test_data_fits_its_buffer_at_the_extremes);
  RUN_TEST(test_data_refuses_short_buffer);
  return UNITY_END();
}
