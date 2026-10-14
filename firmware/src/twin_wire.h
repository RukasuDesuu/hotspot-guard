// Formato de fio e política de retry do link planta → twin (spec §6).
//
// Separado de twin_client.cpp para não depender de Arduino.h, WiFi nem
// FreeRTOS: é a parte que pode errar em silêncio (um campo com nome trocado
// vira 422 em todas as amostras; um backoff mal calculado trava o envio), e
// assim compila no host e é testada no ambiente `native` com o mesmo código que
// roda no ESP32.
//
// Unidades: a planta é SI (kelvin, segundos), o contrato de /twin/step é °C. A
// conversão acontece aqui, na fronteira do fio — nada antes disso vê °C.
#ifndef TWIN_WIRE_H_
#define TWIN_WIRE_H_

#include <stddef.h>
#include <stdint.h>

// Uma amostra da planta, como sai do loop principal. Em SI.
struct TwinSample {
  double t_sim_s;           // Tempo simulado
  double k_load;            // K = I/I_r
  double theta_amb_k;       // Ambiente
  double theta_oil_meas_k;  // Óleo de topo medido (com ruído/bias do sensor)
  double theta_hs_meas_k;   // Hotspot medido
};

// Campos da resposta de /twin/step que o firmware consome. Temperaturas em °C,
// como chegam: só o painel (camada de UI) as usa, e ele exibe °C.
struct TwinReply {
  double theta_oil_pred_c;
  double theta_hs_pred_c;
  double residual_oil_k;
  double residual_hs_k;
  double cusum_pos;
  double cusum_neg;
  double life_consumed_h;
  char alarm[12];             // "none" | "warning" | "critical"
  char fault_hypothesis[16];  // "" quando null
};

// Teto do corpo de request serializado. Cinco números com 6 casas decimais e as
// chaves cabem em ~150 bytes; a folga cobre t_sim de vários anos simulados.
constexpr size_t kTwinRequestMaxLen = 256;

// Política de envio (issue #4): cada tentativa tem timeout de 500 ms e, depois
// da primeira, até 3 novas tentativas com espera dobrando a partir de 100 ms.
// Pior caso por amostra: 4·500 + 100 + 200 + 400 = 2,7 s — maior que o período
// de 1 s do loop, e é por isso que o envio roda numa task própria e não no
// loop da planta.
constexpr uint32_t kTwinAttemptTimeoutMs = 500;
constexpr uint8_t kTwinMaxRetries = 3;
constexpr uint32_t kTwinBackoffBaseMs = 100;

// Serializa a amostra no buffer do chamador (JSON, °C). Devolve o número de
// bytes escritos, ou 0 se não couber ou se algum campo não for finito — o
// backend recusaria com 422 de qualquer forma, e não vale gastar retries nisso.
size_t twin_wire_encode(const TwinSample& s, char* out, size_t out_len);

// Lê a resposta de /twin/step. Devolve false se o JSON for inválido ou faltar
// algum campo numérico obrigatório; nesse caso `out` fica indefinido.
bool twin_wire_decode(const char* body, size_t len, TwinReply& out);

// Espera antes da tentativa de número `retry` (1 = primeiro retry).
uint32_t twin_backoff_ms(uint8_t retry);

// Se vale tentar de novo após o status HTTP `code` (negativo = erro de
// transporte do HTTPClient: timeout, conexão recusada, WiFi fora). 4xx não é
// repetido: o mesmo corpo vai receber a mesma recusa.
bool twin_should_retry(int code);

#endif  // TWIN_WIRE_H_
