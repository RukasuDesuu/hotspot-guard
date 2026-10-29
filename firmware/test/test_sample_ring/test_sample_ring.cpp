// Testes do buffer circular offline (sample_ring.cpp) no host.
//
// O cenário da DoD da issue #5 — WiFi fora por 60 s e de volta — é reproduzido
// aqui sem rede: 60 pushes sem nenhum pop, depois drenagem. O que se verifica é
// o que o backend enxergaria: nenhuma amostra faltando e todas em ordem.
#include <unity.h>

#include "sample_ring.h"

namespace {

TwinSample SampleAt(double t) { return TwinSample{t, 0.8, 298.15, 340.0, 360.0}; }

// Drena tudo com peek + pop_if e confere que os tempos saem consecutivos a
// partir de `first_t`. Testa só o buffer: a política que o SenderTask aplica
// depois de cada POST é twin_drain_step, coberta em test_twin_drain.
void AssertDrainsInOrder(SampleRing& ring, double first_t, size_t expected) {
  TwinSample s;
  uint32_t seq = 0;
  size_t n = 0;
  while (ring.peek(s, seq)) {
    TEST_ASSERT_EQUAL_DOUBLE(first_t + static_cast<double>(n), s.t_sim_s);
    TEST_ASSERT_TRUE(ring.pop_if(seq));
    ++n;
  }
  TEST_ASSERT_EQUAL(expected, n);
  TEST_ASSERT_TRUE(ring.empty());
}

}  // namespace

void setUp() {}
void tearDown() {}

void test_empty_ring() {
  SampleRing ring;
  TwinSample s;
  uint32_t seq = 0;
  TEST_ASSERT_TRUE(ring.empty());
  TEST_ASSERT_FALSE(ring.peek(s, seq));
  TEST_ASSERT_FALSE(ring.pop_if(0));
}

void test_sixty_second_outage_drains_whole_backlog_in_order() {
  static SampleRing ring;
  for (int t = 0; t < 60; ++t) {
    TEST_ASSERT_TRUE(ring.push(SampleAt(t)));
  }
  TEST_ASSERT_EQUAL(60, ring.size());
  TEST_ASSERT_EQUAL_UINT32(0, ring.dropped());
  AssertDrainsInOrder(ring, 0.0, 60);
}

void test_overflow_drops_oldest_and_counts() {
  static SampleRing ring;
  const size_t extra = 25;
  for (size_t t = 0; t < kSampleRingCapacity + extra; ++t) {
    const bool kept = ring.push(SampleAt(static_cast<double>(t)));
    TEST_ASSERT_EQUAL(t < kSampleRingCapacity, kept);
  }
  TEST_ASSERT_EQUAL(kSampleRingCapacity, ring.size());
  TEST_ASSERT_EQUAL_UINT32(extra, ring.dropped());
  AssertDrainsInOrder(ring, static_cast<double>(extra), kSampleRingCapacity);
}

void test_pop_if_ignores_sample_dropped_while_in_flight() {
  static SampleRing ring;
  for (size_t t = 0; t < kSampleRingCapacity; ++t) {
    ring.push(SampleAt(static_cast<double>(t)));
  }
  TwinSample in_flight;
  uint32_t seq = 0;
  TEST_ASSERT_TRUE(ring.peek(in_flight, seq));
  // Durante o POST da amostra t=0, chega t=300 com o buffer cheio: t=0 sai por
  // overflow. O pop_if do envio não pode levar t=1 junto.
  ring.push(SampleAt(static_cast<double>(kSampleRingCapacity)));
  TEST_ASSERT_FALSE(ring.pop_if(seq));
  TwinSample head;
  uint32_t head_seq = 0;
  TEST_ASSERT_TRUE(ring.peek(head, head_seq));
  TEST_ASSERT_EQUAL_DOUBLE(1.0, head.t_sim_s);
}

void test_interleaved_push_pop_wraps_around() {
  static SampleRing ring;
  double next_in = 0.0;
  double next_out = 0.0;
  // Várias voltas no índice circular com ocupação variando.
  for (int round = 0; round < 10; ++round) {
    for (int i = 0; i < 200; ++i) {
      ring.push(SampleAt(next_in++));
    }
    {
      // A partir da 7ª volta o buffer transborda e as mais antigas saem pelo
      // início: a cabeça é a referência de onde a sequência continua.
      TwinSample s;
      uint32_t seq = 0;
      ring.peek(s, seq);
      next_out = s.t_sim_s;
    }
    for (int i = 0; i < 180; ++i) {
      TwinSample s;
      uint32_t seq = 0;
      TEST_ASSERT_TRUE(ring.peek(s, seq));
      TEST_ASSERT_EQUAL_DOUBLE(next_out, s.t_sim_s);
      TEST_ASSERT_TRUE(ring.pop_if(seq));
      next_out += 1.0;
    }
  }
  TEST_ASSERT_EQUAL(next_in - next_out, static_cast<double>(ring.size()));
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_empty_ring);
  RUN_TEST(test_sixty_second_outage_drains_whole_backlog_in_order);
  RUN_TEST(test_overflow_drops_oldest_and_counts);
  RUN_TEST(test_pop_if_ignores_sample_dropped_while_in_flight);
  RUN_TEST(test_interleaved_push_pop_wraps_around);
  return UNITY_END();
}
