// Testes da política de drenagem (twin_drain.cpp) no host.
//
// Exercitam a mesma função que o SenderTask chama depois de cada POST, então a
// DoD da issue #5 ("queda de 60 s e volta: backlog inteiro enviado, em ordem")
// fica protegida aqui: trocar o pop_if por um pop incondicional, ou manter a
// cabeça depois de uma entrega, quebra estes testes.
#include <unity.h>

#include "twin_drain.h"

namespace {

TwinSample SampleAt(double t) { return TwinSample{t, 0.8, 298.15, 340.0, 360.0}; }

// Um "backend" que registra o t de cada amostra entregue, na ordem.
struct FakeBackend {
  double received[2 * kSampleRingCapacity];
  size_t n = 0;
};

// Uma iteração do SenderTask: peek da cabeça, envio com o resultado dado,
// twin_drain_step. Devolve false se o buffer estava vazio.
bool Iterate(SampleRing& ring, FakeBackend& be, TwinOutcome outcome, TwinDrainAction* action) {
  TwinSample s;
  uint32_t seq = 0;
  if (!ring.peek(s, seq)) {
    return false;
  }
  if (outcome == TwinOutcome::kDelivered) {
    be.received[be.n++] = s.t_sim_s;
  }
  *action = twin_drain_step(ring, seq, outcome);
  return true;
}

}  // namespace

void setUp() {}
void tearDown() {}

void test_transient_keeps_head_and_backs_off() {
  static SampleRing ring;
  ring.push(SampleAt(0.0));
  TwinSample s;
  uint32_t seq = 0;
  ring.peek(s, seq);
  TEST_ASSERT_EQUAL(TwinDrainAction::kBackoff, twin_drain_step(ring, seq, TwinOutcome::kTransient));
  TEST_ASSERT_EQUAL(1, ring.size());
}

void test_delivered_and_rejected_pop_head() {
  static SampleRing ring;
  ring.push(SampleAt(0.0));
  ring.push(SampleAt(60.0));
  TwinSample s;
  uint32_t seq = 0;
  ring.peek(s, seq);
  TEST_ASSERT_EQUAL(TwinDrainAction::kNext, twin_drain_step(ring, seq, TwinOutcome::kDelivered));
  ring.peek(s, seq);
  TEST_ASSERT_EQUAL_DOUBLE(60.0, s.t_sim_s);
  TEST_ASSERT_EQUAL(TwinDrainAction::kNext, twin_drain_step(ring, seq, TwinOutcome::kRejected));
  TEST_ASSERT_TRUE(ring.empty());
}

// DoD da #5: 60 s sem rede (cada rodada transitória), depois a rede volta.
// O backend tem de receber tudo, em ordem, sem buraco nem duplicata.
void test_sixty_second_outage_then_recovery_delivers_all_in_order() {
  static SampleRing ring;
  static FakeBackend be;
  TwinDrainAction action = TwinDrainAction::kNext;
  double t = 0.0;
  for (int tick = 0; tick < 60; ++tick) {
    ring.push(SampleAt(t));
    t += 60.0;
    TEST_ASSERT_TRUE(Iterate(ring, be, TwinOutcome::kTransient, &action));
    TEST_ASSERT_EQUAL(TwinDrainAction::kBackoff, action);
  }
  TEST_ASSERT_EQUAL(0, be.n);
  TEST_ASSERT_EQUAL(60, ring.size());
  // Rede de volta: a planta continua produzindo 1 amostra por tick enquanto o
  // envio drena várias por tick (round-trip << 1 s).
  for (int tick = 0; tick < 60 && !ring.empty(); ++tick) {
    ring.push(SampleAt(t));
    t += 60.0;
    for (int k = 0; k < 5; ++k) {
      if (!Iterate(ring, be, TwinOutcome::kDelivered, &action)) {
        break;
      }
    }
  }
  TEST_ASSERT_TRUE(ring.empty());
  TEST_ASSERT_EQUAL_UINT32(0, ring.dropped());
  for (size_t i = 0; i < be.n; ++i) {
    TEST_ASSERT_EQUAL_DOUBLE(60.0 * static_cast<double>(i), be.received[i]);
  }
  TEST_ASSERT_EQUAL_DOUBLE(t - 60.0, be.received[be.n - 1]);
}

// Overflow com POST em voo: a cabeça enviada sai por overflow antes da
// resposta. O drain não pode remover a seguinte, que nunca foi enviada.
void test_overflow_during_post_does_not_skip_next_sample() {
  static SampleRing ring;
  for (size_t i = 0; i < kSampleRingCapacity; ++i) {
    ring.push(SampleAt(static_cast<double>(i)));
  }
  TwinSample in_flight;
  uint32_t seq = 0;
  ring.peek(in_flight, seq);
  ring.push(SampleAt(static_cast<double>(kSampleRingCapacity)));
  twin_drain_step(ring, seq, TwinOutcome::kDelivered);
  TEST_ASSERT_EQUAL(kSampleRingCapacity, ring.size());
  TwinSample head;
  ring.peek(head, seq);
  TEST_ASSERT_EQUAL_DOUBLE(1.0, head.t_sim_s);
}

void test_backlog_watch_warns_once_after_sustained_high() {
  BacklogWatch w;
  const size_t high = kBacklogWarnThreshold + 1;
  TEST_ASSERT_FALSE(w.update(high, 1000));
  TEST_ASSERT_FALSE(w.update(high, 1000 + kBacklogWarnAfterMs - 1));
  TEST_ASSERT_TRUE(w.update(high, 1000 + kBacklogWarnAfterMs));
  TEST_ASSERT_FALSE(w.update(high, 1000 + 3 * kBacklogWarnAfterMs));
  // Abaixo da metade rearma; um pico curto depois não avisa.
  TEST_ASSERT_FALSE(w.update(kBacklogWarnThreshold, 500000));
  TEST_ASSERT_FALSE(w.update(high, 510000));
  TEST_ASSERT_FALSE(w.update(kBacklogWarnThreshold - 10, 520000));
  TEST_ASSERT_FALSE(w.update(high, 530000 + kBacklogWarnAfterMs - 1));
  // O episódio que começou acima completa a janela: o rearme zerou o aviso.
  TEST_ASSERT_FALSE(w.update(high, 530000 + 2 * kBacklogWarnAfterMs - 2));
  TEST_ASSERT_TRUE(w.update(high, 530000 + 2 * kBacklogWarnAfterMs - 1));
}

void test_backlog_watch_survives_millis_wrap() {
  BacklogWatch w;
  const size_t high = kBacklogWarnThreshold + 1;
  const uint32_t start = 0xFFFFFFFFu - 1000u;
  TEST_ASSERT_FALSE(w.update(high, start));
  TEST_ASSERT_TRUE(w.update(high, start + kBacklogWarnAfterMs));  // Já depois do wrap
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_transient_keeps_head_and_backs_off);
  RUN_TEST(test_delivered_and_rejected_pop_head);
  RUN_TEST(test_sixty_second_outage_then_recovery_delivers_all_in_order);
  RUN_TEST(test_overflow_during_post_does_not_skip_next_sample);
  RUN_TEST(test_backlog_watch_warns_once_after_sustained_high);
  RUN_TEST(test_backlog_watch_survives_millis_wrap);
  return UNITY_END();
}
