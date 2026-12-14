<!--
Rascunho do artigo do entregável. Estrutura, ordem e numeração seguem o
Modelo_Artigo_Tecnico-Cientifico_IFSP-SJC.docx (pasta 01 do Drive).
Regras de formato e fluxo de conversão: README.md desta pasta.
Requisitos da entrega: ../requisitos-entrega.md
Escrito na forma de avaliação às cegas: sem nomes, instituição ou câmpus no corpo.
-->

# GÊMEO DIGITAL DE UM TRANSFORMADOR DE POTÊNCIA PARA DETECÇÃO DE FALHAS INCIPIENTES POR CUSUM SOBRE O RESÍDUO TÉRMICO

Autor 1, Autor 2, Autor 3, Orientador

<!-- Na versão final aprovada, substituir pelos nomes completos sem abreviações, na ordem de
contribuição, com o orientador por último, e preencher as notas de rodapé no padrão IFSP:
curso ou titulação, vínculo de bolsa, instituição, câmpus, e-mail institucional e ORCID.
Nome de citação e ORCID de cada autor estão em ficha-dados.md; CPF, celular e e-mail só na
ficha oficial, pasta 04 do Drive. -->

**Grande área:** Engenharias
**Área:** Engenharia Elétrica
**Subárea:** Sistemas Elétricos de Potência
**Área secundária:** Engenharia Elétrica — Eletrônica Industrial, Sistemas e Controles Eletrônicos

## RESUMO

<!-- 150 a 250 palavras, um parágrafo, sem citações, figuras ou equações, na ordem
contexto → problema → objetivo → método → resultado principal com número → conclusão.
Escrever por último. -->

A falha de um transformador de potência raramente é súbita: ela é precedida por degradação térmica
da isolação que nem a proteção elétrica nem o monitoramento por limiar fixo de temperatura observam
a tempo. Este trabalho apresenta um gêmeo digital de transformador ONAN/ONAF de 25 MVA, modelado
conforme a IEC 60076-7, que detecta falhas incipientes pelo desvio entre a temperatura medida e a
prevista. Uma planta térmica simulada em microcontrolador ESP32, integrada por Runge-Kutta de
quarta ordem, envia cada amostra por HTTP a um gêmeo nominal em serviço Python independente, que
normaliza o resíduo pela sua incerteza e o monitora por soma cumulativa bilateral. Os quatro
parâmetros térmicos são identificados por mínimos quadrados sobre um ensaio de degrau com sinal
binário pseudoaleatório. Em 20 sementes de ruído, os quatro foram recuperados conjuntamente dentro
dos intervalos simultâneos de 95 % em 20 de 20 execuções, com desvio quadrático médio do ajuste
igual ao ruído injetado de 0,300 K. Na suíte de falhas injetadas, as de radiador, envelhecimento do
óleo e viés de sensor foram detectadas em todas as sementes dentro do prazo, sem alarme falso em
100 dias simulados; a de ventilador foi detectada com atraso mediano de 54 min, contra o prazo de
45 min, e a sobrecarga não deixou resíduo. Conclui-se que o resíduo normalizado detecta falhas que
alteram o regime térmico, e que as que alteram só o transitório ou a carga exigem, respectivamente,
movimento de carga após a falha e uma regra de limite de temperatura.

**PALAVRAS-CHAVE:** controle estatístico de processo; identificação de parâmetros; IEC 60076-7; manutenção preditiva; sistemas embarcados.

DIGITAL TWIN OF A POWER TRANSFORMER FOR INCIPIENT FAULT DETECTION BY CUSUM ON THE THERMAL RESIDUAL

**ABSTRACT:** The failure of a power transformer is seldom sudden: it is preceded by thermal
degradation of the insulation that neither electrical protection nor fixed-threshold temperature
monitoring observes in time. This work presents a digital twin of a 25 MVA ONAN/ONAF transformer,
modelled according to IEC 60076-7, that detects incipient faults from the deviation between measured
and predicted temperature. A thermal plant simulated on an ESP32 microcontroller, integrated by the
fourth-order Runge-Kutta method, sends each sample over HTTP to a nominal twin in an independent
Python service, which normalizes the residual by its uncertainty and monitors it with a two-sided
cumulative sum. The four thermal parameters are identified by least squares over a step test combined
with a pseudo-random binary signal. Over 20 noise seeds, the four were jointly recovered within the
95 % simultaneous intervals in 20 of 20 runs, with a root mean square fit error equal to the injected
noise of 0.300 K. In the injected-fault suite, the radiator, oil-ageing and sensor-bias faults were
detected in every seed within the deadline, with no false alarm in 100 simulated days; the fan fault
was detected with a median delay of 54 min against the 45 min deadline, and the overload left no
residual. The normalized residual detects faults that change the thermal steady state, whereas faults
that change only the transient or the load require, respectively, load movement after the fault and
a temperature limit rule.

**KEYWORDS:** embedded systems; IEC 60076-7; parameter identification; predictive maintenance; statistical process control.

## DESTAQUES

<!-- 3 a 5 frases de até 85 caracteres, cada uma com uma contribuição ou resultado.
A contagem ao lado de cada linha é o que tem de caber. -->

- Gêmeo digital IEC 60076-7 validado contra planta embarcada em ESP32. <!-- 68 -->
- Quatro parâmetros térmicos recuperados nos IC simultâneos em 20/20 seeds. <!-- 73 -->
- Resíduo normalizado pela incerteza do ajuste, não por limiar fixo. <!-- 66 -->
- Zero alarme falso em 100 dias simulados; três falhas detectadas no prazo. <!-- 74 -->
- Firmware, backend e evidências dos ensaios em repositório aberto. <!-- 65 -->

# 1 Introdução

<!-- 2 a 3 páginas, em funil: contexto → problema → justificativa → proposta e organização.
Toda afirmação que não é nossa precisa de citação. Evitar primeira pessoa. -->

O transformador de potência é o equipamento que liga os níveis de tensão do sistema elétrico, e a
sua indisponibilidade raramente é breve. Uma unidade de grande porte é projetada e fabricada sob
encomenda, e os prazos de entrega desse tipo de equipamento chegaram, em 2024, a valores entre 80 e
210 semanas (NIAC, 2024). Levantamentos internacionais de confiabilidade calculam taxas de falha de
transformadores sobre populações de milhares de unidades e classificam as falhas por local, causa,
modo e efeito (CIGRE, 2015). Com uma reposição que leva anos, detectar a degradação antes da falha
vale mais que reagir a ela.

A degradação que antecede a falha é, em grande parte, térmica: a isolação celulósica envelhece a uma
taxa que cresce exponencialmente com a temperatura do ponto mais quente do enrolamento (IEC, 2018),
e uma refrigeração deficiente, um radiador obstruído ou um óleo envelhecido elevam essa temperatura
por semanas sem produzir nenhum evento elétrico. A proteção elétrica atua sobre a falta já
estabelecida, e o monitoramento térmico por limiar fixo de temperatura só dispara quando a
temperatura já passou do admissível, isto é, quando a vida da isolação já foi consumida. Os métodos
de monitoramento em linha existem justamente para dar informação contínua sobre a condição da
unidade e permitir a detecção de falhas incipientes, mas a interpretação dos dados medidos continua
sendo o ponto difícil (JIN et al., 2022). Entre a proteção e o limiar fixo não há observação do
*desvio de comportamento*, que é o que antecede a falha.

A norma IEC 60076-7 fornece um modelo térmico de duas constantes de tempo que prevê a temperatura do
óleo de topo e do ponto mais quente do enrolamento a partir da carga e da temperatura ambiente
(IEC, 2018). Se esse modelo é alimentado com os parâmetros reais da unidade, a diferença entre a
temperatura medida e a prevista — o resíduo — carrega a informação de falha: um ventilador
queimado aumenta a constante de tempo do óleo, um radiador obstruído aumenta a elevação nominal, e
um sensor em deriva produz um viés constante que o modelo não acompanha.

Comparar o comportamento medido com o previsto por um modelo e decidir sobre o resíduo é a ideia da
detecção de falhas baseada em modelo (ISERMANN, 2006), e o gêmeo digital — uma réplica virtual que
acompanha o ativo físico em tempo real a partir dos seus dados (TAO et al., 2019) — é a forma atual
de organizá-la, com aplicações já levantadas no monitoramento de condição de transformadores, redes e
subestações (MANSOUR et al., 2023). A dificuldade prática é dupla. Os parâmetros do modelo de uma unidade específica
não são os valores típicos da norma e precisam ser identificados, com incerteza; e o resíduo de uma
unidade sadia nunca é zero, de modo que o limiar sobre ele tem de ser calibrado contra a taxa de
falso alarme que a operação tolera, e não escolhido. Este trabalho trata as duas em simulação, por
um motivo metodológico: só uma planta simulada permite injetar falhas que não se provocam em uma
unidade em serviço, repetir cada ensaio sobre dezenas de realizações de ruído e medir o tempo de
detecção contra um instante de injeção conhecido, que em campo não existe.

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
   acerto da classificação e taxa de falso alarme. <!-- resultado: 5.5 e 5.6 -->

# 3 Fundamentação teórica

## 3.1 Modelo térmico da IEC 60076-7

O modelo de duas constantes de tempo descreve a temperatura do óleo de topo θ~o~ e o gradiente entre
o ponto quente e o óleo Δθ~h~ por duas equações diferenciais de primeira ordem, nas quais K = I/I~r~ é
o fator de carga instantâneo, θ~a~ a temperatura ambiente, Δθ~or~ a elevação nominal do óleo, Δθ~hr~ o
gradiente nominal do ponto quente, R a razão entre perdas em carga e em vazio, e x e y os expoentes
de refrigeração (IEC, 2018). As duas equações abaixo são a **forma reduzida** das equações (5) a
(8) da norma: nela as três constantes térmicas do modelo, k~11~, k~21~ e k~22~, valem 1. A Seção 4.10 a)
declara essa redução, a justificativa normativa para adotá-la e o que ela deixa de reproduzir.

$$
\tau_o \,\frac{d\theta_o}{dt} = -\left(\theta_o - \theta_a\right) + \Delta\theta_{or}\left[\frac{1 + R\,K^2}{1 + R}\right]^{x} \qquad (1)
$$

$$
\tau_w \,\frac{d\,\Delta\theta_h}{dt} = -\Delta\theta_h + \Delta\theta_{hr}\,K^{y} \qquad (2)
$$

$$
\theta_h = \theta_o + \Delta\theta_h \qquad (3)
$$

As grandezas das equações (1) a (3) estão no Quadro 1. Em regime permanente as derivadas se
anulam, e o óleo e o gradiente assentam em θ~a~ + Δθ~or~·[(1 + R·K²)/(1 + R)]^x e Δθ~hr~·K^y; com
K = 1, a elevação do ponto quente sobre o ambiente é Δθ~or~ + Δθ~hr~. Como K entra apenas como
forçante, o sistema é linear no estado, com autovalores −1/τ~o~ e −1/τ~w~ em qualquer ponto de
operação.

**Quadro 1 – Grandezas do modelo térmico**

| Símbolo | Grandeza | Unidade |
|--------------|-----------------------------------------------|-------------------|
| θ~o~ | Temperatura do óleo de topo | K |
| θ~a~ | Temperatura ambiente | K |
| Δθ~h~ | Gradiente entre o ponto quente do enrolamento e o óleo de topo | K |
| θ~h~ | Temperatura do ponto quente do enrolamento | K |
| K | Fator de carga, I/I~r~ | adimensional |
| τ~o~ | Constante de tempo do óleo | s |
| τ~w~ | Constante de tempo do enrolamento | s |
| Δθ~or~ | Elevação do óleo de topo sobre o ambiente sob carga nominal, em regime | K |
| Δθ~hr~ | Gradiente ponto quente–óleo sob carga nominal, em regime | K |
| R | Razão entre perdas em carga e perdas em vazio sob carga nominal | adimensional |
| x | Expoente do óleo | adimensional |
| y | Expoente do enrolamento | adimensional |
| t | Tempo | s |

Fonte: IEC (2018). Nota: as diferenças de temperatura valem o mesmo em K e em °C; os valores da
unidade de referência estão na Tabela 1.

A separação de escalas entre as duas constantes — τ~o~ da ordem de horas e τ~w~ de minutos — torna o
sistema rígido, o que condiciona a escolha do integrador (Seção 4).

## 3.2 Perda de vida da isolação

A taxa relativa de envelhecimento da isolação celulósica dobra a cada 6 K acima da referência de
98 °C, conforme a lei de Arrhenius na forma simplificada adotada pela norma, e a vida consumida é a
integral dessa taxa no tempo. A cláusula 6.3 da norma oferece duas leis: a equação (2) da norma, adotada
aqui, vale para papel **não** termoestabilizado (definição 3.12), e a equação (3) da norma, de forma de
Arrhenius completa, para papel termoestabilizado (definição 3.13), cuja referência de V = 1 é
110 °C e não 98 °C. Este trabalho supõe isolação de papel kraft não termoestabilizado, e a escolha
não é cosmética: a 103 °C de ponto quente a primeira lei dá V = 1,78 e a segunda V ≈ 0,48, um
fator de cerca de 3,7 na vida consumida.

Na forma adotada, com θ~h~ em graus Celsius — a única equação deste trabalho em que a temperatura
não é uma diferença —, a taxa relativa de envelhecimento V e a vida consumida L entre os instantes
t~1~ e t~2~, em horas equivalentes à referência, são

$$
V = 2^{\left(\theta_h - 98\right)/6} \qquad (4)
$$

$$
L = \int_{t_1}^{t_2} V \, dt \qquad (5)
$$

Na equação (5) o tempo está em horas, e não em segundos como no Quadro 1, porque a vida consumida é
expressa em horas equivalentes à referência; o código integra em segundos e converte na saída.

## 3.3 Identificação de parâmetros e condicionamento

Os parâmetros são estimados por mínimos quadrados não lineares, minimizando a soma dos quadrados
dos resíduos entre a trajetória medida e a simulada. Com limites físicos sobre cada parâmetro, o
problema é resolvido por um método de região de confiança refletiva, que mantém as iterações
dentro dos limites (BRANCH; COLEMAN; LI, 1999). No ótimo, a linearização do modelo em torno da
estimativa dá a matriz de covariância dos parâmetros como s²(JᵀJ)⁻¹, em que J é o jacobiano dos
resíduos em relação aos parâmetros e s² a variância residual, e dela saem os intervalos de
confiança marginais pela distribuição t de Student (SEBER; WILD, 2003).

O número de condicionamento de JᵀJ mede a identificabilidade conjunta dos parâmetros a partir do
ensaio: um valor alto indica que combinações de parâmetros produzem trajetórias quase idênticas, e
que os intervalos individuais, embora estreitos, não se sustentam em conjunto.

## 3.4 Intervalos simultâneos e correção de Bonferroni

Quatro intervalos marginais de 95 % não garantem cobertura conjunta de 95 %. A correção de
Bonferroni divide o nível por parâmetro pelo número de parâmetros da família, controlando o erro da
família sem exigir independência entre as estimativas (NIST/SEMATECH, 2012). Para p parâmetros,
nível conjunto 1 − α e n observações com q parâmetros ajustados no total, a meia-largura δ_j do
intervalo do parâmetro j é

$$
\delta_j = t_{1-\alpha/(2p);\; n-q}\,\sqrt{C_{jj}} \qquad (6)
$$

em que C~jj~ é o elemento diagonal da matriz de covariância e t o quantil da distribuição t de
Student. Neste trabalho p = 4, α = 0,05, n = 2N, com N amostras por canal, e q = 6, porque os dois
estados iniciais são ajustados junto com os quatro parâmetros térmicos.

## 3.5 Detecção sequencial por CUSUM

O CUSUM bilateral de Page acumula o desvio padronizado do resíduo em relação a uma folga k e dispara
quando o acumulado cruza um limiar h (PAGE, 1954; MONTGOMERY, 2020). Comparado a um teste amostra a amostra, ele
detecta desvios pequenos e sustentados — exatamente o regime de uma falha incipiente — ao custo de
um atraso que cresce quando o desvio diminui.

Para cada canal, com o resíduo r normalizado por z = r/σ~r~, as duas somas acumuladas da amostra
i são

$$
P_i = \max\left(0,\; P_{i-1} + z_i - k\right) \qquad (7)
$$

$$
N_i = \max\left(0,\; N_{i-1} - z_i - k\right) \qquad (8)
$$

com P~0~ = N_0 = 0. P cresce sob desvio positivo sustentado e N sob desvio negativo, e o escore do
detector é o maior dos quatro acumuladores, dois por canal. A folga k, em unidades de σ~r~, faz o
acumulador descer sob ruído puro, e o limiar h fixa o compromisso entre atraso de detecção e taxa
de falso alarme.

## 3.6 Trabalhos relacionados

Susa, Lehtonen e Nordman (2005) propuseram modelos dinâmicos de óleo de topo e de ponto quente
construídos a partir do ensaio de aquecimento, com a variação da viscosidade do óleo e das perdas
com a temperatura, e os validaram contra medição por fibra óptica em unidades de 250 MVA a
605 MVA; é um trabalho de modelagem, sem detecção de falhas. Wang et al. (2021) detectaram o mau
funcionamento incipiente de ventiladores de transformadores ONAF acompanhando o expoente do óleo,
estimado a partir da temperatura de óleo de topo já registrada pelas concessionárias, o que dispensa
sensores novos. Doolgindachbaporn et al. (2022) modelaram o comportamento térmico com redes neurais
autorregressivas e máquinas de vetores de suporte, treinadas com o histórico de nove unidades de
180 MVA a 1 000 MVA, e com elas identificaram uma anomalia térmica em medição de campo. Na linha do
gêmeo digital, Novkovic et al. (2023) e Radakovic et al. (2025) calcularam a distribuição de
temperatura da parte ativa em tempo real por uma rede termo-hidráulica detalhada, enraizada na
física e nos dados construtivos da unidade, e Souza et al. (2024) revisaram os modelos térmicos
baseados em inteligência artificial, com ênfase nos de caixa cinza e adaptativos, e o seu papel nos
gêmeos digitais de transformadores.

O que este trabalho faz de diferente está em três pontos. A incerteza da identificação é propagada
até o resíduo, que entra no detector normalizado por ela, em vez de comparado a um limiar em
kelvin. O limiar do detector sequencial é calibrado contra uma taxa de falso alarme medida, e não
escolhido. E o tempo de detecção é medido contra um instante de injeção conhecido, em um conjunto
de falhas repetido sobre dezenas de realizações de ruído, com o controle sem falha avaliado da
mesma forma — o que permite reportar não só que uma falha é detectada, mas em quanto tempo e a que
custo em alarmes falsos.

# 4 Materiais e Métodos

## 4.1 Visão geral do sistema

Dois processos independentes executam em paralelo. O primeiro é a planta: o firmware de um
microcontrolador ESP32 integra o modelo térmico com os parâmetros reais da unidade, lê "sensores"
com ruído e, a cada amostra, envia a leitura ao segundo processo. O segundo é o gêmeo: um serviço
HTTP que integra o mesmo modelo com os parâmetros nominais identificados, calcula o resíduo, atualiza
o detector e devolve a previsão. O gêmeo **não** está na malha: ele apenas observa, e a comunicação é
unidirecional por amostra. A Figura 1 resume os dois processos, os módulos de cada lado e o enlace
entre eles.

<!-- Figura 1: diagrama de blocos. Fonte do conteúdo: Seção 3 da especificação do projeto.
     Gerada por docs/artigo/figuras/figura-1-diagrama-blocos.py, 300 dpi. -->

**Figura 1 – Diagrama de blocos do sistema**

![Diagrama de blocos: à esquerda a planta no microcontrolador, com perfil de carga, modelo térmico, sensores, cliente HTTP e painel; à direita o gêmeo no serviço HTTP, com modelo nominal, resíduo, banda de incerteza, CUSUM, alarme, hipótese e estimador de vida; entre os dois, o envio de uma amostra por passo e a resposta, que não realimenta a planta.](figuras/figura-1-diagrama-blocos.png){width=12cm}

Fonte: elaborado pelos autores, 2026. Nota: a injeção de falhas atua apenas sobre a planta, e o
ensaio de identificação fixa os parâmetros do gêmeo antes de a detecção ser habilitada.

## 4.2 Planta térmica embarcada

A planta foi implementada em C++ sobre Arduino-ESP32, compilada com PlatformIO. A integração usa
Runge-Kutta de quarta ordem com passo fixo de 1 s e sem alocação dinâmica, escolha verificada pela
margem de estabilidade |λ~max~·dt| para os parâmetros nominais. O laço principal executa a 1 Hz com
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
|--------------|---------------|------------------------|---------------------------|
| τ~o~ | 9 000 s (150 min) | Constante de tempo do óleo | Tabela 4, coluna ONAF de média potência |
| τ~w~ | 420 s (7 min) | Constante de tempo do enrolamento | Tabela 4, coluna ONAF de média potência |
| Δθ~or~ | 55 K | Elevação nominal do óleo | específico da unidade, de ensaio de aquecimento (8.1.2) |
| Δθ~hr~ | 23 K | Gradiente nominal ponto quente–óleo | específico da unidade: Δθ~hr~ = H·g_r (8.1.2, 8.1.4) |
| R | 6 | Razão perdas em carga / perdas em vazio | específico da unidade |
| x | 0,8 | Expoente do óleo | Tabela 4, ONAN e ONAF |
| y | 1,3 | Expoente do enrolamento | Tabela 4, média potência |
| K | 0 a 1,5 | Fator de carga instantâneo | topo = limite de corrente da Tabela 3 (normal cíclico) |

Fonte: IEC (2018) e elaborado pelos autores, 2026. Nota: os valores entre parênteses são os de
placa em minutos; o código usa o SI, e é o valor em segundos que aparece nos registros de ensaio.
A coluna de origem refere as tabelas e cláusulas da IEC 60076-7:2018.

As duas elevações térmicas não são arbitrárias: elas põem a unidade exatamente no limite da Tabela 1
da IEC 60076-2:2011, que fixa em 78 K a elevação admissível de ponto quente do enrolamento e em 60 K
a do líquido de topo. Δθ~or~ + Δθ~hr~ = 55 + 23 = 78 K é o limite de ponto quente cheio, e os 55 K de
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
amostras em um anel circular, drenado em ordem quando o enlace volta. O enlace foi verificado por
um ensaio de 3 600 amostras consecutivas pela rota real do serviço, contando perdas no registro em
Parquet, e o tempo de ida e volta é medido pelo próprio firmware em um histograma de baldes de 5 ms.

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
ajustados τ~o~, τ~w~, Δθ~or~ e Δθ~hr~; R, x e y permanecem fixos nos valores de placa porque o ensaio
proposto não os identifica com bom condicionamento. Os dois estados iniciais entram como parâmetros
auxiliares.

Os intervalos marginais de 95 % vêm da matriz de covariância obtida do jacobiano no ótimo. A família
de quatro intervalos simultâneos usa a meia-largura da equação (6), com p = 4 e q = 6.
Um ajuste só entra em serviço se os quatro parâmetros caírem dentro de ±10 % do valor de placa.

<!-- fonte: docs/spec-twin-transformador.md §7; backend/src/twin/identify.py -->

## 4.7 Banda de incerteza do resíduo

A incerteza dos parâmetros é propagada por Monte Carlo com 500 membros correlacionados pela
covariância do ajuste e restritos aos limites físicos. Os mesmos membros acompanham a trajetória
térmica da sessão, o que dá, a cada instante, a dispersão do resíduo atribuível à identificação. A
banda preditiva é ±1,96 σ~r~ centrada em zero, com σ~r~ composto em quadratura da dispersão do
conjunto e do desvio padrão do sensor:

$$
\sigma_r = \sqrt{\sigma_{\mathrm{MC}}^2 + \sigma_s^2} \qquad (9)
$$

em que σ~MC~ é o desvio padrão amostral da temperatura prevista pelos 500 membros e σ~s~ o desvio
padrão do sensor do canal.

## 4.8 Detector e classificação da hipótese

O resíduo de cada canal é normalizado pelo seu próprio σ~r~ antes de entrar no CUSUM bilateral, o que
dispensa um limiar em kelvin: o detector passa a medir desvio em unidades da própria incerteza. A
folga é k = 0,5 e o limiar h = 12, calibrado para menos de um alarme falso por mês simulado —
0,27 por 30 dias — e não escolhido. O estado de alarme é `none` abaixo de h, `warning` entre h e
2h e `critical` a partir de 2h, e a volta a um estado mais brando exige que o escore caia uma
banda abaixo do limiar que o ativou, para o alarme não piscar em torno do limite. A banda é 2k = 1,0,
ou seja, duas amostras quietas, que é a menor largura que um pico de ruído não desfaz. O detector só pontua a partir de
5·max(τ~o~, τ~w~) após a ativação de um ajuste novo, porque a troca de parâmetros preserva o estado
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
banda ±1,96 σ~r~ e os dois acumuladores do CUSUM à curva de resíduo, num eixo adimensional próprio, e
exibe o estado de alarme e a hipótese ativa num card que muda de cor. Passos que o detector não
pontuou — ensaio, carência ou banda ausente — aparecem como lacuna nas curvas e como indisponibilidade
no card, e não como zero, porque zero ali afirmaria ausência de desvio onde não houve medida. A
latência entre a resposta que muda o estado e a mudança do card foi medida em navegador, com o
histórico das curvas cheio: mediana de 337 ms e máximo de 751 ms, um período de atualização, contra
o requisito de 2 s. A Figura 2 mostra o painel durante um episódio de falha.

**Figura 2 – Painel embarcado durante a falha F-001, 46 min após a injeção**

![Painel do firmware: no topo, o card de detecção em vermelho com "Crítico: desvio sustentado" e a hipótese de perda parcial de refrigeração; abaixo, o gráfico de resíduo com a banda de mais ou menos 1,96 sigma e os dois acumuladores do CUSUM, um dos quais sobe em rampa a partir do instante da falha.](figuras/figura-2-painel.png){width=11cm}

Fonte: elaborado pelos autores, 2026. Nota: captura da gravação de demonstração da Seção 5.5, com a
F-001 injetada às 18 h; a página é a servida pelo firmware, sem alterações. Dela foram recortados,
por espaço, o gráfico de temperaturas e o aviso de que a página busca o último estado a cada 0,75 s
e pode não mostrar toda amostra. O "RTT p50 5 ms" do cabeçalho é o limite superior do primeiro
balde do histograma embarcado (Seção 4.4), e não contradiz a mediana de 2,6 ms da Seção 5.1: o
firmware devolve o teto do balde que contém a mediana, por não guardar as amostras.

<!-- fonte: docs/spec-twin-transformador.md §8; docs/validation/cusum-4-2.md;
     docs/validation/alarm-4-3.md; docs/validation/diagnosis-4-4.md;
     docs/validation/panel-4-6.md -->

## 4.9 Procedimento dos ensaios

**Ensaio de identificação.** Vinte execuções com sementes de ruído fixas de 0 a 19, sem seleção
posterior, sobre a planta e os sensores reais do firmware, com os quatro parâmetros da planta
deslocados dos valores de placa: τ~o~ = 9 720 s, τ~w~ = 394,8 s, Δθ~or~ = 57,2 K e Δθ~hr~ = 21,85 K. Cada
execução roda a janela completa do ensaio e passa pelo mesmo ajuste, intervalo e qualificação do
serviço. Critérios: os quatro valores verdadeiros dentro dos intervalos simultâneos de 95 %,
convergência, qualificação e número de condicionamento abaixo de 10⁸.

**Ensaio da banda de incerteza.** Vinte execuções do ensaio de identificação, sementes 0 a 19,
sobre a planta com os parâmetros de placa. Cada ajuste foi ativado no serviço com a sua própria
covariância, e a planta foi então percorrida por dois dias simulados do perfil nominal, com
sementes de ruído distintas das do ensaio; no segundo dia, já fora da carência do detector, foram
registrados σ~r~ e a fração de amostras com resíduo dentro de ±1,96 σ~r~, por canal.

**Ensaios de detecção.** Os cenários da especificação foram executados pela rota real do serviço,
com a planta do firmware compilada para o computador hospedeiro em vez do microcontrolador: a suíte
soma 191 dias simulados, o que levaria cerca de 76 h na compressão de tempo do firmware, e a
semente de ruído do microcontrolador é fixa em compilação. Cada execução condicionou a planta por um
dia simulado antes do cenário, porque a carência do detector após a ativação, 5·τ~o~ ≈ 12,5 h,
engoliria uma falha injetada às 6 h de uma sessão nova; a falha foi injetada às 6 h do dia seguinte
e o cenário durou 24 h. Os cenários foram F-001 ventilador queimado (τ~o~ × 1,4), F-002 radiador
parcialmente obstruído (Δθ~or~ × 1,15), F-003 envelhecimento do óleo (Δθ~or~ + 0,02 K/dia, 30 dias),
F-004 viés de +2 K no sensor do ponto quente, F-005 sobrecarga cíclica (K de pico de 1,0 para 1,3)
e N-001 sem falha, como controle, com 20 sementes de ruído cada, exceto F-003, com 5, e N-001, com
100. O gêmeo foi ativado com os parâmetros de placa e covariância nula, de modo que a banda é o
ruído do sensor e o resíduo carrega apenas a falha, sem erro de identificação sobreposto; um ajuste
real alarga a banda (Seção 5.4) e só pode atrasar o alarme. Métricas: atraso até `warning`,
fração de sementes detectadas, acerto da hipótese, episódios de alarme por 30 dias no controle e
área sob a curva ROC do pico do escore dentro do prazo de cada cenário, contra exposições sem falha
de mesma duração.

**Ensaio de falso alarme com ruído variável.** O controle N-001 foi repetido com 100 sementes e o
desvio padrão do sensor sorteado por semente, log-uniforme entre 0,10 K e 0,60 K, informado ao
gêmeo; e, como controle positivo, com o desvio padrão real acima do informado.

<!-- fonte: docs/spec-twin-transformador.md §9; docs/validation/gate-3-4.md;
     docs/validation/suite-5-2.md §1; docs/validation/metrics-5-3.md §1;
     docs/validation/sigma-fuzz-5-4.md (protocolos) -->

## 4.10 Conformidade normativa e limitações do modelo

Esta subseção delimita o que significa, neste trabalho, "modelo conforme a IEC 60076-7:2018". Cada
item declara o que foi implementado, o que a norma prescreve ou recomenda, e onde a diferença
aparece nos resultados da Seção 5. Os itens f) a i) invocam a IEC 60076-1:2011 ou a
IEC 60076-2:2011, e não a parte 7; a IEC 60076-11, de transformadores a seco, não se aplica a uma
unidade imersa em líquido.

**a) Forma reduzida das equações (5) a (8) da norma.** A norma modela o gradiente de ponto quente como a
diferença de duas exponenciais: uma rápida, de constante k~22~·τ~w~, e uma lenta, de constante
τ~o~/k~22~, que representa a inércia mecânica do óleo em escoamento junto ao ponto quente. O efeito
combinado é o sobressinal da Figura 14 da norma, em que Δθ~h~(t)/Δθ~hr~ excede a unidade após um
degrau de carga antes de assentar. Para ONAN e ONAF de média potência a Tabela 4 recomenda
k~11~ = 0,5, k~21~ = 2,0 e k~22~ = 2,0; este trabalho adota k~11~ = k~21~ = k~22~ = 1, e portanto não reproduz
esse sobressinal.

A justificativa é da própria norma: a cláusula 8.2.2 estabelece que k~21~, k~22~ e τ~w~ "can be defined
only if the transformer is equipped with fibre optic sensors". A planta simulada não dispõe de
instrumentação de fibra óptica no enrolamento — como não dispõe a maior parte das unidades em
serviço —, de modo que as três constantes não são identificáveis pelo ensaio da Seção 4.6. Fixá-las
na unidade é a hipótese que não introduz informação indisponível. Duas consequências devem ser
consideradas na leitura da Seção 5.3: pela equação (5) da norma, a dinâmica do óleo responde com k~11~·τ~o~, de
forma que o τ~o~ estimado é a constante observável sob k~11~ = 1 e não é comparável, sem conversão, a
um valor de placa declarado sob k~11~ = 0,5; e o sinal de ensaio em degrau com PRBS, que seria a
excitação mais favorável para evidenciar o sobressinal, identifica τ~o~, τ~w~, Δθ~or~ e Δθ~hr~, mas não
k~21~ nem k~22~. Como planta e gêmeo integram a mesma forma reduzida, o resíduo, a curva ROC e a vida
consumida permanecem internamente consistentes; a forma completa fica como trabalho futuro.

**b) Fatores de envelhecimento não modelados.** A cláusula 6.3 declara que o modelo da norma
baseia-se apenas na temperatura da isolação como parâmetro de controle, e remete ao Anexo A para
umidade, oxigênio e acidez. Este trabalho permanece na cláusula 6.3: nenhum dos três é modelado, e
óleo mineral é hipótese implícita, já que óleos alternativos são objeto do Anexo M.

**c) Temperatura ambiente fixa.** A planta opera com θ~a~ constante em 25 °C. A cláusula 8.3.1 pede
o perfil real de temperatura para uso dinâmico e a ambiente ponderada anual θ~E~ da equação (27) da norma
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
constante de tempo do modelo. Com τ~w~ de placa, 420 s, o limite é 210 s, e a cadência de uma
amostra por 60 s simulados o respeita com folga, tanto na integração da perda de vida quanto na
predição. O limite inferior admitido para τ~w~ na identificação está sujeito à mesma regra: um
valor abaixo de 120 s tornaria essa cadência não conforme, e a revisão desse limite fica como
trabalho futuro.

**f) Designação do resfriamento e o que a falha de ventilador supõe.** O código de quatro letras da
cláusula 4.1 da IEC 60076-2:2011 define a quarta letra como N para convecção natural e F para
circulação forçada por ventiladores ou bombas; uma unidade ONAN, portanto, não possui ventilador. A
designação ONAN/ONAF adotada aqui é a de resfriamento alternativo da cláusula 4.2 da mesma norma, e
a potência assinalada é a do modo de maior capacidade, o ONAF, à qual o fator de carga K = I/I~r~ se
refere. A falha de ventilador da Seção 4.3 move os parâmetros térmicos da planta para os valores
ONAN da Tabela 4 da IEC 60076-7:2018, mas não reduz I~r~ à potência assinalada do modo ONAN, menor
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

**h) Origem de Δθ~hr~.** A IEC 60076-2:2011 define Δθ~h~ = Δθ~o~ + H·g, com g o gradiente médio
enrolamento-líquido e H o fator de ponto quente, igual ao produto dos fatores Q, de perda adicional,
e S, de eficiência do circuito de líquido (definições 3.15 a 3.17, Anexos A e B). Para uma unidade
desta potência a determinação não é opcional: a cláusula 7.10.1 exige que, acima de 20/3 MVA por
fase — 25 MVA trifásico são 8,33 MVA por fase —, a elevação de ponto quente seja sempre determinada
por cálculo a partir do resultado do ensaio de aquecimento. Os 23 K da Tabela 1 são, portanto, o
resultado desse estudo, e não um H e um g declarados separadamente.

**i) Sistema de isolação e líquido.** Os limites da Tabela 1 da IEC 60076-2:2011 valem para isolação
sólida de classe 105 °C conforme a IEC 60085:2007, imersa em óleo mineral ou líquido sintético de ponto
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
ensaio de aquecimento prolongado, e o conjunto estimado, aqui τ~o~, τ~w~, Δθ~or~ e Δθ~hr~ em lugar de
k~11~, k~21~ e k~22~, pela razão dada no item a).

# 5 Resultados e Discussão

## 5.1 Planta e sensores

A estabilidade da integração embarcada foi verificada analiticamente e confirmada por comparação. O
jacobiano da forma reduzida é diagonal e constante, de autovalores −1/τ~o~ e −1/τ~w~; o mais rápido,
−1/τ~w~, dá |λ~max~·dt| = 2,381·10⁻³ para dt = 1 s, três ordens de grandeza dentro da região de
estabilidade do Runge-Kutta de quarta ordem no eixo real, que vai até cerca de 2,79. A comparação
direta com o gêmeo, sem ruído e com os mesmos parâmetros nos dois lados, ao longo de um dia simulado
(1 441 amostras, K entre 0,41 e 1,007), deu diferença máxima de 7,34·10⁻⁴ K entre a trajetória do
microcontrolador e a do LSODA. É o piso de discretização dos dois integradores, cerca de 400 vezes
menor que o ruído dos sensores, de modo que nenhum resíduo dos ensaios seguintes é atribuível à
integração.

O ruído dos sensores foi caracterizado sobre 100 sementes e os dois canais, cerca de 290 000
amostras: o desvio padrão agregado foi de 0,2993 K, contra os 0,300 K configurados. O resíduo
normalizado que alimenta o detector teve média −0,016, desvio padrão 1,003 e autocorrelação de
defasagem 1 de −0,01, isto é, foi compatível com ruído normal padrão independente, que é a hipótese
sob a qual a taxa de falso alarme do CUSUM é definida (Seção 5.6).
<!-- fonte: firmware/src/plant.h (autovalores); PR #70 (Gate 2 → 3, piso de 7,34e-4 K e σ agregado);
     docs/validation/cusum-4-2.md (estatística de z) -->

No enlace, 3 600 amostras consecutivas atravessaram a rota real do serviço até o registro em
Parquet sem perda. O tempo de ida e volta mediano medido na gravação de demonstração, com 2 581
amostras todas aceitas, foi de 2,6 ms, contra o requisito de 200 ms. Esse valor foi obtido com o
serviço na mesma máquina que a planta e mede o custo do serviço, não o da rede: o ensaio de enlace
com o microcontrolador simulado na rede do Wokwi está automatizado, mas não foi executado para
medição, de modo que o tempo de ida e volta através da rede não é reportado neste trabalho.
<!-- fonte: backend/tests/test_link_integration.py; docs/validation/demo-6-4.md §4 -->

## 5.2 Resíduo em regime sem falha

Com parâmetros iguais na planta e no gêmeo, o resíduo deveria ser apenas o ruído dos sensores, e
foi. Em 100 sementes de um dia simulado cada, nos dois canais, o pior valor absoluto da média do
resíduo foi de 0,0293 K, e a mediana, de 0,0043 K, contra o requisito de 0,1 K. O teste de
Kolmogorov-Smirnov contra a distribuição do ruído injetado rejeitou 11 das 200 séries ao nível de
5 %, quando cerca de 10 rejeições são esperadas por construção mesmo sob hipótese nula verdadeira, e
os 200 valores-p foram compatíveis com a distribuição uniforme (p = 0,13). O critério foi lido,
portanto, como taxa de rejeição e uniformidade dos valores-p, e não como exigência de p > 0,05 em
cada série, que reprovaria um resíduo perfeito em 5 % dos casos.

Este ensaio também mostrou o que não funcionava. Na primeira versão do firmware a amostra inicial
da sessão era enviada depois do primeiro passo de integração, de modo que o gêmeo, que se inicializa
em regime permanente para a carga recebida, partia de um equilíbrio deslocado: +0,10 K de resíduo
na primeira amostra, decaindo com τ~o~. A média do dia sobrevivia a esse erro (0,037 K), mas o teste
de Kolmogorov-Smirnov não — 20 rejeições em 200 e uniformidade com p < 0,001. A correção foi enviar
a condição inicial antes do primeiro passo, e o caso ficou como teste de regressão.
<!-- fonte: PR #70 (Gate 2 → 3), backend/tests/test_gate_2_3.py -->

## 5.3 Identificação paramétrica

Nas 20 execuções da bateria, os quatro parâmetros foram recuperados **conjuntamente** dentro dos
intervalos simultâneos de 95 % em 20 de 20 casos. O número de condicionamento de JᵀJ ficou entre
3,81·10⁶ e 4,38·10⁶, contra o teto de 10⁸, e convergência e qualificação de ±10 % foram obtidas em
20 de 20. O desvio quadrático médio do ajuste ficou entre 0,296 K e 0,305 K, coerente com os 0,300 K
de ruído injetado nos sensores — ou seja, o ajuste explica a trajetória até o piso imposto pela
instrumentação, e não há erro sistemático residual aproveitável.
<!-- fonte: medição aprovada do Gate 3 → 4 em CLAUDE.md (PR #84, 0ef064a), que registra
     condicionamento de 3,79·10⁶ a 4,38·10⁶; os números aqui e na Tabela 2 são os da reexecução
     da bateria sobre a versão final do código (3,81·10⁶ a 4,38·10⁶), para que corpo e tabela
     relatem a mesma execução. docs/validation/gate-3-4.md guarda a revisão de protocolo e a
     medição reprovada de 17/20 nos intervalos marginais -->

Vale registrar o que o número de condicionamento diz sobre o ensaio: uma folga de cerca de 23 vezes
contra o teto — pouco mais de uma ordem de grandeza — indica que o degrau e o sinal pseudoaleatório
excitam as duas escalas de tempo de forma suficientemente independente. Uma versão anterior do critério usava os intervalos marginais
e foi reprovada, porque quatro intervalos marginais de 95 % não cobrem conjuntamente 95 %. A
reprovação está preservada no registro de validação, e a correção foi no critério, não nos dados.

A Tabela 2 detalha a recuperação por parâmetro. A dispersão das estimativas entre as sementes
ficou abaixo da meia-largura média dos intervalos nos quatro casos, e o viés da média ficou em
menos de 0,1 % do valor verdadeiro. Nos intervalos marginais, cada parâmetro foi coberto em 18 a 20
das 20 execuções, como esperado de intervalos individuais de 95 %; só os simultâneos cobriram os
quatro juntos em todas.

**Tabela 2 – Recuperação dos parâmetros térmicos em 20 execuções do ensaio de identificação**

| Parâmetro | Valor real | Média | Desvio | Marginal | Simultânea | Cobertas |
|----------------|------------|-------------|-------------|---------------|-----------------|---------------|
| τ~o~ | 9 720 s | 9 721,0 s | 11,6 s | 20,0 s | 25,5 s | 19 / 20 |
| τ~w~ | 394,8 s | 395,0 s | 3,1 s | 6,4 s | 8,2 s | 20 / 20 |
| Δθ~or~ | 57,2 K | 57,196 K | 0,009 K | 0,018 K | 0,023 K | 18 / 20 |
| Δθ~hr~ | 21,85 K | 21,856 K | 0,009 K | 0,022 K | 0,028 K | 19 / 20 |

Fonte: elaborado pelos autores, 2026. Nota: "Média" e "Desvio" são a média e o desvio padrão das
estimativas entre as execuções; "Marginal" e "Simultânea" são as meias-larguras médias dos
intervalos de confiança; "Cobertas" é o número de execuções em que o intervalo marginal e o
simultâneo contêm o valor real. Sementes de ruído 0 a 19; intervalos de 95 %, os
simultâneos com correção de Bonferroni sobre os quatro parâmetros. Valores de uma reexecução da
bateria sobre a versão final do código, com o mesmo resultado da medição que aprovou o ensaio
(20 de 20) e número de condicionamento entre 3,81·10⁶ e 4,38·10⁶.
<!-- fonte: backend/tests/test_gate_3_4.py, reexecutado em 3c217ec (Python 3.11.15, SciPy 1.16.3,
     NumPy 2.4.6); o JSON da bateria não é versionado (docs/validation/gate-3-4.md) -->

## 5.4 Banda de incerteza

Com o ajuste real de cada uma das 20 execuções ativado no serviço, o desvio padrão preditivo do
resíduo ficou entre 0,3000 K e 0,3002 K nos dois canais, ao longo de um dia simulado inteiro. A
parcela atribuível à identificação é, portanto, de no máximo 0,012 K, somada em quadratura aos
0,300 K do sensor: a incerteza dos parâmetros, com os intervalos da Tabela 2, quase não se propaga
para a temperatura prevista. É a consequência esperada de um ensaio que identifica os parâmetros
com erro relativo abaixo de 1 %, e significa que a banda é, na prática, a do sensor — o que
justifica a convenção da Seção 4.9 de medir a detecção com a banda do sensor sozinha.
<!-- fonte: docs/validation/banda-artigo.md -->

A banda de ±1,96 σ~r~ conteve 94,8 % das 57 640 amostras de resíduo (20 execuções, dois canais, 1 441
amostras por canal), contra os 95 % nominais, com mínimo de 93,2 % e máximo de 95,9 % por execução
e canal. A média do resíduo por execução ficou entre −0,018 K e +0,027 K. A banda está, assim,
calibrada: nem larga a ponto de esconder um desvio, nem estreita a ponto de transformar ruído em
evidência para o detector.

## 5.5 Detecção

A Tabela 3 resume a suíte de cenários. Quatro das cinco falhas foram detectadas em todas as
sementes, e três delas dentro do prazo da especificação; a classificação da hipótese, onde é
critério, acertou todas as sementes.

**Tabela 3 – Detecção e classificação por cenário, com limiar h = 12**

| Cenário | Detectadas | Atraso até `warning` | Prazo | Hipótese esperada | Veredito |
|---------------------|-----------------|----------------|-----------------|-----------------------|---------------|
| F-001 ventilador queimado (τ~o~ × 1,4) | 20/20 | mediana 54 min (31 a 69) | 45 min | `cooling_loss` | reprova no prazo |
| F-002 radiador obstruído (Δθ~or~ × 1,15) | 20/20 | mediana 20,5 min (14 a 24) | 90 min | `cooling_loss` | aprova |
| F-003 envelhecimento do óleo (+0,02 K/dia) | 5/5 | 5,72 dias (pior: 7,6) | 30 dias | `aging` | aprova |
| F-004 viés de +2 K no sensor do ponto quente | 20/20 | mediana 1 min (1 a 2) | — | `sensor_bias`, acertada em 20/20 | aprova |
| F-005 sobrecarga cíclica (K de pico 1,3) | 0/20 | — | alarme `critical` | — | reprova |

Fonte: elaborado pelos autores, 2026. Nota: injeção às 06 h de um dia simulado, depois de um dia de
condicionamento; o gêmeo usa os parâmetros de placa com covariância nula, de modo que a banda é o
ruído do sensor e o resíduo carrega só a falha (Seção 4.9). A classificação é critério da
especificação só para a F-004; o acerto nos demais cenários está no parágrafo seguinte.
<!-- fonte: docs/validation/suite-5-2.md (Resumo); docs/validation/metrics-5-3.md §2 (F-003 com 5
     sementes e F-005 com 20, atraso da F-003); docs/validation/diagnosis-4-4.md (hipóteses) -->

Fora da suíte, sobre um conjunto mais amplo de injeções que inclui as da Tabela 3 em outros
instantes, a árvore de decisão nomeou a hipótese certa em 117 de 120 casos na primeira amostra
alarmada, e em pelo menos 98,4 % das amostras de todo episódio de alarme. O pior caso foi o
envelhecimento do óleo, com 18 de 20, contra a barra de 80 % adotada; o erro na primeira amostra é
`cooling_loss`, porque nos primeiros minutos do episódio a janela que distingue um viés antigo de um
novo ainda tem poucas amostras, e a hipótese se corrige quando ela cresce.

A falha F-001 é a que este trabalho não detecta dentro do prazo, e a causa foi identificada e medida.
Multiplicar τ~o~ não muda o regime permanente, só o transitório: sob carga constante a falha é
invisível por construção, e o que a revela é a carga se mover depois da injeção. Às 06 h, instante
prescrito pela especificação, a carga está no vale do perfil diário (K = 0,52), e a evidência
acumulada nos 30 min seguintes é de 1,57 desvio padrão; às 18 h, na rampa do fim da tarde, a mesma
janela acumula 5,72. Com o mesmo detector, as medianas até `warning` e `critical` foram de 48 e
63 min para a injeção às 06 h e de 22 e 30 min para a injeção às 18 h, sobre 400 sementes. A
gravação de demonstração, com a injeção às 18 h, registrou 22 e 29 min. O critério de transição de
fase do projeto pede `warning` em menos de 30 min e `critical` em menos de 45 min, e é cumprido no
segundo instante e não no primeiro: o limiar não decide esse resultado — baixá-lo de 12 para 5
reduz o atraso às 06 h apenas para 30 e 44 min, ao custo de quase mil vezes mais falsos alarmes
(Seção 5.6). O que decide é a hora da injeção em relação ao perfil de carga, e a especificação
fixou-a no instante desfavorável.
<!-- fonte: docs/validation/alarm-4-3.md §2 e §3; docs/validation/demo-6-4.md §4 -->

A Figura 3 mostra por que essa é uma reprovação estreita e não uma falha do detector: as sementes da
F-001 se distribuem logo acima do prazo, enquanto os demais cenários ficam uma ou mais ordens de
grandeza abaixo do seu.

**Figura 3 – Atraso até o alarme `warning` por semente, contra o prazo de cada cenário**

![Atraso de detecção por semente, em escala logarítmica. As sementes da F-001 se agrupam entre 31 e 69 min em torno do prazo de 45 min, com apenas três dentro dele, uma delas exatamente no limite; as da F-002 ficam perto de 20 min contra um prazo de 90 min; as da F-003 ficam perto de 6 dias contra 30 dias; as da F-004 alarmam em 1 a 2 min.](../validation/metrics-5-3/detection-delay.png){width=9.5cm}

Fonte: elaborado pelos autores, 2026. Nota: cada ponto é uma semente; a barra é o prazo do cenário.
A F-005 não aparece porque não alarmou em nenhuma semente.
<!-- fonte: docs/validation/metrics-5-3/detection-delay.csv -->

A falha F-005 não é detectada por nenhum limiar, e também por razão estrutural. Planta e gêmeo
integram a mesma equação a partir do mesmo fator de carga medido, de modo que uma sobrecarga não
deixa resíduo: o gêmeo prevê corretamente o aquecimento, e o resíduo continua sendo ruído do
sensor. O alarme crítico que a especificação pede para esse cenário exige uma regra de limite de
temperatura de ponto quente, como a da Tabela 2 da IEC 60076-7, que não foi implementada (Seção
4.10 d). O estimador de vida, ao contrário, registra o cenário com folga (Seção 5.7).
<!-- fonte: docs/validation/diagnosis-4-4.md; docs/validation/metrics-5-3.md §3 -->

## 5.6 Falso alarme e curva ROC

No cenário sem falha, a suíte registrou zero episódios de alarme em 100 dias simulados (100
sementes de 24 h), contra o requisito de menos de um alarme a cada 30 dias. O resultado é coerente
com a calibração do limiar, que mediu 0,27 alarme por 30 dias em h = 12 sobre 8 333 dias de
resíduo normalizado sintético, e 247 em h = 5, o valor inicialmente previsto no plano. Com
0,27 por 30 dias, observar zero em 100 dias tem probabilidade de cerca de 41 %, de modo que este
ensaio confirma a calibração, mas não a estreita. O ensaio que a estreita sorteou o desvio padrão
do sensor por semente entre 0,10 K e 0,60 K, informando-o ao gêmeo: houve um episódio em 100 dias,
ou 0,30 por 30 dias, isto é, a taxa não depende do nível de ruído quando o gêmeo o conhece.

O mesmo ensaio mostrou que a taxa depende muito do ruído declarado estar correto. Com o desvio
padrão real do sensor 8 % acima do informado ao gêmeo, a taxa sobe para 1,08 por 30 dias e já
excede o requisito; com 20 % acima, para 6,80; com o dobro, para 960. O gêmeo não confere o ruído
declarado contra o desvio quadrático médio do ensaio de identificação, que sob planta sadia é a
própria estimativa do ruído (Seção 5.3), e essa verificação fica como trabalho futuro.
<!-- fonte: docs/validation/suite-5-2.md §4; docs/validation/alarm-4-3.md §1;
     docs/validation/sigma-fuzz-5-4.md §1 e §2 -->

A curva ROC foi obtida varrendo o limiar sobre o pico do escore do CUSUM dentro do prazo de cada
cenário, com exposições sem falha da mesma duração como negativos (Figura 4). As falhas F-002,
F-003 e F-004 tiveram área sob a curva de 1,000. A F-001 teve 0,895 dentro do prazo de 45 min e
1,000 sem prazo, o que é o achado da Seção 5.5 em outra unidade: toda semente com falha é
separável da planta sadia, mas não a tempo, quando injetada às 06 h. Para levar a taxa de
verdadeiros positivos da F-001 em 45 min a 85 %, o limiar teria de cair para 5,21, com cerca de
141 falsos alarmes por 30 dias. A F-005 teve 0,574, próximo do acaso, como esperado de um cenário
que não deixa resíduo; com uma única semente essa área havia saído 0,950, o que registra que uma
semente não mede uma área sob a curva.

Uma ressalva pertence a esses números: os negativos não são independentes dos positivos. O bloco sem
falha de cada semente é o contrafactual pareado do bloco com falha dela, o que a estatística de
postos que define a área não pressupõe. O pareamento não enviesa a área em favor do detector, mas
estreita o intervalo de confiança dela, e nenhum intervalo é dado aqui.
<!-- fonte: docs/validation/revisao-polol8-pos-merge.md §7; issue #94 -->

**Figura 4 – Curvas ROC do detector por cenário, com o ponto de operação h = 12**

![Curvas ROC por cenário. F-002, F-003 e F-004 sobem direto ao canto superior esquerdo, com área 1,000; a F-001 dentro do prazo de 45 min tem área 0,895; a F-005 acompanha a diagonal do acaso, com 0,574. O ponto cheio marca o limiar em operação, h = 12.](../validation/metrics-5-3/roc.png){width=8cm}

Fonte: elaborado pelos autores, 2026. Nota: o eixo vertical é a fração das sementes com falha
alarmadas dentro da janela e o horizontal, a das exposições nominais de mesma duração.
<!-- fonte: docs/validation/metrics-5-3.md §2 e §3 -->

## 5.7 Vida consumida

Sob o perfil diário nominal, o gêmeo integrou 2,57 h de vida consumida em 24 h, com ponto quente
máximo de 93,4 °C: como a carga só alcança K = 1,0 no pico e por pouco tempo, a temperatura não
chega ao regime permanente, e a isolação envelhece cerca de um nono do ritmo de referência. Em
carga nominal constante, o mesmo modelo dá 42,8 h por dia a 25 °C de ambiente e exatamente 24 h a
20 °C, que é o ponto de referência V = 1 da norma; a razão de 1,78 entre os dois é o custo da
ambiente fixa discutido na Seção 4.10 c).

No cenário de sobrecarga cíclica, com o pico do perfil multiplicado por 1,3 a partir das 06 h, a
vida consumida no mesmo dia foi de 51,3 h, ou 19,96 vezes a do perfil nominal, contra o requisito
de mais que o dobro. A razão grande é consequência da lei de envelhecimento e não erro de cálculo: o
ponto quente chegou a 122,3 °C, cerca de 29 K acima do pico nominal, e a taxa de envelhecimento
dobra a cada 6 K. Esse pico também excede em 2,3 K o limite de 120 °C da Tabela 2 da IEC 60076-7
para carregamento normal cíclico, que o gêmeo não avalia (Seção 4.10 d) — o estimador de vida é,
neste trabalho, o único subsistema que registra a sobrecarga.
<!-- fonte: docs/validation/vida-artigo.md (os quatro valores de 24 h, reconferidos em
     6f581ea); docs/validation/suite-5-2.md (life_ratio) -->

# 6 Conclusão

<!-- 1 página. Começa respondendo ao objetivo geral, com o número principal. Retoma cada objetivo
específico sem repetir os dados da Seção 5. Fecha com limitações e trabalhos futuros.
Sem informação nova e sem citações. -->

Este trabalho desenvolveu um gêmeo digital de transformador ONAN/ONAF conforme a IEC 60076-7 e
atingiu parcialmente o objetivo proposto: o gêmeo detectou e classificou corretamente, em todas as
sementes, as falhas de radiador, de envelhecimento do óleo e de viés de sensor dentro dos prazos
especificados, sem nenhum falso alarme em 100 dias simulados, mas detectou a falha de ventilador
fora do prazo quando injetada no vale do perfil de carga e não detectou a sobrecarga.

A planta embarcada integrou o modelo com margem de estabilidade ampla e erro desprezível diante do
ruído dos sensores, e o gêmeo nominal reproduziu a planta até esse ruído. A identificação recuperou
os quatro parâmetros térmicos dentro dos intervalos simultâneos de 95 % em todas as execuções, com
condicionamento cerca de 23 vezes abaixo do teto adotado e resíduo do ajuste no piso da
instrumentação. A incerteza propagada a partir desse ajuste revelou-se pequena diante do ruído,
de modo que a banda do resíduo é, na prática, a do sensor. O detector, com limiar calibrado contra
a taxa de falso alarme e não escolhido, cumpriu o requisito de menos de um alarme falso por mês
para qualquer nível de ruído conhecido pelo gêmeo, e a árvore de decisão nomeou a hipótese certa
em quase todos os episódios. O estimador de vida registrou a sobrecarga que o detector não vê.

As duas falhas não cumpridas têm causa medida, e nenhuma delas é de limiar. A falha de ventilador
altera apenas o transitório térmico, e a sua detecção depende de a carga se mover depois dela: o
mesmo detector cumpre o critério de 30 e 45 min quando a falha ocorre na rampa do fim da tarde e o
perde no vale da manhã, instante que a especificação prescreveu. A sobrecarga não deixa resíduo,
porque o gêmeo prevê corretamente o aquecimento que ela causa, e exige uma regra de limite de
temperatura, que a norma fornece e este trabalho não implementou.

Como limitações, a planta é simulada e integra a mesma forma reduzida do modelo que o gêmeo usa,
com parâmetros diferentes, o que exercita erro de parâmetro, mas não de estrutura de modelo; a
unidade de referência é única, a ambiente é fixa e não há validação contra medição de campo. A taxa
de falso alarme depende de o ruído do sensor declarado ao gêmeo estar correto, e o gêmeo não o
verifica.

Como trabalhos futuros, propõem-se: a regra de limite de ponto quente da norma ao lado do detector;
um critério de prazo para a falha de ventilador medido a partir do primeiro movimento de carga, ou
um detector que explore a forma temporal do resíduo em vez de um viés constante; a verificação do
ruído declarado contra o desvio quadrático médio do ensaio de identificação; a forma completa das
equações, com as constantes k~21~ e k~22~; e o ensaio em transformador de bancada com sensor de
temperatura real.

# Contribuição dos autores

<!-- Papéis da taxonomia CRediT (credit.niso.org). Todo autor precisa de pelo menos um papel.
Nomes só na versão final aprovada. Preencher conforme o que cada um de fato executou. -->

| Autor | Papéis CRediT | O que fez no projeto |
|-----------------|------------------------|---------------------------------------|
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
ensaios e os dados brutos das execuções estão disponíveis mediante solicitação ao autor
correspondente.
<!-- O repositório é público, mas o endereço dele identifica os autores, e esta é a versão de
     avaliação às cegas. identificar.py troca esta frase pelo link na versão identificada. -->

**Declaração sobre uso de inteligência artificial.** Durante a preparação deste trabalho, os autores
utilizaram modelos de linguagem Claude (Anthropic), em especial o Claude Opus 5, como auxílio na
implementação de parte do código do firmware e do serviço, na revisão de código, na redação da
documentação técnica e na preparação do texto deste artigo. Após o uso, os autores revisaram e
editaram o conteúdo e assumem total responsabilidade pelo que foi publicado.
<!-- Esta declaração não é opcional neste projeto: parte do código e da documentação foi escrita com
assistência de IA. Preencher a ferramenta e a finalidade com o que de fato foi usado. -->

# Referências

<!-- Mínimo de 10, formatadas pela ABNT NBR 6023, ordem alfabética, metade de livros e periódicos
dos últimos 10 anos. Normas e datasheets contam. Completar os campos entre colchetes. A norma de
formatação em si não entra na lista: só entra referência citada no corpo do texto. -->

BRANCH, M. A.; COLEMAN, T. F.; LI, Y. A subspace, interior, and conjugate gradient method for
large-scale bound-constrained minimization problems. **SIAM Journal on Scientific Computing**, v. 21,
n. 1, p. 1-23, 1999. DOI: 10.1137/S1064827595289108.

CIGRE. **Transformer reliability survey**. Paris: CIGRE, 2015. (Technical Brochure, 642). Working
Group A2.37.

DOOLGINDACHBAPORN, A.; CALLENDER, G.; LEWIN, P. L.; SIMONSON, E.; WILSON, G. Data driven
transformer thermal model for condition monitoring. **IEEE Transactions on Power Delivery**, v. 37,
n. 4, p. 3133-3141, 2022. DOI: 10.1109/TPWRD.2021.3123957.

INTERNATIONAL ELECTROTECHNICAL COMMISSION (IEC). **IEC 60076-1:** power transformers — part 1: general.
3. ed. Genebra: IEC, 2011.

INTERNATIONAL ELECTROTECHNICAL COMMISSION (IEC). **IEC 60076-2:** power transformers — part 2:
temperature rise for liquid-immersed transformers. 3. ed. Genebra: IEC, 2011.

INTERNATIONAL ELECTROTECHNICAL COMMISSION (IEC). **IEC 60076-7:** power transformers — part 7:
loading guide for mineral-oil-immersed power transformers. 2. ed. Genebra: IEC, 2018.

INTERNATIONAL ELECTROTECHNICAL COMMISSION (IEC). **IEC 60085:** electrical insulation — thermal
evaluation and designation. 4. ed. Genebra: IEC, 2007.

ISERMANN, R. **Fault-diagnosis systems:** an introduction from fault detection to fault tolerance.
Berlin: Springer, 2006. DOI: 10.1007/3-540-30368-5.

JIN, L.; KIM, D.; ABU-SIADA, A.; KUMAR, S. Oil-immersed power transformer condition monitoring
methodologies: a review. **Energies**, v. 15, n. 9, 3379, 2022. DOI: 10.3390/en15093379.

MANSOUR, D.-E. A. et al. Applications of IoT and digital twin in electrical power systems: a
comprehensive survey. **IET Generation, Transmission & Distribution**, v. 17, n. 20, p. 4457-4479,
2023. DOI: 10.1049/gtd2.12940.

MONTGOMERY, D. C. **Introduction to statistical quality control**. 8. ed. Hoboken: Wiley, 2020.

NIAC — NATIONAL INFRASTRUCTURE ADVISORY COUNCIL. **Addressing the critical shortage of power
transformers to ensure reliability of the U.S. grid**. Washington, DC: NIAC, 2024.

NIST/SEMATECH. Bonferroni method. *In*: **NIST/SEMATECH e-Handbook of statistical methods**.
Gaithersburg: NIST, 2012. Seção 7.4.7.3. Disponível em:
https://itl.nist.gov/div898/handbook/prc/section4/prc473.htm. Acesso em: 14 dez. 2026.

NOVKOVIC, M.; RADAKOVIC, Z.; TORRIANO, F.; PICHER, P. Proof of the concept of detailed dynamic
thermal-hydraulic network model of liquid immersed power transformers. **Energies**, v. 16, n. 9,
3808, 2023. DOI: 10.3390/en16093808.

PAGE, E. S. Continuous inspection schemes. **Biometrika**, v. 41, n. 1-2, p. 100-115, 1954.
DOI: 10.1093/biomet/41.1-2.100.

RADAKOVIC, Z.; PICHER, P.; NOVKOVIC, M.; TORRIANO, F. Dynamic thermal digital twin of
liquid-immersed power transformer. **IEEE Access**, v. 13, p. 153308-153319, 2025.
DOI: 10.1109/ACCESS.2025.3604720.

SEBER, G. A. F.; WILD, C. J. **Nonlinear regression**. Hoboken: Wiley-Interscience, 2003.

SOUZA, J. P. C.; PICHER, P.; ZINFLOU, A.; FOFANA, I.; BEHESHTI ASL, M. A comprehensive review on
artificial intelligence-based applications for transformer thermal modeling: background and
perspectives. **IEEE Access**, v. 12, p. 152310-152329, 2024. DOI: 10.1109/ACCESS.2024.3480789.

SUSA, D.; LEHTONEN, M.; NORDMAN, H. Dynamic thermal modelling of power transformers. **IEEE
Transactions on Power Delivery**, v. 20, n. 1, p. 197-204, 2005. DOI: 10.1109/TPWRD.2004.835255.

TAO, F.; ZHANG, H.; LIU, A.; NEE, A. Y. C. Digital twin in industry: state-of-the-art. **IEEE
Transactions on Industrial Informatics**, v. 15, n. 4, p. 2405-2415, 2019.
DOI: 10.1109/TII.2018.2873186.

VIRTANEN, P. et al. SciPy 1.0: fundamental algorithms for scientific computing in Python.
**Nature Methods**, v. 17, n. 3, p. 261-272, 2020. DOI: 10.1038/s41592-019-0686-2.

WANG, L.; ZUO, W.; YANG, Z.-X.; ZHANG, J.; CAI, Z. A method for fans' potential malfunction detection
of ONAF transformer using top-oil temperature monitoring. **IEEE Access**, v. 9, p. 129881-129889,
2021. DOI: 10.1109/ACCESS.2021.3114301.
<!-- Conferir no IEEE Xplore antes da submissão: a ordem dos autores de RADAKOVIC et al. (2025) veio
     de uma citação de terceiros, e a de SOUZA et al. (2024) do DOAJ. A data 2012 do e-Handbook do
     NIST é a da última revisão usual; conferir no rodapé da página. -->
