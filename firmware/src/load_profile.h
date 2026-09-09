// Perfil diário de carga da planta simulada (WBS 1.2).
//
// Curva residencial padrão (perfil ONS) de K = I/I_r amostrada a cada minuto
// simulado e mantida em flash (PROGMEM). É a entrada de carga da EDO térmica
// IEC 60076-7: nada aqui aloca, nada aqui depende de rede.
//
// Unidades SI, conforme a convenção do projeto: tempo em segundos de *tempo
// simulado* (o loop roda a 1 Hz com compressão 60×, então 1 s real = 60 s
// simulados — a conversão é do chamador, este módulo só enxerga o relógio da
// simulação). K é adimensional.

#ifndef LOAD_PROFILE_H_
#define LOAD_PROFILE_H_

#include <stdint.h>

namespace load_profile {

// 1 ponto por minuto simulado, 24 h fechadas.
constexpr uint16_t kPoints = 1440;

// Espaçamento entre pontos da tabela [s].
constexpr float kSampleIntervalS = 60.0f;

// Período da curva [s]. kPoints * kSampleIntervalS = 86400 s.
constexpr float kDayLengthS = kPoints * kSampleIntervalS;

// Fator de carga K = I/I_r no instante `t_s` do relógio simulado.
//
// Interpola linearmente entre os dois pontos vizinhos da tabela e fecha o dia:
// o vizinho seguinte ao ponto 1439 é o ponto 0, de modo que t = 24 h e t = 0
// devolvem exatamente o mesmo valor. Aceita `t_s` negativo ou de vários dias —
// o wrap é feito internamente, então o chamador nunca precisa normalizar o
// tempo nem guardar em que dia da simulação está.
float KAt(float t_s);

}  // namespace load_profile

#endif  // LOAD_PROFILE_H_
