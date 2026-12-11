<!--
Rascunho do artigo do entregável. Estrutura, ordem e numeração seguem o
Modelo_Artigo_Tecnico-Cientifico_IFSP-SJC.docx (pasta 01 do Drive).
Regras de formato e fluxo de conversão: README.md desta pasta.
Requisitos da entrega: ../requisitos-entrega.md
Escrito na forma de avaliação às cegas: sem nomes, instituição ou câmpus no corpo.
-->

# GÊMEO DIGITAL DE UM TRANSFORMADOR DE POTÊNCIA PARA DETECÇÃO DE FALHAS INCIPIENTES POR CUSUM SOBRE O RESÍDUO TÉRMICO

Autor 1<sup>1</sup>, Autor 2<sup>2</sup>, Autor 3<sup>3</sup>, Orientador<sup>4</sup>

<!-- Na versão final aprovada, substituir pelos nomes completos sem abreviações, na ordem de
contribuição, com o orientador por último, e preencher as notas de rodapé no padrão IFSP:
curso ou titulação, vínculo de bolsa, instituição, câmpus, e-mail institucional e ORCID.
Nome de citação e ORCID de cada autor estão em ficha-dados.md; CPF, celular e e-mail só na
ficha oficial, pasta 04 do Drive. -->

**Grande área:** Engenharias
**Área:** Engenharia Elétrica
**Subárea:** Sistemas Elétricos de Potência
**Área secundária (opcional):** Engenharia Elétrica — Eletrônica Industrial, Sistemas e Controles Eletrônicos

## RESUMO

<!-- 150 a 250 palavras, um parágrafo, sem citações, figuras ou equações, na ordem
contexto → problema → objetivo → método → resultado principal com número → conclusão.
Escrever por último. Este é um rascunho: o resultado de detecção depende da Fase 5. -->

A falha de um transformador de potência raramente é súbita: ela é precedida por semanas ou meses de
degradação térmica da isolação, que nem a proteção elétrica convencional nem o monitoramento por
limiar fixo de temperatura observam, porque o limiar só dispara quando o dano já está feito. Este
trabalho apresenta um gêmeo digital de transformador de potência ONAN/ONAF de 25 MVA, modelado
conforme a IEC 60076-7, que detecta falhas incipientes de refrigeração e de instrumentação pelo
desvio entre a temperatura medida e a prevista. Uma
planta térmica simulada em um microcontrolador ESP32, integrada por Runge-Kutta de quarta ordem com
passo fixo de 1 s, envia cada amostra por HTTP a um gêmeo nominal em serviço Python independente,
que devolve previsão, resíduo e estado do detector. Os quatro parâmetros térmicos são identificados
por mínimos quadrados não lineares sobre um ensaio de degrau combinado com sinal binário
pseudoaleatório, com intervalos de confiança simultâneos de 95 % derivados da matriz de covariância. Em uma bateria de 20 sementes
de ruído, os quatro parâmetros foram recuperados conjuntamente dentro dos intervalos em 20 de 20
execuções, com número de condicionamento entre 3,79·10⁶ e 4,38·10⁶, e o desvio quadrático médio do
ajuste, de 0,296 K a 0,305 K, coincidiu com os 0,300 K de ruído injetado. [ Resultado de detecção:
tempos de detecção de F-001 a F-005 e taxa de falso alarme de N-001, pendentes da Fase 5. ]
Conclui-se que [ conclusão em uma frase, com o número principal ].

**PALAVRAS-CHAVE:** controle estatístico de processo; diagnóstico térmico; identificação de parâmetros; IEC 60076-7; sistemas embarcados.

## TÍTULO EM INGLÊS

<!-- Tradução fiel, escrita por último. -->

DIGITAL TWIN OF A POWER TRANSFORMER FOR INCIPIENT FAULT DETECTION BY CUSUM ON THE THERMAL RESIDUAL

**ABSTRACT:** [ Tradução do resumo para o inglês, com o mesmo conteúdo e a mesma ordem de frases. ]

**KEYWORDS:** embedded systems; IEC 60076-7; parameter identification; statistical process control; thermal diagnosis.

## DESTAQUES

<!-- 3 a 5 frases de até 85 caracteres, cada uma com uma contribuição ou resultado.
A contagem ao lado de cada linha é o que tem de caber. -->

- Gêmeo digital IEC 60076-7 validado contra planta embarcada em ESP32. <!-- 68 -->
- Quatro parâmetros térmicos recuperados nos IC simultâneos em 20/20 seeds. <!-- 73 -->
- Resíduo normalizado pela incerteza do ajuste, não por limiar fixo. <!-- 66 -->
- [ Falha F-001 detectada em [x] min simulados, contra o limite de 45 min. ] <!-- pendente Fase 5 -->
- Firmware, backend e evidências dos ensaios em repositório aberto. <!-- 65 -->

# 1 Introdução

<!-- 2 a 3 páginas, em funil: contexto → problema → justificativa → proposta e organização.
Toda afirmação que não é nossa precisa de citação. Evitar primeira pessoa. -->

[ Contexto: papel do transformador de potência no sistema elétrico, custo e tempo de reposição de
uma unidade de média potência, e o peso da degradação térmica da isolação entre as causas de falha.
Precisa de dado com fonte — relatório de concessionária, CIGRÉ ou IEEE. ]

[ Problema: a proteção elétrica atua sobre a falta já estabelecida, e o monitoramento térmico por
limiar fixo dispara quando a perda de vida já ocorreu. Entre os dois não há observação do
*desvio de comportamento*, que é o que antecede a falha. ]

A norma IEC 60076-7 fornece um modelo térmico de duas constantes de tempo que prevê a temperatura do
óleo de topo e do ponto mais quente do enrolamento a partir da carga e da temperatura ambiente
(IEC, 2018). Se esse modelo é alimentado com os parâmetros reais da unidade, a diferença entre a
temperatura medida e a prevista — o resíduo — carrega a informação de falha: um ventilador
queimado aumenta a constante de tempo do óleo, um radiador obstruído aumenta a elevação nominal, e
um sensor em deriva produz um viés constante que o modelo não acompanha.

[ Justificativa: por que agora, e por que em simulação. A planta simulada permite injetar falhas que
não se pode provocar em uma unidade em serviço, e permite medir o tempo de detecção contra um
instante de injeção conhecido, que em campo não existe. ]

Neste contexto, este trabalho apresenta o projeto, a implementação e a validação de um gêmeo digital
de transformador ONAN/ONAF com identificação paramétrica, propagação de incerteza e detecção de falhas
incipientes por soma cumulativa (CUSUM) sobre o resíduo térmico normalizado. A Seção 2 apresenta os
objetivos; a Seção 3, a fundamentação teórica; a Seção 4, os materiais e métodos de cada subsistema;
a Seção 5, os resultados dos ensaios; e a Seção 6, as conclusões.

# 2 Objetivos

## 2.1 Objetivo geral

Desenvolver e validar um gêmeo digital de transformador de potência ONAN/ONAF, baseado na IEC 60076-7,
capaz de detectar falhas térmicas incipientes a partir do resíduo entre a temperatura medida e a
prevista, sem participar da malha de controle.

## 2.2 Objetivos específicos

<!-- Cada item tem de ter um resultado correspondente na Seção 5. A coluna de comentário aponta
onde o resultado está, ou que ele ainda não existe. -->

1. Implementar a planta térmica de referência em microcontrolador, com integração numérica estável e
   sensores com ruído caracterizado. <!-- resultado: 5.1 -->
2. Implementar o gêmeo nominal IEC 60076-7 em serviço independente, comunicando-se com a planta por
   HTTP, medir o resíduo em regime sem falha e estimar a vida consumida da isolação pela integração
   da taxa de envelhecimento sobre a temperatura de ponto quente prevista.
   <!-- resultado: 5.2 e 5.7 -->
3. Identificar os quatro parâmetros térmicos da unidade por mínimos quadrados sobre um ensaio
   projetado, com intervalos de confiança e verificação de condicionamento. <!-- resultado: 5.3 -->
4. Propagar a incerteza da identificação para uma banda de confiança sobre o resíduo, por simulação
   de Monte Carlo. <!-- resultado: 5.4 -->
5. Detectar desvios sustentados do resíduo por CUSUM bilateral, com limiar calibrado contra a taxa
   de alarme falso, e classificar a hipótese de falha pelo padrão do resíduo. <!-- resultado: 5.5 -->
6. Avaliar o sistema contra um conjunto de falhas injetadas, medindo tempo de detecção, taxa de
   acerto da classificação e taxa de falso alarme. <!-- resultado: 5.6, pendente da Fase 5 -->

# 3 Fundamentação teórica

## 3.1 Modelo térmico da IEC 60076-7

O modelo de duas constantes de tempo descreve a temperatura do óleo de topo θ_o e o gradiente entre
o ponto quente e o óleo Δθ_h por duas equações diferenciais de primeira ordem, nas quais K = I/I_r é
o fator de carga instantâneo, θ_a a temperatura ambiente, Δθ_or a elevação nominal do óleo, Δθ_hr o
gradiente nominal do ponto quente, R a razão entre perdas em carga e em vazio, e x e y os expoentes
de refrigeração (IEC, 2018). As duas equações abaixo são a **forma reduzida** das equações (5) a
(8) da norma: nela as três constantes térmicas do modelo, k11, k21 e k22, valem 1. A Seção 4.10 a)
declara essa redução, a justificativa normativa para adotá-la e o que ela deixa de reproduzir.

<!-- Equação (1): τ_o dθ_o/dt = -(θ_o - θ_a) + Δθ_or [(1 + R K²)/(1 + R)]^x -->
<!-- Equação (2): τ_w dΔθ_h/dt = -Δθ_h + Δθ_hr K^y, com θ_h = θ_o + Δθ_h -->

[ Inserir as equações numeradas e a tabela de variáveis com unidades. A fonte das equações é a
Seção 4 da especificação do projeto, que as reproduz da norma. ]

A separação de escalas entre as duas constantes — τ_o da ordem de horas e τ_w de minutos — torna o
sistema rígido, o que condiciona a escolha do integrador (Seção 4).

## 3.2 Perda de vida da isolação

A taxa relativa de envelhecimento da isolação celulósica dobra a cada 6 K acima da referência de
98 °C, conforme a lei de Arrhenius na forma simplificada adotada pela norma, e a vida consumida é a
integral dessa taxa no tempo. A cláusula 6.3 da norma oferece duas leis: a equação (2), adotada
aqui, vale para papel **não** termoestabilizado (definição 3.12), e a equação (3), de forma de
Arrhenius completa, para papel termoestabilizado (definição 3.13), cuja referência de V = 1 é
110 °C e não 98 °C. Este trabalho supõe isolação de papel kraft não termoestabilizado, e a escolha
não é cosmética: a 103 °C de ponto quente a primeira lei dá V = 1,78 e a segunda V ≈ 0,48, um
fator de cerca de 3,7 na vida consumida.

<!-- Equação (3): V = 2^((θ_h - 98)/6), com θ_h em °C — é a única equação do artigo em que a
     temperatura não é diferença, então a unidade precisa estar explícita ao lado da equação;
     Equação (4): L(t) = ∫ V dτ -->

## 3.3 Identificação de parâmetros e condicionamento

[ Mínimos quadrados não lineares, região de confiança, matriz de covariância a partir do jacobiano
no ótimo e intervalo de confiança marginal. Citar uma referência de estimação de parâmetros. ]

O número de condicionamento de JᵀJ mede a identificabilidade conjunta dos parâmetros a partir do
ensaio: um valor alto indica que combinações de parâmetros produzem trajetórias quase idênticas, e
que os intervalos individuais, embora estreitos, não se sustentam em conjunto.

## 3.4 Intervalos simultâneos e correção de Bonferroni

Quatro intervalos marginais de 95 % não garantem cobertura conjunta de 95 %. A correção de
Bonferroni divide o nível por parâmetro pelo número de parâmetros da família, controlando o erro da
família sem exigir independência entre as estimativas (NIST, [ano]).

## 3.5 Detecção sequencial por CUSUM

O CUSUM bilateral de Page acumula o desvio padronizado do resíduo em relação a uma folga k e dispara
quando o acumulado cruza um limiar h (PAGE, 1954). Comparado a um teste amostra a amostra, ele
detecta desvios pequenos e sustentados — exatamente o regime de uma falha incipiente — ao custo de
um atraso que cresce quando o desvio diminui.

<!-- Equações (5) e (6): P ← max(0, P + z − k) e N ← max(0, N − z − k), com z = r/σ_r -->

## 3.6 Trabalhos relacionados

[ 3 a 5 trabalhos: monitoramento térmico de transformadores, gêmeos digitais em ativos elétricos e
detecção por resíduo de modelo. Para cada um, o que fez e a limitação que este trabalho ataca —
tipicamente: usam limiar fixo, não propagam a incerteza da identificação, ou não medem tempo de
detecção contra um instante de injeção conhecido. ]

# 4 Materiais e Métodos

## 4.1 Visão geral do sistema

Dois processos independentes executam em paralelo. O primeiro é a planta: o firmware de um
microcontrolador ESP32 integra o modelo térmico com os parâmetros reais da unidade, lê "sensores"
com ruído e, a cada amostra, envia a leitura ao segundo processo. O segundo é o gêmeo: um serviço
HTTP que integra o mesmo modelo com os parâmetros nominais identificados, calcula o resíduo, atualiza
o detector e devolve a previsão. O gêmeo **não** está na malha: ele apenas observa, e a comunicação é
unidirecional por amostra.

<!-- Figura 1: diagrama de blocos. Fonte do conteúdo: Seção 3 da especificação do projeto. -->

[ Inserir Figura 1 — diagrama de blocos do sistema. ]

## 4.2 Planta térmica embarcada

A planta foi implementada em C++ sobre Arduino-ESP32, compilada com PlatformIO. A integração usa
Runge-Kutta de quarta ordem com passo fixo de 1 s e sem alocação dinâmica, escolha verificada pela
margem de estabilidade |λ_max·dt| para os parâmetros nominais. O laço principal executa a 1 Hz com
compressão de tempo de 1 s real para 60 s simulados, de modo que 24 h simuladas levam 24 min.

A entrada é um perfil diário de carga residencial embarcado em memória de programa. Os valores de
placa da unidade de referência, um transformador ONAN/ONAF de 25 MVA — de média potência pela
definição 3.2 da IEC 60076-7:2018, já que 25 MVA trifásico está abaixo dos 100 MVA, e não "pequeno"
pela definição 3.1, que classifica assim a unidade sem radiadores independentemente da potência —,
são os da Tabela 1. A designação dupla é a de resfriamento alternativo da cláusula 4.2 da
IEC 60076-2:2011, cujo exemplo descreve esta unidade: um conjunto de ventiladores que pode ser posto
em serviço em carga alta, com circulação do líquido por termossifão nos dois modos. Pela cláusula 4.1
da mesma norma, a quarta letra do código distingue convecção natural (N) de circulação forçada por
ventiladores (F), o que é o que torna possível a falha de ventilador da Seção 4.3.

**Tabela 1 – Parâmetros de placa da unidade de referência**

| Símbolo | Valor | Descrição | Origem |
|---|---|---|---|
| τ_o | 9 000 s (150 min) | Constante de tempo do óleo | Tabela 4, coluna ONAF de média potência |
| τ_w | 420 s (7 min) | Constante de tempo do enrolamento | Tabela 4, coluna ONAF de média potência |
| Δθ_or | 55 K | Elevação nominal do óleo | específico da unidade, de ensaio de aquecimento (8.1.2) |
| Δθ_hr | 23 K | Gradiente nominal ponto quente–óleo | específico da unidade: Δθ_hr = H·g_r (8.1.2, 8.1.4) |
| R | 6 | Razão perdas em carga / perdas em vazio | específico da unidade |
| x | 0,8 | Expoente do óleo | Tabela 4, ONAN e ONAF |
| y | 1,3 | Expoente do enrolamento | Tabela 4, média potência |
| K | 0 a 1,5 | Fator de carga instantâneo | topo = limite de corrente da Tabela 3 (normal cíclico) |

Fonte: IEC (2018) e elaborado pelos autores (ano). Nota: os valores entre parênteses são os de
placa em minutos; o código usa o SI, e é o valor em segundos que aparece nos registros de ensaio.
A coluna de origem refere as tabelas e cláusulas da IEC 60076-7:2018.

As duas elevações térmicas não são arbitrárias: elas põem a unidade exatamente no limite da Tabela 1
da IEC 60076-2:2011, que fixa em 78 K a elevação admissível de ponto quente do enrolamento e em 60 K
a do líquido de topo. Δθ_or + Δθ_hr = 55 + 23 = 78 K é o limite de ponto quente cheio, e os 55 K de
óleo ficam 5 K abaixo do limite de topo. O limite de 78 K não depende do modo de resfriamento —
apenas o da elevação média do enrolamento depende, com 65 K para ON.. e OF.. e 70 K para OD.. — e a
cláusula 6.2 daquela norma amarra os limites da Tabela 1 a regime permanente sob potência assinalada
contínua e 20 °C de média anual da temperatura do meio de arrefecimento. A essa mesma ambiente de
20 °C, que é a dos exemplos dos anexos H e J da IEC 60076-7:2018, os 78 K põem o ponto quente em
98 °C sob carga nominal, ou seja V = 1 exatamente, que é o ponto de referência da lei de
envelhecimento da Seção 3.2. A planta deste trabalho opera a 25 °C fixos, e a Seção 4.10 c) registra
o que essa diferença custa.
<!-- fonte: docs/spec-twin-transformador.md §4 -->

## 4.3 Sensores simulados e injeção de falhas

Cada canal de temperatura recebe ruído gaussiano de desvio padrão 0,300 K, gerado por PCG32 com
transformação de Box-Muller e semente explícita, de modo que qualquer ensaio é reproduzível. A
injeção de falha altera parâmetros da planta — e somente da planta —, e o gêmeo nunca sabe que
parâmetro mudou: é essa assimetria que torna a detecção um teste honesto. Ela é comandada por um
endpoint HTTP do próprio microcontrolador, autenticado por cabeçalho e desligado quando nenhum token
é configurado. O corpo não carrega número: nomeia um dos cenários tabelados da especificação, e os
multiplicadores vêm dessa tabela, de modo que nenhum valor vindo da rede chega à equação
diferencial. Uma planta degradada por números arbitrários produziria um resíduo que nenhum cenário
descreve e contra o qual nenhuma medição de referência serve de comparação.

<!-- fonte: docs/spec-twin-transformador.md §5; firmware/src/sensors.cpp -->

## 4.4 Enlace de comunicação

Cada amostra é enviada por HTTP com corpo JSON validado no limite da API. O cliente embarcado aplica
tempo limite e repetição com espera exponencial e, se o serviço estiver indisponível, acumula até 300
amostras em um anel circular, drenado em ordem quando o enlace volta. [ Taxa de entrega medida no
ensaio de enlace: ver relatório do Gate 1 → 2. ]

## 4.5 Gêmeo nominal

O gêmeo foi implementado em Python com FastAPI e integra as mesmas equações com
`scipy.integrate.solve_ivp` no método LSODA (VIRTANEN et al., 2020), escolhido pela rigidez do
sistema. A cada amostra
recebida o serviço integra o modelo até o instante da amostra, calcula o resíduo por canal, atualiza
o detector e o estimador de vida consumida, persiste o passo em SQLite e devolve a previsão. Todas as
grandezas internas estão no SI; a conversão para unidade de engenharia ocorre só na interface.

## 4.6 Ensaio de identificação

O ensaio é um sinal de excitação embarcado no firmware, em três trechos: patamar em K = 0,3 por
63 000 s simulados, degrau para K = 1,0 por outros 63 000 s e sinal binário pseudoaleatório de
amplitude ±0,15 com bits de 300 s por 21 600 s. A janela completa tem 147 600 s simulados, ou 2 461
amostras a cada 60 s, e o ajuste usa todas elas, inclusive o transitório do degrau.

O estimador é `scipy.optimize.least_squares` na variante de região de confiança refletiva, limitado
aos intervalos fisicamente admissíveis de cada parâmetro e iniciado nos valores de placa. São
ajustados τ_o, τ_w, Δθ_or e Δθ_hr; R, x e y permanecem fixos nos valores de placa porque o ensaio
proposto não os identifica com bom condicionamento. Os dois estados iniciais entram como parâmetros
auxiliares.

Os intervalos marginais de 95 % vêm da matriz de covariância obtida do jacobiano no ótimo. A família
de quatro intervalos simultâneos usa meia-largura `t.ppf(1 − 0,05/8; 2N − 6) · √diag(covariância)`.
Um ajuste só entra em serviço se os quatro parâmetros caírem dentro de ±10 % do valor de placa.

<!-- fonte: docs/spec-twin-transformador.md §7; backend/src/twin/identify.py -->

## 4.7 Banda de incerteza do resíduo

A incerteza dos parâmetros é propagada por Monte Carlo com 500 membros correlacionados pela
covariância do ajuste e restritos aos limites físicos. Os mesmos membros acompanham a trajetória
térmica da sessão, o que dá, a cada instante, a dispersão do resíduo atribuível à identificação. A
banda preditiva é ±1,96 σ_r centrada em zero, com σ_r composto da dispersão do conjunto e do desvio
padrão do sensor.

## 4.8 Detector e classificação da hipótese

O resíduo de cada canal é normalizado pelo seu próprio σ_r antes de entrar no CUSUM bilateral, o que
dispensa um limiar em kelvin: o detector passa a medir desvio em unidades da própria incerteza. A
folga é k = 0,5 e o limiar h = 12, calibrado para menos de um alarme falso por mês simulado —
0,27 por 30 dias — e não escolhido. O estado de alarme é `none` abaixo de h, `warning` entre h e
2h e `critical` a partir de 2h, e a volta a um estado mais brando exige que o escore caia uma
banda abaixo do limiar que o ativou, para o alarme não piscar em torno do limite. A banda é 2k = 1,0,
ou seja, duas amostras quietas, que é a menor largura que um pico de ruído não desfaz. O detector só pontua a partir de
5·max(τ_o, τ_w) após a ativação de um ajuste novo, porque a troca de parâmetros preserva o estado
térmico instantâneo e produz um degrau transitório no resíduo. Uma lacuna de amostras acima de duas
cadências zera a evidência acumulada, e acima de 30 min simulados reinicia a carência.

Sob alarme, a hipótese de falha é nomeada por uma árvore de decisão sobre duas janelas do resíduo
normalizado e o pico de carga da última hora, e fora do alarme não é nomeada. A ordem em que a
árvore decide é a ordem do que é verificável sem o resíduo: pico de carga acima de 1,05 da placa
indica sobrecarga; um canal com viés de pelo menos 2 σ enquanto o outro fica ao menos três vezes
mais quieto indica deriva de sensor, porque nenhuma falha térmica move um canal sem o outro; um viés
que já estava na média das 24 h anteriores ao episódio indica envelhecimento do óleo; e o que resta
é perda de refrigeração. As duas janelas não têm largura fixa: são ancoradas no que o detector
registrou passo a passo, de modo que uma lacuna estreita a janela em vez de alcançar além do
intervalo calibrado. Todos os limiares foram medidos em conjunto contra os cenários da suíte, e não
escolhidos.

O mesmo estado é apresentado localmente: o painel servido pelo próprio microcontrolador sobrepõe a
banda ±1,96 σ_r e os dois acumuladores do CUSUM à curva de resíduo, num eixo adimensional próprio, e
exibe o estado de alarme e a hipótese ativa num card que muda de cor. Passos que o detector não
pontuou — ensaio, carência ou banda ausente — aparecem como lacuna nas curvas e como indisponibilidade
no card, e não como zero, porque zero ali afirmaria ausência de desvio onde não houve medida. A
latência entre a resposta que muda o estado e a mudança do card foi medida em navegador, com o
histórico das curvas cheio: mediana de 337 ms e máximo de 751 ms, um período de atualização, contra
o requisito de 2 s.

<!-- fonte: docs/spec-twin-transformador.md §8; docs/validation/cusum-4-2.md;
     docs/validation/alarm-4-3.md; docs/validation/diagnosis-4-4.md;
     docs/validation/panel-4-6.md -->

## 4.9 Procedimento dos ensaios

**Ensaio de identificação.** Vinte execuções com sementes de ruído fixas de 0 a 19, sem seleção
posterior, sobre a planta e os sensores reais do firmware, com os quatro parâmetros da planta
deslocados dos valores de placa: τ_o = 9 720 s, τ_w = 394,8 s, Δθ_or = 57,2 K e Δθ_hr = 21,85 K. Cada
execução roda a janela completa do ensaio e passa pelo mesmo ajuste, intervalo e qualificação do
serviço. Critérios: os quatro valores verdadeiros dentro dos intervalos simultâneos de 95 %,
convergência, qualificação e número de condicionamento abaixo de 10⁸.

**Ensaios de detecção.** [ Pendente da Fase 5. Cada cenário roda 24 h simuladas com o perfil de carga
padrão e a falha injetada em t = 6 h: F-001 ventilador queimado (τ_o × 1,4), F-002 radiador
parcialmente obstruído (Δθ_or × 1,15), F-003 envelhecimento do óleo (Δθ_or + 0,02 K/dia), F-004 viés
de +2 K no sensor do ponto quente, F-005 sobrecarga cíclica (K de pico de 1,0 para 1,3) e N-001 sem
falha, como controle. Métricas: tempo até o alarme, acerto da classificação e falso alarme. ]

<!-- fonte: docs/spec-twin-transformador.md §9; docs/validation/gate-3-4.md -->

## 4.10 Conformidade normativa e limitações do modelo

Esta subseção delimita o que significa, neste trabalho, "modelo conforme a IEC 60076-7:2018". Cada
item declara o que foi implementado, o que a norma prescreve ou recomenda, e onde a diferença
aparece nos resultados da Seção 5. Os itens f) a i) invocam a IEC 60076-1:2011 ou a
IEC 60076-2:2011, e não a parte 7; a IEC 60076-11, de transformadores a seco, não se aplica a uma
unidade imersa em líquido.

**a) Forma reduzida das equações (5) a (8).** A norma modela o gradiente de ponto quente como a
diferença de duas exponenciais: uma rápida, de constante k22·τ_w, e uma lenta, de constante
τ_o/k22, que representa a inércia mecânica do óleo em escoamento junto ao ponto quente. O efeito
combinado é o sobressinal da Figura 14 da norma, em que Δθ_h(t)/Δθ_hr excede a unidade após um
degrau de carga antes de assentar. Para ONAN e ONAF de média potência a Tabela 4 recomenda
k11 = 0,5, k21 = 2,0 e k22 = 2,0; este trabalho adota k11 = k21 = k22 = 1, e portanto não reproduz
esse sobressinal.

A justificativa é da própria norma: a cláusula 8.2.2 estabelece que k21, k22 e τ_w "can be defined
only if the transformer is equipped with fibre optic sensors". A planta simulada não dispõe de
instrumentação de fibra óptica no enrolamento — como não dispõe a maior parte das unidades em
serviço —, de modo que as três constantes não são identificáveis pelo ensaio da Seção 4.6. Fixá-las
na unidade é a hipótese que não introduz informação indisponível. Duas consequências devem ser
consideradas na leitura da Seção 5.3: pela equação (5), a dinâmica do óleo responde com k11·τ_o, de
forma que o τ_o estimado é a constante observável sob k11 = 1 e não é comparável, sem conversão, a
um valor de placa declarado sob k11 = 0,5; e o sinal de ensaio em degrau com PRBS, que seria a
excitação mais favorável para evidenciar o sobressinal, identifica τ_o, τ_w, Δθ_or e Δθ_hr, mas não
k21 nem k22. Como planta e gêmeo integram a mesma forma reduzida, o resíduo, a curva ROC e a vida
consumida permanecem internamente consistentes; a forma completa fica como trabalho futuro.

**b) Fatores de envelhecimento não modelados.** A cláusula 6.3 declara que o modelo da norma
baseia-se apenas na temperatura da isolação como parâmetro de controle, e remete ao Anexo A para
umidade, oxigênio e acidez. Este trabalho permanece na cláusula 6.3: nenhum dos três é modelado, e
óleo mineral é hipótese implícita, já que óleos alternativos são objeto do Anexo M.

**c) Temperatura ambiente fixa.** A planta opera com θ_a constante em 25 °C. A cláusula 8.3.1 pede
o perfil real de temperatura para uso dinâmico e a ambiente ponderada anual θ_E da equação (27)
para cálculo de envelhecimento; os exemplos dos anexos H e J adotam 20 °C. A consequência é
quantificável e deve acompanhar os números da Seção 5.7: no pico do perfil nominal (K = 1,0) os
25 °C põem o ponto quente em 103 °C e V em 1,78, de modo que a condição nominal deste trabalho
envelhece cerca de 1,8 vez mais rápido que a referência da norma; a 20 °C o mesmo pico daria
V = 1,00. Convém distinguir dois usos do número. Como ponto de operação, 25 °C é condição normal de
serviço: a cláusula 4.2 b) da IEC 60076-1:2011 admite ar de entrada até 40 °C em qualquer instante,
30 °C de média do mês mais quente e 20 °C de média anual. Como referência de envelhecimento, porém,
o valor pertinente é a média anual, à qual a cláusula 6.2 da IEC 60076-2:2011 amarra os limites de
elevação. Os 25 °C fixos são, assim, um ponto de operação lícito, e o que fica inflada é apenas a
linha de base de vida consumida.

**d) Limites das cláusulas 7.1 e 7.2.** A Tabela 2 limita, em carregamento normal cíclico de
transformador de média potência, o ponto quente a 120 °C e o óleo de topo a 105 °C; a Tabela 3
limita a corrente a 1,5 p.u. O gêmeo deste trabalho não avalia nenhum dos três. A consequência
aparece no cenário de sobrecarga cíclica: nos parâmetros da Tabela 1 e a 25 °C, em regime
permanente, K = 1,3 põe o óleo em 104,8 °C e o ponto quente em 137,1 °C, isto é 17 K acima do
limite da Tabela 2. Esse é também o motivo pelo qual o cenário de sobrecarga não produz alarme pelo
detector (Seção 5.5): planta e gêmeo integram a mesma equação com o mesmo K, logo a sobrecarga não
deixa resíduo, e o critério que a caracteriza é de limite de temperatura, não de resíduo. Note que
o mesmo K = 1,3 não excede o limite de corrente de 1,5 p.u., de forma que um critério baseado em
corrente não detectaria o cenário.

**e) Passo de integração.** As cláusulas 6.4 e 8.2.3 exigem passo menor que metade da menor
constante de tempo do modelo. Com τ_w de placa, 420 s, o limite é 210 s, e a cadência de uma
amostra por 60 s simulados o respeita com folga, tanto na integração da perda de vida quanto na
predição. O limite inferior admitido para τ_w na identificação está sujeito à mesma regra: um
valor abaixo de 120 s tornaria essa cadência não conforme, e elevá-lo é objeto de trabalho em
aberto no repositório, não uma decisão já tomada.

**f) Designação do resfriamento e o que a falha de ventilador supõe.** O código de quatro letras da
cláusula 4.1 da IEC 60076-2:2011 define a quarta letra como N para convecção natural e F para
circulação forçada por ventiladores ou bombas; uma unidade ONAN, portanto, não possui ventilador. A
designação ONAN/ONAF adotada aqui é a de resfriamento alternativo da cláusula 4.2 da mesma norma, e
a potência assinalada é a do modo de maior capacidade, o ONAF, à qual o fator de carga K = I/I_r se
refere. A falha de ventilador da Seção 4.3 move os parâmetros térmicos da planta para os valores
ONAN da Tabela 4 da IEC 60076-7:2018, mas não reduz I_r à potência assinalada do modo ONAN, menor
numa unidade real; operar a K = 1 após a perda dos ventiladores seria, na unidade real, também uma
sobrecarga em relação àquele modo.

**g) Os expoentes x e y são os da IEC 60076-7, não os da IEC 60076-2.** As duas normas tabelam
expoentes homônimos com valores diferentes. A Tabela 4 da IEC 60076-7:2018, que é a do modelo de
carregamento, dá x = 0,8 e y = 1,3 para ONAN e ONAF de média potência, adotados aqui; a Tabela 3 da
IEC 60076-2:2011 dá, para as mesmas colunas, x = 0,9, expoente de elevação média de enrolamento
y = 1,6 e um expoente de gradiente z = 1,6. Os desta última servem para corrigir resultados de
ensaio e são declarados, naquela cláusula, conservadores e destinados apenas ao relato da elevação
de temperatura em regime permanente; não são os do modelo dinâmico, e o y das duas normas não é a
mesma grandeza.

**h) Origem de Δθ_hr.** A IEC 60076-2:2011 define Δθ_h = Δθ_o + H·g, com g o gradiente médio
enrolamento-líquido e H o fator de ponto quente, igual ao produto dos fatores Q, de perda adicional,
e S, de eficiência do circuito de líquido (definições 3.15 a 3.17, Anexos A e B). Para uma unidade
desta potência a determinação não é opcional: a cláusula 7.10.1 exige que, acima de 20/3 MVA por
fase — 25 MVA trifásico são 8,33 MVA por fase —, a elevação de ponto quente seja sempre determinada
por cálculo a partir do resultado do ensaio de aquecimento. Os 23 K da Tabela 1 são, portanto, o
resultado desse estudo, e não um H e um g declarados separadamente.

**i) Sistema de isolação e líquido.** Os limites da Tabela 1 da IEC 60076-2:2011 valem para isolação
sólida de classe 105 °C conforme a IEC 60085, imersa em óleo mineral ou líquido sintético de ponto
de fogo não superior a 300 °C, que é a primeira letra O do código. É a hipótese deste trabalho. Vale
registrar que aquela cláusula declara os limites válidos tanto para papel kraft quanto para papel
termoestabilizado: o tipo de papel entra na lei de envelhecimento da Seção 3.2, não no limite
térmico.

**j) Solução numérica.** A cláusula 8.2.1 apresenta dois caminhos equivalentes em princípio, as
equações exponenciais da cláusula 8.2.2 e as equações de diferenças da cláusula 8.2.3, e indica a
segunda como mais adequada à monitoração em tempo real. Este trabalho integra as equações
diferenciais diretamente — Runge-Kutta de quarta ordem na planta e LSODA no gêmeo —, opção que a
própria cláusula 8.2.3 aponta como mais exata que o seu esquema de diferenças, ao observar que
existem métodos teoricamente mais precisos, "for example trapezoidal or Runge-Kutta methods".

**k) Procedimento de identificação.** O estimador da Seção 4.6 segue o procedimento do Anexo F.2
da norma, que prescreve regressão não linear minimizando a soma dos quadrados das diferenças entre
a curva calculada e a medida, partindo dos valores da Tabela 4 como estimativa inicial. As
diferenças em relação ao anexo são a excitação, aqui um ensaio em degrau com PRBS em lugar do
ensaio de aquecimento prolongado, e o conjunto estimado, aqui τ_o, τ_w, Δθ_or e Δθ_hr em lugar de
k11, k21 e k22, pela razão dada no item a).

# 5 Resultados e Discussão

## 5.1 Planta e sensores

[ Resultado do objetivo 1: estabilidade da integração e caracterização do ruído dos sensores.
Números disponíveis no repositório; falta consolidar em tabela. ]

## 5.2 Resíduo em regime sem falha

[ Resultado do objetivo 2: resíduo do gêmeo nominal contra a planta sem falha, ao longo de 24 h
simuladas. Relatório do Gate 1 → 2 e do Gate 2 → 3. ]

## 5.3 Identificação paramétrica

Nas 20 execuções da bateria, os quatro parâmetros foram recuperados **conjuntamente** dentro dos
intervalos simultâneos de 95 % em 20 de 20 casos. O número de condicionamento de JᵀJ ficou entre
3,79·10⁶ e 4,38·10⁶, contra o teto de 10⁸, e convergência e qualificação de ±10 % foram obtidas em
20 de 20. O desvio quadrático médio do ajuste ficou entre 0,296 K e 0,305 K, coerente com os 0,300 K
de ruído injetado nos sensores — ou seja, o ajuste explica a trajetória até o piso imposto pela
instrumentação, e não há erro sistemático residual aproveitável.
<!-- fonte: medição aprovada do Gate 3 → 4 em CLAUDE.md (PR #84, 0ef064a);
     docs/validation/gate-3-4.md guarda a revisão de protocolo e a medição
     reprovada de 17/20 nos intervalos marginais -->

Vale registrar o que o número de condicionamento diz sobre o ensaio: uma folga de cerca de 23 vezes
contra o teto — pouco mais de uma ordem de grandeza — indica que o degrau e o sinal pseudoaleatório
excitam as duas escalas de tempo de forma suficientemente independente. Uma versão anterior do critério usava os intervalos marginais
e foi reprovada, porque quatro intervalos marginais de 95 % não cobrem conjuntamente 95 %. A
reprovação está preservada no registro de validação, e a correção foi no critério, não nos dados.

[ Inserir Tabela 2 — parâmetro, valor verdadeiro, estimativa média, meia-largura marginal e
simultânea, e número de execuções cobertas. ]

## 5.4 Banda de incerteza

[ Resultado do objetivo 4: σ_r ao longo de um dia simulado e fração de amostras dentro da banda de
±1,96 σ_r em regime sem falha. ]

## 5.5 Detecção

[ Pendente da Fase 5 — resultado do objetivo 5. Para cada cenário: curva do CUSUM, instante da
injeção, instante do alarme e hipótese classificada. F-001 tem de alarmar em warning dentro de
30 min simulados e em critical dentro de 45 min. ]

## 5.6 Falso alarme e curva ROC

[ Pendente da Fase 5 — resultado do objetivo 6. Taxa de falso alarme em N-001 ao longo de 30 dias
simulados, contra o requisito de menos de um alarme por mês, e curva ROC varrendo h. ]

## 5.7 Vida consumida

[ Resultado do estimador de vida: vida consumida em 24 h sob o perfil nominal e sob a sobrecarga
cíclica de F-005, que deve superar o dobro do nominal. ]

# 6 Conclusão

<!-- 1 página. Começa respondendo ao objetivo geral, com o número principal. Retoma cada objetivo
específico sem repetir os dados da Seção 5. Fecha com limitações e trabalhos futuros.
Sem informação nova e sem citações. -->

[ Este trabalho desenvolveu um gêmeo digital de transformador ONAN/ONAF conforme a IEC 60076-7 e
[ atingiu / atingiu parcialmente ] o objetivo proposto. A identificação recuperou os quatro
parâmetros térmicos dentro dos intervalos simultâneos de 95 % em 20 de 20 execuções, com
condicionamento cerca de 23 vezes abaixo do teto adotado, e o resíduo do ajuste ficou no piso
do ruído de instrumentação. [ Resultado de detecção, pendente da Fase 5. ] ]

[ Limitações: a planta é simulada, e o modelo que gera os dados é o mesmo que o gêmeo integra, com
parâmetros diferentes — o que não captura erro de estrutura de modelo, apenas de parâmetro. A
unidade de referência é única, e não há validação contra medição de campo. O prazo de detecção
depende de quanto a carga se move depois da falha: a medição da calibração do limiar dá 48 min para
o primeiro aviso de F-001 injetada às 06 h, contra 22 min às 18 h, de modo que a hora de injeção
prescrita pela suíte, e não só o limiar, decide se o critério de 30 min é cumprido. ]

[ Trabalhos futuros: ensaio em transformador de bancada com sensor de temperatura real, estimação
recursiva dos parâmetros em serviço, e discriminação entre falhas simultâneas. ]

# Contribuição dos autores

<!-- Papéis da taxonomia CRediT (credit.niso.org). Todo autor precisa de pelo menos um papel.
Nomes só na versão final aprovada. Preencher conforme o que cada um de fato executou. -->

| Autor | Papéis CRediT | O que fez no projeto |
|---|---|---|
| Autor 1 | Software; Investigação; Validação | Cliente de comunicação embarcado com tempo limite e repetição; buffer circular offline e drenagem do backlog; bancada de ensaio do enlace, com medição de deriva, tempo de ida e volta e registro das amostras |
| Autor 2 | Conceituação; Metodologia; Software; Validação; Administração do projeto; Escrita – rascunho original | Concepção do sistema e organização do repositório e da integração contínua; planta térmica embarcada com integração de Runge-Kutta de passo fixo; camada de sensores com ruído e viés; perfil diário de carga; modelo do gêmeo no serviço; estimador de vida consumida; máquina de estados de alarme com histerese e calibração do limiar do CUSUM; árvore de decisão da hipótese de falha e calibração dos seus limiares; injeção de falhas autenticada no firmware |
| Autor 3 | Software; Análise formal; Validação; Curadoria de dados; Visualização | Contrato e instrumentação da interface de amostragem; persistência do estado por sessão; cálculo do resíduo; identificação paramétrica completa, da projeção do ensaio aos intervalos simultâneos e à qualificação; propagação de incerteza por Monte Carlo; detector CUSUM; painel embarcado |
| Orientador | Supervisão; Administração do projeto; Escrita – revisão e edição | Orientação técnica, revisão crítica e aprovação da versão final |

<!-- A atribuição acima vem do histórico da main, levantado em docs/artigo/ficha-dados.md.
A ordem dos autores foi definida pelo grupo em 2026-12-04 e é a deste arquivo e daquele.
O mapeamento de Autor N para nome está lá, fora da versão às cegas. -->

# Declarações finais

**Conflito de interesses.** Os autores declaram não haver conflito de interesses.

**Disponibilidade dos dados.** O código-fonte do firmware e do serviço, os registros de validação dos
ensaios e os dados brutos das execuções estão disponíveis em [ link do repositório ].

**Declaração sobre uso de inteligência artificial.** Durante a preparação deste trabalho, os autores
utilizaram [ nome da ferramenta ] para [ finalidade: implementação de parte do código, revisão de
código e redação de documentação ]. Após o uso, os autores revisaram e editaram o conteúdo e assumem
total responsabilidade pelo que foi publicado.
<!-- Esta declaração não é opcional neste projeto: parte do código e da documentação foi escrita com
assistência de IA. Preencher a ferramenta e a finalidade com o que de fato foi usado. -->

**Agradecimentos.** [ Opcional, só na versão final, até 5 linhas. ]

# Referências

<!-- Mínimo de 10, formatadas pela ABNT NBR 6023, ordem alfabética, metade de livros e periódicos
dos últimos 10 anos. Normas e datasheets contam. Completar os campos entre colchetes. A norma de
formatação em si não entra na lista: só entra referência citada no corpo do texto. -->

INTERNATIONAL ELECTROTECHNICAL COMMISSION. **IEC 60076-7:** power transformers — part 7: loading
guide for mineral-oil-immersed power transformers. 2. ed. Genebra: IEC, 2018.

INTERNATIONAL ELECTROTECHNICAL COMMISSION. **IEC 60076-1:** power transformers — part 1: general.
3. ed. Genebra: IEC, 2011.

INTERNATIONAL ELECTROTECHNICAL COMMISSION. **IEC 60076-2:** power transformers — part 2:
temperature rise for liquid-immersed transformers. 3. ed. Genebra: IEC, 2011.

PAGE, E. S. Continuous inspection schemes. **Biometrika**, v. 41, n. 1-2, p. 100-115, 1954.
DOI: 10.1093/biomet/41.1-2.100.

VIRTANEN, P. et al. SciPy 1.0: fundamental algorithms for scientific computing in Python.
**Nature Methods**, v. 17, n. 3, p. 261-272, 2020. DOI: 10.1038/s41592-019-0686-2.

[ + 7 referências: um livro de estimação de parâmetros ou identificação de sistemas, que é o que
§3.3 pede entre colchetes; um livro de detecção de falhas baseada em modelo, para §3.4; um livro ou
norma de manutenção de transformadores; três artigos de periódico dos últimos 10 anos sobre gêmeo
digital, monitoramento térmico ou detecção por resíduo em ativos elétricos; e o guia de controle
estatístico de processo ou o verbete do NIST usado na Seção 3.4. ]
