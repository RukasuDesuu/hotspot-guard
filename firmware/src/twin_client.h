// Cliente HTTP do link planta → twin (POST /twin/step, spec §6).
//
// O twin não está no laço de controle (spec §3), então nada aqui pode atrasar o
// passo da planta. O loop principal só entrega a amostra num buffer circular
// estático de 300 posições (twin_client_submit, não bloqueante); uma task
// FreeRTOS separada, no core do WiFi, faz o POST com timeout e retry. Rede
// lenta ou fora do ar acumula backlog no buffer, nunca atrasa o loop, e o
// backlog é drenado em ordem quando a rede volta.
//
// Sem alocação dinâmica no nosso código: buffer, pilha da task e documentos
// ArduinoJson são estáticos. O HTTPClient do core Arduino ainda usa String
// internamente para cabeçalhos — fora do nosso controle, e restrito à task de
// envio, longe da integração da planta.
#ifndef TWIN_CLIENT_H_
#define TWIN_CLIENT_H_

#include <stdint.h>

#include "twin_wire.h"

// Contadores cumulativos desde o boot. Lidos pelo loop para log e, na Fase 2,
// pelo painel.
//
// Não é contabilidade fechada: sent_ok + rejected + bad_reply + encode_failed +
// dropped_overflow + backlog pode passar de submitted. Uma amostra descartada
// por overflow enquanto seu POST estava no ar ainda chega ao backend e é contada
// nas duas pontas (ex.: buffer cheio, 1 em voo → submitted=301, sent_ok=1,
// backlog=300, dropped_overflow=1). Perda real se mede no backend, pela grade
// de `t` no Parquet (twin.link_report), não somando estes campos.
struct TwinClientStats {
  uint32_t submitted;         // Amostras entregues ao twin_client_submit
  uint32_t sent_ok;           // 2xx com resposta decodificada
  uint32_t encode_failed;     // Amostra não-finita: nem chegou a ser enviada
  uint32_t rejected;          // Backend recusou: 4xx (exceto 408/429); descartada
  uint32_t bad_reply;         // 2xx com corpo ilegível/truncado: o backend aceitou
  uint32_t gave_up;           // Rodadas que esgotaram os retries (amostra mantida no buffer)
  uint32_t dropped_overflow;  // Amostras antigas descartadas com o buffer cheio
  uint32_t backlog;           // Amostras aguardando envio agora
  uint32_t retries;           // Tentativas além da primeira
  uint32_t rtt_p50_ms;        // Mediana do round-trip desde o boot (baldes de 5 ms)
  uint32_t rtt_count;         // Amostras no histograma: só 2xx decodificados entram
  uint32_t last_rtt_ms;       // Última bem-sucedida; fora do log horário (painel da Fase 2)
};

// Sobe o WiFi e a task de envio. `url` precisa durar o programa todo (literal).
void twin_client_begin(const char* ssid, const char* password, const char* url);

// Enfileira a amostra sem bloquear. Com o buffer cheio, descarta a mais antiga,
// conta em dropped_overflow e devolve false; quem loga é a task de envio.
bool twin_client_submit(const TwinSample& sample);

TwinClientStats twin_client_stats();

// Copia a última resposta válida do twin e o t_sim_s da amostra que ela
// respondeu. Com backlog, essa amostra pode ser bem mais velha que a planta
// agora, e é contra ela que o painel plota a previsão. False se ainda não
// houve nenhuma resposta. `age_ms` é a idade desde a recepção, em tempo real.
bool twin_client_last_reply(TwinReply& out, double& t_sim_s, uint32_t& age_ms);

#endif  // TWIN_CLIENT_H_
