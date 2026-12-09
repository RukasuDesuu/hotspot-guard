// Injeção de falha (fault_inject) no host: whitelist, máquina de estados e a
// degradação que chega na EDO.
//
// O contrato que importa: só os identificadores da spec §9 passam; a task HTTP
// apenas enfileira e a planta só muda em apply(), na fronteira de amostra;
// repetir o pedido não desloca o instante da falha; os números que cada tipo
// aplica são os da tabela da spec §9; e nada degrada a planta antes de
// `since_s`.
#include <math.h>
#include <stdio.h>
#include <string.h>
#include <unity.h>

#include "fault_inject.h"
#include "plant.h"

using fault_inject::Controller;
using fault_inject::Effect;
using fault_inject::Reply;
using fault_inject::State;
using fault_inject::Status;
using fault_inject::Type;

namespace {

constexpr double kStep = 60.0;  // Grade de amostragem do loop da planta

Controller ctl;

// Tipo reconhecido a partir do identificador, ou falha o teste: deixa as
// asserções abaixo lendo "F-001" como o cliente HTTP escreve.
Type TypeOf(const char* id) {
  Type type = Type::kNone;
  TEST_ASSERT_TRUE_MESSAGE(fault_inject::type_from_id(id, type), id);
  return type;
}

bool Inject(const char* body) {
  Type type = Type::kNone;
  return fault_inject::parse_inject(body, strlen(body), type);
}

}  // namespace

void setUp() { ctl = Controller(); }
void tearDown() {}

void test_whitelist_accepts_only_the_spec_ids() {
  Type type = Type::kNone;
  TEST_ASSERT_TRUE(fault_inject::type_from_id("F-001", type));
  TEST_ASSERT_EQUAL(Type::kFanFailure, type);
  TEST_ASSERT_TRUE(fault_inject::type_from_id("F-005", type));
  TEST_ASSERT_EQUAL(Type::kCyclicOverload, type);
  TEST_ASSERT_TRUE(fault_inject::type_from_id("none", type));
  TEST_ASSERT_EQUAL(Type::kNone, type);
  // Nada fora da tabela: nem vizinhos plausíveis, nem caixa diferente, nem
  // um tipo que a suíte não descreve.
  TEST_ASSERT_FALSE(fault_inject::type_from_id("F-006", type));
  TEST_ASSERT_FALSE(fault_inject::type_from_id("f-001", type));
  TEST_ASSERT_FALSE(fault_inject::type_from_id("F-001 ", type));
  TEST_ASSERT_FALSE(fault_inject::type_from_id("", type));
  TEST_ASSERT_FALSE(fault_inject::type_from_id(nullptr, type));
  // Ida e volta por todos os tipos.
  const Type all[] = {Type::kNone,     Type::kFanFailure,  Type::kRadiatorFouling,
                      Type::kOilAging, Type::kHotspotBias, Type::kCyclicOverload};
  for (Type t : all) {
    Type back = Type::kNone;
    TEST_ASSERT_TRUE(fault_inject::type_from_id(fault_inject::type_id(t), back));
    TEST_ASSERT_EQUAL(t, back);
  }
}

void test_parse_rejects_anything_but_one_known_type() {
  TEST_ASSERT_TRUE(Inject("{\"type\": \"F-002\"}"));
  TEST_ASSERT_FALSE(Inject("{\"type\": \"F-009\"}"));
  TEST_ASSERT_FALSE(Inject("{\"type\": 1}"));
  TEST_ASSERT_FALSE(Inject("{\"tipo\": \"F-001\"}"));
  // Membro a mais: um corpo que tenta passar multiplicadores próprios não é
  // aceito com a parte conhecida, é recusado inteiro.
  TEST_ASSERT_FALSE(Inject("{\"type\": \"F-001\", \"mul_tau_o\": 9}"));
  TEST_ASSERT_FALSE(Inject("{}"));
  TEST_ASSERT_FALSE(Inject("[]"));
  TEST_ASSERT_FALSE(Inject("nao e json"));
  Type type = Type::kNone;
  TEST_ASSERT_FALSE(fault_inject::parse_inject(nullptr, 0, type));
}

void test_the_table_is_the_spec_table() {
  const Effect fan = fault_inject::effect_of(TypeOf("F-001"));
  TEST_ASSERT_EQUAL_DOUBLE(1.4, fan.mul_tau_o);
  const Effect radiator = fault_inject::effect_of(TypeOf("F-002"));
  TEST_ASSERT_EQUAL_DOUBLE(1.15, radiator.mul_dtheta_or);
  const Effect aging = fault_inject::effect_of(TypeOf("F-003"));
  TEST_ASSERT_EQUAL_DOUBLE(0.02, aging.drift_dtheta_or_k_per_day);
  const Effect bias = fault_inject::effect_of(TypeOf("F-004"));
  TEST_ASSERT_EQUAL_FLOAT(2.0f, bias.bias_hotspot_k);
  const Effect overload = fault_inject::effect_of(TypeOf("F-005"));
  TEST_ASSERT_EQUAL_DOUBLE(1.3, overload.k_scale);
  // Cada tipo mexe num campo só: somar dois efeitos sem querer produziria um
  // resíduo que nenhum cenário da suíte descreve.
  TEST_ASSERT_EQUAL_DOUBLE(1.0, fan.mul_dtheta_or);
  TEST_ASSERT_EQUAL_DOUBLE(1.0, fan.k_scale);
  TEST_ASSERT_EQUAL_FLOAT(0.0f, fan.bias_hotspot_k);
  TEST_ASSERT_EQUAL_DOUBLE(1.0, bias.mul_tau_o);
  TEST_ASSERT_EQUAL_DOUBLE(1.0, overload.mul_dtheta_or);
  // Nenhum efeito da tabela vale antes de ser ativado.
  TEST_ASSERT_FALSE(isfinite(fan.since_s));
}

void test_nothing_is_degraded_before_the_injection() {
  ctl.apply(0.0);
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request(TypeOf("F-001")));
  ctl.apply(3600.0);
  const Effect& effect = ctl.effect();
  // Antes de since_s, os parâmetros são exatamente os de placa.
  const PlantParams before = fault_inject::params_at(kPlantNominal, effect, 3599.0);
  TEST_ASSERT_EQUAL_DOUBLE(kPlantNominal.tau_o_s, before.tau_o_s);
  TEST_ASSERT_EQUAL_DOUBLE(1.0, fault_inject::load_scale(effect, 3599.0));
  TEST_ASSERT_EQUAL_FLOAT(0.0f, fault_inject::hotspot_bias_k(effect, 3599.0));
  // E valem do próprio instante da injeção em diante.
  const PlantParams at = fault_inject::params_at(kPlantNominal, effect, 3600.0);
  TEST_ASSERT_EQUAL_DOUBLE(kPlantNominal.tau_o_s * 1.4, at.tau_o_s);
  TEST_ASSERT_EQUAL_DOUBLE(kPlantNominal.dtheta_or_k, at.dtheta_or_k);
  TEST_ASSERT_EQUAL_DOUBLE(kPlantNominal.dtheta_hr_k, at.dtheta_hr_k);
  TEST_ASSERT_EQUAL_DOUBLE(kPlantNominal.tau_w_s, at.tau_w_s);
}

void test_aging_drift_counts_from_the_injection() {
  ctl.apply(0.0);
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request(TypeOf("F-003")));
  ctl.apply(21600.0);  // 6 h, o instante da suíte (spec §9)
  const Effect& effect = ctl.effect();
  // Um dia depois da injeção, e não um dia depois do boot: +0,02 K.
  const PlantParams one_day = fault_inject::params_at(kPlantNominal, effect, 21600.0 + 86400.0);
  TEST_ASSERT_DOUBLE_WITHIN(1e-12, kPlantNominal.dtheta_or_k + 0.02, one_day.dtheta_or_k);
  const PlantParams start = fault_inject::params_at(kPlantNominal, effect, 21600.0);
  TEST_ASSERT_EQUAL_DOUBLE(kPlantNominal.dtheta_or_k, start.dtheta_or_k);
}

void test_a_nan_time_leaves_the_plant_nominal() {
  ctl.apply(0.0);
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request(TypeOf("F-001")));
  ctl.apply(600.0);
  const PlantParams params = fault_inject::params_at(kPlantNominal, ctl.effect(), NAN);
  TEST_ASSERT_EQUAL_DOUBLE(kPlantNominal.tau_o_s, params.tau_o_s);
  TEST_ASSERT_EQUAL_DOUBLE(1.0, fault_inject::load_scale(ctl.effect(), NAN));
}

void test_injection_takes_effect_only_at_the_next_apply() {
  ctl.apply(600.0);
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request(TypeOf("F-005")));
  TEST_ASSERT_EQUAL(State::kPending, ctl.status().state);
  // Enquanto o loop não aplica, a planta segue nominal — nenhuma amostra sai
  // com meia falha dentro.
  TEST_ASSERT_EQUAL_DOUBLE(1.0, fault_inject::load_scale(ctl.effect(), 600.0));
  TEST_ASSERT_TRUE(ctl.apply(600.0 + kStep));
  const Status st = ctl.status();
  TEST_ASSERT_EQUAL(State::kActive, st.state);
  TEST_ASSERT_EQUAL_DOUBLE(660.0, st.since_s);
  TEST_ASSERT_EQUAL_DOUBLE(1.3, fault_inject::load_scale(ctl.effect(), 660.0));
  // Um tick sem pedido novo não "reativa" nada: o gancho do log só dispara na
  // mudança.
  TEST_ASSERT_FALSE(ctl.apply(720.0));
  TEST_ASSERT_EQUAL_DOUBLE(660.0, ctl.status().since_s);
}

void test_repeating_the_request_does_not_move_the_injection_instant() {
  ctl.apply(0.0);
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request(TypeOf("F-001")));
  ctl.apply(kStep);
  // Cliente que perdeu a resposta e reenvia: aceito, e since_s onde estava —
  // é dele que sai o atraso de detecção que o Gate 4 → 5 mede.
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request(TypeOf("F-001")));
  TEST_ASSERT_FALSE(ctl.apply(2 * kStep));
  TEST_ASSERT_EQUAL_DOUBLE(kStep, ctl.status().since_s);
  TEST_ASSERT_EQUAL(State::kActive, ctl.status().state);
}

void test_a_second_fault_is_refused_while_one_is_active() {
  ctl.apply(0.0);
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request(TypeOf("F-001")));
  // Nem pendente nem ativa aceita troca: duas falhas somadas não são cenário
  // nenhum da spec §9.
  TEST_ASSERT_EQUAL(Reply::kConflict, ctl.request(TypeOf("F-002")));
  ctl.apply(kStep);
  TEST_ASSERT_EQUAL(Reply::kConflict, ctl.request(TypeOf("F-002")));
  TEST_ASSERT_EQUAL(Type::kFanFailure, ctl.status().type);
  TEST_ASSERT_EQUAL_DOUBLE(1.4, ctl.effect().mul_tau_o);
}

void test_clearing_restores_the_nominal_plant_and_frees_the_slot() {
  ctl.apply(0.0);
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request(TypeOf("F-004")));
  ctl.apply(kStep);
  TEST_ASSERT_EQUAL_FLOAT(2.0f, fault_inject::hotspot_bias_k(ctl.effect(), kStep));
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request(Type::kNone));
  TEST_ASSERT_EQUAL(State::kClearPending, ctl.status().state);
  // Como a injeção, a remoção vale só na fronteira seguinte.
  TEST_ASSERT_EQUAL_FLOAT(2.0f, fault_inject::hotspot_bias_k(ctl.effect(), kStep));
  TEST_ASSERT_TRUE(ctl.apply(2 * kStep));
  TEST_ASSERT_EQUAL(State::kCleared, ctl.status().state);
  TEST_ASSERT_EQUAL(Type::kNone, ctl.status().type);
  TEST_ASSERT_FALSE(isfinite(ctl.status().since_s));
  TEST_ASSERT_EQUAL_FLOAT(0.0f, fault_inject::hotspot_bias_k(ctl.effect(), 1e9));
  TEST_ASSERT_EQUAL_DOUBLE(kPlantNominal.tau_o_s,
                           fault_inject::params_at(kPlantNominal, ctl.effect(), 1e9).tau_o_s);
  // Com a planta limpa, a próxima falha entra: é assim que a suíte roda dois
  // cenários sem reiniciar o ESP32.
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request(TypeOf("F-002")));
  TEST_ASSERT_TRUE(ctl.apply(3 * kStep));
  TEST_ASSERT_EQUAL_DOUBLE(180.0, ctl.status().since_s);
}

void test_clearing_a_pending_fault_never_reaches_the_plant() {
  ctl.apply(0.0);
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request(TypeOf("F-001")));
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request(Type::kNone));
  // Nada a desfazer e nada a aplicar: volta a idle sem gastar um tick.
  TEST_ASSERT_EQUAL(State::kIdle, ctl.status().state);
  TEST_ASSERT_FALSE(ctl.apply(kStep));
  TEST_ASSERT_EQUAL_DOUBLE(1.0, ctl.effect().mul_tau_o);
  // E limpar uma planta já limpa é aceito, para a suíte poder resetar sem
  // saber em que estado o firmware está.
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request(Type::kNone));
  TEST_ASSERT_EQUAL(State::kIdle, ctl.status().state);
}

void test_status_json_carries_the_whole_effect() {
  ctl.apply(0.0);
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request(TypeOf("F-001")));
  ctl.apply(21600.0);
  char out[fault_inject::kStatusMaxLen];
  const size_t n =
      fault_inject::format_status(ctl.status(), ctl.effect(), "sessao-1", out, sizeof(out));
  TEST_ASSERT_GREATER_THAN(0u, n);
  TEST_ASSERT_EQUAL(n, strlen(out));
  TEST_ASSERT_NOT_NULL(strstr(out, "\"session_id\":\"sessao-1\""));
  TEST_ASSERT_NOT_NULL(strstr(out, "\"type\":\"F-001\""));
  TEST_ASSERT_NOT_NULL(strstr(out, "\"state\":\"active\""));
  TEST_ASSERT_NOT_NULL(strstr(out, "\"since_s\":21600"));
  TEST_ASSERT_NOT_NULL(strstr(out, "\"mul_tau_o\":1.4"));
  TEST_ASSERT_NOT_NULL(strstr(out, "\"k_scale\":1"));
  // Um buffer curto não escreve nada pela metade.
  char small[16];
  TEST_ASSERT_EQUAL(0u, fault_inject::format_status(ctl.status(), ctl.effect(), "sessao-1", small,
                                                    sizeof(small)));
}

void test_status_json_before_any_tick_has_no_time_and_no_fault() {
  char out[fault_inject::kStatusMaxLen];
  const size_t n =
      fault_inject::format_status(ctl.status(), ctl.effect(), "sessao-1", out, sizeof(out));
  TEST_ASSERT_GREATER_THAN(0u, n);
  TEST_ASSERT_NOT_NULL(strstr(out, "\"type\":\"none\""));
  TEST_ASSERT_NOT_NULL(strstr(out, "\"state\":\"idle\""));
  TEST_ASSERT_NOT_NULL(strstr(out, "\"t_s\":0"));
  // NAN não é JSON: o instante ausente sai como null, como nas rotas /trial.
  TEST_ASSERT_NOT_NULL(strstr(out, "\"since_s\":null"));
}

void test_state_names_are_all_distinct() {
  const State all[] = {State::kIdle, State::kPending, State::kActive, State::kClearPending,
                       State::kCleared};
  for (size_t i = 0; i < sizeof(all) / sizeof(all[0]); ++i) {
    TEST_ASSERT_GREATER_THAN(0u, strlen(fault_inject::state_name(all[i])));
    for (size_t j = i + 1; j < sizeof(all) / sizeof(all[0]); ++j) {
      TEST_ASSERT_NOT_EQUAL(
          0, strcmp(fault_inject::state_name(all[i]), fault_inject::state_name(all[j])));
    }
  }
}

void test_clear_pending_refuses_another_fault_but_accepts_the_clear() {
  ctl.apply(0.0);
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request(TypeOf("F-001")));
  ctl.apply(kStep);
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request(Type::kNone));
  TEST_ASSERT_EQUAL(State::kClearPending, ctl.status().state);
  // A remoção está a caminho da planta: trocar de falha agora atropelaria o
  // instante em que ela sai.
  TEST_ASSERT_EQUAL(Reply::kConflict, ctl.request(TypeOf("F-002")));
  TEST_ASSERT_EQUAL(Reply::kConflict, ctl.request(TypeOf("F-001")));
  // Repetir a remoção é aceito, para um cliente que perdeu a resposta.
  TEST_ASSERT_EQUAL(Reply::kAccepted, ctl.request(Type::kNone));
  TEST_ASSERT_EQUAL(State::kClearPending, ctl.status().state);
}

void test_is_busy_covers_every_state_with_a_pending_decision() {
  TEST_ASSERT_FALSE(fault_inject::is_busy(State::kIdle));
  TEST_ASSERT_TRUE(fault_inject::is_busy(State::kPending));
  TEST_ASSERT_TRUE(fault_inject::is_busy(State::kActive));
  TEST_ASSERT_TRUE(fault_inject::is_busy(State::kClearPending));
  TEST_ASSERT_FALSE(fault_inject::is_busy(State::kCleared));
}

void test_parse_rejects_wrong_json_types_and_oversized_bodies() {
  TEST_ASSERT_FALSE(Inject("{\"type\": null}"));
  TEST_ASSERT_FALSE(Inject("{\"type\": true}"));
  TEST_ASSERT_FALSE(Inject("{\"type\": [\"F-001\"]}"));
  TEST_ASSERT_FALSE(Inject("{\"type\": {\"id\": \"F-001\"}}"));
  // Chave repetida: o ArduinoJson 6 sobrescreve, então o objeto tem um membro
  // e vale o último valor. Fica assertado para ser decisão, e não surpresa; os
  // dois valores são da whitelist, então o pior caso é o cliente receber o
  // segundo tipo — e a resposta 202 diz qual entrou.
  {
    const char* duplicated = "{\"type\":\"F-001\",\"type\":\"F-002\"}";
    Type last = Type::kNone;
    TEST_ASSERT_TRUE(fault_inject::parse_inject(duplicated, strlen(duplicated), last));
    TEST_ASSERT_EQUAL(Type::kRadiatorFouling, last);
  }
  // Valor mais longo que o pool do StaticJsonDocument (64 B além do objeto):
  // é o caminho de NoMemory do deserializeJson, e não a whitelist, porque o
  // documento nem chega a ser montado. 200 bytes passam de qualquer folga.
  char big[256];
  char value[201];
  memset(value, 'A', sizeof(value) - 1);
  value[sizeof(value) - 1] = '\0';
  const int n = snprintf(big, sizeof(big), "{\"type\": \"%s\"}", value);
  TEST_ASSERT_GREATER_THAN(200, n);
  TEST_ASSERT_FALSE(Inject(big));
  // E um valor que cabe no pool mas não está na lista continua recusado pela
  // whitelist — os dois caminhos de recusa, não um no lugar do outro.
  TEST_ASSERT_FALSE(Inject("{\"type\": \"F-001   \"}"));
  char padded[600];
  memset(padded, ' ', sizeof(padded));
  padded[sizeof(padded) - 1] = '\0';
  memcpy(padded, "{\"type\":\"F-001\"}", 17);
  // Espaços depois do objeto não mudam o veredito: o que não cabe é o conteúdo.
  TEST_ASSERT_TRUE(Inject(padded));
}

void test_the_token_of_a_build_without_one_refuses_everything() {
  // Default do firmware: sem token no build, a rota não autentica ninguém.
  TEST_ASSERT_FALSE(fault_inject::token_matches("", "hotspot-local"));
  TEST_ASSERT_FALSE(fault_inject::token_matches("", ""));
  TEST_ASSERT_FALSE(fault_inject::token_matches(nullptr, "x"));
  TEST_ASSERT_FALSE(fault_inject::token_matches("bancada-1", nullptr));
}

void test_the_token_matches_only_the_exact_value() {
  TEST_ASSERT_TRUE(fault_inject::token_matches("bancada-1", "bancada-1"));
  TEST_ASSERT_FALSE(fault_inject::token_matches("bancada-1", "bancada-2"));
  TEST_ASSERT_FALSE(fault_inject::token_matches("bancada-1", "bancada-11"));
  TEST_ASSERT_FALSE(fault_inject::token_matches("bancada-1", "bancada-"));
  TEST_ASSERT_FALSE(fault_inject::token_matches("bancada-1", "Bancada-1"));
  TEST_ASSERT_FALSE(fault_inject::token_matches("bancada-1", ""));
}

void test_only_local_addresses_are_accepted() {
  TEST_ASSERT_TRUE(fault_inject::is_local_ipv4(127, 0));
  TEST_ASSERT_TRUE(fault_inject::is_local_ipv4(10, 0));
  TEST_ASSERT_TRUE(fault_inject::is_local_ipv4(10, 255));
  TEST_ASSERT_TRUE(fault_inject::is_local_ipv4(192, 168));
  TEST_ASSERT_TRUE(fault_inject::is_local_ipv4(169, 254));  // gateway do Wokwi
  // Bordas do /12 do 172: 172.16 e 172.31 entram, 172.15 e 172.32 não.
  TEST_ASSERT_TRUE(fault_inject::is_local_ipv4(172, 16));
  TEST_ASSERT_TRUE(fault_inject::is_local_ipv4(172, 31));
  TEST_ASSERT_FALSE(fault_inject::is_local_ipv4(172, 15));
  TEST_ASSERT_FALSE(fault_inject::is_local_ipv4(172, 32));
  TEST_ASSERT_FALSE(fault_inject::is_local_ipv4(192, 169));
  TEST_ASSERT_FALSE(fault_inject::is_local_ipv4(169, 253));
  TEST_ASSERT_FALSE(fault_inject::is_local_ipv4(8, 8));
  TEST_ASSERT_FALSE(fault_inject::is_local_ipv4(0, 0));
  TEST_ASSERT_FALSE(fault_inject::is_local_ipv4(11, 0));
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_whitelist_accepts_only_the_spec_ids);
  RUN_TEST(test_parse_rejects_anything_but_one_known_type);
  RUN_TEST(test_the_table_is_the_spec_table);
  RUN_TEST(test_nothing_is_degraded_before_the_injection);
  RUN_TEST(test_aging_drift_counts_from_the_injection);
  RUN_TEST(test_a_nan_time_leaves_the_plant_nominal);
  RUN_TEST(test_injection_takes_effect_only_at_the_next_apply);
  RUN_TEST(test_repeating_the_request_does_not_move_the_injection_instant);
  RUN_TEST(test_a_second_fault_is_refused_while_one_is_active);
  RUN_TEST(test_clearing_restores_the_nominal_plant_and_frees_the_slot);
  RUN_TEST(test_clearing_a_pending_fault_never_reaches_the_plant);
  RUN_TEST(test_clear_pending_refuses_another_fault_but_accepts_the_clear);
  RUN_TEST(test_is_busy_covers_every_state_with_a_pending_decision);
  RUN_TEST(test_parse_rejects_wrong_json_types_and_oversized_bodies);
  RUN_TEST(test_the_token_of_a_build_without_one_refuses_everything);
  RUN_TEST(test_the_token_matches_only_the_exact_value);
  RUN_TEST(test_only_local_addresses_are_accepted);
  RUN_TEST(test_status_json_carries_the_whole_effect);
  RUN_TEST(test_status_json_before_any_tick_has_no_time_and_no_fault);
  RUN_TEST(test_state_names_are_all_distinct);
  return UNITY_END();
}
