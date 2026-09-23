// Validação numérica da planta térmica (plant.cpp) no host.
//
// A planta é linear nos estados, então tanto o regime permanente quanto a
// resposta ao degrau têm solução fechada: o teste compara o RK4 contra a física
// exata, não contra um valor capturado de uma execução anterior.
#include <math.h>
#include <unity.h>

#include "plant.h"

namespace {

constexpr double kAmbK = 298.15;  // 25 °C

// Erro de truncamento do RK4 com dt = 1 s é O((dt/τ_w)^5) por passo — muito
// abaixo disto. A tolerância cobre só o arredondamento acumulado.
constexpr double kExactTolK = 1e-9;

// Convergência a partir de fora do equilíbrio: 20·τ_o deixa e^-20 ≈ 2e-9 do
// transitório inicial, que tem no máximo ~80 K.
constexpr double kSteadyTolK = 1e-5;

PlantInput Input(double k_load) { return PlantInput{k_load, kAmbK}; }

void Run(const PlantInput& u, uint32_t steps) {
  for (uint32_t i = 0; i < steps; ++i) plant_step(kPlantNominal, u, kPlantDtS);
}

}  // namespace

void setUp() {}
void tearDown() {}

// A placa da unidade de referência: em K = 1 e 25 °C de ambiente, 80 °C de óleo
// e 103 °C de hotspot (spec §4).
void test_nameplate_steady_state() {
  plant_reset(kPlantNominal, Input(1.0));
  const PlantState& s = plant_state();
  TEST_ASSERT_DOUBLE_WITHIN(kExactTolK, kAmbK + 55.0, s.theta_oil_k);
  TEST_ASSERT_DOUBLE_WITHIN(kExactTolK, kAmbK + 78.0, plant_theta_hotspot_k(s));
}

// plant_reset promete partir do equilíbrio: sob a mesma entrada, o RK4 não pode
// sair do lugar, senão a identificação da fase 3 veria um transitório espúrio.
void test_reset_is_fixed_point() {
  const PlantInput u = Input(0.8);
  plant_reset(kPlantNominal, u);
  const PlantState before = plant_state();
  Run(u, 3600);
  const PlantState& after = plant_state();
  TEST_ASSERT_DOUBLE_WITHIN(kExactTolK, before.theta_oil_k, after.theta_oil_k);
  TEST_ASSERT_DOUBLE_WITHIN(kExactTolK, before.dtheta_h_k, after.dtheta_h_k);
  TEST_ASSERT_DOUBLE_WITHIN(0.0, 3600.0, after.t_sim_s);
}

// Partindo do vazio, a integração converge para o valor analítico
// Δθ_or·[(1+R·K²)/(1+R)]^x e Δθ_hr·K^y em toda a faixa de K da spec.
void test_converges_to_analytic_steady_state() {
  const double loads[] = {0.0, 0.3, 0.6, 0.8, 1.0, 1.2, 1.5};
  const uint32_t steps = static_cast<uint32_t>(20.0 * kPlantNominal.tau_o_s / kPlantDtS);
  for (double k : loads) {
    plant_reset(kPlantNominal, Input(0.0));
    Run(Input(k), steps);
    const PlantState& s = plant_state();
    const double oil =
        kAmbK + kPlantNominal.dtheta_or_k *
                    pow((1.0 + kPlantNominal.r_ratio * k * k) / (1.0 + kPlantNominal.r_ratio),
                        kPlantNominal.x_exp);
    const double hot = oil + kPlantNominal.dtheta_hr_k * pow(k, kPlantNominal.y_exp);
    TEST_ASSERT_DOUBLE_WITHIN(kSteadyTolK, oil, s.theta_oil_k);
    TEST_ASSERT_DOUBLE_WITHIN(kSteadyTolK, hot, plant_theta_hotspot_k(s));
  }
}

// Degrau de carga 0 → 1: cada estado é um primeiro-ordem desacoplado, então
// x(t) = x_ss + (x_0 - x_ss)·e^(-t/τ). Checa o transitório, não só o destino —
// um erro de peso nos estágios do RK4 ainda convergiria para o valor certo.
void test_step_response_matches_closed_form() {
  const PlantParams& p = kPlantNominal;
  plant_reset(p, Input(0.0));
  const double oil0 = plant_state().theta_oil_k;
  const double dh0 = plant_state().dtheta_h_k;
  const double oil_ss = kAmbK + plant_steady_dtheta_oil_k(p, 1.0);
  const double dh_ss = plant_steady_dtheta_h_k(p, 1.0);

  // Amostra no meio do transitório de cada estado (τ_w ≪ τ_o).
  const uint32_t checkpoints[] = {60, 420, 1800, 9000, 27000};
  uint32_t t = 0;
  for (uint32_t cp : checkpoints) {
    Run(Input(1.0), cp - t);
    t = cp;
    const double t_s = static_cast<double>(t) * kPlantDtS;
    const PlantState& s = plant_state();
    TEST_ASSERT_DOUBLE_WITHIN(kExactTolK, oil_ss + (oil0 - oil_ss) * exp(-t_s / p.tau_o_s),
                              s.theta_oil_k);
    TEST_ASSERT_DOUBLE_WITHIN(kExactTolK, dh_ss + (dh0 - dh_ss) * exp(-t_s / p.tau_w_s),
                              s.dtheta_h_k);
  }
}

// K negativo satura em zero: pow() com base negativa e expoente não inteiro é
// NaN, e um NaN no estado nunca mais sai.
void test_negative_load_saturates_to_zero() {
  TEST_ASSERT_EQUAL_DOUBLE(plant_steady_dtheta_oil_k(kPlantNominal, 0.0),
                           plant_steady_dtheta_oil_k(kPlantNominal, -0.5));
  TEST_ASSERT_EQUAL_DOUBLE(plant_steady_dtheta_h_k(kPlantNominal, 0.0),
                           plant_steady_dtheta_h_k(kPlantNominal, -0.5));

  plant_reset(kPlantNominal, Input(1.0));
  Run(Input(-0.5), 3600);
  const PlantState& s = plant_state();
  TEST_ASSERT_TRUE(isfinite(s.theta_oil_k));
  TEST_ASSERT_TRUE(isfinite(s.dtheta_h_k));
  TEST_ASSERT_TRUE(s.dtheta_h_k >= 0.0);
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_nameplate_steady_state);
  RUN_TEST(test_reset_is_fixed_point);
  RUN_TEST(test_converges_to_analytic_steady_state);
  RUN_TEST(test_step_response_matches_closed_form);
  RUN_TEST(test_negative_load_saturates_to_zero);
  return UNITY_END();
}
