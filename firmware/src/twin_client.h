// Cliente HTTP do link planta → twin (POST /twin/step, spec §6).
//
// O twin não está no laço de controle (spec §3), então nada aqui pode atrasar o
// passo da planta. O loop principal só entrega a amostra numa fila estática
// (twin_client_submit, não bloqueante); uma task FreeRTOS separada, no core do
// WiFi, faz o POST com timeout e retry. Rede lenta ou fora do ar enche a fila,
// nunca o loop.
//
// Sem alocação dinâmica no nosso código: fila, pilha da task e documentos
// ArduinoJson são estáticos. O HTTPClient do core Arduino ainda usa String
// internamente para cabeçalhos — fora do nosso controle, e restrito à task de
// envio, longe da integração da planta.
#ifndef TWIN_CLIENT_H_
#define TWIN_CLIENT_H_

#include <stdint.h>

#include "twin_wire.h"

// Contadores cumulativos desde o boot. Lidos pelo loop para log e, na Fase 2,
// pelo painel.
struct TwinClientStats {
  uint32_t sent_ok;             // 2xx com resposta decodificada
  uint32_t encode_failed;       // Amostra não-finita: nem chegou a ser enviada
  uint32_t rejected;            // Backend recusou: 4xx (exceto 408/429); descartada
  uint32_t bad_reply;           // 2xx com corpo ilegível/truncado: o backend aceitou
  uint32_t gave_up;             // Esgotou os retries com erro transitório
  uint32_t dropped_queue_full;  // Submit encontrou a fila cheia
  uint32_t retries;             // Tentativas além da primeira
  uint32_t last_rtt_ms;         // Round-trip da última tentativa bem-sucedida
};

// Sobe o WiFi e a task de envio. `url` precisa durar o programa todo (literal).
void twin_client_begin(const char* ssid, const char* password, const char* url);

// Enfileira a amostra sem bloquear. Devolve false se a fila estava cheia; a
// amostra é perdida e contada em dropped_queue_full.
bool twin_client_submit(const TwinSample& sample);

TwinClientStats twin_client_stats();

// Copia a última resposta válida do twin. False se ainda não houve nenhuma.
bool twin_client_last_reply(TwinReply& out);

#endif  // TWIN_CLIENT_H_
