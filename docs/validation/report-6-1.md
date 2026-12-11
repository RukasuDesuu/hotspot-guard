# Relatório PDF por run (tarefa 6.1) — o que ele afirma e o que ele não afirma

Medições e decisões por trás de `suite/report_gen.py` (código em
`backend/src/twin/report_gen.py`) e de `GET /report/latest`. A DoD da #34 pede
"PDF com parâmetros identificados + IC, resultados dos testes, curva ROC, vida
consumida e hash do commit, gerado por weasyprint", e o entregável da spec §10
é o mesmo documento.

## 1. O relatório lê; não simula, não julga, não recalcula

A entrada é o log JSONL que `run_suite.py --log` escreveu, mais — quando
existem — o diretório de figuras da 5.3 e um SQLite do twin. É a mesma regra
que `twin.metrics` já segue: *"Nothing here simulates anything: it reads the
runs `twin.suite_run` produced, the same way the verdict does."*

Três coisas ficam deliberadamente de fora:

- **O veredito por critério é copiado do log**, onde `twin.criteria` o
  escreveu. Recalculá-lo aqui colocaria duas implementações da spec §9 no
  repositório — exatamente o defeito que a #79 registra, de a bateria do
  Gate 3 → 4 ter duas regras para a mesma pergunta.
- **O relatório não declara gate nenhum passado.** Ele imprime a AUC medida e,
  ao lado, a barra do Gate 5 → 6 (AUC > 0,95 em F-001..F-004) com um ✓/✗ de
  referência, e diz, no próprio PDF, que medir um gate é um PR próprio
  (`CONTRIBUTING.md`).
- **Um número que a run não carrega sai ausente, com o motivo.** Uma run sem
  `--metrics-dir` não tem ROC nem atraso, e o PDF diz isso em vez de deixar a
  seção vazia.

## 2. Parâmetros identificados: por que `qualified` não basta

Uma run da suíte **não identifica a planta**: `suite_run.activate_nominal_fit`
grava um ensaio `succeeded` com os valores de placa, `ci95 = 1.0` em cada
parâmetro e uma **covariância de zeros**, pela rota de ativação de produção.
Lido pelo `GET /twin/state`, isso é uma sessão `qualified` com intervalos.

Se o relatório chamasse isso de "parâmetros identificados", entregaria ao
leitor quatro parâmetros que ninguém ajustou, com um intervalo de ±1 em
unidade SI que não veio de JᵀJ. Então `TwinSnapshot.identified` exige
**covariância não nula**, e o PDF distingue três casos: ajuste de verdade,
placa sem intervalos, e "intervalos presentes mas covariância zero —
ativação de stand-in". Medido: um SQLite em que só `activate_nominal_fit`
correu cai no terceiro caso (`test_a_stand_in_activation_is_not_reported_as_an_identification`).

Sem `--db` o relatório não inventa nada: diz que a run não traz modelo ativo e
aponta para `GET /twin/state`. Isso também é a resposta ao item da #94 sobre a
suíte identificar por semente — enquanto ela não identificar, o PDF de uma run
da suíte não tem IC para mostrar, e diz por quê.

## 3. A vida consumida é a do twin, não a da planta

Medido nesta run (F-001 + N-001, 2 sementes, 24 h de janela após 1 dia de
aquecimento): **2,5699 h de vida consumida, o mesmo valor nos dois cenários e
nas duas sementes**, até o último dígito.

Isso não é um defeito do relatório, é o que o backend integra: `life_consumed_h`
vem de `life.life_increment_s` sobre o **ponto quente que o twin prediz**
(`y[0] + y[1]` em `twin.api`), nunca sobre o medido. Então a vida responde ao
que o twin enxerga — a carga reportada, e por isso a sobrecarga da F-005, cujo
`life_ratio` passa com 19,96× — e **não** a uma falha que só aparece na
resposta térmica da planta: a F-001 (τ_o × 1,4, ventilador queimado) envelhece
a isolação na planta e gasta, no relatório, exatamente a mesma vida que o
controle. Pela mesma razão a vida não depende do ruído do sensor, que é por
que as sementes coincidem.

O PDF diz isso em uma nota ao lado da tabela, porque um leitor que veja
"2,57 h" sob um cenário de falha vai ler aquilo como vida perdida pela falha.
Registrado como item na #94: estimar a vida que a *planta* gastou exigiria
integrar o ponto quente medido, que é uma decisão de contrato (spec §6), não
uma mudança de relatório.

## 4. weasyprint

`weasyprint 70.0`, acrescentado ao extra `suite` e ao grupo `dev` do
`backend/pyproject.toml` — a mesma duplicação que o `matplotlib` já tem, porque
a CI instala com `uv sync --all-groups`, que não instala extras.

Ele carrega pango/harfbuzz/fontconfig por `ctypes` no import, então uma máquina
sem essas bibliotecas falha com `OSError` e não com `ImportError`; os dois são
capturados e viram um `ReportError` com a mensagem da biblioteca. Medido neste
container: `libpango-1.0.so.0`, `libharfbuzz.so.0` e `libfontconfig.so.1`
presentes, 119 fontes no `fc-list`, PDF renderizado sem instalar nada do
sistema. A imagem `ubuntu-latest` da CI carrega as mesmas bibliotecas:
confirmado na run do #116 sobre `23b06bd`, verde nas duas pernas da matriz
(3.11 e 3.12) sem nenhum passo de `apt`.

Um detalhe de log: o weasyprint subconjunta as fontes pelo `fontTools`, que
emite ~40 linhas INFO por render. Com o `configure_logging()` do backend ativo
elas caem no mesmo stream JSON do log da suíte e enterram os eventos da run, e
por isso `write_pdf` baixa `fontTools*` e `weasyprint` para WARNING — o mesmo
que `twin.metrics` faz com a varredura de fontes do matplotlib.

## 5. Medições desta run

Log de `--scenario F-001 --scenario N-001 --seeds 2 --metrics-dir`:

| Grandeza | Valor |
|---|---|
| Páginas do PDF | 3 |
| Tamanho do PDF | 366 kB (três PNGs de 300 dpi embutidos em base64) |
| Tamanho do HTML equivalente (`--html`) | 473 kB |
| Tempo de parede do `report_gen.py` | 3,7 s |
| Figuras | ROC e atraso (da 5.3) + vida (desta tarefa) |

As figuras entram como **data URI** e não como caminho relativo: o PDF é
entregue a quem não tem o diretório de métricas nem o repositório, e um
caminho relativo renderizaria como um retângulo vazio. O custo é o tamanho
acima.

A figura de vida é gerada aqui, a 300 dpi como as da 5.3 (conferido lendo o
chunk `pHYs` do PNG, não confiando na chamada), e é a "curva de vida útil" que
a spec §10 pede para uma run: vida consumida por semente contra a baseline que
a planta nominal gastaria na mesma janela.

## 6. `GET /report/latest`

Serve o arquivo mais recente de `TWIN_REPORT_DIR` (`.pdf` ou `.html`), 404 com
a instrução de gerar um quando não há nenhum. **Mais recente por `mtime`, não
por nome**: o nome carrega o commit e o fim da run, mas um relatório copiado de
um artefato de CI mantém o nome que tinha e chega depois.

O backend não gera o relatório. Um relatório é de uma *run da suíte*, e o
backend não roda a suíte — ele é o twin que a suíte exercita. Por isso a rota é
só a metade de entrega da DoD, e `suite/report_gen.py` é a outra.

Bump de API para **0.15.0**: rota nova é mudança de contrato (DoD §7 do plano).

O diretório padrão de saída é `suite/reports/`, que já estava no `.gitignore`
desde o bootstrap da Fase 0 — um PDF de 366 kB por run não entra no
repositório.

## 7. Onde um relatório é produzido de verdade

No job noturno da 5.5, logo depois da suíte e **com `if: always()`**: o
relatório de uma run vermelha é justamente o que vale ler, e a suíte reprova
hoje em dois critérios conhecidos. O passo é `continue-on-error`, porque um
render que falhe não pode transformar uma reprovação medida em job quebrado, e
o PDF sobe junto com o log e as métricas no mesmo artefato.
