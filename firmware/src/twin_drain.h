// Política de drenagem do buffer offline (issue #5), separada da task de envio.
//
// A garantia da DoD — "queda de 60 s e volta: backlog inteiro é enviado, em
// ordem" — não vem do SampleRing sozinho, e sim do que a task faz com a cabeça
// depois de cada POST. Essa decisão mora aqui, sem Arduino.h/WiFi/FreeRTOS,
// para ser testada no ambiente native; o SenderTask em twin_client.cpp fica só
// com o acoplamento à rede. Mesmo raciocínio que separou twin_wire do cliente.
#ifndef TWIN_DRAIN_H_
#define TWIN_DRAIN_H_

#include <stddef.h>
#include <stdint.h>

#include "sample_ring.h"

// Resultado de uma rodada de envio (POST + retries) da amostra da cabeça.
enum class TwinOutcome : uint8_t {
  kDelivered,  // 2xx, inclusive com resposta ilegível: o backend aceitou
  kRejected,   // Recusa permanente (4xx, corpo não-finito): reenviar não adianta
  kTransient,  // Rede/servidor fora: a amostra fica na cabeça
};

// O que a task faz em seguida.
enum class TwinDrainAction : uint8_t {
  kNext,     // Segue para a próxima cabeça sem esperar
  kBackoff,  // Espera kOutageBackoffMs antes de tentar a mesma cabeça
};

// Aplica o resultado do envio da amostra `seq` ao buffer. Só remove com
// pop_if(seq): se o buffer transbordou durante o POST, a amostra enviada já
// saiu por overflow e a cabeça atual nunca foi enviada.
TwinDrainAction twin_drain_step(SampleRing& ring, uint32_t seq, TwinOutcome outcome);

// Vigia de backlog persistente.
//
// O buffer só drena porque o envio é mais rápido que a produção: a planta
// submete 1 amostra por segundo de relógio e o envio é sequencial, então a
// condição é round-trip médio por amostra < 1 s — senão o backlog nunca
// esvazia. Perto desse limite o buffer encosta em 300, o twin passa a observar
// a planta com minutos de atraso e o overflow descarta amostras de forma
// contínua, sem nenhum erro de rede para explicar. Este vigia transforma isso
// em uma linha de diagnóstico: avisa uma vez quando o backlog fica acima de
// metade da capacidade por mais de kBacklogWarnAfterMs, e se rearma quando ele
// volta para baixo da metade.
constexpr size_t kBacklogWarnThreshold = kSampleRingCapacity / 2;
constexpr uint32_t kBacklogWarnAfterMs = 60000;

class BacklogWatch {
 public:
  // Devolve true exatamente na chamada em que o aviso deve ser emitido.
  bool update(size_t backlog, uint32_t now_ms);

 private:
  bool high_ = false;
  bool warned_ = false;
  uint32_t high_since_ms_ = 0;
};

#endif  // TWIN_DRAIN_H_
