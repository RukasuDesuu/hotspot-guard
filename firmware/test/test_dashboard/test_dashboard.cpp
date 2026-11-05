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

const TwinReply kReply = {67.9, 83.7, 0.5, -0.25, 2.1, 0.0, 0.0142, "none", ""};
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

void test_page_polls_data_every_2_s() {
  TEST_ASSERT_NOT_NULL(strstr(kDashboardPage, "fetch('/data'"));
  TEST_ASSERT_NOT_NULL(strstr(kDashboardPage, "PERIOD=2000"));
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
  TwinReply r = {-1234.567, 9999.999, -999.999, 999.999, 0, 0, 0, "none", ""};
  TwinClientStats link = kLink;
  link.sent_ok = link.backlog = link.rtt_p50_ms = 4294967295U;
  const size_t n = dashboard_format_data(&r, 3.0e9, link, buf, sizeof(buf), 0);
  TEST_ASSERT_GREATER_THAN(0, n);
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
  RUN_TEST(test_page_polls_data_every_2_s);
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
