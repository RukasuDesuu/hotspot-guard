// Planta térmica "real" do transformador — modelo IEC 60076-7 (spec §4).
//
// Este é o processo que o twin observa, não o twin. O twin nominal roda no
// backend; aqui a planta é livre para receber injeção de falha e ruído sem que
// o modelo do backend saiba disso.
//
// Unidades SI em todo o módulo: temperatura em kelvin, tempo em segundos. A
// conversão para °C existe só na camada de apresentação (log/dashboard/JSON).
//
// Precisão: `double` em todo o módulo, apesar de o ESP32 só ter FPU de precisão
// simples. Em `float` a integração *empaca* antes do regime permanente: perto do
// equilíbrio o incremento por passo cai para ~1.5e-5 K, abaixo de meio ULP de
// uma temperatura absoluta de ~350 K (ULP = 3.05e-5), e o estado para de andar.
// Medido no host: erro residual de 0.137 K sob K constante — mesma ordem do
// ruído de sensor σ ≈ 0.3 K e do bias de 2 K que o detector precisa separar em
// F-004. Com `double` o mesmo teste fecha em < 1e-5 K. O custo é software float,
// mas são só 60 passos por segundo de relógio.
//
// O módulo não depende de Arduino.h de propósito: assim a mesma tradução das
// EDOs compila no host para validação numérica, sem uma segunda implementação
// que possa divergir da que roda no ESP32.
#ifndef PLANT_H_
#define PLANT_H_

#include <stdint.h>

// Parâmetros do modelo térmico. Valores nominais da unidade de referência de
// 25 MVA ONAN/ONAF (spec §4); ficam num struct, e não em constantes soltas, porque a
// injeção de falha da fase 4 age sobre eles (F-001 multiplica τ_o por 1.4).
struct PlantParams {
  double tau_o_s;      // Constante de tempo do óleo, τ_o
  double tau_w_s;      // Constante de tempo do enrolamento, τ_w
  double dtheta_or_k;  // Elevação nominal do óleo sobre o ambiente, Δθ_or
  double dtheta_hr_k;  // Gradiente hotspot-óleo nominal, Δθ_hr
  double r_ratio;      // Perdas em carga / perdas em vazio, R
  double x_exp;        // Expoente do óleo, x
  double y_exp;        // Expoente do enrolamento, y
};

// Entrada da planta, mantida constante ao longo de um passo (segurador de ordem
// zero). Amostrar a entrada a cada passo de 1 s simulado é mais fino que a
// resolução de 1 min do perfil de carga embarcado, então o ZOH não é a fonte de
// erro dominante.
struct PlantInput {
  double k_load;       // K = I/I_r, fator de carga instantâneo (0…1.5)
  double theta_amb_k;  // Temperatura ambiente θ_a
};

// Estado explícito da planta. Duas variáveis de estado: o óleo de topo e o
// gradiente hotspot-óleo (θ_h = θ_o + Δθ_h é derivado, não integrado).
struct PlantState {
  double theta_oil_k;  // θ_o
  double dtheta_h_k;   // Δθ_h
  double t_sim_s;      // Tempo simulado acumulado
};

// Passo fixo do RK4, em segundos SIMULADOS.
//
// Verificação de rigidez exigida pelo risco do plano §5 ("RK4 no ESP32 diverge
// com dt = 1 s"): as duas EDOs são lineares nos estados — K entra só como
// forçante — logo o jacobiano é constante e diagonal, e os autovalores são
// exatamente λ = -1/τ_o e -1/τ_w, independentes do ponto de operação. O mais
// rápido é -1/τ_w = -2.381e-3 s⁻¹, portanto |λ_max·dt| = 2.381e-3 para dt = 1 s
// — quase três ordens de grandeza abaixo do limite de 2 do risco e do limite de
// estabilidade do RK4 no eixo real negativo (≈2.785). Nenhuma falha injetável da
// suíte acelera o sistema (F-001 *aumenta* τ_o, afastando ainda mais do limite),
// então a margem se mantém. dt = 1 s fica como está.
constexpr double kPlantDtS = 1.0;

// Compressão de tempo: 1 s de relógio = 60 s simulados (spec §5). Com o loop
// principal a 1 Hz são kPlantTimeCompression passos de RK4 por tick, o que
// coloca 24 h simuladas (86400 s) em 1440 s = 24 min de relógio.
constexpr uint8_t kPlantTimeCompression = 60;

// Parâmetros nominais de placa (spec §4). τ em segundos: 150 min e 7 min.
constexpr PlantParams kPlantNominal = {
    9000.0,  // tau_o_s
    420.0,   // tau_w_s
    55.0,    // dtheta_or_k
    23.0,    // dtheta_hr_k
    6.0,     // r_ratio
    0.8,     // x_exp
    1.3,     // y_exp
};

// Elevação do óleo em regime permanente para K constante:
// Δθ_or·[(1 + R·K²)/(1 + R)]^x.
double plant_steady_dtheta_oil_k(const PlantParams& p, double k_load);

// Gradiente hotspot em regime permanente para K constante: Δθ_hr·K^y.
double plant_steady_dtheta_h_k(const PlantParams& p, double k_load);

// Inicializa a planta no regime permanente do ponto de operação dado.
//
// Partir do equilíbrio, e não do ambiente, evita um transitório de partida de
// ~5·τ_o (12,5 h simuladas) que contaminaria a janela de identificação da fase 3
// e dispararia o CUSUM antes de existir qualquer falha.
void plant_reset(const PlantParams& p, const PlantInput& u);

// Avança a planta um passo de RK4 de tamanho dt_s (segundos simulados) com a
// entrada mantida constante. O chamador de produção usa dt_s = kPlantDtS: o
// passo é fixo por decisão de projeto (CLAUDE.md); o parâmetro existe para o
// teste numérico poder varrer dt. Retorna o novo estado.
const PlantState& plant_step(const PlantParams& p, const PlantInput& u, double dt_s);

// Estado corrente. A instância vive em memória estática dentro de plant.cpp —
// nenhuma alocação dinâmica em runtime.
const PlantState& plant_state();

// Temperatura do ponto quente: θ_h = θ_o + Δθ_h.
double plant_theta_hotspot_k(const PlantState& s);

#endif  // PLANT_H_
