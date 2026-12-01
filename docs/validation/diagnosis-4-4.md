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
| `SHORT_SPAN_S` | 10.800 s (3 h) | teto da janela do episódio |
| `SHORT_MIN_SPAN_S` | 600 s (10 amostras) | piso da mesma janela |
| `LONG_SPAN_S` | 86.400 s (24 h) | janela longa, um período do perfil de carga |
| `LOAD_SPAN_S` | 3.600 s (1 h) | janela do pico de carga |
| `sensor_loud` / `sensor_quiet` / `sensor_ratio` | 2,0 / 2,0 / 3,0 | assimetria entre canais |
| `aging_long_min` / `aging_short_max` / `aging_min_samples` | 0,10 / 2,0 / 720 | deriva antiga e pequena |
| `rated_load` + `overload_margin` | 1,0 + 0,05 | sobrecarga |

A árvore, na ordem em que decide (`backend/src/twin/diagnose.py`):

0. **sem alarme → `null`**, é o DoD da [#26](https://github.com/RukasuDesuu/hotspot-guard/issues/26):
   a hipótese é o que se diz sobre um desvio que o detector já aceitou, não um palpite sobre ruído.
1. **pico de carga da última hora ≥ 1,05 → `overload`**. Primeiro dos ramos de padrão, porque
   acima da carga nominal o twin extrapola um modelo ajustado em K ≤ 1 e os outros três ramos
   estariam lendo o erro dessa extrapolação. A carga é medida, não inferida (vem do `I_load` da
   própria planta).
2. **um canal com viés ≥ 2 σ e o outro ao menos 3× mais quieto → `sensor_bias`**.
3. **viés na janela de 24 h ≥ 0,10 σ, com ≥ 720 amostras de histórico e viés curto ≤ 2 σ →
   `aging`**.
4. **caso contrário → `cooling_loss`**.

O quarto padrão da spec §8 — aumento de σ_r sem viés, folga mecânica — **não** é um ramo: não tem
membro no enum do contrato (spec §6) e a própria §8 o marca como "menos aplicável a trafo", já
que descreve bomba de óleo forçado, que a unidade ONAN de referência não tem.

## Protocolo

Planta da firmware (`firmware/src/plant.cpp`) pelo harness de host, com a falha injetada em C++
(`plant_trajectory.cpp --fault`, acrescentado nesta tarefa); twin pelo `twin.api._advance`;
detector, máquina de estados e classificador nos padrões de produção. Resíduo normalizado por
σ = 0,3 K por canal — o termo de sensor da banda da 4.1; o termo paramétrico só aumentaria σ_r,
então os `z` daqui são, se algo, um pouco maiores que os da rota. 20 sementes de ruído por
cenário (`np.random.default_rng(4000…4019)`), classificando **na primeira amostra alarmada**, que
é o instante mais difícil: é quando todas as falhas térmicas ainda valem poucos décimos de σ.

Trajetórias: F-001 com `τ_o × 1,4` injetado às 18 h (rampa — num patamar a falha é invisível por
construção, [`alarm-4-3.md`](alarm-4-3.md) §3), F-002 com `Δθ_or × 1,15` às 06 h, F-003 com
deriva de +0,02 K/dia por 40 dias, F-004 com +2 K no sensor de hotspot, F-005 com a carga
multiplicada por 1,3 às 06 h, e N-001 um dia de planta sadia.

## Acerto medido

| Cenário | Falha | Detectado | Classificação correta | Instante do alarme |
|---|---|---|---|---|
| F-001 | `τ_o × 1,4` @18 h | 20/20 | **20/20** `cooling_loss` | 18,3–18,4 h |
| F-002 | `Δθ_or × 1,15` @6 h | 20/20 | **20/20** `cooling_loss` | 6,3–6,4 h |
| F-003 | +0,02 K/dia, 40 dias | 20/20 | **18/20** `aging` (2 × `cooling_loss`) | 30,7–191,8 h |
| F-004 | +2 K no hotspot | 20/20 | **20/20** `sensor_bias` | 0,0 h |
| F-005 | `K × 1,3` @6 h | **0/20** (ver abaixo) | — | — |
| N-001 | — | 1/20 alarmes | 19/20 sem hipótese | 6,7 h |

**78/80** nos quatro cenários que o detector vê. O pior, F-003, fica em 90 %, acima da barra de
80 % do DoD; a F-004, única com métrica de classificação na spec §9, fica em 100 %. A F-005 não
entra na conta porque não chega a alarmar — é o item abaixo.

Bateria: `backend/tests/test_diagnosis_4_4.py`, que roda em ~15 s (a trajetória e o traço do twin
são calculados uma vez por cenário e só o ruído muda por semente), então roda sem marcador `slow`
em todo push.

## Custo por amostra

Três leituras a mais por passo elegível. Medidas num banco com 1.600 passos gravados, janela
longa cheia (1.440 amostras): `residual_window` 0,70 ms, `evidence_origin` 0,04 ms e `peak_load`
0,008 ms — 0,75 ms no total, contra os 500 ms por tentativa do `twin_client`. As janelas voltam
do SQLite como somas agregadas, então nenhuma das 1.440 linhas atravessa para o Python.

## Por que cada limiar

### Assimetria entre canais (`sensor_bias`)

O hotspot é o óleo mais um gradiente, então nenhuma falha térmica move um canal sem o outro: com
`Δθ_hr` intacto, a F-001 e a F-002 movem os dois quase igualmente, e a razão entre os vieses fica
perto de 1 por mais que o desvio cresça. Medido na primeira amostra alarmada, viés médio por
canal na janela do episódio:

| Cenário | canal alto | canal quieto |
|---|---|---|
| F-004 (+2 K hotspot) | +5,7 a +8,0 σ | −0,9 a +1,3 σ |
| F-001 / F-002 / F-003 | ≤ 1,65 σ | ≤ 1,2 σ |

Daí `sensor_loud = 2,0`: acima do que as falhas térmicas alcançam no instante da detecção, abaixo
dos 6,7 σ que 2 K a σ = 0,3 K produzem. A razão de 3× é o que cobre o caso em que a falha térmica
já está grande (uma F-002 acomodada dá 12 σ nos **dois** canais, razão ~1).

O piso de 10 amostras (`SHORT_MIN_SPAN_S`) foi necessário: com `h = 12` e 6,7 σ por amostra, o
CUSUM cruza o limiar em **uma** amostra, e a média de uma amostra põe um σ inteiro de ruído no
canal quieto — era o que errava 3 de 20 sementes da F-004 antes do piso. Com 10 amostras o ruído
do canal quieto cai para 0,32 σ e o viés real, por ser permanente, lê igual.

### Deriva antiga e pequena (`aging` vs `cooling_loss`)

No primeiro alarme, F-002 e F-003 são indistinguíveis em magnitude: as duas valem poucos décimos
de σ, por definição (é o mínimo que o detector aceita). O que as separa é **quanto tempo o viés
já existia**. Na média da janela de 24 h, no instante do primeiro alarme:

| Cenário | mín | p10 | mediana | máx |
|---|---|---|---|---|
| F-001 @30 h | 0,004 | 0,010 | 0,031 | 0,074 |
| F-002 @30 h | 0,007 | 0,011 | 0,035 | 0,084 |
| F-003 (40 dias) | 0,029 | 0,118 | 0,220 | 0,335 |

(As variantes @30 h existem para que as três tenham 24 h de histórico; às 06 h a janela longa nem
chega às 720 amostras e o ramo do `aging` está fechado de todo modo.) O ruído da média de 1.440
amostras é 0,026 σ, e `aging_long_min = 0,10` fica entre as duas populações — as 2 sementes que a
F-003 perde são alarmes muito precoces (30,7 h e 45,8 h, com a deriva ainda em ~0,1 K), onde a
evidência de que a deriva é antiga simplesmente não existe ainda.

`aging_short_max = 2,0` é o que impede o inverso: uma F-002 deixada rodando tem a média longa
subindo até parecer uma deriva, se não fosse o fato de que uma deriva de 0,02 K/dia não chega a
vários σ quando o detector a encontra. Medido seis horas depois do primeiro alarme da F-002:
mediana de 2,64 σ na janela longa (já acima de `aging_long_min`) contra 13,6 σ na curta, e as 20
sementes seguem em `cooling_loss`.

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
- **O `aging` é indistinguível de uma perda de refrigeração quando envelhece muito.** A 0,02 K/dia
  o viés da janela curta passa de 2 σ entre o 30º e o 45º dia simulado (medido com a semente 4000:
  1,66 σ e `aging` no dia 30, 2,39 σ e `cooling_loss` no dia 45, 6,4 σ no dia 119), e dali em
  diante `aging_short_max` manda a resposta para `cooling_loss`. Fica dentro do que a spec §9
  pede, que é achar a F-003 em **até 30 dias** simulados — nas 20 sementes o alarme sai entre
  1,3 e 8,0 dias. É uma limitação declarada: passado esse ponto o envelhecimento é tão severo
  quanto uma falha de refrigeração, e a ação de manutenção é a mesma inspeção.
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
