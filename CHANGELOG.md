# Changelog

Todas as mudanças notáveis deste projeto são documentadas aqui.

O formato segue [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/).
A numeração de versão referida abaixo é a **versão da API do backend**
(`FastAPI(version=...)` em `backend/src/twin/api.py`), que versiona o contrato
dos endpoints `/twin/*`. Conforme DoD §7 do plano, qualquer mudança em contrato
de API exige bump dessa versão e uma entrada neste arquivo.

## [Não lançado]

### Corrigido
- **Revisão pós-merge do Polol8 nos seis PRs internos (#111, #112, #114, #115, #116, #117).**
  Sessenta achados, 59 procedentes, consertados num PR só a pedido do Pikachu. Evidência e números
  remedidos em [`docs/validation/revisao-polol8-pos-merge.md`](docs/validation/revisao-polol8-pos-merge.md).
  O que muda comportamento medido:
  - **detecção passa a exigir uma transição, não um nível.** `SeedRun.first_at_least` devolvia o
    primeiro passo *já* acima do nível depois da injeção, então um alarme aberto antes dela e
    mantido pela histerese media atraso ≈ 0 e contava como detecção — o contrário do que o
    docstring de `twin.criteria` promete. Uma escalada para um nível que o episódio aberto não
    tinha alcançado continua sendo detecção. **Efeito medido na suíte: nenhum** (nenhuma semente
    tinha alarme aberto na injeção), mas é a trava de que a perna gravada do Gate 4 → 5 precisa;
  - **os limites viraram estritos, como a spec §9 os escreve** (`< 45 min`, `> 95 %`, `> 80 %`,
    `> 2×`). Com 20 sementes, "TP > 95 %" só é 20/20; era possível passar com 19/20. Nenhum
    veredito muda: F-001 e F-002 dão 20/20, F-004 dá 100,0 %, F-005 dá 19,96×;
  - **uma regra só para o tempo pontuado.** `criteria.scored_exposure_s` substitui as duas contas
    que mediam a mesma grandeza de jeitos diferentes (o veredito somava trechos contíguos, a
    métrica ia do primeiro ao último passo e contava o buraco no meio), e o corte passa a ser
    `twin.detect.CUSUM_RESET_GAP_S` em vez de duas vezes a mediana da run. A N-001 foi de 100,0
    para 100,069 dias pontuados e a taxa da 5.4 de 0,30 para **0,2998 por 30 dias**;
  - **uma run mais curta que o cenário declara reprova dizendo por quê** (`seeds_run`): a F-003 e a
    F-005 não têm critério de frequência e passavam verdes com `--seeds 1`;
  - **o braço nominal casado só roda com `--metrics-dir`.** Eram 5 runs de 30 dias simulados no
    caminho crítico de toda run, inclusive sem ninguém ler a ROC: a suíte foi de **12 min 33 s para
    8 min 34 s** sem métricas, medido;
  - **códigos de saída:** o `--log` deixou de ser aberto fora do `try` (um diretório inexistente
    dava traceback e saída 1, reservada a "um critério reprovou"), `sqlite3.Error` entrou em
    `RUN_ERRORS`, as métricas passaram a ser escritas **depois** do veredito ser impresso e logado,
    `--seeds 0`/`--jobs 0` são recusados, e `sigma_fuzz` trata argumento inválido como saída 2;
  - **uma gravação é lida sem ser escrita:** `TwinStore(path, read_only=True)` para o driver
    `recorded` e para o relatório — abrir do jeito normal criava o arquivo quando o caminho tinha
    typo, trocava para WAL e rodava migrações sobre a evidência;
  - **`TwinSnapshot.identified` passou a olhar o ajuste ativo**, não o `status` da sessão: abrir ou
    rejeitar uma re-identificação põe o status em `unidentified`/`rejected` com o ajuste anterior
    ainda ativo, e o PDF chamava um twin identificado de *stand-in* — imprimindo, ao lado dos
    parâmetros ativos, o RMS e o cond(JᵀJ) do candidato novo. `SessionModel` carrega agora o ensaio
    ativo, e o relatório declara um candidato pendente ou rejeitado separadamente;
  - **o relatório não embute figuras de outra run** (só as que o evento `metrics` do log desta
    listou), o PDF é escrito num nome temporário e renomeado, o carimbo `-dirty` deixou de contar
    arquivos não rastreados (`--untracked-files=no`) e `main()` sai 2 em vez de dar traceback;
  - **a catraca do nightly guarda o número, não só o par:** `worse_than`/`better_than` no
    `suite/known-failures.yaml`, sobre as chaves do `measured` do critério. O atraso da F-001 podia
    ir de 54 min para três horas e o badge continuaria dizendo "nenhuma regressão nova"; a entrada
    registra `worst_delay_s: 5400`. O campo `issue` passou a ser validado como referência
    (URL ou `#123`);
  - **as baterias `slow` disparam em `pull_request`** nos arquivos que elas medem, para o Gate 3 → 4
    não depender de alguém lembrar; agendado e manual deixaram de dividir o grupo de concorrência,
    e o `for id in $SCENARIOS` deixou de expandir curingas;
  - **`make demo` dá o veredito cru** (sem o baseline, que é assunto do PR do Gate 6), `make suite`
    é a catraca, `make test` roda a partir de `backend/` (da raiz o pytest não carregava o
    `[tool.pytest.ini_options]`, então as marcas não eram registradas), `make report` não herda as
    métricas da run anterior, `make suite` cria o diretório do log, `|| true` virou
    `|| [ $? -eq 1 ]` e o `CXX ?=` passou a funcionar e a ser exportado;
  - **σ da 5.4:** `SIGMA_LOW_K` de 0,10 para **0,15 K**, porque 0,10 é fator três abaixo da placa e
    a faixa se descrevia como fator dois para cada lado; o "~1 % de flake" da bateria é, de fato,
    **1,9 %** de um sorteio reprovar um detector correto, e a bateria é determinística; a conta do
    protocolo B no doc não fechava (23/4 dias não são 86 por 30 dias) e remedida dá **119,9 contra
    os 119,53 do sintético**, que concordam.

### Modificado
- **API 0.15.1 — `GET /report/latest` prefere o PDF.** Quando o mesmo relatório existe como `.pdf`
  e como `.html` (`report_gen.py --html` escreve o HTML depois, logo com `mtime` maior), a rota
  serve o PDF, que é o que a DoD da 6.1 nomeia; entre relatórios diferentes o critério segue sendo
  o `mtime`. Um arquivo que desaparece entre a listagem e a leitura deixa de virar 500. Nada do
  contrato `/twin/*` muda.

### Modificado
- **A IEC 60076-1:2011 e a IEC 60076-2:2011 entram na conformidade declarada (documentação).**
  O #119 deixara um item pendente: o 78 K que o repositório atribuía à IEC 60076-2 não era
  verificável, porque a IEC 60076-7 só diz que o limite daquela norma é menor que o da sua
  Tabela 2 e não repete o valor. Com os textos das partes 1 e 2 em mão, o item fecha —
  **confirmado** — e mais seis pontos passam a ter citação normativa. Nada do contrato
  `/twin/*` muda e nenhuma constante física muda de valor.
  - **Tabela 1 da IEC 60076-2:2011 confirma o 78 K**: elevação de ponto quente do enrolamento
    78 K, líquido de topo 60 K, elevação média de enrolamento 65 K para ON../OF.. e 70 K para
    OD.. Logo Δθ_or + Δθ_hr = 55 + 23 = 78 K é o limite de ponto quente **cheio**, e os 55 K de
    óleo ficam 5 K abaixo do limite de topo. Duas correções ao que o #119 dizia: o limite de
    78 K **não** depende do modo de resfriamento (só o de elevação média depende), e a
    cláusula 6.2 amarra os limites a "continuous rated power, and 20 °C average yearly
    temperature of the external cooling medium" — ou seja, a ambiente de referência de 20 °C
    que o repositório vinha citando dos anexos H e J da parte 7 é também normativa na parte 2.
  - **A designação passa a ser ONAN/ONAF.** A cláusula 4.1 da IEC 60076-2:2011 define a quarta
    letra do código como N para convecção natural e F para circulação forçada por ventiladores
    ou bombas, o que fecha normativamente o argumento do #119 de que uma unidade ONAN não tem
    ventilador para queimar; e o exemplo da cláusula 4.2 descreve exatamente esta unidade:
    "ONAN/ONAF. The transformer has a set of fans which may be put into service as desired at
    high loading." A potência assinalada é a do modo de maior capacidade, o ONAF, e é a ela que
    K = I/I_r se refere. Nova simplificação declarada na spec §4.1 i): a F-001 move os
    parâmetros térmicos para os valores ONAN, mas **não** reduz I_r à potência assinalada do
    modo ONAN, menor numa unidade real.
  - **Por que x = 0,8 e y = 1,3, e não 0,9 e 1,6.** As duas normas tabelam expoentes homônimos
    com valores diferentes: a Tabela 3 da IEC 60076-2:2011 dá x = 0,9, y = 1,6 (elevação média
    de enrolamento) e z = 1,6 (gradiente) para ONAN e ONAF de média potência, contra os 0,8 e
    1,3 da Tabela 4 da parte 7. Não é divergência a resolver: os da parte 2 corrigem resultados
    de ensaio, são declarados conservadores e "intended only for reporting the temperature rise
    during a test", e o y das duas normas não é a mesma grandeza. Declarado na spec §4.1 j).
  - **Δθ_hr = 23 K ganhou origem obrigatória.** A IEC 60076-2:2011 define Δθ_h = Δθ_o + H·g com
    H = Q·S (definições 3.15 a 3.17, Anexos A e B; a Figura B.2 põe Q entre 1,0 e 1,8 e o texto
    toma S = 1 para enrolamento em disco sem anéis desviadores), e a cláusula 7.10.1 **exige**
    que acima de 20/3 MVA por fase a elevação de ponto quente seja sempre determinada por
    cálculo a partir do ensaio de aquecimento. 25 MVA trifásico são 8,33 MVA por fase, então os
    23 K são o resultado desse estudo e não um H e um g declarados à parte. Fecha o item que o
    #119 deixara como "número cru".
  - **Sistema de isolação declarado:** classe 105 °C pela IEC 60085, imersa em óleo mineral ou
    líquido sintético com ponto de fogo ≤ 300 °C (primeira letra O). E uma nuance que corrige a
    leitura do tipo de papel: a mesma cláusula 6.2 diz que os limites da Tabela 1 valem "for
    both kraft and upgraded paper" — o tipo de papel entra na lei de envelhecimento, não no
    limite térmico.
  - **O ambiente fixo de 25 °C ficou mais bem situado.** Pela cláusula 4.2 b) da
    IEC 60076-1:2011 ele é condição normal de serviço (o limite é 40 °C em qualquer instante,
    30 °C de média do mês mais quente, 20 °C de média anual): é ponto de operação lícito, e o
    que fica inflado é só a linha de base de vida. Nota nova, para o dia em que alguém ler os
    25 °C como média anual: a Tabela 2 da parte 2 manda corrigir *todos* os limites em −5 K
    nesse caso, o que poria o limite de ponto quente em 73 K contra os 78 K de hoje.
  - **Segunda confirmação de que 25 MVA não é "distribuição":** a nota da Tabela 3 da
    IEC 60076-2:2011 define, para efeito daquela tabela, transformador de distribuição como o
    de potência assinalada até 2 500 kVA inclusive. São dez vezes menos.
  - **A IEC 60076-11 não se aplica** — é a parte de transformadores a seco, e esta unidade é
    imersa em líquido. Registrado na spec §4.1, no README e no `CLAUDE.md` para que ninguém a
    cite por engano.
  - O artigo ganhou os itens f) a i) na §4.10, que passou a se chamar "Conformidade normativa e
    limitações do modelo", a **IEC 60076-1** nas referências (agora citada no corpo, via o
    ambiente de serviço) e a nota da Tabela 1 reescrita com o limite confirmado.
- **Alinhamento declarado com a IEC 60076-7:2018 (documentação).** A revisão da 2ª edição da
  norma contra o repositório achou dez divergências, nenhuma corrigível só no código, e esta
  entrada registra o que passou a estar **declarado** em vez de implícito. Nada do contrato
  `/twin/*` muda; nenhuma constante física muda de valor.
  - A unidade de referência passa a ser declarada **ONAF de média potência** (definição 3.2 da
    norma), e não "classe distribuição, ONAN": τ_o = 150 min e τ_w = 7 min são exatamente a
    coluna ONAF da Tabela 4 (a de ONAN de média potência é 210 min e 10 min; a de
    transformadores pequenos, 180 min e 4 min), e um "ventilador queimado" — a
    F-001 da spec §9 — não existe num resfriamento ONAN, que é óleo natural e ar natural. Pela
    definição 3.1 a unidade também não é "pequena", classificação que depende da ausência de
    radiadores e não da potência. Sem a reclassificação, y = 1,3 (coluna de média potência)
    também ficaria sem respaldo: a coluna de transformadores pequenos pede 1,6.
  - **O fator 1,4 da F-001 ganhou origem:** 210/150 = 1,40, a razão entre as colunas ONAN e ONAF
    da Tabela 4. A falha é a degradação ONAF → ONAN da perda de ventilação forçada. Fica
    registrado que ela simplifica ao mover só τ_o — a mesma tabela levaria τ_w de 7 a 10 min, e
    Δθ_or subiria.
  - **A nova §4.1 da spec declara a forma reduzida do modelo:** as equações do projeto são as
    (5) a (8) da norma com `k11 = k21 = k22 = 1`, enquanto a Tabela 4 recomenda 0,5, 2,0 e 2,0
    para ONAN/ONAF. O custo é não reproduzir o sobressinal de ponto quente da Figura 14, e a
    justificativa é da própria cláusula 8.2.2: k21, k22 e τ_w "can be defined only if the
    transformer is equipped with fibre optic sensors", instrumentação que a planta não tem. Como
    planta e twin integram a mesma forma reduzida, resíduo, ROC e vida seguem internamente
    válidos. A forma completa é pendência, não dívida escondida.
  - A mesma §4.1 declara os outros seis pontos: isolação de **papel kraft não termoestabilizado**
    (a cláusula 6.3 tem duas leis, e a equação (3), de papel termoestabilizado, daria V ≈ 0,48
    onde a nossa dá 1,78); modelo governado só pela temperatura (6.3, com o Anexo A como o que
    fica fora); ambiente fixo em 25 °C sem base em 8.3.1, que infla a linha de base de vida em
    ~1,8× contra os 20 °C dos anexos H e J; **os limites das Tabelas 2 e 3 não são avaliados**;
    a classe da unidade; a escolha da forma contínua contra as equações de diferenças de 8.2.3;
    e a regra de passo de 6.4/8.2.3.
  - **A F-005 ganhou o critério que lhe faltava, como pendência nomeada.** Nos parâmetros da
    spec §4 e a 25 °C, o pico de K = 1,3 põe o óleo em 104,8 °C e o ponto quente em 137,1 °C,
    17 K acima do limite da Tabela 2 (cláusula 7.1) para carregamento normal cíclico. Essa é a
    "regra de limite de carga ou hotspot" que a §9 pede para o alarme crítico e que o CUSUM não
    pode dar. O mesmo K = 1,3 **não** excede o limite de corrente de 1,5 p.u. da Tabela 3, logo
    o critério tem de ser de temperatura.
  - A §7 da spec anota que a Tabela 4 não lista τ_w fora de 4–10 min em nenhuma coluna, e que um
    τ̂_w abaixo de 120 s deixaria a cadência de 60 s fora da regra de passo das cláusulas 6.4 e
    8.2.3 — relevante para o limite inferior em `identify.THERMAL_LOWER`.
  - O artigo ganhou a §4.10 ("Conformidade com a IEC 60076-7:2018 e limitações do modelo"), uma
    coluna de origem na Tabela 1, a declaração do tipo de papel na §3.2 e a **IEC 60076-2** nas
    referências. Registra-se também a coerência que o conjunto de parâmetros já tinha e que
    ninguém havia escrito: a 20 °C de ambiente, que é o dos exemplos dos anexos H e J,
    Δθ_or + Δθ_hr = 78 K dá ponto quente de 98 °C na carga nominal, isto é V = 1 exatamente — o
    ponto de referência da lei de envelhecimento. Se esses 78 K coincidem com a elevação
    admissível da IEC 60076-2 para resfriamento ON ficou como pendência marcada e **não** como
    afirmação: a IEC 60076-7 só diz que o limite daquela norma é menor que o da sua Tabela 2
    (Anexo C a)), e não temos o texto dela para conferir o valor.
  - O título do artigo e o da ficha de dados perderam o "ONAN": o modo de resfriamento não é a
    contribuição do trabalho, e o título deixa de afirmar o que o corpo precisava corrigir.
  - A §4.6/§4.10 g) do artigo passa a citar o **Anexo F.2** da norma, que prescreve exatamente
    regressão não linear por mínimos quadrados partindo da Tabela 4: é o procedimento que a
    `identify.py` já seguia sem dizer.
- **API 0.15.0 — `GET /report/latest`.** Serve o relatório mais recente de `TWIN_REPORT_DIR`
  (`.pdf` ou `.html`), escolhido por `mtime` e não por nome, com 404 e a instrução de gerar um
  quando o diretório está vazio ou não foi configurado. O backend não gera o relatório: um
  relatório é de uma run da suíte, e quem a roda é `suite/run_suite.py`. Nada mais do contrato
  `/twin/*` muda.

### Adicionado
- **Infra: dashboards Grafana e datasource InfluxDB provisionados via arquivo (#35, tarefa 6.2).**
  `grafana/provisioning/datasources/influxdb.yaml` provisiona o datasource Flux (`uid: twin-influxdb`)
  contra `http://influxdb:8086` (org `twin-trafo`, bucket `twin`), e
  `grafana/provisioning/dashboards/dashboards.yaml` monta dois dashboards versionados em JSON
  (`grafana/dashboards/twin-overview.json`, configurado como página inicial do Grafana, e
  `grafana/dashboards/twin-diagnostics.json`). O `docker-compose.yml` monta ambos em modo somente
  leitura e abre o Grafana pronto em `http://localhost:3000` sem configuração manual. Para alimentar
  os painéis sem alterar o caminho crítico de `POST /twin/step`, `twin.influx` acrescenta um sink
  opcional em Line Protocol (ativado apenas quando `TWIN_INFLUX_URL` está definida, em thread de
  fundo com fila limitada e sem novas dependências). `/twin/*` não muda, logo não há bump de versão
  da API.
- **Vídeo demo de ~3 min publicado e linkado no README (#37, tarefa 6.4).**
  [`docs/demo/hotspot-guard-demo.mp4`](docs/demo/hotspot-guard-demo.mp4) (03:12, 1920×1080 a
  60 fps, H.264 High, com narração, 16,78 MiB) percorre a arquitetura e a fiação de `wokwi/diagram.json`, a sessão
  qualificada (`GET /health` e `GET /twin/state` reais), a operação nominal no painel do firmware
  (`firmware/src/dashboard_view.cpp` sem alteração, Chart.js 4.4.1), a injeção e a detecção da
  falha `F-001` às 18:00 (`warning` em +22 min, `critical` em +29 min, hipótese `cooling_loss`) e
  os resultados da suíte (`metrics-5-3`), lado a lado com a condição da suíte (F-001 às 06:00 com
  mediana de 54 min, reprovando no #94).
  - **O vídeo é uma gravação, e o gerador está no repositório.** `make demo-video` roda a planta
    C++ do firmware contra `twin.api:app` real por HTTP (as 2 581 amostras de 0 a 43 h), captura
    a página do painel em Chromium headless e codifica o MP4. O código fica em
    `twin.demo_video` e `twin.demo_capture` e o palco em `docs/demo/stage/`. A narração em pt-BR
    é uma voz humana gravada fala por fala em `docs/demo/voice/` (FLAC, 4,8 MiB), limpa e
    posicionada pelo gerador. Como as tomadas dizem os números desta gravação,
    `docs/demo/voice/falas.txt` guarda o texto lido, e o gerador recusa as tomadas se o roteiro
    mudar. `make demo-video VOICE_DIR=` narra com o Piper (voz `pt_BR-faber-medium`, fixada por
    sha256), que relê os números de cada gravação.
  - **O que o primeiro corte mostrava e o firmware não faz saiu do vídeo:** o OLED e os LEDs de
    estado acompanhando o alarme (o firmware só pisca o D2 como heartbeat) e uma resposta de
    `/fault/inject` que não é a de `format_status`.
  - **Painel na revisão do vídeo:** o painel embarcado passou a usar cores distintas para medido
    vs. previsto (azul/turquesa no óleo; vermelho/âmbar no hotspot) e declarou o eixo `y` à
    esquerda no gráfico de resíduo, para o Chart.js 4 não achatar os resíduos na escala de `y2`
    (CUSUM).
  - **Onde estão os detalhes:** protocolo, medições e o que a gravação não cobre (a interface
    do Wokwi, o `twin_client` do ESP32, `/twin/identify`) estão em
    `docs/validation/demo-6-4.md`. O teste do link, do arquivo (1080p, `moov` antes de `mdat`,
    ≤ 32 MiB) e do gerador está em `backend/tests/test_demo_video_6_4.py`. `websockets`
    (cliente do DevTools) passa a ser dependência declarada do grupo `dev`.
  - **Demonstração ao vivo para gravar a tela (`make demo-live`).** Usa as mesmas peças do
    vídeo, mas rodando na hora: a planta C++ do firmware envia amostras aceleradas (4 por
    segundo) ao `twin.api` real, o terminal mostra cada `POST /twin/step` e as mudanças de
    alarme, e o painel do firmware, sem alteração, abre no Chromium. A tecla F injeta a F-001 a
    partir da amostra seguinte: a planta é recalculada com a falha e coincide com a nominal até
    ali, então nada é encenado. É dela o vídeo de 30 s da entrega (subpasta 03 do Drive, ver
    `docs/requisitos-entrega.md` §3). Na gravação, a F-001 às 18:07 deu `warning` em +22 min e
    `critical` em +29 min. Código em `twin.demo_live`, testes em
    `backend/tests/test_demo_live.py`.
  - Nada do contrato `/twin/*` muda.

- **`Makefile`: do clone ao relatório num comando (#36, tarefa 6.3).** `make` lista os alvos e
  `make demo` faz o caminho inteiro — instala as dependências, roda os seis cenários da spec §9
  contra a planta C++ do firmware, escreve as métricas da 5.3 e gera o PDF da 6.1. **Medido:
  10 min 22 s de ponta a ponta, saída 0**, dentro dos 15 min que o Gate 6 → done pede, com a
  suíte como caminho crítico (a instalação são segundos, mesmo com a `.venv` apagada). Também
  entram `make demo-quick` (o mesmo caminho em 28 s, com 2 cenários e 2 sementes), `make suite`
  (o veredito **sem** baseline), `serve`, `test`, `lint`, `firmware` e `clean`. O `demo` julga a
  run contra `suite/known-failures.yaml` e **diz isso enquanto roda**, não só no README: sem o
  baseline um checkout correto sai com 1 hoje, pelas duas falhas medidas e abertas na #94, e um
  demo vermelho diria a um avaliador externo que o repositório está quebrado. (**Revertido na
  revisão pós-merge**: o `demo` dá o veredito cru e a catraca passou para o `make suite`, porque
  tolerar uma falha medida muda o que "suíte verde" quer dizer no Gate 6 → done.) O README ganhou a
  seção "Do clone ao relatório" na frente de tudo, e `backend/tests/test_makefile_6_3.py` amarra
  os dois: todo `make <alvo>` que o README promete tem de existir no Makefile. Medições em
  `docs/validation/setup-6-3.md`. Nada do contrato `/twin/*` muda.

- **Relatório PDF por run, e `GET /report/latest` (#34, tarefa 6.1).**
  `suite/report_gen.py` (código em `twin.report_gen`) lê o log JSONL de uma run da suíte e escreve
  um PDF autocontido com os parâmetros ativos e seus IC 95 %, o veredito de cada critério da
  spec §9, as métricas da 5.3 (AUC, TPR, FPR, atraso mediano e pior), a vida consumida por semente
  contra a baseline nominal, as três figuras a 300 dpi embutidas e o hash do commit — o entregável
  da spec §10. Gerado por **weasyprint** (acrescentado ao extra `suite` e ao grupo `dev`; carrega
  pango por `ctypes`, e a falta dele vira um erro com a mensagem da biblioteca, não um traceback).
  O relatório **lê, não recalcula**: o veredito por critério é o que `twin.criteria` escreveu no
  log, e um número que a run não carrega sai ausente com o motivo, em vez de em branco. Ele também
  **não declara gate nenhum passado** — imprime a AUC medida ao lado da barra do Gate 5 → 6 e diz
  no próprio PDF que medir um gate é um PR próprio (`CONTRIBUTING.md`). Duas coisas que a tarefa
  mediu e que o PDF explicita: uma run da suíte **não identifica a planta** (a ativação de
  stand-in grava intervalos sobre covariância zero, então "qualified" não basta para chamar os
  parâmetros de identificados), e a **vida consumida é a que o twin prediz**, não a que a planta
  gastou — a F-001 gasta exatamente a mesma vida que o controle, até o último dígito. Medições em
  `docs/validation/report-6-1.md`.

- **CI: a suíte vira job noturno com badge de saúde (#33, tarefa 5.5).**
  `.github/workflows/suite-nightly.yml` roda, por `schedule` (03:17 BRT) e por
  `workflow_dispatch`, a suíte de sistema inteira (`suite/run_suite.py --metrics-dir`) e as
  baterias marcadas `slow`, publicando como artefatos da run o log JSONL e os CSV/PNG de 300 dpi
  da 5.3 — inclusive quando a run falha. Em troca, o job de push passou a rodar `-m "not slow"`:
  é a opção 1 da #89, que mediu a bateria do Gate 3 → 4 rodando nas **duas** pernas da matriz a
  cada push (job de ~6 min para 12–16 min, ~22 min de runner por push) para um resultado que só
  muda quando a identificação, a planta ou os sensores mudam. O `workflow_dispatch` é o que devolve
  essas baterias a um branch, sob demanda. O badge novo no README é desse workflow e afirma
  **"nenhuma regressão nova"**, não "a suíte está verde": a suíte reprova hoje em dois critérios
  medidos e em aberto na #94, então o veredito noturno é comparado com o baseline nominal
  `suite/known-failures.yaml` (`--known-failures`, código em `twin.known_failures`), que é uma
  **catraca e não um silenciador** — falha fora da lista reprova, falha da lista que volte a passar
  **também** reprova com "tire do baseline", cada entrada tem de nomear a issue que a rastreia, e
  nenhuma falha deixa de ser impressa e registrada. Sem a opção, o código de saída da 5.2 (0/1/2)
  não muda. `/twin/*` não muda, logo não há bump de versão da API.

- **Suíte: fuzzing do σ do sensor na N-001 (#32, tarefa 5.4).** `twin.sigma_fuzz`
  (`python -m twin.sigma_fuzz`, bateria em `backend/tests/test_sigma_fuzz_5_4.py`) roda **o cenário
  de controle** — mesma planta, mesma rota, mesmo avaliador — com o σ do sensor **sorteado por
  semente**, log-uniforme em [0,15; 0,60] K (um fator de dois para cada lado da placa de 0,3 K da
  spec §5), declarado ao twin, e agrupa os episódios na taxa por 30 dias que a
  `suite/scenarios/N-001.yaml` já define. A barra, as 100 sementes e as 24 h saem do YAML e o
  veredito é o `twin.criteria.evaluate` da 5.2: a 5.4 não escreve uma segunda cópia da regra (o
  defeito da #79). **Medido: 0,30 falso alarme por 30 dias** sobre 100 sementes e 100 dias
  pontuados, contra < 1 da spec §12 — **passa** —, com o desvio de `z` em [0,961; 1,025] por
  semente e sem tendência com σ, o que fecha a limitação declarada em `alarm-4-3.md` ("tudo está
  calibrado para σ = 0,3 K"). Os 0,30 da planta real concordam com os 0,27 que o protocolo
  sintético da 4.3 previu. Junto vai o que a invariância **não** cobre: com o σ mal declarado `z`
  escala por `σ_planta/σ_twin` e a taxa é exponencial no limiar, então **8 % de subestimação de σ já
  gasta o orçamento inteiro da spec §12** (6,80 por 30 dias a 20 %, 960 ao dobro) — achado de
  operação registrado na #94, porque conferir o σ declarado contra o `rms_k` do ensaio é mudança de
  contrato. A perna de σ mal declarado é também o controle positivo da bateria: uma varredura que
  nunca pudesse ver um episódio relataria "zero falso alarme" sem medir nada. `/twin/*` não muda,
  logo não há bump de versão da API.

- **Suíte: métricas do detector — atraso, TPR, FPR e ROC (#31, tarefa 5.3).** `--metrics-dir <dir>`
  no runner escreve, a partir da execução que acabou de rodar, `metrics-summary.csv`,
  `detection-delay.csv` (uma linha por semente), `roc.csv` e dois PNGs de 300 dpi (ROC por cenário
  com o ponto de operação marcado, atraso por semente contra o prazo da spec §9). O código é
  `twin.metrics`, puro sobre o que o twin já respondeu, e **não decide o código de saída**: o
  veredito continua sendo dos critérios da spec §9. A ROC varre `h` sobre a estatística do CUSUM (o
  maior dos quatro acumuladores), uma decisão por run e não por amostra, dentro da janela de
  decisão do cenário, contra um braço nominal **construído com a mesma exposição**: blocos disjuntos da N-001 quando a
  janela cabe num run nominal, e um **braço casado** — planta sadia rodada por exatamente a janela,
  com sementes próprias — quando não cabe (F-003, que decide em 30 dias), com a reamostragem de
  runs curtos ficando ao lado como conferência, porque o acumulador de Page não zera na virada do
  dia e reamostrar favorece o detector. Sem a N-001 na execução, AUC e FPR saem nulos com o motivo.
  As colunas da ROC são `tpr_window`/`fpr_window` e não `tpr`/`fpr`: o critério `true_positive_rate`
  da spec §9 conta qualquer alarme após a injeção, sem prazo, e na F-001 lê 100 % onde a TPR da ROC
  lê 15 % — duas perguntas, não uma contradição.
  **Medido sobre a suíte inteira (`h = 12`):** AUC 1,000 em F-002, F-003 e F-004, **0,895 na
  F-001** — que com o prazo levantado dá 1,000, ou seja, a falha é separável e o que não cabe nos
  45 min da spec §9 é o prazo, a mesma causa dos 54 min de mediana da 5.2. TPR agregado de 56 %
  sobre 85 sementes com falha e **0 falso positivo em 3 200 exposições nominais** de 45 min
  (100 dias nominais pontuados). A F-005 fica em AUC 0,574, perto do acaso, o que **confirma** a
  conclusão da 4.4 de que a sobrecarga não aparece no resíduo — com a semente única de antes a
  mesma AUC dava 0,950 e parecia o contrário. Com isso o **Gate 5 → 6 ("AUC > 0,95 para
  F-001..F-004") não passa hoje, só pela F-001**. Protocolo, figuras e o que a medição não cobre em
  `docs/validation/metrics-5-3.md`. Junto vão as sementes que os cenários não declaravam
  (`suite/scenarios/`): **F-003 de 1 para 5** e **F-005 de 1 para 20** — uma semente não mede uma
  AUC. A suíte inteira passa de ~5 min para **11 min**, com a F-003 (5 runs de 30 dias mais o braço
  casado de outros 5) como caminho crítico. `/twin/*` não muda, logo não há bump de versão da API.
- **Suíte: runner headless `suite/run_suite.py` (#30, tarefa 5.2).** Roda os cenários da
  spec §9 de ponta a ponta, escreve um log estruturado JSONL (uma linha por cenário, por semente e
  por critério) e sai `0` só com tudo verde, `1` com critério reprovado e `2` quando a suíte não
  pôde rodar — a diferença existe para o nightly da 5.5 distinguir detector vermelho de checkout
  quebrado. O runner é `twin.suite_run` e o que cada critério conta é `twin.criteria`; o arquivo em
  `suite/` é só o ponto de entrada, para o código ficar onde ruff, `mypy --strict` e o pytest
  chegam. Dois drivers, um avaliador: `host` dirige a planta C++ do firmware compilada na máquina
  (0,79 ms por passo pela rota real, a suíte inteira em ~6 min contra as ~76 h que seriam 191 dias
  simulados a 60× no ESP32 — e a semente do sensor é fixa em build, então cada semente seria um
  build) e `recorded` julga uma sessão já gravada num backend com `TWIN_STATE_DB`, que é o caminho
  do ensaio no Wokwi. Cada run leva **um dia simulado de condicionamento** antes do cenário: a
  carência do detector é 5·τ_o ≈ 12,5 h e a injeção às 6 h da spec cairia dentro dela, invisível por
  construção; o dia inteiro mantém a hora do perfil diário, que é o que manda no atraso. Critério
  sem evidência reprova em vez de passar calado (frequência sobre menos sementes do que o cenário
  define, `life_ratio` sem baseline, taxa por 30 dias com menos de 30 dias pontuados). **A suíte
  hoje reprova em dois critérios já conhecidos**: F-001 detecta em 54 min de mediana (31–69) contra
  os 45 min da spec §9, e F-005 não alarma porque planta e twin integram a mesma EDO a partir do
  mesmo K reportado; os dois estão na #94. Passam F-002 (24 min no pior caso contra 90), F-003
  (5,7 dias contra 30), F-004 (20/20 de `sensor_bias`), o `life_ratio` da F-005 (19,96× o nominal) e
  a N-001 (0 episódios em 100 dias pontuados). Medições e protocolo em
  `docs/validation/suite-5-2.md`. `/twin/*` não muda, logo não há bump de versão da API.
- **Firmware: painel v1 com overlay de detecção (#28, tarefa 4.6).** O painel
  servido pelo ESP32 passa a mostrar a detecção da mesma amostra que já plota:
  a banda ±1,96 σ_r por canal centrada em zero (spec §8) e os dois
  acumuladores do CUSUM sobre a curva de resíduo, num eixo adimensional
  próprio no mesmo eixo temporal, e um card que muda de cor nos três estados
  de alarme (`none`/`warning`/`critical`) com a hipótese de falha traduzida.
  Para isso `twin_wire_decode` passa a ler `detection_eligible` e os dois
  `sigma_residual_*_k` do contrato, e `/data` a publicá-los: os três são
  opcionais na decodificação, e os dois σ independentes, de modo que uma
  resposta sem eles descreve um passo inelegível em vez de invalidar as curvas
  térmicas, e um canal sem banda não apaga a do outro. Passo inelegível e
  canal sem σ saem como `null` e viram lacuna na curva, não zero: zero no eixo
  do CUSUM afirmaria ausência de desvio onde não houve medida. Resposta mais
  velha que 6 s tira a cor do card e passa a dizer "último estado", em vez de
  deixá-lo congelado num crítico que não é de agora. O polling de `/data` vai
  de 2 s para 750 ms, por medição em navegador: a mudança do card sai em 337 ms
  de mediana e **751 ms no máximo**, contra 1 970 ms com os 2 s anteriores — isto
  é, 30 ms do requisito de 2 s da DoD antes de somar o round-trip da planta
  (`docs/validation/panel-4-6.md`, harness em
  `firmware/tools/panel_latency.mjs`). A página reagenda cada busca ao fim da
  anterior, em vez de usar um intervalo fixo, para que um `/data` lento não
  perca um tick inteiro e dobre o pior caso. O teto do corpo de `/data` sobe de
  384 B para 544 B, com o pior caso medido em 505 B. `/twin/*` não muda, logo
  não há bump de versão da API; o **Gate 4 → 5** segue pendente de ensaio no
  Wokwi, em PR próprio.
- **Suíte: cenários F-001…F-005 e N-001 em YAML com schema Pydantic (#29,
  tarefa 5.1).** `suite/scenarios/<ID>.yaml` descreve falha, timeline, número
  de sementes e critérios de sucesso da spec §9; `twin.scenario` valida com
  `extra="forbid"` e falha no carregamento citando arquivo e campo, e
  `load_suite` recusa suíte incompleta. O efeito de cada falha é conferido
  contra o espelho de `fault_inject::effect_of`, e um teste lê cada `case` do
  header do firmware para o espelho não divergir. Timeline padrão de 24 h com
  injeção às 6 h; F-003 roda 30 dias. N-001 é taxa de falso alarme sobre
  100 sementes × 24 h, não contagem numa run (calibrado em 0,27/30 dias, zero
  numa run reprovaria ~24 % das execuções). `pyyaml` entra como extra opcional
  `suite`, fora do runtime da API. Não muda contrato de API.
- **Firmware: injeção de falha `POST /fault/inject` (#27, tarefa 4.5).** O
  painel passa a servir `GET /fault` e `POST /fault/inject`, com as duas
  condições da #27 em código: cliente na rede local (403 fora de `127/8`,
  `10/8`, `172.16/12`, `192.168/16` e `169.254/16`) e o token do build no
  cabeçalho `X-Fault-Token`, comparado em tempo constante (401 sem ele ou com
  valor errado). O token vem de `-DTWIN_FAULT_TOKEN` e **o default é vazio**,
  que não registra as duas rotas: nenhum build padrão serve injeção de falha e
  o repositório não versiona credencial. Injeção e ensaio de identificação são
  mutuamente exclusivos nos dois sentidos (409), inclusive com o ensaio de
  boot. O corpo é `{"type": "F-001".."F-005"|"none"}`: a whitelist é o enum
  de `fault_inject`, não há caminho que aceite multiplicadores vindos da rede,
  e cada tipo aplica exatamente os números da tabela da spec §9. Como o ensaio,
  o pedido é aplicado pelo loop da planta na fronteira de 60 s e antes da
  amostra, então nenhum intervalo reportado mistura duas plantas, e as duas
  fronteiras em que a falha entra ou sai levam `I_load_before` com a carga que
  o intervalo de fato viu; repetir o
  pedido é idempotente e não desloca o instante da injeção (é dele que sai o
  atraso que o Gate 4 → 5 mede), uma segunda falha com uma ativa é 409 e
  `"none"` limpa. A ativação vira uma linha `fault:` no log serial com o tipo,
  o instante simulado e o efeito inteiro. A F-004 vai para o bias do sensor de
  hotspot, não para a EDO. `/twin/*` não muda, logo não há bump de versão da
  API.
- **API 0.14.0 — hipótese heurística de falha (#26).** `/twin/step` passa a
  popular `fault_hypothesis` (`cooling_loss`, `sensor_bias`, `aging`,
  `overload` ou `null`) a partir do padrão do resíduo e da carga, pela árvore
  da spec §8. Só passos pontuados pelo detector recebem hipótese, e com
  `alarm = "none"` o campo é sempre `null`. A hipótese é gravada junto da amostra (colunas novas
  em `step_cusum`, com migração: a hipótese, as duas origens das janelas, `rise_t` e
  `episode_t`, e o último passo alarmado, `alarmed_t`, que junta num episódio só os
  alarmes a menos de 24 h um do outro), então replays devolvem a que foi reportada
  (ou a reclassificam, se um limiar alterado desde então tirou o passo de `none`), e
  acompanha a linha `alarm_transition` do log estruturado. `/twin/state` não
  muda. Limiares medidos contra os cenários da spec §9 em 20 sementes cada
  (117/120 de acerto na primeira amostra alarmada, contra a barra de 80 % do
  DoD; a F-005 não alarma por construção e está registrada como item em
  aberto): `docs/validation/diagnosis-4-4.md`.
- **API 0.13.0 — alarme none/warning/critical (#25).** `/twin/step` passa a
  popular `alarm` a partir do maior dos quatro acumuladores, nas faixas da
  spec §8 (`none` < `h` ≤ `warning` < `2h` ≤ `critical`). A máquina de estados
  tem histerese: cada estado só é deixado quando o escore cai mais de
  `TWIN_ALARM_RELEASE` abaixo do limiar que o ativou. O padrão da banda são
  duas amostras quietas de decaimento ao `k` configurado (`2k`, isto é `1.0`
  com os padrões), reduzido a `h / 2` só quando `2k` alcançaria o limiar e
  deixaria de ser banda — entre `h / 2` e `h` as duas amostras valem; a entrada
  é inclusiva como a spec §8 escreve as faixas, e a liberação é estrita, de
  modo que a banda vale exatamente as amostras que o seu valor diz. Os escores
  persistidos, e com eles a histerese, valem só para o `k` e os σ de sensor que
  os produziram: mudar qualquer um reinicia a evidência. Um passo sem evidência — ensaio, carência, banda ausente, acumulador
  fora de faixa — volta a `none`. O estado e os limiares que o produziram são
  gravados junto da amostra, e um replay devolve o estado gravado enquanto esses
  limiares e o `k` continuarem valendo — o único replay que o firmware provoca,
  porque ele não muda configuração. Sob limiares mudados desde então, o estado
  gravado não é reutilizável, mas o escore é: o alarme é derivado dele outra
  vez, sem memória de histerese, e nunca aparece `none` ao lado de um escore
  acima de `h`; a evidência acumulada em si não é apagada nesse caso, e o passo
  seguinte volta a pontuar e recomeça a histerese. Sob outro `k` ou outro σ, ao
  contrário, não há escore válido: os acumuladores são zerados, e o alarme, os
  escores e a elegibilidade dizem juntos que não há evidência. Um
  banco anterior à 0.13.0 não grava σ nenhum, e um passo sem σ gravado cai na
  mesma regra: a evidência é reconquistada, mesmo com `k` e revisão iguais.
  Cada transição é registrada no log estruturado como `alarm_transition`,
  emitido depois do commit e por isso fora da seção crítica: duas amostras da
  mesma sessão em voo ao mesmo tempo podem ser registradas fora de ordem, e um
  consumidor ordena pelo `t` simulado de cada linha, por sessão.
- **Limiar `h` calibrado: `12.0` (era `5.0`, #93).** O padrão do plano produz
  ~247 episódios de falso alarme por 30 dias simulados na planta sadia, contra
  o máximo de 1 da spec §12; `h = 12` dá 0,27. No cenário de F-001 medido às
  18 h, o pico do perfil diário, o `warning` sai em 22 min e o `critical` em
  30, dentro da janela do Gate 4 → 5; às 06 h, o instante da suíte, o mesmo
  detector leva 48 e 63 min. A decimação de
  amostras foi medida e descartada. Protocolos, tabelas e limitações em
  `docs/validation/alarm-4-3.md`.
- **API 0.12.0 — CUSUM bilateral de Page (#24).** `/twin/step` expõe os
  escores por sentido após normalizar o resíduo de cada canal pelo σ local.
  Os escores, a prontidão e o `k` são gravados junto com a amostra.
  `TWIN_CUSUM_K` e `TWIN_CUSUM_H` configuram os padrões `0.5` e `5.0` na
  inicialização. Mudar `k` reinicia os acumuladores. `detection_eligible`
  indicava a qualificação da revisão e agora informa se o CUSUM pontuou a
  amostra da resposta. Consulte `qualification` para o estado da revisão.
  A carência é de `5 × max(τ_o, τ_w)` após ativação ou lacuna acima de 30 min
  simulados. Lacunas acima de 120 s zeram a evidência acumulada.
- **API 0.11.0 — banda preditiva dos resíduos (#23).** `/twin/step` e
  `/twin/state` expõem `sigma_residual_oil_k` e `sigma_residual_hs_k`.
  O SQLite guarda a covariância do ajuste e o ensemble corrente de 500
  membros por sessão. Cada passo guarda seus próprios σ para replays.
  Um novo ensaio invalida a banda, e ajustes antigos sem covariância
  exibem σ nulos até a próxima identificação qualificada.
  O backend usa SciPy <1.17 até uma versão corrigir a retenção de memória
  do LSODA ([SciPy #26373](https://github.com/scipy/scipy/issues/26373)).
- **API 0.10.0 — ICs simultâneos de identificação (#22).**
  `POST /twin/identify` acrescenta `confidence_simultaneous_95`, com quatro
  intervalos de cobertura conjunta aproximada de 95% por Bonferroni,
  derivados da covariância e de `2*N-6` graus de liberdade. Os campos
  `confidence_95`, os dados antigos no SQLite e `GET /twin/state` mantêm seus
  ICs marginais; não há migração nem alteração da qualificação ±10%.
  A definição estatística é revisada separadamente no PR #85.
- **Teste do Gate 3 → 4 (#22):** bateria de 20 seeds fixas com planta,
  sensores e sinal de ensaio C++ reais, quatro parâmetros off-nominal,
  janela completa e ajuste/IC/qualificação do backend. Exige recuperação
  conjunta em ≥19/20 e cond(JᵀJ) < 10⁸ em todas as runs; preserva JSON por
  seed como artefato CI, inclusive em falha. O relatório conserva também
  a cobertura marginal e a cobertura conjunta dos marginais originais.
- **API 0.9.0 — qualificação e ativação por sessão (#21).** Os quatro
  parâmetros térmicos são aceitos dentro de ±10% da placa (limites inclusivos).
  Parâmetros/IC aceitos são promovidos junto com `qualified` em uma transação;
  `rejected` conserva o modelo ativo anterior, guarda o candidato e emite log
  estruturado com os limites excedidos. `GET /twin/state` separa `candidate`
  de `params`/`confidence_95` ativos e expõe `qualification` e
  `detection_eligible`; identify acrescenta `qualification` e `activated`.
  `/twin/step` usa os parâmetros ativos e acrescenta `detection_eligible`.
  Novo ensaio invalida a elegibilidade; falhas/interrupções não são rejeições.
  Estado e vida não são resetados na troca; revisão e tempo protegem commits
  concorrentes, e 409 `trial_superseded` recusa resultados de ensaios antigos.
  Essa recusa esperada gera warning, preserva o motivo terminal gravado pelo
  sucessor e mantém o cancelamento do ensaio antigo, sem traceback de persistência.
  O CUSUM continua placeholder até a Fase 4. Migração preserva dados antigos
  sem qualificá-los automaticamente; parser do firmware aceita o campo novo.
- **API 0.8.0 — `POST /twin/identify` (#20).** Uma chamada dispara o ensaio
  degrau + PRBS no ESP32, espera a planta concluí-lo e a última amostra chegar
  pelo `/twin/step`, lê a janela do SQLite pelo `t` simulado que a planta
  informou e devolve `params`, `confidence_95`, `rms_k`, `condition_jtj`,
  `trial_id`, `t_start_s`, `t_end_s` e `n_samples`. Request estrito
  `{session_id, seed}` (seed 1–65535); o destino da planta é
  `TWIN_PLANT_URL`, nunca o request. Recusas estruturadas
  `{"detail": {"code", "message", "trial_id"}}`: 409 (conflito de ensaio ou
  de sessão ou janela de execução anterior, `window_in_the_past`),
  422 (janela incompleta, excitação insuficiente, ajuste inválido),
  502 (planta inacessível), 503 (`plant_not_configured`, `store_busy` ou
  `fit_worker_failed`) e 504
  (prazo de `TWIN_IDENTIFY_DEADLINE_S`, 3000 s por default), todas no OpenAPI.
  Cada execução é uma linha da nova tabela `trials`, com um ensaio ativo por
  sessão garantido por índice único entre processos e heartbeat para retomar
  após reinício do backend. O ajuste roda num processo separado. Os
  parâmetros são registrados, não ativados: `/twin/step` e `/twin/state`
  seguem na placa até a aceitação da #21.
- Firmware: rotas `GET /trial`, `POST /trial/start` e `POST /trial/cancel` no
  painel (`trial_control`), aplicadas pelo loop da planta na fronteira de
  60 s antes da amostra; pedido repetido não reinicia o ensaio. Toda amostra
  passa a levar `session_id` (`TWIN_SESSION_ID`, default `"default"`), e o
  teto do corpo do request sobe para 320 bytes.
- **Identificação (#19):** `FitResult` passa a trazer a covariância dos quatro
  parâmetros térmicos, marginalizando os estados iniciais (`s² (JᵀJ)⁻¹` com
  `2*N - 6` graus de liberdade), a meia-largura do IC 95 % e `cond(JᵀJ)` das
  seis colunas em SI. Janelas com `cond(JᵀJ) ≥ 1e8` (`MAX_CONDITION_NUMBER`,
  teto do Gate 3 → 4), inclusive as singulares, levantam
  `InsufficientExcitation`, subclasse de `InvalidFit`. O contrato da API não
  muda.
- **Identificação (#18):** limites de engenharia para os quatro parâmetros
  térmicos em torno dos valores de placa da unidade ONAN de referência. O
  limite é exclusão dura: ótimos a menos de 1e-6 da faixa de um limite, ou com
  saída não finita, são recusados, e a recusa lista todos os limites atingidos. Os estados iniciais
  continuam sem limites, o Jacobiano completo `(2*N, 6)` é preservado, e o
  contrato da API não muda. Esses limites não substituem a qualificação
  separada de ±10% (#21).
- **API 0.7.0.** Campo opcional `I_load_before` no `POST /twin/step`: K
  imediatamente antes de `t`, onde `I_load` passa a valer. Evita antecipar
  degraus e PRBS, incluindo a entrada e a saída do ensaio. Sem o campo, mantém
  a interpolação diária. Metadado preservado no SQLite e no Parquet, com
  migração automática que preserva as linhas de bancos anteriores.
- Ausência de `I_load_before` usa `None` no modelo e `NULL` no SQLite e
  nos dois Parquets. A migração de bancos pré-0.7 adiciona uma coluna
  anulável; bancos criados pelas primeiras versões deste PR, com sentinel
  `-1.0`, são convertidos em transação sem perder histórico ou estado.
- Firmware: o primeiro HTTP 422 por boot registra até 511 bytes do corpo
  na task de envio e avisa que o ensaio exige backend API >= 0.7.0.
  Mantida a política de descarte de 4xx, sem fallback de contrato.
- Firmware: sinal de ensaio da tarefa 3.1 (`trial_signal::Profile`), ativado
  no boot com `TWIN_IDENTIFICATION_TRIAL=1`: patamares K = 0,3 e K = 1,0
  de 7 τ_o nominais cada, seguidos de 6 h de PRBS ±0,15 com seed explícita e
  bits de 300 s. Integração e telemetria usam o mesmo perfil ativo; término
  ou cancelamento restaura a curva diária no tempo corrente sem reset da run.
- Backend: `twin.identify.fit` (task 3.2) ajusta τ_o, τ_w, Δθ_or e Δθ_hr
  com mínimos quadrados TRF, mantendo R/x/y de placa e a integração LSODA.
  Recebe janela SI com entrada em ZOH e reporta parâmetros, RMS, resíduos e
  Jacobiano no ótimo; rejeita dados inválidos e falha de convergência.
  Estima também os dois estados iniciais de incômodo `[θ_o0, Δθ_h0]`,
  retornados em `initial_state_k`, sem fixá-los na primeira leitura ruidosa.
  Mantém todos os pares de resíduos e o Jacobiano completo de seis colunas
  para a futura marginalização dos estados na tarefa #19.
  Não altera o contrato HTTP; IC e orquestração entram nas tasks seguintes.
- **API 0.5.0.** Novo `GET /twin/state?session_id=` (default `"default"`),
  tarefa 2.5. Devolve `session_id`, o `t` da última amostra, `params` (os
  parâmetros com que o twin integra: os de placa até a Fase 3, com a unidade
  no nome da chave), `confidence_95` (IC 95 % `[low, high]` de τ_o, τ_w,
  Δθ_or e Δθ_hr, `null` até a identificação) e `life_consumed_h`. Uma sessão
  sem amostras responde 200 com `t: null` e vida 0: `params` e
  `confidence_95` não dependem de sessão, e a aceitação da Fase 3 compara
  contra a placa antes de a planta rodar. Um `session_id` inexistente ou
  digitado errado recebe a mesma resposta: `t: null` indica apenas que não
  há amostras armazenadas para esse id, sem confirmar que a planta está
  ativa ou aguardando início. Todas as chaves, inclusive as de
  `params`, saem como required no schema OpenAPI, e as de `confidence_95`
  já existem, então preenchê-las na Fase 3 não muda o shape.
- Firmware: painel local v0 (tarefa 2.7) servido pelo próprio ESP32 na porta
  80, numa task FreeRTOS fora do loop da planta. `/` devolve uma página de
  ~3 KB (HTML cru + Chart.js 4.4.1 via CDN, sem framework) com as curvas
  medido vs. previsto de óleo e hotspot e o resíduo; a página busca `/data`
  (JSON com a última resposta do twin e o estado do link) a cada 2 s e guarda
  os últimos 300 pontos no navegador. O medido vem da própria resposta
  (previsto + resíduo), para que as curvas sejam da mesma amostra mesmo com
  backlog. No Wokwi, `wokwi.toml` encaminha a porta para
  `http://localhost:8180/`. `twin_client_last_reply` passa a devolver também
  o `t` da amostra respondida. O contrato da API do backend não muda.
- Firmware: revisão do painel v0 (#66): `/data` inclui `reply_age_ms`
  (tempo real desde a recepção, `null` sem resposta utilizável) e
  `link.rtt_count`. A página avisa após 6 s sem nova resposta e mostra RTT
  “—” antes da primeira medição. JSON usa ArduinoJson 6 com documento
  estático, notação científica e checagem de capacidade antes de serializar;
  overflow na soma previsto + resíduo resulta em `twin: null`, mantendo o
  link legível. Os gráficos acompanham as cores do tema claro/escuro.
  A página e o README explicitam as amostras omitidas pelo poll de 2 s,
  inclusive durante a drenagem do backlog. O contrato `/twin/*` não muda.
- Backend: `twin.model` — modelo térmico nominal IEC 60076-7 (spec §4) em
  SI, integrado com `solve_ivp(method="LSODA")` e jacobiano analítico
  diagonal. `step` avança um intervalo com a entrada constante que o
  chamador escolher; `simulate` encadeia amostras em ZOH para a
  identificação da Fase 3, e o `POST /twin/step` usa o ponto médio (ver
  API 0.4.0 abaixo). O campo vetorial aceita estados `(2, m)` para o Monte
  Carlo da Fase 4. Reproduz a solução analítica sob K constante com erro
  < 1e-4 K (DoD: ±0,01 K).
  Novas dependências: `numpy`, `scipy` (e `scipy-stubs` no grupo dev).
- Firmware: `twin_client` envia cada amostra da planta a `POST /twin/step`
  numa task FreeRTOS separada do loop da planta, com timeout de 500 ms por
  tentativa e até 3 retries com backoff exponencial (100/200/400 ms). Só
  erros transitórios (transporte, 408, 429, 5xx) são repetidos. Serialização
  em `twin_wire` (ArduinoJson 6, documentos estáticos), testada no host.
- Firmware: buffer circular estático de 300 amostras (`sample_ring`) entre o
  loop da planta e o envio. Com a rede fora, as amostras acumulam e são
  drenadas em ordem quando ela volta; cheio, descarta a mais antiga e
  incrementa `dropped_overflow`, logado na serial pela task de envio. A
  política de drenagem (`twin_drain`) é testada no host, e um aviso na serial
  dispara quando o backlog fica acima de 150 amostras por mais de 60 s
  (envio mais lento que 1 amostra/s).
- Backend: `TWIN_SAMPLE_LOG=<arquivo>.parquet` grava toda amostra aceita em
  `POST /twin/step` (mais o instante de recepção) num Parquet, reescrito a
  cada 60 amostras e no shutdown. Desligado por default. O contrato da API
  não muda.
- `python -m twin.link_report` julga o Gate 1 → 2 a partir desse Parquet
  (perda, drift temporal) e do log serial do firmware (round-trip mediano,
  novo campo `rtt_p50` na linha horária). `wokwi/run_gate_1_2.sh` orquestra
  a run de 3600 amostras no Wokwi.
- Backend: `twin.storage.TwinStore` guarda o estado do twin (θ_óleo,
  Δθ_hotspot, vida consumida) por `session_id` num arquivo SQLite único,
  junto com o log de passos, numa transação por amostra; reabrir o arquivo
  retoma a sessão no último passo gravado. O `commit` recebe o `t` do estado
  de onde o novo foi integrado e levanta `StaleState` se a sessão andou desde
  então (concorrência otimista, atômica entre processos via `BEGIN
  IMMEDIATE`). Se outra conexão segurar o lock de escrita por mais de 0,2 s
  (abaixo dos 500 ms do `twin_client`), o `commit` levanta `StoreBusy`, uma
  subclasse de `StaleState`, em vez de esperar os 5 s default do `sqlite3`.
  `reset` apaga estado e log de uma sessão, a saída para uma
  planta reiniciada no mesmo `session_id`. `dump_parquet` exporta o log de
  passos para análise offline, numa conexão só de leitura e em row groups,
  sem travar as escritas. Caminho em `TWIN_STATE_DB`; sem ele, o store
  fica em memória.
- Backend: `twin.life` — perda de vida útil da isolação pela lei de
  Arrhenius/Montsinger referenciada a 98 °C (spec §4), `V = 2^((θ_h−98)/6)`,
  integrada no tempo. `life_increment_s` acumula um intervalo (trapézio em
  V); `cumulative_life_s` dá a curva inteira para os relatórios da Fase 5.
  Sob carga nominal e ambiente de referência o twin fica exatamente em 98 °C,
  e 24 h de operação consomem 24 h de vida (DoD da tarefa 2.4). A integral
  acompanha os subpassos com que o `/twin/step` atravessa uma lacuna de
  amostras, e não as duas pontas dela: V dobra a cada 6 K, então é na lacuna
  que a quadratura precisa dos pontos intermediários. O trapézio é
  a regra escolhida porque o erro composto dele telescopa nas duas pontas do
  intervalo (Euler–Maclaurin), isto é, não cresce com a duração da run: medido
  contra um θ_h analítico de um dia amostrado a 1 s, dá +6e-9 relativo a 60 s
  de amostragem, contra −8e-6 de linearizar θ_h no passo e −4,7e-6 de segurar
  V no fim do intervalo.
- `firmware/tools/plant_trajectory.cpp` — programa de host que linka
  `plant.cpp` e `load_profile.cpp` e imprime a trajetória da planta, para o
  teste do Gate 2 → 3 comparar o twin contra o C++ que o ESP32 roda, e não
  contra uma segunda implementação da EDO em Python. Fora do build do
  firmware, como o `gen_load_profile.py`; o teste do backend o compila na hora.
- Instrumentação mínima do backend (INFRA-1, plano §8): log estruturado
  JSON via `twin.instrumentation` (nível por `TWIN_LOG_LEVEL`, default
  `INFO`; `DEBUG` é a flag), middleware que registra uma linha INFO por
  request.
- `GET /metrics` em formato Prometheus (`prometheus-client`), fora do
  schema OpenAPI: contador `twin_requests_total`, histograma
  `twin_request_latency_seconds` (buckets densos em torno de 200 ms, o alvo
  do Gate 1 → 2), gauges `twin_residual_oil` / `twin_residual_hs` /
  `twin_life_consumed_hours`.
- **Atenção:** os três gauges são exportados em `0.0` até a Fase 2 alimentá-los,
  e `0.0` é indistinguível de "resíduo nulo, sem falha". Não montar alarme nem
  painel sobre eles antes da Fase 2.
- `TWIN_LOG_LEVEL` com valor desconhecido emite um aviso e cai para `INFO`,
  em vez de degradar a flag de debug em silêncio.
- Os loggers do uvicorn (`uvicorn`, `uvicorn.access`, `uvicorn.error`) passam
  a propagar para o root, de modo que o access log também sai em JSON.
- Requests que terminam em exceção não tratada também são contados
  (`status="500"`) e logados (nível `ERROR`, com traceback) — antes o 500
  não deixava rastro em nenhum dos dois canais.
- Requests sem rota correspondente são agrupados sob `path="<unmatched>"`:
  o path cru é controlado por quem chama e criaria uma série nova por 404.

`/metrics` é operacional, não faz parte do contrato `/twin/*` — sem bump
de versão.

### Corrigido
- **O OpenAPI de `POST /twin/step` passa a declarar 409, 422 e 503 (#76).** O endpoint já
  respondia esses três, mas o schema só listava 200 e o 422 padrão do FastAPI. A distinção
  409 × 503 é a que o firmware usa (`twin_should_retry` descarta um 4xx e mantém um 5xx na
  cabeça do buffer), e a única instrução acionável do backend, "start a new session_id", não
  estava em documentação nenhuma. O corpo de 409 e de 503 é modelado (`StepErrorBody`,
  `{"detail": str}`), e o de 422 é o `ValidationErrorBody` que o handler customizado de fato
  devolve, não o `HTTPValidationError` padrão. Um teste falha se qualquer um dos três sumir do
  schema. **Sem bump de versão:** nenhum status, corpo ou campo muda; passa a estar documentado
  o que já acontece.
- **A linha de status do README afirmava uma fase que já tinha passado.** Dizia "Fase 4 —
  Detecção e diagnóstico (em andamento)" com o código das Fases 4 e 5 inteiro na `main`. Agora
  diz o que é verificável e nada além: o código das Fases 0 a 5 está na `main` (com o CHANGELOG
  como índice do que cada tarefa entregou), o último gate **medido** continua sendo o Gate 3 → 4,
  e o Gate 4 → 5 e o Gate 5 → 6 ainda não foram medidos — com a #94 dizendo o que falta para
  cada um. Um teste guarda a afirmação.

- **O denominador da taxa de falso alarme não conta mais o trecho que o detector não pontuou**
  (achado da revisão do #111). `SeedRun.scored_span_s` devolvia o intervalo do primeiro ao último
  passo pontuado, o que incluía uma lacuna no meio — o caminho do Wokwi perde amostras (#67/#68) e
  o detector reinicia a carência depois de uma —, e a taxa saía otimista contra o que o docstring
  afirmava. Agora é a soma dos intervalos entre passos pontuados **consecutivos**, e um par
  separado por mais de duas cadências não conta, porque além disso a rota zera os acumuladores
  (`CUSUM_RESET_GAP_S`) e nenhuma evidência atravessou o buraco. Nenhum número publicado se move:
  o driver de host não tem lacunas.
- **`run_suite.py` sai com 2, e não 1, quando a execução não aconteceu** (achado da revisão do
  #111). A compilação da planta levanta `CalledProcessError`, que é `SubprocessError` e não
  `OSError`, então um checkout sem compilador era relatado como "um critério reprovou" — justamente
  a distinção que o job noturno da 5.5 precisa. A lista virou `twin.suite_run.RUN_ERRORS` (inclui
  `BrokenProcessPool`, para um worker morto), e a escrita das métricas da 5.3 passou para dentro
  dela: um `--metrics-dir` sem matplotlib é uma execução que não entregou o que foi pedido, e vira
  erro de execução onde acontece, para que um import quebrado dentro do twin continue estourando.
- **Painel e decoder: os cinco achados da revisão da 4.6 (#101–#105).** Nenhum muda o contrato
  `/twin/*`, logo não há bump de versão da API.
  - `renderAlarm` testa **`stale` antes de `backlog`** (#101): com o backend fora, o ring cresce e a
    resposta envelhece ao mesmo tempo, e o card dizia "o envio está 60 amostras atrás", mandando o
    operador drenar um buffer que está cheio porque o destino caiu.
  - Motivo novo **`esp`** para resposta não-2xx ou corpo inválido do ESP32 (#102), separado de
    `link` (navegador sem o ESP32). Falha de render **depois** da resposta sobe para o laço e é
    rotulada como erro do painel, não do ESP32.
  - **`draining = backlog > BACKLOG_STALE`** (#103), não `>=`: o ring guarda a amostra em voo até a
    resposta chegar, então um único timeout + retry já dava backlog 2 e um `critical` vivo piscava
    sem cor. O `>` é a desigualdade estrita da spec §8 e a mesma que o detector aplica.
  - O laço de polling **trata a própria exceção** (#104) e segue reagendando; antes uma rejeição
    encerrava a cadeia e o card congelava, possivelmente no crítico. Junto, o card **perde a cor**
    quando o painel não consegue renderizar.
  - O decode da resposta usa **`DeserializationOption::Filter`** com as 12 chaves que o firmware lê
    (#105): o valor de um campo desconhecido não ocupa mais o pool. A **chave** ocupa, porque
    `parseKey` copia antes de o filtro decidir, e por isso o pool ganhou `kUnknownKeyBudget = 128 B`
    — sem ele sobravam ~61 B e uma chave nova maior que isso, emitida depois dos campos conhecidos,
    devolvia `NoMemory` e a #105 inteira. Como o outro teto passou a ser o buffer de leitura,
    `kReplyMaxLen` subiu de 512 B para 768 B. Os dois orçamentos são medidos em `test_twin_wire`.

### Alterado
- `firmware/tools/plant_trajectory.cpp --fault` passa a usar a degradação de
  `src/fault_inject.h`, o mesmo header do endpoint `POST /fault/inject`, em vez
  de uma cópia da aritmética: uma segunda cópia faria a bateria medir uma
  planta que o ESP32 não roda. A CLI e a trajetória não mudam (saída byte a
  byte idêntica nos cenários F-001, F-002, F-003, F-005 e no nominal).
- Firmware: a condição inicial da planta (t_sim = 0) vai como primeira
  amostra, antes do primeiro passo de integração. Sem ela a sessão começava em
  t = 60 s com K(60) e o twin, que inicializa em regime permanente para o K
  que recebe, assumia equilíbrio em K(60) quando a planta estava em equilíbrio
  em K(0): ~1e-3 p.u. de diferença em K, mas ∂θ_h/∂K ≈ 73 K/p.u., o que dava
  +0,10 K de resíduo na primeira amostra decaindo com τ_o. A média do dia
  sobrevivia a isso; o teste KS do Gate 2 → 3, não.
- **API 0.6.0.** `life_consumed_h` do `POST /twin/step` passa a carregar a
  integral da lei de envelhecimento (tarefa 2.4), em vez do 0,0 constante que
  os clientes viam. O twin integra o **hotspot previsto por ele**, não o
  medido: o sensor tem ruído e, nos cenários da Fase 5, bias, e V é convexa,
  então o ruído por si só inflaria a vida consumida. A primeira amostra de
  uma sessão reporta 0,0 (nenhum intervalo decorreu), e uma sessão retomada do
  SQLite continua a integral de onde o último estado gravado parou.
- **API 0.4.0.** `POST /twin/step` passa a ter o twin nominal por trás
  (tarefa 2.3). `theta_*_pred` vem do modelo IEC 60076-7, e não mais do eco
  da medida. `residual_oil`/`residual_hs` = medido − previsto, em K. A
  primeira amostra de uma sessão começa em regime permanente, como a planta.
  Nas seguintes, o twin integra a partir do estado anterior com K e θ_a no
  ponto médio do intervalo: o perfil é linear entre pontos, e segurar o K
  do início atrasa o hotspot em ~0,08 K. Uma lacuna de amostras perdidas
  (buffer do firmware cheio numa queda longa) é integrada em subpassos de
  até 60 s ao longo da reta entre as duas amostras: num passo só, 60 min de
  lacuna erravam ~0,9 K. São no máximo 60 subpassos: depois de ~1 h de
  lacuna o erro vem da reta assumida para K, não da discretização, e sem
  teto uma lacuna de 55 h levava 584 ms, acima do timeout do `twin_client`. `life_consumed_h` segue em 0 até a tarefa 2.4;
  CUSUM e alarme seguem quietos até a Fase 4.
- Campo opcional `session_id` no request (1–64 caracteres, default
  `"default"`). Cada sessão tem o seu estado. O firmware atual não manda o
  campo e continua funcionando numa sessão implícita.
- Uma amostra com `t` já processado e o mesmo conteúdo (retry do firmware)
  recebe de novo a resposta original, sem integrar duas vezes. Um `t` atrás
  do último da sessão, ou um `t` repetido com outra leitura, responde
  **409**: o `twin_client` não repete um 4xx, e repetir não resolveria.
  Esse 409 é o que uma planta reiniciada na mesma sessão recebe.
- Uma amostra cuja sessão foi movida por outra requisição entre a leitura do
  estado e o commit responde **503**, e o `twin_client` repete: a nova
  tentativa integra a partir do estado atual, sem sobrescrever o outro passo.

## [0.3.0] — 2026-09-30

Endurece a validação de `POST /twin/step` (issue #54, levantado na review do
PR #51). O contrato congelado em 0.2.0 não muda de forma — o que muda é o que
ele aceita e o que devolve em caso de recusa, ambos observáveis por quem chama.

### Alterado
- `I_load` passa a exigir `le=1.5` além do `ge=0.0`, fechando a faixa de
  K = I/I_r definida na spec §4 (a mesma que `firmware/src/plant.h` declara;
  a planta em si só satura K negativo em runtime, o limite superior é checado
  aqui). Um payload com `I_load` acima de 1.5 — tipicamente erro de unidade no
  ESP32 — agora é recusado com 422 em vez de passar como carga válida.
- O handler de `RequestValidationError` só remove o campo `input` quando o
  valor recusado não é serializável em JSON com `allow_nan=False`. Antes
  removia de todo erro: os 422 comuns (campo faltando, tipo errado) serializam
  sem problema, e o valor recusado é justamente o que interessa a quem depura o
  payload. O teste é de serialização, não de tipo, porque em erros `missing` e
  `extra_forbidden` o Pydantic devolve em `input` o corpo inteiro ou uma lista,
  com o valor não-finito aninhado dentro.

## [0.2.0] — 2026-09-11

Fase 1, tarefa 1.6: primeiro corte de `POST /twin/step`. O contrato do
endpoint fica **congelado** antes da Fase 2 — ainda sem modelo por trás. O
endpoint ecoa `theta_*_meas` em `theta_*_pred` e zera resíduo, CUSUM e vida
(`alarm = none`, `fault_hypothesis = null`); o modelo IEC 60076-7, o CUSUM e
o estimador de vida entram nas Fases 2-4.

### Adicionado
- `POST /twin/step`: request Pydantic v2 (`StepRequest`, `extra="forbid"`,
  `strict=True`) valida `t` ≥ 0, `I_load` ≥ 0, `theta_amb`, `theta_oil_meas`,
  `theta_hs_meas`, todos finitos (`allow_inf_nan=False`); entrada malformada,
  de tipo errado ou não-finita → 422.
- Response (`StepResponse`) com a forma final do contrato (spec §6):
  `theta_oil_pred`, `theta_hs_pred`, `residual_oil`, `residual_hs`,
  `cusum_pos`, `cusum_neg`, `alarm`, `fault_hypothesis`, `life_consumed_h`.
- `alarm` e `fault_hypothesis` como enums (`Alarm`, `FaultHypothesis`), não
  strings livres; `fault_hypothesis` é obrigatório e anulável no schema
  (sem default — o servidor sempre emite a chave).
- Handler de `RequestValidationError` que remove o valor recusado do corpo do
  422; um float não-finito ali quebraria a serialização e viraria 500.
- Unidade do fio é °C (spec §6); a conversão para SI/Kelvin acontece na
  fronteira da API (entra na Fase 2 junto com o modelo).

### Alterado
- `FastAPI(version=...)`: `0.1.0` → `0.2.0` (primeiro contrato `/twin/*`).

## [0.1.0] — 2026-09-02

Fundação do repositório (Fase 0). Ainda **não há contrato de API estável**:
apenas `GET /health` existe, e a versão `0.1.0` marca o ponto de partida.

### Adicionado
- Layout do repo conforme plano §2: `firmware/`, `backend/`, `wokwi/`,
  `suite/`, `docker-compose.yml`, `.github/workflows/ci.yml`.
- `backend/`: esqueleto FastAPI (uv, Python 3.11+), `GET /health` → 200,
  `FastAPI(title="Twin Trafo Backend", version="0.1.0")`. Lint (`ruff`),
  type-check (`mypy --strict`) e `pytest` verdes.
- `firmware/`: projeto PlatformIO (Arduino-ESP32), blink hello-world que
  builda com `pio run`.
- `wokwi/`: `diagram.json` inicial (ESP32 + 4 LEDs de status + OLED SSD1306)
  e `wokwi.toml`.
- `docker-compose.yml`: InfluxDB 2.7 + Grafana com healthchecks (opcional).
- CI GitHub Actions: matriz `{3.11, 3.12}`, lint + mypy + pytest no backend,
  `pio check` + `pio run` + `clang-format` no firmware.

[Não lançado]: https://github.com/RukasuDesuu/hotspot-guard/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/RukasuDesuu/hotspot-guard/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/RukasuDesuu/hotspot-guard/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/RukasuDesuu/hotspot-guard/releases/tag/v0.1.0
