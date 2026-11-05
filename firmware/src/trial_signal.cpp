#include "trial_signal.h"

#include <math.h>

#include "load_profile.h"

namespace trial_signal {

bool Profile::start(double t_s, uint16_t seed) {
  if (!isfinite(t_s) || t_s < 0.0 || fmod(t_s, kSamplePeriodS) != 0.0 || seed == 0 ||
      (start_s_ >= 0.0 && t_s <= end_s_)) {
    return false;
  }
  start_s_ = t_s;
  end_s_ = t_s + kDurationS;
  seed_ = seed;
  return true;
}

bool Profile::cancel(double t_s) {
  if (!isfinite(t_s) || fmod(t_s, kSamplePeriodS) != 0.0 || stage(t_s) == Stage::kNormal) {
    return false;
  }
  // Mantém o histórico anterior ao cancelamento para o sample na fronteira
  // ainda indicar que o intervalo que acabou usou o sinal mantido.
  end_s_ = t_s;
  return true;
}

Stage Profile::stage(double t_s) const {
  if (!isfinite(t_s) || start_s_ < 0.0 || t_s < start_s_ || t_s >= end_s_) {
    return Stage::kNormal;
  }
  const double elapsed = t_s - start_s_;
  if (elapsed < kSettlingS) return Stage::kBaseline;
  if (elapsed < kPrbsStartS) return Stage::kStep;
  if (elapsed < kDurationS) return Stage::kPrbs;
  return Stage::kNormal;
}

bool Profile::interval_end_load(double t_s, double& out) const {
  const bool was_trial = stage(t_s - kPlantDtS) != Stage::kNormal;
  if (!was_trial && stage(t_s) == Stage::kNormal) return false;
  // O perfil diário é contínuo; os patamares do ensaio são mantidos.
  out = was_trial ? KAt(t_s - kPlantDtS) : load_profile::KAt(t_s);
  return true;
}

float Profile::KAt(double t_s) const {
  switch (stage(t_s)) {
    case Stage::kBaseline:
      return 0.3f;
    case Stage::kStep:
      return 1.0f;
    case Stage::kPrbs: {
      const auto bit = static_cast<uint16_t>((t_s - start_s_ - kPrbsStartS) / kBitPeriodS);
      uint16_t state = seed_;
      // LFSR Galois de 16 bits: x^16+x^14+x^13+x^11+1. Recalcular até o
      // índice (no máximo 71 passos) mantém o sinal independente da ordem e
      // frequência de consultas: integração e telemetria não avançam o PRNG.
      for (uint16_t i = 0; i < bit; ++i) {
        state = static_cast<uint16_t>((state >> 1U) ^ ((state & 1U) ? 0xB400U : 0U));
      }
      return (state & 1U) ? 1.15f : 0.85f;
    }
    case Stage::kNormal:
      return load_profile::KAt(t_s);
  }
  return load_profile::KAt(t_s);
}

}  // namespace trial_signal
