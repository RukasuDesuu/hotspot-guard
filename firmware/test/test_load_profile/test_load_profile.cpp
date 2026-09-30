// Testes de firmware/src/load_profile.cpp — rodam sob `pio test -e native`,
// sem hardware. Cobrem exatamente os pontos discutidos na revisão do PR: a
// continuidade na virada do dia, o wrap de t_s negativo/multi-dia, e a
// precisão de KAt para um t_s que acumula por muito tempo (o motivo de
// KAt agora receber `double`, não `float` — ver o header do módulo).
#include <math.h>
#include <unity.h>

#include "load_profile.h"

using load_profile::KAt;
using load_profile::kDayLengthS;

void setUp() {}
void tearDown() {}

void test_day_wrap_continuity() {
  // t = 24h e t = 0h são o mesmo instante do ciclo diário.
  TEST_ASSERT_FLOAT_WITHIN(1e-4f, KAt(0.0), KAt(static_cast<double>(kDayLengthS)));
}

void test_negative_time_wraps_to_previous_day() {
  // t = -1s é o último segundo do dia anterior.
  TEST_ASSERT_FLOAT_WITHIN(1e-4f, KAt(kDayLengthS - 1.0), KAt(-1.0));
}

void test_multi_day_periodicity() {
  const double three_days_later = 3.0 * kDayLengthS + 100.0;
  TEST_ASSERT_FLOAT_WITHIN(1e-4f, KAt(100.0), KAt(three_days_later));
}

void test_known_peak_near_19h() {
  // Âncora do gerador: pico às 19h com K = 1.0 (ver gen_load_profile.py).
  TEST_ASSERT_FLOAT_WITHIN(0.01f, 1.0f, KAt(19.0 * 3600.0));
}

void test_known_trough_near_4h() {
  // Âncora do gerador: mínimo às 4h com K = 0.41.
  TEST_ASSERT_FLOAT_WITHIN(0.02f, 0.41f, KAt(4.0 * 3600.0));
}

void test_long_uptime_precision() {
  // Regressao do achado de revisao: com t_s em float32, a fase deriva depois de
  // ~500 dias simulados de uptime continuo. O instante tem que ficar FORA da
  // virada do dia: 500*86400 = 43200000 e exato em float32 e o fmod da zero,
  // logo um multiplo inteiro de dia passaria igual nos dois caminhos e nao
  // testaria nada. Com o offset de 37.5 s o passo do float32 nessa magnitude
  // (4 s) arredonda a fase para 36.0 s, um erro medido de 3.5e-05 em K; em
  // double a fase sai exata e a diferenca e zero, dai a tolerancia apertada.
  const double offset_s = 37.5;
  const double far_future = 500.0 * kDayLengthS + offset_s;
  TEST_ASSERT_FLOAT_WITHIN(1e-6f, KAt(offset_s), KAt(far_future));
}

void test_non_finite_time_returns_zero() {
  // Guarda de NaN/Inf: sem ela o cast de x para uint16_t seria UB. Zero e o
  // valor de retorno escolhido, o mesmo criterio do SafeLoad() em plant.cpp.
  const double inf = HUGE_VAL;
  TEST_ASSERT_EQUAL_FLOAT(0.0f, KAt(inf));
  TEST_ASSERT_EQUAL_FLOAT(0.0f, KAt(-inf));
  TEST_ASSERT_EQUAL_FLOAT(0.0f, KAt(inf - inf));  // NaN sem depender de NAN
}

int main(int /*argc*/, char** /*argv*/) {
  UNITY_BEGIN();
  RUN_TEST(test_day_wrap_continuity);
  RUN_TEST(test_negative_time_wraps_to_previous_day);
  RUN_TEST(test_multi_day_periodicity);
  RUN_TEST(test_known_peak_near_19h);
  RUN_TEST(test_known_trough_near_4h);
  RUN_TEST(test_long_uptime_precision);
  RUN_TEST(test_non_finite_time_returns_zero);
  return UNITY_END();
}
