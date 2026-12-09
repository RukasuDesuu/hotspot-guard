// Comando do ensaio de identificação vindo do backend (tarefa 3.5, spec §7).
//
// POST /twin/identify no backend chama as rotas /trial do painel local. A task
// HTTP só registra o pedido aqui; quem liga ou cancela o trial_signal::Profile
// é o loop da planta, em apply(), na fronteira de 60 s e antes de
// SubmitSample. Assim nenhum intervalo reportado mistura duas cargas, e a
// rede nunca entra no RK4. Sem Arduino.h nem FreeRTOS, para rodar no `native`;
// a trava entre as duas tasks fica em dashboard.cpp.
#ifndef TRIAL_CONTROL_H_
#define TRIAL_CONTROL_H_

#include <stddef.h>
#include <stdint.h>

#include "trial_signal.h"

namespace trial_control {

enum class State : uint8_t {
  kIdle,           // Nenhum ensaio pedido desde o boot
  kPending,        // Aceito; começa no próximo apply()
  kRunning,        // Perfil de ensaio ativo
  kCancelPending,  // Cancelamento aceito; vale no próximo apply()
  kDone,           // Chegou a t_end: a janela [t_start, t_end] está completa
  kCancelled,
  kRejected,  // O Profile recusou o início (instante inválido)
};

enum class Reply : uint8_t { kAccepted, kConflict };

struct Status {
  uint32_t trial_id;  // 0 = nenhum
  uint16_t seed;
  State state;
  double t_s;        // Tempo simulado do último apply(); NAN antes do primeiro
  double t_start_s;  // NAN até a planta aplicar o início
  double t_end_s;    // Fim previsto, ou instante do cancelamento; NAN antes
};

class Controller {
 public:
  Controller();

  // Pedido da task HTTP. Repetir o pedido do ensaio ativo (mesmo id e seed)
  // é aceito sem reiniciá-lo: o backend reenvia quando perde a resposta.
  // Um id já encerrado é recusado, para um retry atrasado não rodar de novo
  // um ensaio cujo resultado o backend já leu. trial_id e seed não nulos são
  // responsabilidade de quem faz o parse.
  Reply request_start(uint32_t trial_id, uint16_t seed);
  Reply request_cancel(uint32_t trial_id);

  // Loop da planta, com t na grade de amostragem, antes de SubmitSample.
  void apply(double t_s, trial_signal::Profile& profile);

  Status status() const { return status_; }

 private:
  Status status_;
};

const char* state_name(State state);

// Verdadeiro enquanto o ensaio está pedido, rodando ou sendo cancelado. É o
// que a injeção de falha consulta para não degradar a planta no meio de uma
// janela de identificação (tarefa 4.5).
bool is_busy(State state);

// Corpo de POST /trial/start: {"trial_id": 1..2^32-1, "seed": 1..65535}.
// Recusa JSON inválido, campo ausente, fora da faixa ou não inteiro.
bool parse_start(const char* body, size_t len, uint32_t& trial_id, uint16_t& seed);
// Corpo de POST /trial/cancel: {"trial_id": 1..2^32-1}.
bool parse_cancel(const char* body, size_t len, uint32_t& trial_id);

// JSON de GET /trial e das respostas de start/cancel. Os nomes são o contrato
// com PlantStatus em backend/src/twin/identification_trial.py. Devolve os
// bytes escritos, ou 0 se não couber.
constexpr size_t kStatusMaxLen = 256;
size_t format_status(const Status& status, const char* session_id, char* out, size_t out_len);

}  // namespace trial_control

#endif  // TRIAL_CONTROL_H_
