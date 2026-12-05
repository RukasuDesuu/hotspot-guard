---
title: Digital Twin de Transformador de Potência com Detecção de Falhas
plataforma: ESP32 (Wokwi) + serviço Python (FastAPI)
norma-base: IEC 60076-7 (loading guide for oil-immersed transformers)
versão: 0.1
---

# 1. Objetivo

Implementar um digital twin de um transformador de potência (classe distribuição, ONAN) rodando em paralelo a uma planta simulada num ESP32, detectando falhas incipientes via análise estatística do resíduo térmico e estimando perda de vida útil da isolação.

# 2. Escopo

**Dentro:**
- Planta simulada no firmware do ESP32 (modelo térmico + injeção de falhas).
- Modelo IEC 60076-7 executando no backend como twin.
- Identificação paramétrica com quantificação de incerteza.
- Detecção de falha por CUSUM sobre resíduo normalizado.
- Cálculo de perda de vida útil (Arrhenius/Montsinger).
- Suíte de testes automatizada + relatório versionado.

**Fora:**
- Hardware físico (fica pra V2).
- Modelagem eletromagnética; só térmica.
- Múltiplas unidades / SCADA hierárquico.

# 3. Arquitetura

```
┌─────────────────────────┐         HTTP           ┌──────────────────────────┐
│  ESP32 (Wokwi)          │ ─── POST /twin/step ─→ │  FastAPI backend         │
│  ─ planta térmica sim.  │ ←─── JSON response ─── │  ─ modelo IEC nominal    │
│  ─ leitura "sensores"   │                        │  ─ CUSUM + banda incert. │
│  ─ injeção de falha     │                        │  ─ estimador de vida     │
│  ─ dashboard local HTML │                        │  ─ log estruturado       │
└─────────────────────────┘                        └──────────────────────────┘
                                                              │
                                                              ▼
                                                    ┌──────────────────┐
                                                    │  InfluxDB +       │
                                                    │  Grafana (opc.)   │
                                                    └──────────────────┘
```

# 4. Modelo físico (IEC 60076-7)

**Óleo de topo:**
$$\tau_o \frac{d\theta_o}{dt} = -(\theta_o - \theta_a) + \Delta\theta_{or}\left[\frac{1 + R K^2}{1+R}\right]^x$$

**Ponto quente (hotspot):**
$$\tau_w \frac{d\Delta\theta_h}{dt} = -\Delta\theta_h + \Delta\theta_{hr} K^y$$
$$\theta_h = \theta_o + \Delta\theta_h$$

**Parâmetros nominais (unidade de referência 25 MVA ONAN):**

| Símbolo         | Valor típico | Descrição                                  |
|-----------------|--------------|--------------------------------------------|
| τ_o             | 150 min      | Constante de tempo do óleo                 |
| τ_w             | 7 min        | Constante de tempo do enrolamento          |
| Δθ_or           | 55 K         | Elevação nominal do óleo                   |
| Δθ_hr           | 23 K         | Gradiente hotspot-óleo nominal             |
| R               | 6            | Razão perdas em carga / perdas em vazio    |
| x               | 0.8          | Expoente do óleo (ONAN)                    |
| y               | 1.3          | Expoente do enrolamento (ONAN)             |
| K = I/I_r       | 0–1.5        | Fator de carga instantâneo                 |

**Perda de vida (referência 98 °C):**
$$V = 2^{(\theta_h - 98)/6}, \qquad L(t) = \int_0^t V(\tau)\, d\tau$$

# 5. Firmware (ESP32)

- Loop principal 1 Hz (compressão de tempo: 1 s real = 60 s simulados → 24 h em 24 min).
- Integração numérica: RK4 passo fixo.
- Entradas: perfil diário de carga I(t) — curva ONS residencial padrão embarcada em flash.
- "Sensores" simulados: θ_óleo + θ_hotspot com ruído gaussiano configurável (σ ≈ 0.3 K) + bias opcional (falha).
- Injeção de falha via endpoint POST local `/fault/inject` do próprio ESP32 (não expor à internet).
- Comunicação com backend via HTTP JSON, retry exponencial, buffer circular de 300 amostras se offline.
- Dashboard HTML servido no `/`: duas curvas sobrepostas (medido vs. previsto), resíduo, CUSUM, LEDs de status.

# 6. Backend (FastAPI)

**Endpoints:**

| Método | Rota                | Descrição                                              |
|--------|---------------------|--------------------------------------------------------|
| POST   | `/twin/step`        | Recebe amostra, retorna predição + resíduo + estado    |
| POST   | `/twin/identify`    | Executa LS sobre janela de dados de ensaio             |
| GET    | `/twin/state`       | Estado atual: parâmetros, IC, vida acumulada           |
| POST   | `/tests/run`        | Dispara suíte de testes contra planta simulada         |
| GET    | `/report/latest`    | PDF/HTML do último relatório                           |

**Contrato `/twin/step`:**
```json
// request
{ "t": 1234.5, "I_load": 0.82, "theta_amb": 25.0,
  "theta_oil_meas": 68.4, "theta_hs_meas": 84.2 }

// response
{ "theta_oil_pred": 67.9, "theta_hs_pred": 83.7,
  "residual_oil": 0.5, "residual_hs": 0.5,
  "sigma_residual_oil_k": 0.32, "sigma_residual_hs_k": 0.36,
  "cusum_pos": 2.1, "cusum_neg": 0.0,
  "alarm": "none",                    // none | warning | critical
  "fault_hypothesis": null,           // cooling_loss | sensor_bias | aging | overload
  "life_consumed_h": 0.0142,
  "detection_eligible": true }        // CUSUM pronto para a amostra
```

Na API 0.9.0, `/twin/identify` informa `qualification` e `activated`.
`/twin/state` separa os parâmetros/IC ativos do `candidate` da tentativa mais
recente (null enquanto executa ou se falhou) e expõe `qualification` e
`detection_eligible`. Falha ou
interrupção deixa a sessão `unidentified`; rejeição de parâmetros fica
`rejected`, preserva o modelo ativo anterior e bloqueia a detecção.

A API 0.10.0 deve acrescentar `confidence_simultaneous_95` à resposta de
`POST /twin/identify`: quatro pares `[low, high]` em SI com cobertura conjunta
aproximada de pelo menos 95%, pelo método de Bonferroni descrito na §7.
`confidence_95` continua marginal, com a mesma semântica e persistência;
`GET /twin/state` e os registros existentes não mudam. Os intervalos
simultâneos são derivados do ajuste e retornados nessa resposta, sem nova
persistência nem mudança na qualificação por ±10% da placa.

A API 0.11.0 acrescenta `sigma_residual_oil_k` e `sigma_residual_hs_k` a
`POST /twin/step` e `GET /twin/state`. Cada campo é positivo ou `null` e
descreve o instante `t` da amostra da resposta. O state mostra a banda
somente para a revisão qualificada atual, depois do primeiro passo gravado.
Uma repetição de passo devolve os σ gravados para aquele instante e a
elegibilidade da revisão atual. Em passos novos os campos ficam nulos durante um ensaio,
após uma recusa ou falha, quando falta covariância (inclusive em bancos
anteriores à 0.11.0) ou quando os sorteios atingem o limite de tentativas.

A API 0.12.0 preenche `cusum_pos` e `cusum_neg` com os máximos entre os dois
canais em cada sentido. Ambos são magnitudes não negativas. O backend
persiste os quatro acumuladores, a prontidão e o `k` usado junto com a amostra
e o estado térmico. `/twin/state` expõe a prontidão da última amostra da
revisão qualificada sob o `k` atual. Um replay devolve os escores originais se
o passo estava pronto, sua revisão ainda está qualificada e ativa e o `k`
gravado coincide com o atual. Nos demais casos, incluindo passos anteriores
à 0.12.0, devolve os escores em zero e `detection_eligible=false`.
A predição, os resíduos, os σ e a vida seguem os valores gravados no passo.

A API 0.13.0 preenche `alarm` nas faixas da §8 sobre o maior dos quatro
acumuladores, e acrescenta duas condições ao parágrafo acima. Primeira: o
escore gravado também vale só para os σ de sensor que o produziram, porque
`z = r/σ_r` e `σ_r` é construído a partir deles. Um passo gravado com outros σ,
**ou sem σ nenhum gravado** — o caso de todo banco anterior à 0.13.0, que não
tem a coluna —, cai na mesma regra dos demais casos: escores em zero e
`detection_eligible=false`, mesmo com `k` e revisão coincidentes. Segunda: o
alarme gravado é devolvido enquanto `h` e a banda de liberação que o
produziram continuarem valendo; sob limiares mudados, o alarme é derivado do
escore gravado outra vez, sem histerese, de modo que a resposta nunca traz
`none` ao lado de um escore acima de `h`.

As transições de alarme vão para o log estruturado como `alarm_transition`,
emitido depois do commit da amostra e por isso fora da seção crítica: duas
amostras da mesma sessão em voo ao mesmo tempo podem ser registradas fora de
ordem. Cada registro traz `session_id` e o `t` simulado, e é por esse `t`, por
sessão, que um consumidor ordena as transições — não pela ordem de chegada.

A API 0.14.0 preenche `fault_hypothesis` em `POST /twin/step`. O valor é um
dos quatro do enum ou `null`, e descreve o passo da resposta. Só passos que o
detector pontuou recebem hipótese; os demais vêm `null`, como os escores. A
classificação lê, da própria sessão e revisão e só entre os passos que o
detector pontuou (a carência fica de fora), duas janelas do resíduo, em σ e em
kelvin, mais o pico de `I_load` da última hora, e segue a árvore da §8:

- **janela de subida**: os passos depois do último em que o maior dos quatro
  acumuladores caiu ou ficou em zero, até o passo da resposta, inclusive, e no
  máximo 3 h. Fica vazia quando o próprio passo da resposta é o que caiu, e
  pode ter uma única amostra;
- **janela anterior**: as 24 h que terminam no começo do episódio de alarme
  corrente, isto é, o dia antes dele, sem o passo da resposta. O começo é o
  último passo cujo alarme foi `none`, mas alarmes separados por menos de 24 h
  de silêncio são um episódio só; um alarme sem começo registrado (primeiro
  passo pontuado depois de um reset) começa o episódio em si mesmo.

As duas origens são as do detector, gravadas por passo, e um intervalo que
zera os acumuladores (> 120 s) recomeça as duas. Enquanto a janela de subida
tiver menos de 10 passos, a resposta repete a hipótese do passo anterior do
mesmo episódio, quando há uma. Com `alarm = "none"` a hipótese é sempre `null`.
A hipótese é persistida junto da amostra, então um replay devolve a que foi
reportada; um replay cujo alarme resulte `none` devolve `null`, e um cujo
alarme resulte acima de `none` num passo gravado como `none` (limiar alterado
desde então) é classificado de novo a partir das origens gravadas. `GET /twin/state` não
muda.

# 7. Identificação paramétrica

- Ensaio automatizado: patamar em K = 0.3 por 7 τ_o nominais, degrau para
  K = 1.0 por mais 7 τ_o nominais e PRBS de amplitude ±0.15 por 6 h simuladas.
  O ajuste usa as amostras desde o início do primeiro patamar até o fim da PRBS,
  incluindo o transitório do degrau. A janela completa tem 147.600 s simulados
  para a unidade de referência (2.461 amostras a cada 60 s).
- Estimador: mínimos quadrados não-lineares (`scipy.optimize.least_squares`) sobre {τ_o, τ_w, Δθ_or, Δθ_hr}.
- Fixos por placa: R, x, y (não identificáveis com boa condição no ensaio proposto).
- Incerteza marginal: matriz de covariância via jacobiano no ótimo → IC 95%
  para cada parâmetro, preservados em `confidence_95`.
- Incerteza conjunta: os quatro parâmetros formam uma família de ICs
  simultâneos de 95% por Bonferroni: meia-largura
  `t.ppf(1 - 0.05/(2*4), 2*N - 6) * sqrt(diag(covariance))`.
  Os dois estados iniciais auxiliares entram nos graus de liberdade, mas não
  na família de quatro parâmetros. A cobertura é aproximada, sob as mesmas
  hipóteses de linearização local e resíduos independentes/homocedásticos
  usadas pela covariância; Bonferroni não corrige violações dessas hipóteses.
  A correção controla o erro da família sem exigir independência entre os
  parâmetros ([NIST](https://itl.nist.gov/div898/handbook/prc/section4/prc473.htm)).
- Critério de aceitação do twin: cada parâmetro identificado deve cair dentro de ±10 % do valor de placa; caso contrário, alerta e não entra em serviço.

# 8. Detecção de falhas

- Resíduo normalizado por canal: r̃(t) = r(t) / σ_r(t). Cada revisão
  qualificada usa 500 vetores correlacionados pela covariância do ajuste,
  restritos aos limites físicos da identificação. Os mesmos membros
  acompanham a trajetória térmica da sessão. O hotspot de cada membro
  é a soma do óleo e do gradiente hotspot–óleo.
- Banda preditiva aproximada do resíduo: ±1,96 σ_r centrada em zero, com
  σ_r = max(10⁻⁶ K, √(s²_ensemble + σ²_sensor)). A fórmula assume
  independência entre a incerteza paramétrica e a observação. O backend
  usa σ_sensor = 0,3 K por canal por padrão, como o firmware, e aceita
  valores finitos não negativos em `TWIN_SENSOR_SIGMA_OIL_K` e
  `TWIN_SENSOR_SIGMA_HS_K`. Configure os valores antes de iniciar o backend
  quando o ruído da planta for diferente.
- CUSUM bilateral de Page por canal. Para z = r̃(t), o acumulador positivo
  avança por P ← max(0, P + z − k) e o negativo por N ← max(0, N − z − k).
  `TWIN_CUSUM_K` (padrão `0.5`, k ≥ 0) e `TWIN_CUSUM_H` (padrão `12.0`, h > 0)
  aceitam valores finitos e são lidos ao iniciar o backend. O padrão de `h`
  saiu de medição da taxa de falso alarme na tarefa 4.3, não de escolha de
  projeto: ver `docs/validation/alarm-4-3.md`. O primeiro passo
  sob um `k` diferente parte de acumuladores zerados.
- O CUSUM inicia na primeira amostra com os dois σ positivos e finitos
  gravada a partir de `5 × max(τ_o, τ_w)` segundos simulados após a primeira
  amostra da revisão qualificada. Uma lacuna acima de duas cadências (120 s
  simulados) zera os acumuladores antes da próxima amostra. Acima de 30 min
  simulados, a próxima amostra também reinicia a carência para deixar decair
  o erro da previsão com entradas interpoladas. Esse limite de 30 min foi
  verificado com o perfil diário nominal e os padrões do detector.
  Uma fila de amostras recebidas de uma vez na cadência nominal preserva a
  continuidade. Durante ensaio, carência ou indisponibilidade da banda,
  o passo fica inelegível com escores zerados. Um acumulador fora da faixa
  numérica representável também zera a evidência e deixa o passo inelegível.
- Classificação heurística da hipótese de falha pelo padrão do resíduo:
  - Bias constante no óleo → deriva de sensor
  - Rampa positiva no hotspot com carga estável → perda parcial de refrigeração
  - Aumento de σ_r sem bias → folga mecânica / cavitação (menos aplicável a trafo, mais a bomba forçada)
  - Deriva lenta do ganho estático → envelhecimento do óleo
- Árvore de decisão (WBS 4.4), na ordem em que decide, com os limiares medidos
  em `docs/validation/diagnosis-4-4.md`:
  0. `alarm = "none"` → `null`. Um padrão de resíduo abaixo do limiar é ruído
     com forma.
  1. pico de `I_load` da última hora ≥ 1,05 → `overload`. Primeiro dos ramos de
     padrão: acima da carga nominal o twin extrapola um modelo ajustado em
     K ≤ 1. Note que a F-005 não chega aqui sob parâmetros nominais — planta e
     twin recebem o mesmo K e integram a mesma EDO, então o resíduo de uma
     sobrecarga é zero e o CUSUM não a vê; o alarme crítico que a §9 pede para
     ela precisa de uma regra de limite de carga, que não é do detector.
  1a. janela de subida com menos de 10 passos e uma hipótese já reportada no
     passo anterior do mesmo episódio → a mesma hipótese. Uma janela tão curta
     não tem evidência para desfazer o que uma mais longa disse.
  2. na janela de subida, o canal com maior |viés| em σ tem ≥ 2 σ, é ao menos
     3× o outro em σ **e** em kelvin, e está separado dele por ≥ 3
     erros-padrão (`(alto − quieto)·√(n/2) ≥ 3`) → `sensor_bias`. Nenhuma falha
     térmica move um canal sem o outro, porque o hotspot é o óleo mais um
     gradiente.
  3. |viés| ≥ 0,10 σ nas 24 h que terminam no começo do episódio de alarme,
     com ≥ 720 amostras nelas → `aging`: a mesma deriva já estava no resíduo
     antes de o detector a aceitar.
  4. caso contrário → `cooling_loss`: o resto sob alarme, inclusive um falso
     alarme da planta sã. Um critério positivo (mesmo sinal nos dois canais)
     foi medido e derruba a F-001 para 50 %, porque uma planta mais lenta fica
     abaixo do twin na descida de cada ciclo
     (`docs/validation/diagnosis-4-4.md`).
  O terceiro padrão da lista acima não é um ramo: não tem membro no enum do
  contrato e descreve bomba de óleo forçado, que a unidade ONAN não tem. A
  hipótese é `null` só quando o alarme é `none`.
- Estados de alarme (WBS 4.3): `none` (CUSUM < h), `warning` (h ≤ CUSUM < 2h), `critical` (CUSUM ≥ 2h).

# 9. Suíte de testes (falhas injetáveis)

Cada teste roda 24 h simuladas com perfil de carga padrão + falha injetada em t = 6 h.

| ID     | Falha                        | Parâmetro alterado         | Métrica de sucesso                    |
|--------|------------------------------|----------------------------|---------------------------------------|
| F-001  | Ventilador queimado          | τ_o × 1.4                  | Detecção < 45 min sim; TP > 95 %      |
| F-002  | Radiador parcialmente obstr. | Δθ_or × 1.15               | Detecção < 90 min sim; TP > 90 %      |
| F-003  | Envelhecimento óleo (lento)  | Δθ_or +0.02 K/dia          | Detecção em ≤ 30 dias sim             |
| F-004  | Bias sensor hotspot          | +2 K constante             | Classificação correta > 80 %          |
| F-005  | Sobrecarga cíclica           | K_pico 1.0 → 1.3           | Alarme crítico; vida > 2× nominal     |
| N-001  | Sem falha (controle)         | —                          | Falso alarme < 1 em 30 dias sim       |

CI: `pytest` + `hypothesis` pra fuzzing dos parâmetros de ruído. Cada PR roda a suíte, gera curva ROC, compara com baseline.

# 10. Entregáveis

- Firmware ESP32 (PlatformIO, C++).
- Backend Python (FastAPI + uvicorn + scipy + numpy).
- Diagrama Wokwi (`diagram.json`) reproduzível.
- Dashboard: HTML embarcado + Grafana opcional (docker-compose).
- Relatório automático PDF por run: parâmetros identificados com IC, resultados dos testes, curva ROC, curva de vida útil, hash do commit.
- README com instruções de setup em < 10 min.

# 11. Cronograma sugerido

| Semana | Marco                                                              |
|--------|--------------------------------------------------------------------|
| 1      | Firmware base + planta simulada + comunicação HTTP funcionando     |
| 2      | Modelo IEC no backend + twin rodando em paralelo, resíduo visível  |
| 3      | Rotina de identificação + intervalos de confiança                  |
| 4      | Injeção de falhas + CUSUM + classificação heurística               |
| 5      | Suíte de testes automatizada + integração CI                       |
| 6      | Dashboard, gerador de relatório, documentação, vídeo demo          |

# 12. Métricas de sucesso do projeto

- Twin identificado com todos os parâmetros dentro de ±10 % dos valores de placa.
- Todas as falhas F-001…F-005 detectadas dentro do tempo especificado.
- Taxa de falso alarme em N-001 abaixo de 1/mês simulado.
- Reprodutibilidade: qualquer avaliador clona o repo, roda `make demo` e vê a suíte verde em < 15 min.

# 13. Riscos e mitigações

| Risco                                              | Mitigação                                          |
|----------------------------------------------------|----------------------------------------------------|
| Ensaio de identificação mal-condicionado           | PRBS + degrau combinados; verificar cond(J^T J)    |
| Ruído dominar resíduo em falhas lentas             | Janela adaptativa no CUSUM; filtro passa-baixa     |
| Latência HTTP quebrar loop de controle             | Buffer local no ESP32; twin não está no lace       |
| Wokwi não suportar carga computacional             | Twin roda no backend; ESP32 só integra planta      |

# 14. Extensões futuras (não-escopo V1)

- Hardware físico: trafo de bancada com PT100 real.
- Modelo eletromagnético (perdas em vazio dependentes de U).
- Manutenção preditiva com LSTM sobre janelas de resíduo.
- Federação de múltiplas unidades com agregação em subestação virtual.
