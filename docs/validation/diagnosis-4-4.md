# Hipótese de falha (tarefa 4.4) — calibração da árvore e acerto medido

Registro das medições que desenharam a árvore de decisão da hipótese de falha e do acerto que
ela tem contra as falhas injetáveis da spec §9. Existe pelo mesmo motivo que
[`alarm-4-3.md`](alarm-4-3.md): os limiares saíram de medição, não de escolha de projeto, e o
número que justifica cada um não sobrevive no código.

A pergunta é a do DoD da 4.4: uma árvore simples com **≥ 80 % de acerto**, mais a métrica da
spec §9 para a F-004 (**classificação correta > 80 %**). A spec §8 lista os padrões, mas não os
limiares; cada um deles está medido abaixo.

## Decisão

| Constante | Valor | Papel |
|---|---|---|
| `SHORT_SPAN_S` | 10.800 s (3 h) | teto da janela de subida (custo, não decisão) |
| `LONG_SPAN_S` | 86.400 s (24 h) | janela anterior ao episódio, um período do perfil de carga |
| `LOAD_SPAN_S` | 3.600 s (1 h) | janela do pico de carga |
| `sensor_loud` / `sensor_gap` / `sensor_ratio` | 2,0 / 3,0 / 3,0 | assimetria entre canais |
| `hold_samples` | 10 | janela de subida curta demais para desfazer a hipótese do episódio |
| `aging_long_min` / `aging_min_samples` | 0,10 / 720 | deriva que já existia antes do episódio |
| `rated_load` + `overload_margin` | 1,0 + 0,05 | sobrecarga |

As duas janelas de resíduo **não têm largura fixa**: são ancoradas no que o próprio detector
registrou, passo a passo, em `step_cusum` (colunas `rise_t`, `episode_t` e `alarmed_t`, levadas
adiante a cada passo; o intervalo que descarta os acumuladores zera só `rise_t`). As duas contam **só os passos
que o detector pontuou**: a carência tem banda gravada mas não tem escore, e fica de fora.

- **janela de subida** — as amostras desde o último passo em que o score do CUSUM caiu ou esteve
  em zero: a sequência ininterrupta de evidência que está crescendo agora. Lê o viés de sensor.
- **janela anterior** — as 24 h que terminam no começo do episódio, ou seja, o dia **antes** dele.
  Lê se o viés já existia. O começo é o último passo cujo alarme foi `none`, com uma exceção:
  **alarmes separados por menos de 24 h de silêncio são um episódio só** (`episode_origin`). As
  datas do episódio (`episode_t`, `alarmed_t`) atravessam lacunas e mudanças de `k` ou dos σ, que
  zeram os acumuladores mas não mudam quando o episódio começou; a migração as preenche a partir da
  coluna `alarm`. Um alarme sem começo conhecido deixa o ramo `aging` desligado.

A árvore, na ordem em que decide (`backend/src/twin/diagnose.py`):

0. **sem alarme → `null`**, é o DoD da [#26](https://github.com/RukasuDesuu/hotspot-guard/issues/26):
   a hipótese é o que se diz sobre um desvio que o detector já aceitou, não um palpite sobre ruído.
1. **pico de carga da última hora ≥ 1,05 → `overload`**. Primeiro dos ramos de padrão, porque
   acima da carga nominal o twin extrapola um modelo ajustado em K ≤ 1 e os outros três ramos
   estariam lendo o erro dessa extrapolação. A carga é medida, não inferida (vem do `I_load` da
   própria planta).
1a. **janela de subida com menos de 10 passos e uma hipótese já reportada no passo anterior do
   mesmo episódio → a mesma hipótese**.
2. **na janela de subida, o canal com maior viés em σ tem ≥ 2 σ, está ≥ 3 erros-padrão acima do
   outro (`(alto − quieto)·√(n/2) ≥ 3`) e é ≥ 3× o outro em σ e em kelvin → `sensor_bias`**.
3. **na janela anterior, ≥ 720 amostras e viés ≥ 0,10 σ → `aging`**.
4. **caso contrário → `cooling_loss`**. É o resto sob alarme, não um ramo com teste próprio; o
   critério positivo medido e rejeitado está em "O que a medição mostrou" abaixo.

O quarto padrão da spec §8 — aumento de σ_r sem viés, folga mecânica — **não** é um ramo: não tem
membro no enum do contrato (spec §6) e a própria §8 o marca como "menos aplicável a trafo", já
que descreve bomba de óleo forçado, que a unidade ONAN de referência não tem.

## Protocolo

Planta da firmware (`firmware/src/plant.cpp`) pelo harness de host, com a falha injetada em C++
(`plant_trajectory.cpp --fault`, acrescentado nesta tarefa); twin pelo `twin.api._advance`;
detector, máquina de estados e classificador nos padrões de produção, com as duas origens
mantidas como a rota as mantém. Resíduo normalizado por σ = 0,3 K por canal — o termo de sensor
da banda da 4.1; o termo paramétrico só aumentaria σ_r, então os `z` daqui são, se algo, um pouco
maiores que os da rota. 20 sementes de ruído por cenário (`np.random.default_rng(4000…4019)`),
classificando **na primeira amostra alarmada**, que é o instante mais difícil: é quando todas as
falhas térmicas ainda valem poucos décimos de σ — e, além disso, **em toda amostra alarmada do
episódio**, que é o que o painel mostra por horas.

Trajetórias: F-001 com `τ_o × 1,4` injetado às 18 h (rampa — num patamar a falha é invisível por
construção, [`alarm-4-3.md`](alarm-4-3.md) §3), F-002 com `Δθ_or × 1,15` às 06 h, F-003 com
deriva de +0,02 K/dia por 40 dias, F-004 com +2 K no sensor de hotspot desde o início **e a
partir das 30 h** numa sessão até então sadia, F-005 com a carga multiplicada por 1,3 às 06 h, e
N-001 um dia de planta sadia. Dois cenários fora da spec §9, ambos da revisão do #96: a F-002
injetada às 11 h **dentro da carência** de 12 h 30 min de um modelo recém-ativado (o detector só
pontua a partir dela), e um viés de sensor de só **0,7 K** (2,3 σ), perto do piso de
`sensor_loud`.

## Acerto medido

| Cenário | Falha | Detectado | Correta na 1ª amostra | Correta no episódio inteiro |
|---|---|---|---|---|
| F-001 | `τ_o × 1,4` @18 h | 20/20 | **20/20** `cooling_loss` | 35.589/35.589 (100 %) |
| F-002 | `Δθ_or × 1,15` @6 h | 20/20 | **20/20** `cooling_loss` | 21.201/21.201 (100 %) |
| F-002 @11 h | o mesmo, dentro da carência | 20/20 | **20/20** `cooling_loss` | 42.600/42.600 (100 %) |
| F-003 | +0,02 K/dia, 40 dias | 20/20 | **18/20** `aging` (2 × `cooling_loss`) | 844.183/845.107 (99,9 %) |
| F-004 | +2 K no hotspot @0 | 20/20 | **20/20** `sensor_bias` | 28.790/28.790 (100 %) |
| F-004 @30 h | +2 K no hotspot @30 h | 20/20 | **19/20** `sensor_bias` (1 × `cooling_loss`) | 21.592/21.597 (100 %) |
| F-004 0,7 K | +0,7 K no hotspot @0 | 20/20 | **14/20** `sensor_bias` (6 × `cooling_loss`) | 56.549/57.487 (98,4 %) |
| F-001 1,1× 6 d | `τ_o × 1,1` @18 h, 6 dias | 20/20 | **20/20** `cooling_loss` | 150.314/150.314 (100 %) |
| F-005 | `K × 1,3` @6 h | **0/20** (ver abaixo) | — | — |
| N-001 | — | 1/20 alarmes | — | — |

**117/120** na primeira amostra alarmada, nos seis cenários de falha da spec §9 que o detector vê
(as injeções extras da F-002 e da F-004 incluídas). O pior, F-003, fica em 90 %, acima da barra
de 80 % do DoD; a F-004, única com métrica de classificação na spec §9, fica em 39/40 somando as
duas injeções de 2 K. No episódio inteiro, todo cenário fica em ≥ 98,4 %, e a bateria exige 95 %.
A F-005 não entra na conta porque não chega a alarmar — é o item abaixo.

O viés de 0,7 K fica fora da conta do DoD e tem uma barra própria, a medida: 14/20 na primeira
amostra alarmada. É um terço da F-004 da spec, 2,3 σ contra o piso de 2 σ de `sensor_loud`, e a
subida que cruza `h` tem uma ou duas amostras — com 2,3 σ de diferença, `sensor_gap` exige quatro.
Depois disso a janela cresce e a hipótese se corrige; é por isso que o episódio fica em 98,4 %.

A F-001 1,1× de seis dias também fica fora da conta do DoD: não é da spec, é o cenário que a
revisão do #96 pediu para um alarme que fecha e reabre (ver "O que a medição mostrou").

Bateria: `backend/tests/test_diagnosis_4_4.py`, que roda em ~40 s (a trajetória e o traço do twin
são calculados uma vez por cenário e só o ruído muda por semente), então roda sem marcador `slow`
em todo push.

### Versão anterior, e o que a revisão do #96 achou nela

A primeira versão desta árvore (78/80) lia janelas de **largura fixa ou ancoradas no último zero
do CUSUM**, e media só a primeira amostra das injeções desde o início da sessão. A revisão do #96
reproduziu dois erros que essa protocolo não via, e os dois foram confirmados aqui:

- um viés de +2 K injetado às 30 h saía `cooling_loss` em **20/20**: a janela ainda continha as
  horas sadias anteriores e diluía o canal alto abaixo da razão de 3×. A origem do CUSUM não
  resolve, porque a planta sadia mantém um desvio sistemático de ~0,045 σ e o score raramente
  volta a zero — medido, a origem fica 84 a 134 amostras (1,5 a 2 h) antes do degrau;
- ao longo do episódio da F-001, **25,7 %** das amostras alarmadas saíam `aging`, porque a
  "janela de 24 h" incluía o próprio resíduo da falha, que crescia até passar `aging_long_min`.

Os dois cenários estão agora na bateria (F-004 @30 h e o teste do episódio inteiro).

A segunda rodada da revisão achou mais três, também reproduzidos aqui antes de corrigir:

- **a carência entrava na janela anterior.** A banda é gravada desde a ativação, o escore só depois
  da carência, e a janela lia todo passo com banda. Uma F-002 injetada às 11 h, dentro da carência,
  punha o próprio resíduo no "dia antes do episódio" e saía `aging` em **20/20**. A janela agora
  só conta passos pontuados (junção com `step_cusum`), e o cenário está na bateria: 20/20
  `cooling_loss`.
- **uma queda breve do score trocava `sensor_bias` por `cooling_loss`.** Cada queda recomeça a
  janela de subida, e nas amostras seguintes ela tem uma ou duas amostras: um viés de 0,7 K saía
  `cooling_loss` em **16,5 %** das amostras alarmadas. A regra 1a mantém a hipótese do episódio
  enquanto a janela tiver menos de 10 amostras: 98,4 %. Medido, e descartado, o outro remédio —
  tolerar quedas de até 0,5, 1 ou 2 no score antes de recomeçar a subida: melhora o episódio de
  0,7 K (93–99,8 %), mas a janela passa a alcançar as horas sadias antes de um degrau e a F-004
  @30 h cai de 19/20 para 17, 15 e 9/20. Reter só `sensor_bias` e decidir o resto de novo também
  foi medido: cada janela curta vira um voto para o retido, e 47.603 amostras da F-003 viraram
  `sensor_bias`.
- **as duas razões podiam vir de canais diferentes.** 6 σ e 0,6 K no óleo contra 1 σ e 2,4 K no
  hotspot passavam como `sensor_bias`: o maior em σ era o óleo e o maior em kelvin o hotspot. As
  duas razões agora são do mesmo canal, o mais alto em σ. Na bateria as bandas são iguais e nada
  muda; o caso é teste unitário.

A barra do episódio inteiro, que era a mesma de 80 % do DoD, deixava passar os 83,5 % do viés de
0,7 K; agora é 95 %, abaixo do pior medido (98,4 %).

## Custo por amostra

Três leituras a mais por passo elegível, medidas num banco com 3.000 passos gravados:
`residual_window` na janela de subida (até 180 amostras) 0,14 ms, na janela anterior (1.440
amostras) 1,28 ms, e `peak_load` 0,007 ms — ~1,4 ms no total, contra os 500 ms por tentativa do
`twin_client`. As janelas voltam do SQLite como somas agregadas, então nenhuma das 1.440 linhas
atravessa para o Python, e as origens são lidas da linha do passo anterior, sem varredura.

## Por que cada limiar

### Assimetria entre canais (`sensor_bias`)

O hotspot é o óleo mais um gradiente, então nenhuma falha térmica move um canal sem o outro: com
`Δθ_hr` intacto, a F-001 e a F-002 movem os dois quase igualmente, e a razão entre os vieses fica
perto de 1 por mais que o desvio cresça. Medido na primeira amostra alarmada, na janela de subida
(mín / p10 / mediana / máx):

| Cenário | amostras | canal alto (σ) | canal quieto (σ) |
|---|---|---|---|
| F-004 @0 | 1 / 1 / 1,5 / 2 | 5,26 / 5,87 / 6,66 / 7,60 | 0,12 / 0,25 / 0,59 / 2,15 |
| F-004 @30 h | 2 / 2 / 3 / 7 | 2,40 / 3,17 / 6,17 / 8,51 | 0,04 / 0,10 / 0,50 / 1,39 |
| F-001 | 1 / 1 / 4,5 / 13 | 1,46 / 1,49 / 1,84 / 2,88 | 0,51 / 0,97 / 1,34 / 2,39 |
| F-002 | 2 / 3,9 / 5 / 11 | 1,50 / 1,58 / 1,95 / 2,54 | 0,51 / 0,76 / 1,25 / 1,62 |
| F-003 | 1 / 1 / 2 / 11 | 0,80 / 1,16 / 1,67 / 3,39 | 0,02 / 0,18 / 0,55 / 1,66 |

A janela é curta — a subida que levou ao alarme tem poucas amostras — e por isso o teste tem três
partes. `sensor_loud = 2,0` é o nível: acima da mediana do que as falhas térmicas alcançam no
instante da detecção, abaixo dos 6,7 σ que 2 K a σ = 0,3 K produzem. `sensor_ratio = 3,0` é a
forma: cobre o caso em que a falha térmica passa do nível (uma F-002 acomodada dá 12 σ nos **dois**
canais, razão ~1). E `sensor_gap = 3,0` é a significância: a diferença entre os canais é lida
contra o seu próprio erro-padrão, √(2/n), porque com uma ou duas amostras a média de cada canal
carrega um σ inteiro de ruído, e é com uma ou duas amostras que as falhas térmicas da tabela
passam de 2 σ e de 3× ao mesmo tempo.

A razão também é checada **em kelvin**: com bandas diferentes por canal (0,3 K no óleo e 1,0 K
no hotspot, por exemplo), a mesma subida de 1,5 K nos dois vira 5 σ e 1,5 σ — uma assimetria da
normalização, não da planta. Na bateria as duas bandas são iguais e os dois testes coincidem; o
caso de bandas diferentes é teste unitário.

O teto de 3 h na janela de subida não decide nada: uma F-004 nunca deixa o score cair, então sem
teto a janela cresceria até a sessão inteira e cada classificação viraria uma varredura do log. Um
viés permanente lê igual em 180 amostras ou numa semana; medido, o acerto é o mesmo com e sem o
teto.

### Deriva que já existia (`aging` vs `cooling_loss`)

No primeiro alarme, F-002 e F-003 são indistinguíveis em magnitude: as duas valem poucos décimos
de σ, por definição (é o mínimo que o detector aceita). O que as separa é **quanto tempo o viés
já existia**. Viés médio na janela anterior ao episódio, no instante do primeiro alarme
(mín / p10 / mediana / máx):

| Cenário | amostras na janela | viés (σ) |
|---|---|---|
| F-001 @18 h | 1.098–1.106 | 0,016 / 0,018 / 0,042 / 0,079 |
| F-002 @6 h | 377–385 | 0,027 / 0,037 / 0,072 / 0,146 |
| F-004 @30 h | 1.440 | 0,008 / 0,014 / 0,033 / 0,080 |
| N-001 (o alarme falso) | 401 | 0,054 |
| F-003 (40 dias) | 1.440 | 0,030 / 0,118 / 0,224 / 0,322 |

`aging_long_min = 0,10` fica acima de tudo que não é envelhecimento (máximo 0,080 com histórico
suficiente; a planta sadia carrega ~0,045 σ de desvio sistemático) e abaixo de 18 das 20 sementes
da F-003. As 2 que a F-003 perde são alarmes muito precoces (30,7 h e 45,8 h, com a deriva ainda
em ~0,1 K), onde a evidência de que a deriva é antiga simplesmente não existe ainda. Limiares entre
0,075 e 0,10 dão o mesmo resultado; 0,07 recupera uma semente da F-003 com margem de 0,01 σ sobre
a F-001 e não foi adotado. A F-002 chega a 0,146, mas com ~380 amostras: é `aging_min_samples` que
a mantém fora, e não o limiar.

**Por que não há mais um teto no resíduo do episódio.** A versão anterior exigia, além disso, que
o viés do episódio fosse ≤ 2 σ (`aging_short_max`), para que uma F-002 acomodada não fosse culpada
na idade do óleo. Com a janela anterior terminando no começo do episódio, essa proteção vem da
própria janela — o resíduo da falha não está nela. E medida na janela nova, a guarda só fazia mal:
na primeira amostra alarmada o episódio tem **uma** amostra, então ela rejeitava as sementes que
por acaso alarmaram numa amostra alta — custava à F-003 8 das 20 sementes (10/20 com ela, 18/20
sem) e não separava nada.

### Pico de carga (`overload`)

O perfil diário gravado chega a **1,007** — um pico diário logo acima do nominal — então a margem
tem de livrar o pico, e não a placa. 5 % livra, e a F-005 chega a 1,31.

## O que a medição mostrou que a árvore não resolve

- **A F-005 não é detectável pelo resíduo, por construção.** Planta e twin recebem o mesmo `K`, e
  o twin é a mesma EDO: com os parâmetros nominais o resíduo de uma sobrecarga é ruído de sensor
  puro (medido em 24 h com `K × 1,3`: média de `z` = 0,00, desvio 1,00, e 19 das 20 sementes sem
  nenhum alarme — a vigésima alarma na mesma amostra em que o controle N-001 alarma, que é a taxa
  de falso alarme de `h = 12`). A métrica da spec §9 para a F-005 é "**alarme crítico**; vida >
  2× nominal", e o CUSUM não pode dar esse alarme: ele precisa de uma regra de limite de carga ou
  de hotspot, que não é do detector. Item em aberto na #94, decisão da Fase 5. O ramo `overload`
  da árvore nomeia, então, a sobrecarga que **também** deixou evidência no resíduo — o que um
  twin apenas qualificado (±10 %) deixa, porque o erro do ajuste cresce com a carga.
- **Nada é nomeado sem alarme**, sobrecarga incluída: é o terceiro item do DoD da #26. A
  alternativa — reportar `overload` com `alarm = "none"`, que torna a F-005 classificável — foi
  implementada, medida e revertida por causa desse DoD; a decisão fica registrada aqui para o
  caso de a Fase 5 querer o contrário junto com a regra de limite de carga.
- **Um episódio que fecha e reabre era lido como `aging` — corrigido na revisão do #96.** A
  versão anterior desta nota declarava isso como consequência da regra, sem medir. Medido: uma
  F-001 com um terço do tamanho (`τ_o × 1,1`, 6 dias, injetada às 18 h) fecha de madrugada,
  quando a carga cai e o resíduo junto, e reabre na rampa seguinte em 3 de 20 sementes; com a
  janela anterior terminando na madrugada, o primeiro episódio caía dentro do "dia antes" e o
  segundo saía `aging` — numa semente, 6.123 amostras seguidas (95,9 % do episódio). Duas
  correções foram medidas:
  - **episódios a menos de 24 h um do outro são um só** (a adotada): 100 % no episódio, e
    nenhum outro cenário da bateria muda em uma amostra sequer;
  - **tirar da janela anterior os passos alarmados**: também resolve a F-001, mas derruba a F-003
    para 23,2 % no episódio, porque os falsos alarmes iniciais de uma deriva de envelhecimento são
    parte da evidência de que ela já existia.

  A subida pré-alarme continua dentro da janela anterior, e foi medida: na F-001 ela leva o viés
  dessa janela a no máximo 0,079 σ, contra o limiar de 0,10 σ de `aging_long_min`. A margem é essa,
  medida, não estrutural.
- **Três caminhos ainda davam `aging` a um episódio reaberto** (segunda revisão do Polol8):
  uma lacuna que zera os acumuladores também zerava as datas do episódio, e o primeiro passo
  quieto depois dela começava um novo; um alarme sem origem ancorado em si mesmo lia as próprias
  horas de alarme como "o dia antes"; e um banco migrado sem `alarmed_t` lia "nunca alarmou". As
  datas agora atravessam o reset, a âncora deu lugar a `aging` desligado e a migração preenche as
  datas; um episódio sem começo conhecido continua sem data por 24 h depois do último alarme, em
  vez de ser datado pelo primeiro passo quieto (terceira revisão do Polol8). Cada caso tem um teste
  que falha sem a sua correção: a lacuna sai `aging` pela rota, e a migração e o episódio sem
  começo são conferidos nas datas gravadas e em `episode_origin`. O teste de rota do alarme que
  fecha e reabre guarda a regra das 24 h da rodada anterior, não estas: com `episode_origin`
  datando cada passo quieto, ele sai `aging`.
- **Quarta revisão do Cesar (três P2).** O primeiro passo pontuado depois da carência ou de uma
  lacuna ficava fora da própria janela de subida, e um viés de sensor isolado saía `cooling_loss`
  pelos 10 passos da regra 1a; agora a corrida começa logo antes dele. A regra 1a não mantém
  `overload`, que vem da carga (já retida por uma hora) e não da janela: mantido, durava horas
  depois do pico. E a hipótese só é levada adiante com o alarme que explicava: um `h` alterado que
  derruba o alarme derruba a hipótese junto.
- **`cooling_loss` é o resto sob alarme, e um falso alarme também cai nele.** Um critério
  positivo foi medido (viés de mesmo sinal nos dois canais na janela de subida, e `null` no resto):
  derruba a F-001 de 100 % para 50,1 % das amostras alarmadas (43 % na F-001 1,1×), porque uma
  planta mais lenta fica **abaixo** do twin na descida de cada ciclo de carga, e um resfriamento
  pior é isso nos dois sentidos. O custo do resto é o falso alarme da planta sã, cerca de um a
  cada 600 sementes-dia em `h = 12` (o da N-001, semente 5016 às 47,5 h: óleo +0,82 σ, hotspot
  −1,99 σ), que sai `cooling_loss` em vez de `null`.
- **Um replay sob outro `h` é reclassificado quando o alarme muda de lado.** Um passo gravado como
  `none` não tem hipótese; se a configuração baixou `h` e o replay deriva `warning` do mesmo score,
  a hipótese é calculada de novo a partir das origens que o passo gravou, sem a hipótese mantida
  (1a), porque os alarmes que a teriam sustentado nunca foram respondidos sob esse `h`.
- **Nenhum ramo usa a inclinação do resíduo.** Foi a primeira tentativa (a spec §8 fala de "rampa
  positiva no hotspot"), e falhou de duas formas opostas: num janela fixa de 3 h a inclinação da
  F-002 dilui e o acerto cai para 8/20 e 5/20; na janela do episódio, curta, o ruído da própria
  inclinação (σ ≈ 1,5 σ/h em 27 amostras) manda a F-003 para `cooling_loss` em 11 de 20 sementes.
  A estatística de sinal (fração de resíduos positivos na janela longa) também foi medida e é um
  separador pior que a média: dá 0,27 tanto para a F-003 quanto para uma F-002 de seis horas.

## Reprodução

```bash
cd backend
uv run pytest -q tests/test_diagnosis_4_4.py
```

As trajetórias com falha saem do mesmo harness de host que o Gate 2 → 3 usa:

```bash
cd firmware
c++ -std=gnu++17 -O2 -I src -I test/native_stubs tools/plant_trajectory.cpp \
    src/plant.cpp src/load_profile.cpp src/trial_signal.cpp src/sensors.cpp -o /tmp/plant
# <ambiente_K> --fault <duração_s> <t_falha_s> <mult_τ_o> <mult_Δθ_or> <mult_Δθ_hr> \
#     <deriva_Δθ_or_K_dia> <escala_K>
/tmp/plant 298.15 --fault 172800 64800 1.4 1 1 0 1     # F-001 na rampa das 18 h
/tmp/plant 298.15 --fault 86400 21600 1 1 1 0 1.3      # F-005
```
