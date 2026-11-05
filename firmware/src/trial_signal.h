// Sinal do ensaio de identificação (tarefa 3.1, spec §7). Nenhuma alocação.
// O relógio continua sendo o da planta: iniciar/cancelar não reinicia a run.
#ifndef TRIAL_SIGNAL_H_
#define TRIAL_SIGNAL_H_

#include <stdint.h>

#include "plant.h"

namespace trial_signal {

enum class Stage { kNormal, kBaseline, kStep, kPrbs };

// Sete tau_o deixam <0.05 K do transitório nominal do óleo. O patamar baixo
// permite começar também com a planta já rodando, sem supor equilíbrio.
constexpr double kSettlingS = 7.0 * kPlantNominal.tau_o_s;
constexpr double kPrbsStartS = 2.0 * kSettlingS;
constexpr double kPrbsDurationS = 6.0 * 3600.0;
// 5 min excita a dinâmica do enrolamento (tau_w = 7 min); o degrau longo
// identifica a dinâmica lenta do óleo (tau_o = 150 min).
constexpr double kBitPeriodS = 300.0;
constexpr double kDurationS = kPrbsStartS + kPrbsDurationS;
constexpr uint16_t kDefaultSeed = 0xACE1;
constexpr double kSamplePeriodS = kPlantDtS * kPlantTimeCompression;
static_assert(kSettlingS == static_cast<uint32_t>(kSettlingS / kSamplePeriodS) * kSamplePeriodS,
              "trial transitions must align with sample boundaries");

class Profile {
 public:
  // Início/cancelamento só na grade de amostragem, antes de SubmitSample:
  // cada intervalo reportado deve ter carga constante ou perfil diário.
  // Recusa tempo inválido, seed zero e sobreposição; mantém o ensaio atual.
  // Não reinicia no mesmo instante do fim: preserva o metadado do intervalo.
  [[nodiscard]] bool start(double t_s, uint16_t seed = kDefaultSeed);
  [[nodiscard]] bool cancel(double t_s);
  Stage stage(double t_s) const;
  // Metadado do intervalo que terminou em t, incluindo início e fim do
  // ensaio. False no perfil diário sem transição; out fica inalterado.
  bool interval_end_load(double t_s, double& out) const;

  // Mesma entrada para integrar a planta e serializar I_load. Fora da janela
  // de ensaio devolve o perfil diário no tempo absoluto atual, sem rebobiná-lo.
  float KAt(double t_s) const;

 private:
  double start_s_ = -1.0;
  double end_s_ = -1.0;
  uint16_t seed_ = kDefaultSeed;
};

}  // namespace trial_signal
#endif  // TRIAL_SIGNAL_H_
