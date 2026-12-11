---
title: Digital Twin de Transformador de Potência com Detecção de Falhas
plataforma: ESP32 (Wokwi) + serviço Python (FastAPI)
norma-base: IEC 60076-7:2018 (loading guide for oil-immersed transformers)
normas-complementares: IEC 60076-1:2011 (geral) e IEC 60076-2:2011 (elevação de temperatura)
versão: 0.1
---

# 1. Objetivo

Implementar um digital twin de um transformador de potência (média potência pela definição 3.2 da
IEC 60076-7:2018, resfriamento ONAN/ONAF) rodando em paralelo a uma planta simulada num ESP32, detectando falhas incipientes via análise estatística do resíduo térmico e estimando perda de vida útil da isolação.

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

# 4. Modelo físico (IEC 60076-7:2018)

O modelo é a **forma reduzida** das equações (5) a (8) da IEC 60076-7:2018: as três
constantes térmicas da norma ficam em `k11 = k21 = k22 = 1`. A §4.1 declara essa redução,
o que ela custa e por que ela é a escolha deste projeto — a norma a admite como caso
particular, mas recomenda outros valores (Tabela 4), então a redução é declarada aqui em
vez de ser descoberta por quem abrir o código.

**Óleo de topo** — equação (5) da norma, com `k11 = 1`:
$$\tau_o \frac{d\theta_o}{dt} = -(\theta_o - \theta_a) + \Delta\theta_{or}\left[\frac{1 + R K^2}{1+R}\right]^x$$

**Ponto quente (hotspot)** — equações (6) a (9) da norma, com `k21 = 1` (o que anula a
equação (8) e deixa um gradiente só, em vez da diferença de dois) e `k22 = 1`:
$$\tau_w \frac{d\Delta\theta_h}{dt} = -\Delta\theta_h + \Delta\theta_{hr} K^y$$
$$\theta_h = \theta_o + \Delta\theta_h$$

**Parâmetros nominais (unidade de referência 25 MVA ONAN/ONAF):**

| Símbolo         | Valor típico | Descrição                                  | Origem na IEC 60076-7:2018                         |
|-----------------|--------------|--------------------------------------------|----------------------------------------------------|
| τ_o             | 150 min      | Constante de tempo do óleo                 | Tabela 4, coluna ONAF de média potência            |
| τ_w             | 7 min        | Constante de tempo do enrolamento          | Tabela 4, coluna ONAF de média potência            |
| Δθ_or           | 55 K         | Elevação nominal do óleo                   | de ensaio de aquecimento (8.1.2); limite de 60 K na Tabela 1 da IEC 60076-2 |
| Δθ_hr           | 23 K         | Gradiente hotspot-óleo nominal             | Δθ_hr = H·g_r (8.1.2 c, 8.1.4); ver §4.1 k)             |
| R               | 6            | Razão perdas em carga / perdas em vazio    | específico da unidade (símbolo R, cláusula 4)      |
| x               | 0.8          | Expoente do óleo                           | Tabela 4, ONAN e ONAF                              |
| y               | 1.3          | Expoente do enrolamento                    | Tabela 4, média potência                           |
| K = I/I_r       | 0–1.5        | Fator de carga instantâneo                 | topo = limite de corrente da Tabela 3 para carregamento normal cíclico |

As duas elevações não são arbitrárias: elas põem a unidade **exatamente no limite** da
Tabela 1 da IEC 60076-2:2011, que fixa a elevação de ponto quente do enrolamento em
**78 K** e a do líquido de topo em 60 K. Δθ_or + Δθ_hr = 55 + 23 = 78 K é o limite de
ponto quente cheio, e os 55 K de óleo ficam 5 K abaixo do limite de topo. Dois detalhes
que a 60076-2 fixa e que importam aqui: o limite de 78 K **não** depende do modo de
resfriamento (só o da elevação média do enrolamento depende — 65 K para ON../OF.. e
70 K para OD..), e os limites da Tabela 1 valem "under continuous rated power, and
20 °C average yearly temperature of the external cooling medium" (cláusula 6.2). A essa
ambiente de referência de 20 °C, que é também a dos exemplos dos anexos H e J da
IEC 60076-7, os 78 K põem o hotspot em 98 °C na carga nominal, isto é **V = 1
exatamente**, o ponto de referência da equação (2). O ambiente que o firmware usa é
outro — ver §4.1 d).

**Perda de vida (referência 98 °C, papel não termoestabilizado):**
$$V = 2^{(\theta_h - 98)/6}, \qquad L(t) = \int_0^t V(\tau)\, d\tau$$

## 4.1 Conformidade com a IEC 60076-7:2018

Esta subseção existe para que a frase "modelo IEC 60076-7" não seja lida como
"implementação integral da IEC 60076-7". Cada item diz o que o projeto faz, o que a
norma diz, e onde a diferença aparece. Onde um item cita a **IEC 60076-1:2011** ou a
**IEC 60076-2:2011**, é a cláusula daquela norma que está sendo invocada, não da
IEC 60076-7. A **IEC 60076-11** não se aplica: é a parte de transformadores a seco, e
esta unidade é imersa em líquido.

**a) Forma reduzida das equações (5) a (8).** A norma modela o gradiente de hotspot como
a *diferença* de duas exponenciais (equações (6) a (8)): uma rápida, com constante
`k22·τ_w`, e uma lenta, com constante `τ_o/k22`, que representa a inércia mecânica do
óleo passando pelo ponto quente. O efeito combinado é o sobressinal da Figura 14 da
norma: depois de um degrau de carga, `Δθ_h(t)/Δθ_hr` passa de 1 antes de assentar. Para
ONAN e ONAF de média potência a Tabela 4 recomenda `k11 = 0,5`, `k21 = 2,0` e
`k22 = 2,0`; este projeto usa 1, 1 e 1, e **não reproduz esse sobressinal**.

A justificativa é da própria norma: a cláusula 8.2.2 diz que `k21`, `k22` e `τ_w` "can be
defined only if the transformer is equipped with fibre optic sensors". A planta simulada
não tem instrumentação de fibra óptica no enrolamento, e a maioria das unidades em campo
também não — logo as três constantes não são identificáveis pelo ensaio que o projeto
realiza (§7), e fixá-las em 1 é a hipótese que não inventa dado que não existe.

Duas consequências a ter em mente ao ler os resultados:

1. Pela equação (5) a dinâmica do óleo responde com `k11·τ_o`. Com `k11 = 1`, o τ_o que a
   identificação (§7) estima **é** a constante observável do projeto; ela não é
   comparável, sem conversão, a um τ_o de placa que tenha sido declarado sob `k11 = 0,5`.
2. O sinal de ensaio degrau + PRBS é justamente a excitação que evidenciaria o
   sobressinal. Ele identifica τ_o, τ_w, Δθ_or e Δθ_hr; não identifica `k21` nem `k22`.

Planta e twin integram a mesma forma reduzida, então o resíduo, o CUSUM, a curva ROC e a
vida consumida permanecem internamente válidos. A forma completa é trabalho futuro.

**b) Isolação: papel kraft não termoestabilizado.** A cláusula 6.3 dá duas leis de
envelhecimento: a equação (2), `V = 2^((θ_h−98)/6)`, para papel **não** termoestabilizado
(definição 3.12), e a equação (3), de forma de Arrhenius, para papel termoestabilizado
(definição 3.13), cuja referência de `V = 1` é 110 °C e não 98 °C. Este projeto adota a
equação (2). A escolha não é cosmética: a 103 °C de hotspot a equação (2) dá V = 1,78 e a
equação (3) dá V ≈ 0,48 — fator ~3,7. O que **não** muda com a escolha são os limites de
elevação: a cláusula 6.2 da IEC 60076-2:2011 diz explicitamente que os limites da sua
Tabela 1 "are valid for both kraft and upgraded paper". O tipo de papel entra na lei de
envelhecimento, não no limite térmico.

**c) Modelo governado apenas pela temperatura.** A cláusula 6.3 declara que o modelo da
norma "is based only on the insulation temperature as the controlling parameter", e
remete ao Anexo A para umidade, oxigênio e acidez. O projeto fica na cláusula 6.3: não
modela nenhum dos três, e óleo mineral é hipótese implícita (o Anexo M trata de óleos
alternativos e está fora do escopo).

**d) Temperatura ambiente fixa em 25 °C.** O firmware mantém θ_a constante em 25 °C
(`main.cpp`), à espera de um perfil. A cláusula 8.3.1 pede o perfil real para uso
dinâmico, e a ambiente ponderada anual θ_E da equação (27) para cálculo de
envelhecimento; os exemplos dos anexos H e J usam 20 °C. Consequência a declarar junto de
qualquer número de vida consumida: no pico do perfil nominal (K = 1,0) os 25 °C põem o
hotspot em 103 °C e V em 1,78, de modo que a run "nominal" envelhece ~1,8× mais rápido
que a referência da norma — a 20 °C o mesmo pico daria V = 1,00.

Vale separar duas coisas que esse item mistura com facilidade. Como **ambiente de
operação**, 25 °C é condição normal de serviço: a cláusula 4.2 b) da IEC 60076-1:2011
admite ar de entrada até 40 °C em qualquer instante, 30 °C de média do mês mais quente e
20 °C de média anual. Como **referência de envelhecimento**, porém, o número é a média
anual, e é a ela que a cláusula 6.2 da IEC 60076-2:2011 amarra os limites da Tabela 1.
Os 25 °C fixos do firmware são, portanto, um ponto de operação lícito, não a referência:
é só a linha de base de vida consumida que sai inflada. Nota de projeto, caso algum dia
os 25 °C passem a ser lidos como média anual e não como instante: a Tabela 2 da
IEC 60076-2 manda corrigir *todos* os limites de elevação em −5 K para 25 °C de média
anual, o que poria o limite de ponto quente em 73 K contra os 78 K do item da §4.

**e) Limites das cláusulas 7.1 e 7.2 não são verificados.** A Tabela 2 limita, em
carregamento normal cíclico de transformador de média potência, o hotspot a 120 °C e o
óleo de topo a 105 °C; a Tabela 3 limita a corrente a 1,5 p.u. Nenhum dos três é avaliado
pelo twin hoje. Nos parâmetros desta spec e a 25 °C de ambiente, em regime permanente,
K = 1,3 põe o óleo em 104,8 °C e o hotspot em 137,1 °C, isto é 17 K acima do limite da
Tabela 2 — e é exatamente o pico da F-005 (§9). Implementar as Tabelas 2 e 3 é a regra de
limite que a §9 dessa suíte precisa para o alarme crítico da F-005, que o CUSUM não pode
dar (§9); está registrado como pendência, não como algo já feito.

**f) Classe da unidade.** 25 MVA trifásico é um transformador de **média potência** pela
definição 3.2 (até 100 MVA). A definição 3.1 classifica como "small power transformer" a
unidade *sem radiadores, trocadores ou tubos*, independentemente da potência — não é o
caso. Por isso as colunas de média potência da Tabela 2, da Tabela 3 e da Tabela 4 são as
que valem aqui, e y = 1,3 (e não o 1,6 da coluna de transformadores pequenos). A
IEC 60076-2:2011 confirma por outro caminho: a nota da sua Tabela 3 define que, para
efeito daquela tabela, "distribution transformers are transformers with a rated power up
to and equal to 2 500 kVA" — 25 MVA é dez vezes esse limiar.

**g) Solução numérica.** A cláusula 8.2.1 oferece dois caminhos equivalentes em
princípio, as equações exponenciais (8.2.2) e as equações de diferenças (8.2.3), e aponta
a segunda como a mais adequada a monitoração em tempo real. Este projeto integra as EDOs
diretamente — RK4 na planta, LSODA no twin —, o que a própria cláusula 8.2.3 aponta como
mais exato que o seu esquema: "there are theoretically more accurate numerical analysis
solution methods ..., for example trapezoidal or Runge-Kutta methods".

**h) Passo de integração.** As cláusulas 6.4 e 8.2.3 exigem passo menor que metade da
menor constante de tempo do modelo. Com τ_w de placa (7 min) o limite é 210 s, e a
cadência de uma amostra por 60 s simulados o respeita com folga. O limite inferior de τ̂_w
na identificação (§7) tem de respeitar a mesma regra: um τ̂_w abaixo de 120 s tornaria a
cadência de 60 s não conforme.

**i) Designação do resfriamento: ONAN/ONAF.** O código de quatro letras é da cláusula 4.1
da IEC 60076-2:2011: primeira letra O = óleo mineral ou líquido sintético com ponto de
fogo ≤ 300 °C; segunda N = circulação natural por termossifão; terceira A = ar; quarta
**N = convecção natural** e **F = circulação forçada (ventiladores, bombas)**. Portanto
uma unidade ONAN não tem ventilador, e a falha F-001 da §9 só existe numa unidade com a
quarta letra F. A designação correta é a de resfriamento alternativo da cláusula 4.2
daquela norma, cujo próprio exemplo descreve esta unidade: "ONAN/ONAF. The transformer
has a set of fans which may be put into service as desired at high loading." A potência
assinalada é a do modo de maior capacidade, o ONAF, e é a ela que K = I/I_r se refere
aqui. **Simplificação a declarar:** a F-001 move só os parâmetros térmicos para os
valores ONAN da Tabela 4 da IEC 60076-7; ela não reduz I_r para a potência assinalada do
modo ONAN, que numa unidade real é menor. Operar a K = 1 depois de perder os
ventiladores é, na unidade real, também uma sobrecarga em relação ao modo ONAN.

**j) Os expoentes x e y são os da IEC 60076-7, não os da IEC 60076-2.** As duas normas
tabelam expoentes com os mesmos nomes e valores diferentes, e a divergência é esperada.
A Tabela 4 da IEC 60076-7:2018, que é a do modelo de carregamento, dá x = 0,8 e y = 1,3
para ONAN e ONAF de média potência — os valores deste projeto. A Tabela 3 da
IEC 60076-2:2011 dá, para as mesmas colunas, x = 0,9, expoente de elevação média do
enrolamento y = 1,6 e um terceiro expoente z = 1,6 para o gradiente. Os da 60076-2 são
para **corrigir resultados de ensaio**, e aquela cláusula diz que são conservadores e
"intended only for reporting the temperature rise during a test in steady state
conditions". Não são os do modelo dinâmico, e o y delas nem é a mesma grandeza.

**k) Δθ_hr vem de ensaio, e é H·g.** A IEC 60076-2:2011 define, no Anexo A e no Anexo B,
Δθ_h = Δθ_o + H·g, com g o gradiente médio enrolamento-líquido e H o fator de ponto
quente, que a definição 3.15 dá como o produto dos fatores Q (3.16, perda adicional) e S
(3.17, eficiência do circuito de líquido); a Figura B.2 põe Q entre 1,0 e 1,8 e o texto
toma S = 1 para enrolamentos em disco ou camada sem anéis desviadores. Para esta unidade
a determinação não é opcional: a cláusula 7.10.1 exige que, em transformadores de
potência assinalada ≥ 20/3 MVA por fase, a elevação de ponto quente "shall be always
determined through calculation based on the result of a temperature rise test" — 25 MVA
trifásico são 8,33 MVA por fase. Os 23 K da §4 são, portanto, o resultado desse estudo,
e não um H e um g declarados separadamente aqui.

**l) Sistema de isolação e líquido.** Os limites da Tabela 1 da IEC 60076-2:2011 valem
para isolação sólida de classe 105 °C pela IEC 60085, imersa em óleo mineral ou líquido
sintético com ponto de fogo não superior a 300 °C (primeira letra do código: O). É a
hipótese deste projeto, e é o que torna o item b) e o limite de 78 K aplicáveis.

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
  de silêncio são um episódio só. Sem começo conhecido, a janela fica ausente.

As duas origens são as do detector, gravadas por passo, e um intervalo que
zera os acumuladores (> 120 s) recomeça a de subida; as datas do episódio
atravessam qualquer lacuna. Enquanto a janela de subida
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
- Limites de busca: engenharia, não normativos. Dois deles merecem nota contra a
  IEC 60076-7:2018. A Tabela 4 não lista τ_w fora de 4 a 10 min em nenhuma coluna de
  nenhum modo de resfriamento, e as cláusulas 6.4 e 8.2.3 exigem passo de integração
  menor que τ_w/2 — com a cadência de 60 s, um τ̂_w abaixo de 120 s deixa a integração
  da perda de vida fora da regra da norma. O limite inferior em vigor é menor que isso
  (ver `identify.THERMAL_LOWER`), e elevá-lo é pendência registrada, não decisão já
  tomada: o piso novo tem de ser medido contra o ensaio, não suposto.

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
  contrato e descreve bomba de óleo forçado, que a unidade ONAF não tem. A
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

**De onde vem o fator da F-001.** A Tabela 4 da IEC 60076-7:2018 dá τ_o = 150 min para
ONAF e 210 min para ONAN de média potência, e 210/150 = 1,40. Ou seja: a F-001 é a
degradação ONAF → ONAN que a perda da ventilação forçada produz, e o fator 1,4 é a razão
entre as duas colunas da Tabela 4, não um número escolhido a dedo. Quem autoriza ler a
unidade nos dois modos é a cláusula 4.2 da IEC 60076-2:2011, cujo exemplo de
resfriamento alternativo é esta unidade — "ONAN/ONAF. The transformer has a set of fans
which may be put into service as desired at high loading" —, e é a cláusula 4.1 da mesma
norma que faz da falha algo possível: a quarta letra do código é N para convecção
natural e F para circulação forçada por ventiladores, de modo que uma unidade ONAN não
tem ventilador para queimar. A falha simplifica ao mover só τ_o: a perda dos
ventiladores também levaria τ_w de 7 para 10 min (mesma Tabela 4), elevaria Δθ_or e, na
unidade real, reduziria a potência assinalada ao valor do modo ONAN (§4.1 i)). Como a
falha é injetada só na planta, essas simplificações não criam divergência artificial
entre planta e twin — mas são simplificações.

**O alarme crítico da F-005 não é do detector.** Planta e twin integram a mesma EDO com o
mesmo K, então uma sobrecarga não deixa resíduo e o CUSUM não a vê. O que caracteriza a
F-005 é temperatura fora de limite, e o limite é normativo: Tabela 2 da cláusula 7.1
(hotspot 120 °C, óleo de topo 105 °C em carregamento normal cíclico de média potência).
Nos parâmetros da §4 e a 25 °C de ambiente, o pico de K = 1,3 da F-005 põe o hotspot em
137,1 °C — 17 K acima. Note que o mesmo K = 1,3 **não** excede o limite de corrente de
1,5 p.u. da Tabela 3, logo um critério de corrente sozinho não detectaria a F-005: o
critério tem de ser de temperatura. A §4.1 e) registra que esses limites ainda não são
avaliados pelo twin.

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
