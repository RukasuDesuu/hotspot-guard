// Injeção de falha na planta (tarefa 4.5, spec §5 e §9).
//
// Duas coisas vivem aqui, e de propósito no mesmo lugar:
//
//  1. *O que* cada falha da suíte faz à planta — a tabela `effect_of`, que é a
//     tradução literal da tabela da spec §9 (F-001 multiplica τ_o por 1.4,
//     F-002 multiplica Δθ_or por 1.15, F-003 soma deriva a Δθ_or, F-004 põe
//     bias no sensor de hotspot, F-005 multiplica a carga) e as duas funções
//     que a aplicam, `params_at` e `load_scale`.
//  2. *Quando* ela entra: o `Controller`, pedido pela task HTTP de
//     `POST /fault/inject` e aplicado pelo loop da planta na fronteira de 60 s,
//     como o `trial_control` faz com o ensaio. Assim nenhum intervalo
//     reportado ao twin mistura duas plantas, e a rede nunca entra no RK4.
//
// A degradação fica aqui, e não no main.cpp nem numa segunda EDO, porque o
// harness de host `tools/plant_trajectory.cpp --fault` — que é a planta vista
// pelas baterias do backend (tarefas 4.3 e 4.4) — linka este mesmo arquivo. Se
// a tabela ou a aritmética da deriva divergirem, a bateria mede uma planta que
// o ESP32 não roda, que é exatamente o que o Gate 2 → 3 existe para impedir.
//
// Sem Arduino.h nem FreeRTOS, para rodar no ambiente `native`; a trava entre a
// task HTTP e o loop fica em dashboard.cpp, como no ensaio.
//
// Unidades SI: kelvin e segundos.
#ifndef FAULT_INJECT_H_
#define FAULT_INJECT_H_

#include <math.h>
#include <stddef.h>
#include <stdint.h>

#include "plant.h"

namespace fault_inject {

// Whitelist de tipos injetáveis (DoD da 4.5). O enum *é* a whitelist: não há
// caminho que aceite multiplicadores arbitrários vindos da rede, só um dos
// identificadores da spec §9. Um corpo com números soltos degradaria a planta
// de um jeito que nenhum cenário da suíte descreve, e o resíduo medido deixaria
// de ser comparável com `docs/validation/`.
enum class Type : uint8_t {
  kNone,             // Planta nominal (também é o pedido que limpa a falha)
  kFanFailure,       // F-001 — ventilador queimado
  kRadiatorFouling,  // F-002 — radiador parcialmente obstruído
  kOilAging,         // F-003 — envelhecimento do óleo
  kHotspotBias,      // F-004 — bias no sensor de hotspot
  kCyclicOverload,   // F-005 — sobrecarga cíclica
};

// Degradação ativa. É um struct de valores, e não um ponteiro para o
// Controller, para o loop da planta poder ler uma cópia imutável sem entrar na
// seção crítica a cada passo de RK4 (60 por tick).
//
// `since_s` em HUGE_VAL significa "nenhuma falha": toda consulta compara
// `t_s >= since_s`, então um tempo simulado qualquer cai no caso nominal sem
// precisar de uma flag separada que pudesse discordar dos multiplicadores.
struct Effect {
  double since_s;
  double mul_tau_o;
  double mul_dtheta_or;
  double mul_dtheta_hr;
  double drift_dtheta_or_k_per_day;
  double k_scale;
  // F-004 não é uma falha da planta: a EDO continua nominal e o que mente é o
  // sensor. Por isso o bias sai daqui para sensors::SensorArray::setBias, e não
  // para params_at — é a diferença que o ramo `sensor_bias` da árvore de
  // diagnóstico (tarefa 4.4) procura no resíduo.
  float bias_hotspot_k;
};

// Planta nominal.
constexpr Effect kNoFault = {HUGE_VAL, 1.0, 1.0, 1.0, 0.0, 1.0, 0.0f};

// A degradação em si é inline, e não em fault_inject.cpp, porque o harness de
// host `tools/plant_trajectory.cpp` precisa dela e não tem ArduinoJson no
// caminho de include — o .cpp tem (parse e serialização do endpoint). É o que
// permite ao harness usar esta aritmética em vez de uma cópia dela.

// Efeito de cada tipo da whitelist, com `since_s` ainda em HUGE_VAL: quem
// ativa é o Controller, que conhece o instante. Para kNone devolve kNoFault.
inline Effect effect_of(Type type) {
  Effect e = kNoFault;
  switch (type) {
    case Type::kNone:
      break;
    case Type::kFanFailure:
      e.mul_tau_o = 1.4;  // F-001: τ_o × 1.4
      break;
    case Type::kRadiatorFouling:
      e.mul_dtheta_or = 1.15;  // F-002: Δθ_or × 1.15
      break;
    case Type::kOilAging:
      e.drift_dtheta_or_k_per_day = 0.02;  // F-003: Δθ_or +0.02 K/dia
      break;
    case Type::kHotspotBias:
      e.bias_hotspot_k = 2.0f;  // F-004: +2 K constante no hotspot
      break;
    case Type::kCyclicOverload:
      e.k_scale = 1.3;  // F-005: K_pico 1.0 → 1.3
      break;
  }
  return e;
}

// Parâmetros da planta no instante `t_s`. Antes de `since_s` são os nominais.
inline PlantParams params_at(const PlantParams& nominal, const Effect& effect, double t_s) {
  // Comparação negada para que um t_s NaN caia no caso nominal em vez de
  // degradar a planta com uma condição indefinida.
  if (!(t_s >= effect.since_s)) return nominal;
  PlantParams degraded = nominal;
  degraded.tau_o_s *= effect.mul_tau_o;
  degraded.dtheta_hr_k *= effect.mul_dtheta_hr;
  // A deriva da F-003 conta do instante da injeção, não do boot: é o que faz a
  // falha ser "lenta a partir de quando foi injetada", e o que a bateria do
  // backend reproduz ao gerar a trajetória.
  degraded.dtheta_or_k = nominal.dtheta_or_k * effect.mul_dtheta_or +
                         effect.drift_dtheta_or_k_per_day * (t_s - effect.since_s) / 86400.0;
  return degraded;
}

// Fator que multiplica o K do perfil diário em `t_s` (1.0 fora da falha).
//
// A escala entra na integração *e* na amostra publicada: sob F-005 a planta de
// fato puxa 1.3 e reporta 1.3, senão o twin receberia uma carga que não é a que
// gerou a temperatura e o resíduo mediria o erro do relato, não a sobrecarga.
inline double load_scale(const Effect& effect, double t_s) {
  return t_s >= effect.since_s ? effect.k_scale : 1.0;
}

// Bias do sensor de hotspot em `t_s` (0 fora da falha).
inline float hotspot_bias_k(const Effect& effect, double t_s) {
  return t_s >= effect.since_s ? effect.bias_hotspot_k : 0.0f;
}

// Identificador da spec §9 ("F-001"… "F-005", "none") ↔ tipo. `type_from_id`
// devolve falso para qualquer outro texto: é aqui que a whitelist recusa.
bool type_from_id(const char* id, Type& type);
const char* type_id(Type type);

enum class State : uint8_t {
  kIdle,          // Nenhuma injeção pedida desde o boot
  kPending,       // Aceita; entra no próximo apply()
  kActive,        // Planta degradada
  kClearPending,  // Remoção aceita; vale no próximo apply()
  kCleared,       // Planta de volta ao nominal
};

enum class Reply : uint8_t { kAccepted, kConflict };

struct Status {
  Type type;
  State state;
  double t_s;      // Tempo simulado do último apply(); NAN antes do primeiro
  double since_s;  // Instante da ativação; NAN enquanto não houver
};

class Controller {
 public:
  Controller();

  // Pedido da task HTTP.
  //
  // Repetir o tipo já pedido é aceito sem reiniciar a falha: um cliente que
  // perdeu a resposta reenvia, e reativar deslocaria `since_s` para a frente,
  // o que falsearia o atraso de detecção que o Gate 4 → 5 mede. Trocar de
  // falha com uma ativa é conflito: a suíte da spec §9 injeta uma falha por
  // run, e somar duas produziria um resíduo que nenhum cenário descreve. Para
  // trocar, limpe primeiro com Type::kNone, que é sempre aceito.
  Reply request(Type type);

  // Loop da planta, com `t_s` na grade de amostragem, depois de integrar e
  // antes de montar a amostra. Devolve true quando o efeito mudou neste
  // instante — é o gancho do log de ativação exigido pela DoD, que o chamador
  // emite fora da seção crítica.
  bool apply(double t_s);

  Status status() const { return status_; }
  const Effect& effect() const { return effect_; }

 private:
  Status status_;
  Effect effect_;
};

const char* state_name(State state);

// Verdadeiro enquanto há pedido em andamento: é o que o início de um ensaio de
// identificação consulta para não identificar uma planta degradada.
bool is_busy(State state);

// Autenticação de `POST /fault/inject`, em funções puras aqui e não inline no
// handler, para o `pio test -e native` cobrir as duas regras — o handler, que
// depende de WebServer e FreeRTOS, não roda no host.

// Token do build contra o token do cabeçalho. Um `expected` vazio é "rota
// desligada" e recusa qualquer coisa, inclusive um `received` vazio: é o
// default do firmware, de modo que um build que não configurou token não serve
// injeção de falha.
//
// A comparação é em tempo constante no comprimento do esperado. O comprimento
// do token ainda vaza pelo tempo, e isso é aceito: o que protege a rota é a
// rede (spec §5), e o token só separa um acidente de um pedido deliberado.
bool token_matches(const char* expected, const char* received);

// Verdadeiro para os dois primeiros octetos de um IPv4 de loopback, privado
// (RFC 1918) ou link-local: 127/8, 10/8, 172.16/12, 192.168/16 e 169.254/16.
// É o "restrito à rede local" da #27 em código, e não só no README; a faixa
// link-local cobre o gateway que o Wokwi usa. Dois octetos bastam porque
// nenhuma dessas faixas é mais estreita que /16.
bool is_local_ipv4(uint8_t first_octet, uint8_t second_octet);

// Corpo de POST /fault/inject: {"type": "F-001"}. Recusa JSON inválido, campo
// ausente, membro a mais e tipo fora da whitelist.
bool parse_inject(const char* body, size_t len, Type& type);

// JSON de GET /fault e das respostas de /fault/inject. Carrega o efeito inteiro
// porque é ele, e não o nome do tipo, que diz o que a planta está fazendo: é a
// resposta que a suíte da Fase 5 arquiva junto do run. Devolve os bytes
// escritos, ou 0 se não couber.
constexpr size_t kStatusMaxLen = 384;
size_t format_status(const Status& status, const Effect& effect, const char* session_id, char* out,
                     size_t out_len);

}  // namespace fault_inject

#endif  // FAULT_INJECT_H_
