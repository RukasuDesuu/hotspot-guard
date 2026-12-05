#include <Arduino.h>

#include "dashboard.h"
#include "fault_inject.h"
#include "load_profile.h"
#include "plant.h"
#include "sensors.h"
#include "trial_signal.h"
#include "twin_client.h"

// Destino do link com o twin. Defaults para a simulação no Wokwi:
// host.wokwi.internal é a máquina host vista de dentro da simulação pelo
// gateway privado (plano §5, risco de rede). Para outro backend, passe
// -DTWIN_BACKEND_URL=... via PLATFORMIO_BUILD_FLAGS.
#ifndef TWIN_WIFI_SSID
#define TWIN_WIFI_SSID "Wokwi-GUEST"
#endif
#ifndef TWIN_WIFI_PASSWORD
#define TWIN_WIFI_PASSWORD ""
#endif
#ifndef TWIN_BACKEND_URL
#define TWIN_BACKEND_URL "http://host.wokwi.internal:8000/twin/step"
#endif

// Ensaio opt-in no boot, antes de inicializar a planta. Com a planta rodando,
// o ensaio é pedido pelo backend nas rotas /trial do painel (dashboard.h).
#ifndef TWIN_IDENTIFICATION_TRIAL
#define TWIN_IDENTIFICATION_TRIAL 0
#endif

namespace {

constexpr int kStatusLedPin = 2;
constexpr uint32_t kTickPeriodMs = 1000;  // Loop principal a 1 Hz (spec §5)
constexpr double kAmbientK = 298.15;      // 25 °C; ambiente fixo até haver perfil
constexpr double kZeroCelsiusK = 273.15;

// Fator de carga K do perfil diário embarcado (load_profile, issue #2). Mesma
// função para a integração e para a amostra enviada ao twin: o I_load no fio
// tem de ser o K que a planta de fato viu.
trial_signal::Profile g_profile;

// Falha injetada em vigor (tarefa 4.5). Cópia local do efeito publicado pela
// task HTTP no tick, lida sem trava pelos 60 passos de RK4 e pela amostra: é
// um struct de valores, e trocá-lo só no tick é o que garante que o intervalo
// integrado e a amostra que o descreve veem a mesma planta.
fault_inject::Effect g_fault_effect = fault_inject::kNoFault;

// Efeito que valia no tick anterior, isto é durante o intervalo que a próxima
// amostra descreve. É o que `I_load_before` tem de usar: a amostra da fronteira
// em que a falha entra ou sai fala de um intervalo que a outra planta integrou.
fault_inject::Effect g_fault_prev_effect = fault_inject::kNoFault;

// K visto pela planta: perfil diário × escala da falha (F-005 puxa 1.3).
double LoadAt(double t_sim_s) {
  return static_cast<double>(g_profile.KAt(t_sim_s)) *
         fault_inject::load_scale(g_fault_effect, t_sim_s);
}

double ToCelsius(double kelvin) { return kelvin - kZeroCelsiusK; }

// Instante do próximo tick, em ms de relógio. O agendamento é por instante
// absoluto e não por delay(kTickPeriodMs) porque delay() acumula o tempo gasto
// na integração e na serial: a 60× de compressão, 5 ms de atraso por tick viram
// 5 min de deriva no dia simulado, e o gate 1→2 exige deriva temporal < 1 %.
uint32_t g_next_tick_ms = 0;

// Log a cada minuto de relógio (1 h simulada) para não afogar a serial.
constexpr uint32_t kLogEveryTicks = 60;
uint32_t g_tick_count = 0;

sensors::SensorArray g_sensors;

// Lê os sensores no estado atual da planta e entrega a amostra ao twin_client.
//
// Usada no setup() e no loop(): a amostra de partida tem de ser construída do
// mesmo jeito que as outras, senão o twin recebe a condição inicial num
// formato que não é o do resto da sessão.
void SubmitSample() {
  const PlantState& st = plant_state();
  double before = 0.0;
  bool has_before = g_profile.interval_end_load(st.t_sim_s, before);
  // `before` descreve o intervalo que acabou de ser integrado, cujo último
  // passo foi em t − kPlantDtS: a escala é a do efeito que valia *nele*, e não
  // a do que acabou de entrar. Ler `g_fault_effect` aqui dava 1.0 na remoção
  // de uma F-005 — o intervalo tinha sido integrado em 1.3× e a amostra
  // informava carga nominal.
  const double prev_scale = fault_inject::load_scale(g_fault_prev_effect, st.t_sim_s - kPlantDtS);
  const double curr_scale = fault_inject::load_scale(g_fault_effect, st.t_sim_s);
  if (has_before) {
    before *= prev_scale;
  } else if (prev_scale != curr_scale && st.t_sim_s > 0.0) {
    // Entrar e sair de uma F-005 é uma descontinuidade de carga como as do
    // ensaio, e o perfil diário sozinho não tem nenhuma para reportar. Sem o
    // limite à esquerda o twin integra o intervalo anterior rampando até a
    // carga nova (`_intervals` no backend) quando ele foi integrado na antiga.
    before = static_cast<double>(g_profile.KAt(st.t_sim_s)) * prev_scale;
    has_before = true;
  }
  const TwinSample sample = {
      st.t_sim_s,
      LoadAt(st.t_sim_s),
      kAmbientK,
      g_sensors.read(sensors::kOil, static_cast<float>(st.theta_oil_k)),
      g_sensors.read(sensors::kHotspot, static_cast<float>(plant_theta_hotspot_k(st))),
      before,
      has_before,
  };
  twin_client_submit(sample);
}

}  // namespace

void setup() {
  pinMode(kStatusLedPin, OUTPUT);
  Serial.begin(115200);

  if (TWIN_IDENTIFICATION_TRIAL) {
    if (!g_profile.start(0.0)) {
      Serial.println(F("trial: invalid start"));
    } else {
      Serial.printf("trial: seed=%u baseline_s=%.0f step_s=%.0f prbs_s=%.0f bit_s=%.0f\n",
                    static_cast<unsigned>(trial_signal::kDefaultSeed), trial_signal::kSettlingS,
                    trial_signal::kSettlingS, trial_signal::kPrbsDurationS,
                    trial_signal::kBitPeriodS);
    }
  }

  const PlantInput initial = {LoadAt(0.0), kAmbientK};
  plant_reset(kPlantNominal, initial);

  twin_client_begin(TWIN_WIFI_SSID, TWIN_WIFI_PASSWORD, TWIN_BACKEND_URL);
  dashboard_begin();  // Painel em http://<ip>/ (no Wokwi, http://localhost:8180/)

  // Condição inicial (t_sim = 0) como primeira amostra, antes de qualquer
  // passo de integração. Sem ela a primeira amostra da sessão é t = 60 s com
  // K(60), e o twin — que inicializa em regime permanente para o K que recebe
  // — assume que a planta estava em equilíbrio em K(60), quando ela estava em
  // equilíbrio em K(0). A diferença é pequena no K (~1e-3 p.u. no perfil
  // diário) e grande no hotspot, porque ∂θ_h/∂K ≈ 73 K/p.u.: dá +0,10 K de
  // resíduo na primeira amostra, decaindo com τ_o. É um transitório de
  // partida, não ruído, e o Gate 2 → 3 (resíduo = ruído puro, teste KS) o
  // detecta. A amostra fica no buffer circular até o WiFi subir, como
  // qualquer outra. Ver backend/tests/test_gate_2_3.py.
  SubmitSample();

  g_next_tick_ms = millis();
  Serial.println(F("plant: IEC 60076-7 ONAN, RK4 dt=1 s sim, compressao 60x"));
  // Seed e sigma/bias dos sensores (DoD da 1.3): é com esta linha que a média e
  // o desvio das leituras no Parquet do backend são conferidos offline.
  char sensors_line[256];  // Mesmo tamanho validado em test_sensors no pior caso
  g_sensors.describe(sensors_line, sizeof(sensors_line));
  Serial.println(sensors_line);
}

void loop() {
  // Comparação por diferença com sinal: sobrevive ao wrap de millis() em 49,7
  // dias de relógio, mais que qualquer cenário da suíte a 60×.
  if (static_cast<int32_t>(millis() - g_next_tick_ms) < 0) {
    return;
  }
  g_next_tick_ms += kTickPeriodMs;

  // Um tick de relógio = kPlantTimeCompression passos de RK4 de 1 s simulado. A
  // entrada é reamostrada a cada passo, de modo que a compressão de tempo não
  // reduz a resolução com que a planta enxerga o perfil de carga.
  for (uint8_t i = 0; i < kPlantTimeCompression; ++i) {
    const double t_sim_s = plant_state().t_sim_s;
    const PlantInput u = {LoadAt(t_sim_s), kAmbientK};
    // Os parâmetros são avaliados por passo, e não por tick, porque a deriva
    // lenta da F-003 é função do tempo simulado: com 60 s de granularidade o
    // valor integrado atrasaria meio passo de amostra em relação ao que o
    // harness de host produz, e as duas plantas deixariam de bater.
    plant_step(fault_inject::params_at(kPlantNominal, g_fault_effect, t_sim_s), u, kPlantDtS);
  }

  // Comando de ensaio pedido pelo backend (POST /twin/identify) entra aqui, na
  // fronteira de 60 s e antes da amostra: o intervalo que acabou de ser
  // integrado nunca muda de carga, e a amostra de t já sai com o perfil novo.
  dashboard_trial_tick(plant_state().t_sim_s, g_profile);

  // Injeção de falha pedida por POST /fault/inject, na mesma fronteira e pelo
  // mesmo motivo: a planta degradada vale a partir deste instante, e o
  // intervalo já integrado continua sendo o que a amostra abaixo descreve.
  {
    bool activated = false;
    fault_inject::Status st{};
    const double t_sim_s = plant_state().t_sim_s;
    g_fault_prev_effect = g_fault_effect;
    g_fault_effect = dashboard_fault_tick(t_sim_s, activated, st);
    if (activated) {
      // O bias da F-004 não é da EDO: mente no sensor, e é o que separa o ramo
      // `sensor_bias` da árvore de diagnóstico de uma falha térmica real.
      const float bias = fault_inject::hotspot_bias_k(g_fault_effect, t_sim_s);
      if (!g_sensors.setBias(sensors::kHotspot, bias)) {
        Serial.printf("fault: bias %.3f K recusado pelo sensor\n", static_cast<double>(bias));
      }
      // Log de ativação (DoD da 4.5): é por esta linha que a análise offline
      // sabe em que tempo simulado a planta deixou de ser a nominal.
      Serial.printf(
          "fault: session=%s type=%s state=%s t_sim=%.0f s mul_tau_o=%.3f mul_dtheta_or=%.3f "
          "mul_dtheta_hr=%.3f drift_dtheta_or=%.4f K/dia k_scale=%.3f bias_hs=%.3f K\n",
          kTwinSessionId, fault_inject::type_id(st.type), fault_inject::state_name(st.state),
          t_sim_s, g_fault_effect.mul_tau_o, g_fault_effect.mul_dtheta_or,
          g_fault_effect.mul_dtheta_hr, g_fault_effect.drift_dtheta_or_k_per_day,
          g_fault_effect.k_scale, static_cast<double>(bias));
    }
  }

  // Uma amostra por tick de relógio (1 Hz). O submit não bloqueia: o POST roda
  // na task do twin_client, então a rede nunca atrasa o próximo passo.
  SubmitSample();

  digitalWrite(kStatusLedPin, (g_tick_count % 2U) == 0U ? HIGH : LOW);

  if ((g_tick_count % kLogEveryTicks) == 0U) {
    const PlantState& s = plant_state();
    // Conversão para °C só aqui: internamente tudo é SI (CLAUDE.md).
    Serial.printf("t_sim=%.2f h K=%.2f theta_oil=%.2f C theta_hs=%.2f C\n", s.t_sim_s / 3600.0,
                  LoadAt(s.t_sim_s), ToCelsius(s.theta_oil_k), ToCelsius(plant_theta_hotspot_k(s)));
    const TwinClientStats tx = twin_client_stats();
    Serial.printf(
        "twin: submitted=%u ok=%u encode_failed=%u rejected=%u bad_reply=%u gave_up=%u overflow=%u "
        "backlog=%u retries=%u rtt_p50=%u ms rtt_n=%u\n",
        tx.submitted, tx.sent_ok, tx.encode_failed, tx.rejected, tx.bad_reply, tx.gave_up,
        tx.dropped_overflow, tx.backlog, tx.retries, tx.rtt_p50_ms, tx.rtt_count);
  }
  ++g_tick_count;
}
