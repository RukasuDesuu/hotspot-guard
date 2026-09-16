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
//
// `t_s` é `double`, não `float`: como o chamador tem licença para acumular o
// relógio indefinidamente (ver acima), um float32 perde a resolução de
// segundo inteiro depois de ~2^24 s simulados — com a compressão 60× isso é
// só uns 3 dias reais de uptime contínuo. Em double a perda de precisão só
// apareceria depois de milhões de anos, o que resolve o problema para
// qualquer duração de simulação que este projeto vá rodar.
float KAt(double t_s);

}  // namespace load_profile

#endif  // LOAD_PROFILE_H_
