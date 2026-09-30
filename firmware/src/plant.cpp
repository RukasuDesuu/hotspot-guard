#include "plant.h"

#include <math.h>

namespace {

// Termos forçantes das duas EDOs. São função só de (parâmetros, entrada) e a
// entrada é segurada durante o passo, então valem para os quatro estágios do
// RK4: calculá-los uma vez por passo economiza seis das oito chamadas a pow(),
// que são o item caro num MCU sem FPU de precisão dupla.
struct PlantForcing {
  double dtheta_oil_ss;  // Δθ_or·[(1 + R·K²)/(1 + R)]^x
  double dtheta_h_ss;    // Δθ_hr·K^y
};

// Derivadas do vetor de estado. Não é um PlantState porque não tem tempo: é só o
// campo vetorial avaliado num ponto.
struct PlantDerivative {
  double dtheta_oil_dt;
  double ddtheta_h_dt;
};

// K^y com base negativa é NaN em pow(), e um NaN aqui envenena o estado para
// sempre. K negativo não tem significado físico — é razão de módulos de corrente
// — então saturar em zero é a resposta correta, não um remendo.
double SafeLoad(double k_load) { return k_load > 0.0 ? k_load : 0.0; }

// Campo vetorial do IEC 60076-7 (spec §4):
//   τ_o·dθ_o/dt  = -(θ_o - θ_a) + Δθ_or·[(1 + R·K²)/(1 + R)]^x
//   τ_w·dΔθ_h/dt = -Δθ_h + Δθ_hr·K^y
PlantDerivative Derivative(const PlantState& s, const PlantParams& p, const PlantInput& u,
                           const PlantForcing& f) {
  PlantDerivative d;
  d.dtheta_oil_dt = (-(s.theta_oil_k - u.theta_amb_k) + f.dtheta_oil_ss) / p.tau_o_s;
  d.ddtheta_h_dt = (-s.dtheta_h_k + f.dtheta_h_ss) / p.tau_w_s;
  return d;
}

// Estado deslocado por h·d, para montar os estágios intermediários do RK4.
// t_sim_s não entra na conta porque o campo vetorial não depende explicitamente
// do tempo: toda a dependência temporal está na entrada, congelada no passo.
PlantState Shift(const PlantState& s, const PlantDerivative& d, double h) {
  PlantState out = s;
  out.theta_oil_k = s.theta_oil_k + h * d.dtheta_oil_dt;
  out.dtheta_h_k = s.dtheta_h_k + h * d.ddtheta_h_dt;
  return out;
}

// Estado da planta em memória estática: zero alocação dinâmica em runtime, como
// o plano exige do firmware. Inicializado a 25 °C e a vazio para que uma chamada
// a plant_state() antes de plant_reset() devolva algo fisicamente plausível em
// vez de lixo.
PlantState g_state = {298.15, 0.0, 0.0};

}  // namespace

double plant_steady_dtheta_oil_k(const PlantParams& p, double k_load) {
  const double k = SafeLoad(k_load);
  const double loss_ratio = (1.0 + p.r_ratio * k * k) / (1.0 + p.r_ratio);
  return p.dtheta_or_k * pow(loss_ratio, p.x_exp);
}

double plant_steady_dtheta_h_k(const PlantParams& p, double k_load) {
  return p.dtheta_hr_k * pow(SafeLoad(k_load), p.y_exp);
}

void plant_reset(const PlantParams& p, const PlantInput& u) {
  g_state.theta_oil_k = u.theta_amb_k + plant_steady_dtheta_oil_k(p, u.k_load);
  g_state.dtheta_h_k = plant_steady_dtheta_h_k(p, u.k_load);
  g_state.t_sim_s = 0.0;
}

const PlantState& plant_step(const PlantParams& p, const PlantInput& u, double dt_s) {
  const PlantForcing f = {plant_steady_dtheta_oil_k(p, u.k_load),
                          plant_steady_dtheta_h_k(p, u.k_load)};

  // RK4 clássico. Os quatro estágios compartilham u e f porque a entrada é
  // segurada durante o passo; se um dia ela passar a ser interpolada dentro do
  // passo, k2/k3 precisam de u(t + dt/2) e k4 de u(t + dt), e a forçante volta
  // a ser recalculada por estágio.
  const PlantDerivative k1 = Derivative(g_state, p, u, f);
  const PlantDerivative k2 = Derivative(Shift(g_state, k1, 0.5 * dt_s), p, u, f);
  const PlantDerivative k3 = Derivative(Shift(g_state, k2, 0.5 * dt_s), p, u, f);
  const PlantDerivative k4 = Derivative(Shift(g_state, k3, dt_s), p, u, f);

  const double weight = dt_s / 6.0;
  g_state.theta_oil_k += weight * (k1.dtheta_oil_dt + 2.0 * k2.dtheta_oil_dt +
                                   2.0 * k3.dtheta_oil_dt + k4.dtheta_oil_dt);
  g_state.dtheta_h_k +=
      weight * (k1.ddtheta_h_dt + 2.0 * k2.ddtheta_h_dt + 2.0 * k3.ddtheta_h_dt + k4.ddtheta_h_dt);
  g_state.t_sim_s += dt_s;
  return g_state;
}

const PlantState& plant_state() { return g_state; }

double plant_theta_hotspot_k(const PlantState& s) { return s.theta_oil_k + s.dtheta_h_k; }
