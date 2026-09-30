// Camada de "sensores" simulados da planta (spec §5): aplica ruído gaussiano e
// bias aditivo sobre a temperatura verdadeira produzida pela EDO térmica.
//
// O módulo é deliberadamente independente da planta — recebe a temperatura
// verdadeira como argumento e devolve a leitura. Isso mantém o arquivo
// compilável no host com g++, que é o que torna a distribuição do ruído
// verificável offline sem subir o firmware inteiro.
//
// Unidades: SI (Kelvin) em todo o módulo, conforme convenção do plano §1.

#ifndef SENSORS_H_
#define SENSORS_H_

#include <cstddef>
#include <cstdint>

namespace sensors {

// Canais de medição publicados pela planta. O valor numérico também seleciona o
// stream do PRNG, então cada sensor tem sua própria sequência: reconfigurar ou
// deixar de ler um canal não desloca o ruído do outro.
enum Channel : uint8_t {
  kOil = 0,
  kHotspot = 1,
  kChannelCount = 2,
};

// Desvio padrão default do ruído de medição (spec §5).
constexpr float kDefaultSigmaK = 0.3f;

// Sem bias por default: bias != 0 é falha injetada (F-004, +2 K no hotspot),
// nunca condição normal de operação.
constexpr float kDefaultBiasK = 0.0f;

// Faixa aceita pelos setters. Não é limite físico de nenhum sensor específico:
// é uma ordem de grandeza acima de qualquer falha da suíte (F-004 usa +2 K) e
// pequena o bastante para sigma·z + bias nunca estourar o float e para a linha
// do describe() ter largura fixa. Sem ela, um sigma finito perto de FLT_MAX
// vindo do /fault/inject passaria pela validação e daria leituras inf.
constexpr float kMaxSigmaK = 50.0f;
constexpr float kMaxBiasK = 50.0f;

// Seed default. O valor é arbitrário; o que importa é ser fixo e logado. A
// reprodutibilidade exigida pela DoD vem da seed ser explícita — nunca de
// entropia de boot (millis(), analogRead() em pino solto, etc.).
constexpr uint64_t kDefaultSeed = 0xC0FFEEULL;

// Configuração de um canal, ajustável em runtime.
struct ChannelConfig {
  float sigma_k;
  float bias_k;
};

// PCG-XSH-RR 32/64 (O'Neill, 2014).
//
// PRNG próprio, e não rand() da libc nem random() do Arduino, porque a DoD pede
// que a distribuição seja verificável em log offline: a mesma seed precisa gerar
// a mesma sequência no ESP32 e no host. rand() varia com a implementação da libc
// e random() do Arduino-ESP32 puxa entropia de hardware — nenhum dos dois
// reproduz. PCG cabe em 16 bytes de estado e não aloca nada.
class Pcg32 {
 public:
  Pcg32();
  Pcg32(uint64_t seed, uint64_t stream);

  // `stream` seleciona sequências disjuntas a partir da mesma seed.
  void seed(uint64_t seed, uint64_t stream);

  uint32_t next();

  // Uniforme em (0, 1), extremos excluídos porque nextGaussian() calcula log(u).
  // Usa 24 bits (mantissa exata de um float) para garantir que nenhum
  // arredondamento produza exatamente 0.0f ou 1.0f.
  float nextUnitFloat();

 private:
  uint64_t state_;
  uint64_t inc_;
};

// Normal padrão N(0, 1) por Box-Muller, consumindo dois draws do `rng`.
float nextGaussian(Pcg32& rng);

// Conjunto de sensores da planta: um PRNG e uma configuração por canal.
// Sem alocação dinâmica — tudo dimensionado em tempo de compilação.
class SensorArray {
 public:
  explicit SensorArray(uint64_t seed = kDefaultSeed);

  // Reinicia todos os streams e só eles: sigma e bias configurados sobrevivem.
  // É isso que permite repetir uma run com falha injetada (F-004) apenas
  // voltando a seed, em qualquer ordem em relação aos setters. Duas instâncias
  // com a mesma seed e a mesma config produzem exatamente as mesmas leituras.
  void reseed(uint64_t seed);

  uint64_t seed() const { return seed_; }

  // Devolvem false e mantêm o valor anterior para canal inválido, valor
  // não-finito ou fora de kMaxSigmaK/kMaxBiasK: um valor desses viraria todas as
  // leituras do canal e a linha do describe(), que deixaria de ser JSON válido.
  // O retorno existe para quem aplica config vinda de fora (o /fault/inject)
  // poder recusar a requisição, daí o [[nodiscard]].
  //
  // Sigma negativo é saturado em 0 K (e aceito): sigma < 0 não tem significado
  // físico e silenciaria o ruído de forma difícil de perceber no log.
  [[nodiscard]] bool setSigma(Channel channel, float sigma_k);
  [[nodiscard]] bool setBias(Channel channel, float bias_k);

  // Tudo ou nada: se um dos campos for recusado, nenhum é aplicado. Limpar uma
  // falha injetada é setConfig(canal, {kDefaultSigmaK, kDefaultBiasK}), já que
  // reseed() não mexe na config.
  [[nodiscard]] bool setConfig(Channel channel, const ChannelConfig& config);

  const ChannelConfig& config(Channel channel) const;

  // Leitura do sensor: verdade + ruído N(0, sigma²) + bias, tudo em Kelvin.
  float read(Channel channel, float true_temperature_k);

  // Serializa seed e configuração como uma linha JSON no buffer do chamador
  // (plano §8: log estruturado). Escreve no máximo `out_len` bytes, sempre com
  // terminador, e devolve o número de caracteres gravados (sem o '\0').
  //
  // É esta linha que fecha a DoD "seed explícita e logada": quem analisa o log
  // offline lê daqui o sigma e o bias configurados e compara com a média e o
  // desvio medidos nas amostras.
  size_t describe(char* out, size_t out_len) const;

 private:
  uint64_t seed_;
  ChannelConfig config_[kChannelCount];
  Pcg32 rng_[kChannelCount];
};

}  // namespace sensors

#endif  // SENSORS_H_
