#include <Arduino.h>

#include "plant.h"

namespace {

constexpr int kStatusLedPin = 2;
constexpr uint32_t kTickPeriodMs = 1000;  // Loop principal a 1 Hz (spec §5)
constexpr double kAmbientK = 298.15;      // 25 °C; ambiente fixo até haver perfil
constexpr double kZeroCelsiusK = 273.15;

// Carga de teste provisória: degrau de K = 0.6 para 1.0 às 6 h simuladas. Existe
// só para exercitar o transitório do óleo enquanto o perfil diário ONS embarcado
// em PROGMEM não chega (issue #2). Nada fora desta função deve depender dela.
constexpr double kStepLoadBefore = 0.6;
constexpr double kStepLoadAfter = 1.0;
constexpr double kStepTimeS = 6.0 * 3600.0;

double PlaceholderLoad(double t_sim_s) {
  return t_sim_s < kStepTimeS ? kStepLoadBefore : kStepLoadAfter;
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

}  // namespace

void setup() {
  pinMode(kStatusLedPin, OUTPUT);
  Serial.begin(115200);

  const PlantInput initial = {PlaceholderLoad(0.0), kAmbientK};
  plant_reset(kPlantNominal, initial);

  g_next_tick_ms = millis();
  Serial.println(F("plant: IEC 60076-7 ONAN, RK4 dt=1 s sim, compressao 60x"));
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
    const PlantInput u = {PlaceholderLoad(plant_state().t_sim_s), kAmbientK};
    plant_step(kPlantNominal, u, kPlantDtS);
  }

  digitalWrite(kStatusLedPin, (g_tick_count % 2U) == 0U ? HIGH : LOW);

  if ((g_tick_count % kLogEveryTicks) == 0U) {
    const PlantState& s = plant_state();
    // Conversão para °C só aqui: internamente tudo é SI (CLAUDE.md).
    Serial.printf("t_sim=%.2f h K=%.2f theta_oil=%.2f C theta_hs=%.2f C\n", s.t_sim_s / 3600.0,
                  PlaceholderLoad(s.t_sim_s), ToCelsius(s.theta_oil_k),
                  ToCelsius(plant_theta_hotspot_k(s)));
  }
  ++g_tick_count;
}
