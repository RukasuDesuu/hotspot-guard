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
  // Limite à esquerda de K em t; o k_load acima passa a valer em t.
  // Callers antigos zeram has_load_before na inicialização agregada.
  double k_load_before;
  bool has_load_before;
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
  // Campos de detecção (spec §8). Os dois σ do contrato são `float | null`
  // independentes, e um σ sem o outro desenha a banda de um canal só; por isso
  // cada um tem o seu `has_`, em vez de um sinalizador para o par. Null, ausente,
  // não-finito ou ≤ 0 (o contrato declara σ > 0) deixa o canal sem banda, não a
  // resposta inteira inválida: o painel térmico continua valendo.
  double sigma_residual_oil_k;
  double sigma_residual_hs_k;
  bool has_sigma_oil;
  bool has_sigma_hs;
  // False também quando o campo não vem na resposta: um backend anterior à
  // tarefa 4.1 não pontua nada, e "inelegível" é exatamente o que o painel
  // precisa mostrar. Os acumuladores de um passo inelegível valem zero no
  // contrato, e o painel não os desenha — zero ali é ausência de evidência,
  // não evidência de que não há desvio.
  bool detection_eligible;
};

// Sessão do twin a que esta planta posta (StepRequest.session_id no backend).
// Fixa por build: o POST /twin/identify confere que a sessão pedida é a que a
// planta informa em GET /trial, e uma identidade que mudasse durante a
// execução separaria a janela do ensaio do seu próprio backlog. O default é o
// mesmo DEFAULT_SESSION do backend, que valia quando o campo não ia no fio.
#ifndef TWIN_SESSION_ID
#define TWIN_SESSION_ID "default"
#endif
constexpr char kTwinSessionId[] = TWIN_SESSION_ID;
// Mesmos limites de SESSION_ID_MAX_LEN no backend: fora deles, todo POST seria 422.
static_assert(sizeof(kTwinSessionId) > 1 && sizeof(kTwinSessionId) - 1 <= 64,
              "TWIN_SESSION_ID must have 1..64 characters");

// Teto do corpo de request serializado. Seis números com 6 casas decimais e as
// chaves cabem em ~180 bytes, mais ~80 de session_id no pior caso; a folga
// cobre t_sim de vários anos simulados.
constexpr size_t kTwinRequestMaxLen = 320;

// Teto do corpo de resposta que o twin_client lê do stream (kReplyMaxLen - 1
// bytes úteis). Fica aqui, e não em twin_client.cpp, para o teste do decode
// poder medir o pior caso contra ele em vez de repetir o número à mão.
//
// Depois do filtro de desserialização (#105) o pool do documento não depende
// mais de quantos campos o backend manda — mas este buffer sim: corpo maior
// que ele é truncado e cai em bad_reply, perdendo a resposta inteira, curvas
// térmicas incluídas. Com 512 o pior caso de 447 B deixava 64 B de folga, e um
// único campo novo um pouco mais verboso que isso reabriria a #105 pela outra
// porta. 768 dá ~320 B de folga, medida em test_twin_wire, por 256 B de .bss.
constexpr size_t kReplyMaxLen = 768;

// Política de envio (issue #4): até 3 retries após a primeira tentativa, com
// espera dobrando a partir de 100 ms. kTwinAttemptTimeoutMs vai para
// setConnectTimeout e setTimeout do HTTPClient, mas NÃO é um prazo de 500 ms
// por tentativa — o HTTPClient do core 2.0.x não oferece isso:
//  - conexão e leitura são orçamentos independentes (até ~500 ms + leitura);
//  - o timeout de socket tem granularidade de segundo: (500 + 500) / 1000 = 1 s;
//  - na leitura do cabeçalho ele conta o intervalo ENTRE bytes, não o total,
//    então um servidor que goteje bytes mantém a tentativa viva sem limite.
// Contra o backend real (resposta de ~170 bytes) uma tentativa falha em ~1,5 s
// no pior caso, e a rodada inteira em ~6,7 s. De qualquer forma é bem mais que
// o período de 1 s do loop — e é por isso que o envio roda numa task própria,
// fora do loop da planta: o tempo da tentativa não precisa ser exato para que
// a planta não atrase.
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

// Histograma de round-trip para a mediana que o Gate 1 → 2 exige (< 200 ms).
// Round-trip só é observável no cliente, e guardar cada amostra de uma run de
// 3600 custaria 14 KB. Baldes de 5 ms (800 B): p50_ms() devolve o limite
// superior do balde e o gate compara com `<` estrito, então a faixa de
// medianas reais que reprova um link bom é [195, 200) ms — com 10 ms era
// [190, 200).
class RttHistogram {
 public:
  static constexpr uint32_t kBucketMs = 5;
  static constexpr size_t kBuckets = 200;  // Último balde acumula tudo ≥ 995 ms

  void record(uint32_t rtt_ms);

  // Limite superior do balde que contém a mediana (estimativa conservadora:
  // nunca menor que a mediana real). 0 se vazio.
  uint32_t p50_ms() const;

  uint32_t count() const { return count_; }

 private:
  uint32_t buckets_[kBuckets] = {};
  uint32_t count_ = 0;
};

#endif  // TWIN_WIRE_H_
