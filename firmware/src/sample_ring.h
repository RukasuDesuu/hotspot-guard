// Buffer circular de amostras pendentes de envio ao twin (spec §5, issue #5).
//
// Se o WiFi cai, as amostras se acumulam aqui e são drenadas em ordem quando a
// conexão volta, para que a série do backend não tenha buracos. Cheio, o
// buffer descarta a amostra MAIS ANTIGA: depois de uma queda longa, o estado
// recente da planta vale mais para o detector que o começo da queda.
//
// Não é thread-safe por conta própria — o twin_client serializa o acesso com o
// spinlock dele. Fica sem Arduino.h/FreeRTOS para ser testado no host.
#ifndef SAMPLE_RING_H_
#define SAMPLE_RING_H_

#include <stddef.h>
#include <stdint.h>

#include "twin_wire.h"

// 300 amostras = 5 min de relógio a 1 Hz (5 h simuladas a 60×). A DoD pede
// atravessar uma queda de 60 s sem perda; a folga cobre também o tempo de
// drenagem, durante o qual amostras novas continuam chegando.
constexpr size_t kSampleRingCapacity = 300;

class SampleRing {
 public:
  SampleRing() = default;

  // Enfileira no fim. Com o buffer cheio, descarta a mais antiga e incrementa
  // dropped(). Devolve false quando houve descarte.
  bool push(const TwinSample& s);

  // Copia a mais antiga sem removê-la; `seq` identifica essa amostra para o
  // pop_if(). False se vazio.
  bool peek(TwinSample& out, uint32_t& seq) const;

  // Remove a mais antiga só se ela ainda for `seq`. O envio acontece fora do
  // lock: enquanto o POST está no ar, um push com o buffer cheio pode descartar
  // justamente a amostra em voo, e um pop incondicional apagaria a seguinte,
  // que nunca foi enviada.
  bool pop_if(uint32_t seq);

  size_t size() const { return count_; }
  bool empty() const { return count_ == 0; }
  uint32_t dropped() const { return dropped_; }

 private:
  TwinSample slots_[kSampleRingCapacity] = {};
  size_t head_ = 0;  // Índice da mais antiga
  size_t count_ = 0;
  uint32_t head_seq_ = 0;  // Sequência da amostra em head_
  uint32_t dropped_ = 0;
};

#endif  // SAMPLE_RING_H_
