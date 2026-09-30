#include "sensors.h"

#include <cmath>
#include <cstdio>

namespace sensors {
namespace {

// Constantes do PCG-XSH-RR 32/64 (O'Neill, 2014), multiplicador LCG de 64 bits.
constexpr uint64_t kPcgMultiplier = 6364136223846793005ULL;
constexpr uint64_t kPcgDefaultStream = 1442695040888963407ULL;

constexpr float kTwoPi = 6.28318530717958647692f;

// 2^24: os 24 bits altos do draw cabem exatos na mantissa de um float, então
// nextUnitFloat() nunca arredonda para 0.0f nem para 1.0f.
constexpr float kUnitFloatScale = 16777216.0f;

// Um stream de PRNG por canal, derivado da mesma seed raiz.
uint64_t streamFor(Channel channel) { return static_cast<uint64_t>(channel); }

bool isValid(Channel channel) { return static_cast<uint8_t>(channel) < kChannelCount; }

const char* nameOf(Channel channel) { return channel == kOil ? "oil" : "hotspot"; }

// isfinite explícito porque as comparações de faixa sozinhas deixam passar
// -inf no sigma (-inf <= kMaxSigmaK) e são falsas para NaN só por acidente.
bool isAcceptableSigma(float sigma_k) { return std::isfinite(sigma_k) && sigma_k <= kMaxSigmaK; }

bool isAcceptableBias(float bias_k) {
  return std::isfinite(bias_k) && std::fabs(bias_k) <= kMaxBiasK;
}

// Sigma negativo não tem significado físico; saturar em vez de recusar mantém o
// comportamento documentado desde o #49.
float saturateSigma(float sigma_k) { return sigma_k < 0.0f ? 0.0f : sigma_k; }

}  // namespace

Pcg32::Pcg32() : state_(0), inc_(0) { seed(kDefaultSeed, kPcgDefaultStream); }

Pcg32::Pcg32(uint64_t seed_value, uint64_t stream) : state_(0), inc_(0) {
  seed(seed_value, stream);
}

void Pcg32::seed(uint64_t seed_value, uint64_t stream) {
  // Sequência de inicialização canônica do PCG: o incremento precisa ser ímpar
  // para o LCG ter período completo, e os dois avanços espalham a seed pelo
  // estado antes do primeiro uso (seeds próximas geram saídas descorrelatas).
  state_ = 0;
  inc_ = (stream << 1u) | 1u;
  next();
  state_ += seed_value;
  next();
}

uint32_t Pcg32::next() {
  const uint64_t old_state = state_;
  state_ = old_state * kPcgMultiplier + inc_;

  const uint32_t xorshifted = static_cast<uint32_t>(((old_state >> 18u) ^ old_state) >> 27u);
  const uint32_t rot = static_cast<uint32_t>(old_state >> 59u);
  return (xorshifted >> rot) | (xorshifted << ((32u - rot) & 31u));
}

float Pcg32::nextUnitFloat() {
  const uint32_t bits = next() >> 8u;  // 24 bits
  return (static_cast<float>(bits) + 0.5f) / kUnitFloatScale;
}

float nextGaussian(Pcg32& rng) {
  // Box-Muller. O segundo normal do par é descartado de propósito: guardar o
  // spare criaria estado escondido cuja validade depende da ordem das chamadas,
  // e a 1 Hz o custo de dois draws por amostra é irrelevante perto disso.
  //
  // Com 24 bits de uniforme, o menor u1 possível limita |z| em ~5.9 sigma —
  // cauda truncada em um evento a cada ~2.5·10^8 amostras, ou ~8 anos a 1 Hz.
  const float u1 = rng.nextUnitFloat();
  const float u2 = rng.nextUnitFloat();
  return std::sqrt(-2.0f * std::log(u1)) * std::cos(kTwoPi * u2);
}

// Um inicializador por canal, escrito à mão: um canal novo sem entrada aqui
// nasceria com sigma = 0 em silêncio, daí o static_assert.
static_assert(kChannelCount == 2, "inicialize config_ do canal novo no construtor");

SensorArray::SensorArray(uint64_t seed_value)
    : config_{{kDefaultSigmaK, kDefaultBiasK}, {kDefaultSigmaK, kDefaultBiasK}} {
  reseed(seed_value);
}

void SensorArray::reseed(uint64_t seed_value) {
  seed_ = seed_value;
  for (uint8_t i = 0; i < kChannelCount; ++i) {
    rng_[i].seed(seed_value, streamFor(static_cast<Channel>(i)));
  }
}

bool SensorArray::setSigma(Channel channel, float sigma_k) {
  if (!isValid(channel) || !isAcceptableSigma(sigma_k)) {
    return false;
  }
  config_[channel].sigma_k = saturateSigma(sigma_k);
  return true;
}

bool SensorArray::setBias(Channel channel, float bias_k) {
  if (!isValid(channel) || !isAcceptableBias(bias_k)) {
    return false;
  }
  config_[channel].bias_k = bias_k;
  return true;
}

bool SensorArray::setConfig(Channel channel, const ChannelConfig& config) {
  // Valida tudo antes de escrever qualquer campo: é isso que garante o "tudo ou
  // nada", sem depender da ordem de avaliação de chamadas aos setters.
  if (!isValid(channel) || !isAcceptableSigma(config.sigma_k) || !isAcceptableBias(config.bias_k)) {
    return false;
  }
  config_[channel] = {saturateSigma(config.sigma_k), config.bias_k};
  return true;
}

const ChannelConfig& SensorArray::config(Channel channel) const {
  return config_[isValid(channel) ? channel : kOil];
}

float SensorArray::read(Channel channel, float true_temperature_k) {
  if (!isValid(channel)) {
    return true_temperature_k;
  }

  // O draw acontece mesmo com sigma = 0 para que a posição do stream dependa só
  // da contagem de leituras, e não da configuração: assim dá para comparar duas
  // runs com bias diferente sobre exatamente a mesma realização de ruído.
  const float noise_k = nextGaussian(rng_[channel]);
  return true_temperature_k + config_[channel].sigma_k * noise_k + config_[channel].bias_k;
}

size_t SensorArray::describe(char* out, size_t out_len) const {
  if (out == nullptr || out_len == 0) {
    return 0;
  }

  static const char kFormat[] =
      "{\"rng\":\"pcg32\",\"seed\":%llu,\"channels\":["
      "{\"name\":\"%s\",\"sigma_k\":%.4f,\"bias_k\":%.4f},"
      "{\"name\":\"%s\",\"sigma_k\":%.4f,\"bias_k\":%.4f}]}";

  const ChannelConfig& oil = config_[kOil];
  const ChannelConfig& hs = config_[kHotspot];
  const int written = std::snprintf(
      out, out_len, kFormat, static_cast<unsigned long long>(seed_), nameOf(kOil),
      static_cast<double>(oil.sigma_k), static_cast<double>(oil.bias_k), nameOf(kHotspot),
      static_cast<double>(hs.sigma_k), static_cast<double>(hs.bias_k));
  if (written < 0) {
    out[0] = '\0';
    return 0;
  }

  // snprintf devolve o tamanho que a string teria sem truncamento.
  const size_t needed = static_cast<size_t>(written);
  return needed < out_len ? needed : out_len - 1;
}

}  // namespace sensors
