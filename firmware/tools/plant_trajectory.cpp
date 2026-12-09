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
//         ../src/trial_signal.cpp ../src/sensors.cpp -o plant_trajectory
//     ./plant_trajectory <ambiente_K> <duração_s>
//     ./plant_trajectory <ambiente_K> --trial <tau_o_s>
//     ./plant_trajectory <ambiente_K> --trial <tau_o_s> <tau_w_s> <dtheta_or_K> <dtheta_hr_K>
//     <seed>
//     ./plant_trajectory <ambiente_K> --fault <duracao_s> <t_falha_s> <mult_tau_o>
//     <mult_dtheta_or> <mult_dtheta_hr> <deriva_dtheta_or_K_por_dia> <escala_K>
// A forma longa acrescenta oil_meas,hs_meas,I_load_before,theta_amb ao CSV,
// usando os sensores reais; a seed do PRBS permanece kDefaultSeed (não zero).
//
// A forma --fault degrada a planta a partir de <t_falha_s>, que é o que as
// falhas injetáveis da spec §9 fazem: F-001 multiplica τ_o por 1.4, F-002
// multiplica Δθ_or por 1.15, F-003 soma uma deriva lenta a Δθ_or e F-005
// multiplica a carga (a planta de fato puxa 1.3 e reporta 1.3). A injeção vive
// aqui, e não numa segunda EDO em Python, pelo mesmo motivo que o resto do
// arquivo: a bateria de diagnóstico da tarefa 4.4 tem de ver a planta que o
// ESP32 roda. A degradação vem de `../src/fault_inject.h`, o mesmo header do
// endpoint POST /fault/inject da tarefa 4.5: lá a whitelist de tipos fixa os
// números da spec §9, aqui a CLI os recebe soltos, e a aritmética é a mesma.
// O bias de sensor da F-004 não tem forma na CLI porque não é da planta — é
// argumento de PlantRun.measure no backend.
//
// Saída: uma linha CSV por amostra, `t_s,k_load,theta_oil_k,theta_hs_k`, em SI.
// Temperaturas em kelvin: a conversão para °C é do consumidor, como no resto
// do projeto.

#include <cerrno>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "fault_inject.h"
#include "plant.h"
#include "sensors.h"
#include "trial_signal.h"

namespace {

// Mesma função para a integração e para o K publicado na amostra, como no
// main.cpp: o I_load da amostra tem de ser o K que a planta de fato viu.
trial_signal::Profile g_profile;

// Falha injetada, se houver. Fora de --fault, `since_s` é infinito e tanto a
// carga quanto os parâmetros ficam nominais em todo instante.
//
// A degradação em si vem de fault_inject.h, o mesmo header que o endpoint
// POST /fault/inject do firmware usa: aqui a CLI escolhe números arbitrários e
// lá a whitelist de tipos os escolhe, mas a aritmética que chega na EDO é uma
// só. Uma segunda cópia dela faria a bateria medir uma planta que o ESP32 não
// roda.
fault_inject::Effect g_fault = fault_inject::kNoFault;

double LoadAt(double t_sim_s) {
  const double k = g_profile.KAt(t_sim_s);
  // A escala entra na integração e na amostra publicada, como no main.cpp: o
  // I_load da amostra tem de ser o K que a planta de fato viu.
  return k * fault_inject::load_scale(g_fault, t_sim_s);
}

PlantParams ParamsAt(const PlantParams& nominal, double t_sim_s) {
  return fault_inject::params_at(nominal, g_fault, t_sim_s);
}

void PrintSample(sensors::SensorArray* readings, double theta_amb_k) {
  const PlantState& s = plant_state();
  // %.17g: a trajetória é lida por um teste que compara contra o integrador do
  // backend com tolerância de milikelvin, então o texto não pode ser o que
  // introduz erro. 17 dígitos significativos é o round-trip exato de um double.
  std::printf("%.17g,%.17g,%.17g,%.17g", s.t_sim_s, LoadAt(s.t_sim_s), s.theta_oil_k,
              plant_theta_hotspot_k(s));
  if (readings != nullptr) {
    double before = 0.0;
    if (!g_profile.interval_end_load(s.t_sim_s, before)) std::abort();
    const float oil = readings->read(sensors::kOil, static_cast<float>(s.theta_oil_k));
    const float hs =
        readings->read(sensors::kHotspot, static_cast<float>(plant_theta_hotspot_k(s)));
    std::printf(",%.17g,%.17g,%.17g,%.17g", static_cast<double>(oil), static_cast<double>(hs),
                before, theta_amb_k);
  }
  std::putchar('\n');
}

// O texto inteiro lido como número finito, ou falso. atof devolve 0 para "wrong" e
// para "--fault", o que fazia uma chamada errada imprimir uma amostra nominal
// em t = 0 e sair com 0 — e um teste consumia isso como trajetória com falha.
bool ParseFinite(const char* text, double& out) {
  char* end = nullptr;
  out = std::strtod(text, &end);
  return end != text && *end == '\0' && std::isfinite(out);
}

}  // namespace

int main(int argc, char** argv) {
  const bool trial = argc >= 3 && std::strcmp(argv[2], "--trial") == 0;
  const bool measured = trial && argc == 8;
  // A flag reconhecida decide a forma: `--fault` com argumentos a menos é erro
  // de chamada, não a forma nominal com duração "--fault".
  const bool fault_flag = argc >= 3 && std::strcmp(argv[2], "--fault") == 0;
  const bool fault = fault_flag && argc == 10;
  if ((fault_flag && !fault) || (argc != (trial ? 4 : 3) && !measured && !fault)) {
    std::fprintf(stderr,
                 "uso: %s <ambiente_K> <duracao_s | --trial tau_o_s "
                 "[tau_w_s dtheta_or_K dtheta_hr_K seed] | --fault duracao_s t_falha_s "
                 "mult_tau_o mult_dtheta_or mult_dtheta_hr deriva_dtheta_or_K_dia escala_K>\n",
                 argv[0]);
    return 2;
  }
  double theta_amb_k = 0.0;
  // Em --fault a duração é argv[3]: argv[2] é a própria flag.
  double duration_s = trial_signal::kDurationS;
  if (!ParseFinite(argv[1], theta_amb_k) ||
      (!trial && !ParseFinite(fault ? argv[3] : argv[2], duration_s)) || !(theta_amb_k > 0.0) ||
      !(duration_s >= 0.0)) {
    std::fprintf(stderr, "ambiente em kelvin e duracao nao-negativa\n");
    return 2;
  }

  PlantParams params = kPlantNominal;
  sensors::SensorArray readings;
  if (fault) {
    double* values[] = {&g_fault.since_s,
                        &g_fault.mul_tau_o,
                        &g_fault.mul_dtheta_or,
                        &g_fault.mul_dtheta_hr,
                        &g_fault.drift_dtheta_or_k_per_day,
                        &g_fault.k_scale};
    for (int i = 0; i < 6; ++i) {
      if (!ParseFinite(argv[4 + i], *values[i])) {
        std::fprintf(stderr, "parametros da falha devem ser finitos\n");
        return 2;
      }
    }
    // Um multiplicador nulo ou negativo faria a EDO crescer sem limite ou
    // dividir por zero; é um erro de chamada, não uma falha a simular.
    if (g_fault.since_s < 0.0 || g_fault.mul_tau_o <= 0.0 || g_fault.mul_dtheta_or <= 0.0 ||
        g_fault.mul_dtheta_hr <= 0.0 || g_fault.k_scale <= 0.0) {
      std::fprintf(stderr, "multiplicadores da falha devem ser positivos\n");
      return 2;
    }
  }
  if (trial) {
    double* thermal[] = {&params.tau_o_s, &params.tau_w_s, &params.dtheta_or_k,
                         &params.dtheta_hr_k};
    for (int i = 0; i < (measured ? 4 : 1); ++i) {
      char* end = nullptr;
      *thermal[i] = std::strtod(argv[3 + i], &end);
      if (end == argv[3 + i] || *end != '\0' || !std::isfinite(*thermal[i]) || *thermal[i] <= 0.0) {
        std::fprintf(stderr, "parametros termicos devem ser positivos e finitos\n");
        return 2;
      }
    }
    if (measured) {
      char* end = nullptr;
      errno = 0;
      const auto seed = std::strtoull(argv[7], &end, 10);
      if (end == argv[7] || *end != '\0' || argv[7][0] == '-' || errno == ERANGE) {
        std::fprintf(stderr, "seed deve ser um inteiro uint64\n");
        return 2;
      }
      readings.reseed(seed);
    }
    if (!g_profile.start(0.0)) return 2;
  }
  const PlantInput initial = {LoadAt(0.0), theta_amb_k};
  plant_reset(ParamsAt(params, 0.0), initial);
  PrintSample(measured ? &readings : nullptr, theta_amb_k);

  const double sample_period_s = kPlantDtS * kPlantTimeCompression;
  const long samples = static_cast<long>(duration_s / sample_period_s);
  for (long sample = 0; sample < samples; ++sample) {
    for (uint8_t i = 0; i < kPlantTimeCompression; ++i) {
      const double t_sim_s = plant_state().t_sim_s;
      const PlantInput u = {LoadAt(t_sim_s), theta_amb_k};
      plant_step(ParamsAt(params, t_sim_s), u, kPlantDtS);
    }
    PrintSample(measured ? &readings : nullptr, theta_amb_k);
  }
  return 0;
}
