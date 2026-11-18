// Imprime a trajetória da planta simulada, rodando no host.
//
// Fora do build do firmware, como o gen_load_profile.py: o PlatformIO só
// compila src/, e isto é um programa de host. Existe para que o teste do Gate
// 2 → 3 (backend/tests/test_gate_2_3.py, tarefa 2.6) compare o twin contra a
// planta que o ESP32 de fato roda — este arquivo linka plant.cpp,
// load_profile.cpp e trial_signal.cpp, os mesmos .cpp do firmware, em vez de uma segunda
// implementação da EDO em Python. Sem ele, o gate compararia dois
// integradores do modelo do backend e passaria mesmo com os parâmetros da
// planta divergindo dos do twin.
//
// A sequência abaixo é a do loop() do main.cpp: estado inicial em equilíbrio
// para K(0), e por tick kPlantTimeCompression passos de RK4 de kPlantDtS com K
// reamostrado a cada passo, seguidos de uma amostra. A condição inicial sai
// como a primeira amostra, como o main.cpp faz desde o Gate 2 → 3.
//
// Uso:
//     c++ -std=gnu++17 -O2 -I ../src -I ../test/native_stubs \
//         plant_trajectory.cpp ../src/plant.cpp ../src/load_profile.cpp \
//         ../src/trial_signal.cpp -o plant_trajectory
//     ./plant_trajectory <ambiente_K> <duração_s>
//     ./plant_trajectory <ambiente_K> --trial <tau_o_s>
//
// Saída: uma linha CSV por amostra, `t_s,k_load,theta_oil_k,theta_hs_k`, em SI.
// Temperaturas em kelvin: a conversão para °C é do consumidor, como no resto
// do projeto.

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "plant.h"
#include "trial_signal.h"

namespace {

// Mesma função para a integração e para o K publicado na amostra, como no
// main.cpp: o I_load da amostra tem de ser o K que a planta de fato viu.
trial_signal::Profile g_profile;
double LoadAt(double t_sim_s) { return g_profile.KAt(t_sim_s); }

void PrintSample() {
  const PlantState& s = plant_state();
  // %.17g: a trajetória é lida por um teste que compara contra o integrador do
  // backend com tolerância de milikelvin, então o texto não pode ser o que
  // introduz erro. 17 dígitos significativos é o round-trip exato de um double.
  std::printf("%.17g,%.17g,%.17g,%.17g\n", s.t_sim_s, LoadAt(s.t_sim_s), s.theta_oil_k,
              plant_theta_hotspot_k(s));
}

}  // namespace

int main(int argc, char** argv) {
  const bool trial = argc >= 3 && std::strcmp(argv[2], "--trial") == 0;
  if (argc != (trial ? 4 : 3)) {
    std::fprintf(stderr, "uso: %s <ambiente_K> <duracao_s | --trial tau_o_s>\n", argv[0]);
    return 2;
  }
  const double theta_amb_k = std::atof(argv[1]);
  const double duration_s = trial ? trial_signal::kDurationS : std::atof(argv[2]);
  if (!(theta_amb_k > 0.0) || !(duration_s >= 0.0)) {
    std::fprintf(stderr, "ambiente em kelvin e duracao nao-negativa\n");
    return 2;
  }

  PlantParams params = kPlantNominal;
  if (trial) {
    char* end = nullptr;
    params.tau_o_s = std::strtod(argv[3], &end);
    if (*end != '\0' || !std::isfinite(params.tau_o_s) || params.tau_o_s <= 0.0) {
      std::fprintf(stderr, "tau_o_s deve ser positivo e finito\n");
      return 2;
    }
    if (!g_profile.start(0.0)) return 2;
  }
  const PlantInput initial = {LoadAt(0.0), theta_amb_k};
  plant_reset(params, initial);
  PrintSample();

  const double sample_period_s = kPlantDtS * kPlantTimeCompression;
  const long samples = static_cast<long>(duration_s / sample_period_s);
  for (long sample = 0; sample < samples; ++sample) {
    for (uint8_t i = 0; i < kPlantTimeCompression; ++i) {
      const PlantInput u = {LoadAt(plant_state().t_sim_s), theta_amb_k};
      plant_step(params, u, kPlantDtS);
    }
    PrintSample();
  }
  return 0;
}
