#include <Arduino.h>

#include "plant.h"
#include "sensors.h"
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

sensors::SensorArray g_sensors;

}  // namespace

void setup() {
  pinMode(kStatusLedPin, OUTPUT);
  Serial.begin(115200);

  const PlantInput initial = {PlaceholderLoad(0.0), kAmbientK};
  plant_reset(kPlantNominal, initial);

  twin_client_begin(TWIN_WIFI_SSID, TWIN_WIFI_PASSWORD, TWIN_BACKEND_URL);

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

  // Uma amostra por tick de relógio (1 Hz). O submit não bloqueia: o POST roda
  // na task do twin_client, então a rede nunca atrasa o próximo passo.
  const PlantState& st = plant_state();
  const TwinSample sample = {
      st.t_sim_s,
      PlaceholderLoad(st.t_sim_s),
      kAmbientK,
      g_sensors.read(sensors::kOil, static_cast<float>(st.theta_oil_k)),
      g_sensors.read(sensors::kHotspot, static_cast<float>(plant_theta_hotspot_k(st))),
  };
  twin_client_submit(sample);

  digitalWrite(kStatusLedPin, (g_tick_count % 2U) == 0U ? HIGH : LOW);

  if ((g_tick_count % kLogEveryTicks) == 0U) {
    const PlantState& s = plant_state();
    // Conversão para °C só aqui: internamente tudo é SI (CLAUDE.md).
    Serial.printf("t_sim=%.2f h K=%.2f theta_oil=%.2f C theta_hs=%.2f C\n", s.t_sim_s / 3600.0,
                  PlaceholderLoad(s.t_sim_s), ToCelsius(s.theta_oil_k),
                  ToCelsius(plant_theta_hotspot_k(s)));
    const TwinClientStats tx = twin_client_stats();
    Serial.printf("twin: ok=%u rejected=%u gave_up=%u queue_full=%u retries=%u rtt=%u ms\n",
                  tx.sent_ok, tx.rejected, tx.gave_up, tx.dropped_queue_full, tx.retries,
                  tx.last_rtt_ms);
  }
  ++g_tick_count;
}
