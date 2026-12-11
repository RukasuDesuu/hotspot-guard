# Revisão pós-merge do Polol8 nos seis PRs internos — o que mudou e o que foi remedido

Em 2026-12-11 o Polol8 revisou, depois do merge, os seis PRs que entraram com revisão interna pelo
combinado de prazo de dezembro: **#111** (5.2, runner), **#112** (5.3, métricas), **#114** (5.4,
fuzzing de σ), **#115** (5.5, nightly), **#116** (6.1, relatório) e **#117** (6.3, Makefile). Dez
achados por PR, sessenta ao todo.

Este documento registra o que foi conferido, o que foi consertado num PR só (por decisão do
Pikachu) e **que números se moveram**. As respostas achado por achado estão nos comentários de cada
PR; o que importa aqui é a evidência.

## 1. O veredito da conferência

**Cinquenta e nove dos sessenta achados procedem**, conferidos contra a `main` em `307f19e`. A
exceção é o achado 1 do #117, "o `make test` está quebrado": não reproduz neste container —
`make test` sai 0 com 760 passed, 12 skipped e 23 deselected em 7 min 46 s, e
`firmware/tools/test_twin_client.py` não é coletado. **A causa que ele aponta procede**, e está
consertada: o pytest rodava com `rootdir` na raiz e **sem nenhum `inifile`**, então o
`[tool.pytest.ini_options]` do `backend/pyproject.toml` não era carregado — a prova é o
`PytestUnknownMarkWarning: Unknown pytest.mark.slow` no próprio stdout. Com a marca não registrada,
um erro de digitação num `-m` passaria calado.

Três dos achados corrigem afirmações nossas, e nos três ele está certo:

| Afirmação nossa | Correção dele |
|---|---|
| "σ sorteado em [0,10; 0,60] K, um fator de dois para cada lado de 0,3 K" | 0,10 K é fator **três** abaixo. Estava errado em quatro lugares. Agora `SIGMA_LOW_K = 0,15`. |
| "a bateria da 5.4 tem ~1 % de flake" | Não é flake (é determinística), e o número é P(X ≥ 4) ≈ **1,9 %** com λ ≈ 1. |
| "`rms_k` serve para conferir o σ declarado" (item proposto para a #94) | `activate_nominal_fit` grava `rms_k = 0,3` em toda semente, então a checagem dispararia na própria varredura. O item da #94 foi reescrito. |

## 2. Os dois consertos que podiam mover números — e o que mediram

### 2.1 Detecção passa a exigir uma transição, não um nível (achado 1 do #111)

`SeedRun.first_at_least` devolvia o primeiro passo *já* acima do nível depois da injeção, sem
olhar se o alarme tinha **aberto** antes dela. Um episódio aberto às 5 h 50 e mantido pela
histerese até a injeção às 6 h media atraso ≈ 0 e contava como detecção — o contrário do que o
segundo parágrafo do docstring de `twin.criteria` promete. Agora: um episódio já aberto no instante
da injeção não é detecção nos níveis que ele já tinha alcançado, e uma **escalada** para um nível
novo é (evidência nova). O mesmo conserto arruma o "1º alarme" impresso no PDF da 6.1 (achado 8 do
#116).

**Efeito medido na suíte inteira: nenhum.** Na bateria de 20 sementes de cada cenário, nenhuma
semente tinha alarme aberto no instante da injeção, então o atraso da F-001 segue em 54 min de
mediana e 69 min de pior caso, e a TPR do critério segue 20/20. O conserto é uma trava, não uma
correção de número — mas uma trava que a perna gravada do Gate 4 → 5 vai precisar, porque lá a
injeção é manual.

### 2.2 Uma regra só para o tempo pontuado (achado 1 do #114)

`criteria.scored_span_s` e `metrics.nominal_peaks` mediam a mesma grandeza — o tempo que o detector
esteve olhando — de dois jeitos: a primeira somava os intervalos entre passos pontuados
consecutivos, a segunda ia do primeiro ao último passo pontuado e **contava o buraco no meio**. As
duas agora chamam `criteria.scored_exposure_s`, que soma os trechos contíguos, conta cada trecho
do primeiro passo até **uma cadência depois** do último (uma amostra vale o intervalo que abre) e
corta em `twin.detect.CUSUM_RESET_GAP_S` (120 s, a constante da própria rota) em vez de inferir o
corte como duas vezes a mediana da run, que numa gravação de cadência maior chamava de contíguo um
par que não carregava nada.

Efeito: os 100 dias nominais da N-001 viraram **100,069 dias pontuados** (0,07 %), e a taxa de
falso alarme da 5.4 foi de 0,30 para **0,2998 por 30 dias** — o mesmo episódio, na mesma semente.
Veredito e métrica agora dividem pelo mesmo denominador.

## 3. Os limites viraram estritos, como a spec §9 os escreve

A spec §9 escreve "Detecção < 45 min", "TP > 95 %", "Classificação > 80 %" e "vida > 2×"; o código
comparava com `<=` e `>=`. Com 20 sementes, "TP > 95 %" só é 20/20 — era possível passar com 19/20.
Remedido: F-001 e F-002 dão 20/20, F-004 dá 100,0 % e a F-005 dá 19,96×, então **nenhum veredito
muda** e a barra agora é a escrita.

A F-003 é "Detecção em ≤ 30 dias" na mesma tabela; o pior caso medido é 10 927 min (7,6 dias)
contra 43 200 min, três ordens de grandeza de folga, então uma comparação estrita serve para as
duas redações.

## 4. Uma run mais curta que o cenário declara agora reprova dizendo por quê

Só os critérios de frequência reprovavam quando a run tinha menos sementes do que o YAML declara.
A F-003 (só `detection_delay`) e a F-005 (`alarm_reached` + `life_ratio`) não têm nenhum, e
passavam verdes com `--seeds 1`. Agora `evaluate` acrescenta um resultado próprio, de tipo
`seeds_run`, antes dos critérios — visível na perna B da 5.4, que roda 4 das 100 sementes e diz
isso em vez de calar.

## 5. A suíte, remedida de ponta a ponta

Driver `host`, `h = 12`, aquecimento de 1 dia, nesta máquina:

| | com `--metrics-dir` | sem |
|---|---|---|
| Parede | **12 min 33 s** | **8 min 34 s** |
| Braço nominal casado da F-003 | 5 runs, 150 dias simulados | não roda |
| Saída | 1 (F-001 e F-005, as duas da #94) | 1 |

Os 4 min de diferença são o achado 2 do #112: o braço casado existe para a ROC de 5.3 e nada mais o
lê, mas rodava sempre, inclusive no `make demo` e no nightly sem métricas.

Veredito (igual ao publicado na 5.2 e na 5.3):

```
FAIL F-001  no detection_delay: warning in 69 min at worst (54 min median) against 45 min
            ok true_positive_rate: 20/20 seeds detected (100%) against 95%
PASS F-002  24 min no pior caso contra 90 · 20/20
PASS F-003  10 927 min no pior caso contra 43 200
PASS F-004  sensor_bias em 20/20 (100,0 %) contra 80 %
FAIL F-005  no alarm_reached: critical on 0/20 seeds
            ok life_ratio: 19,96x contra 2,00x
PASS N-001  0 episódios em 100,1 dias pontuados = 0,00 por 30 dias
AUC: F-001 0,895 (1,000 sem prazo) · F-002 1,000 · F-003 1,000 · F-004 1,000 · F-005 0,574
```

## 6. A catraca do nightly passou a guardar o número, não só o par

`suite/known-failures.yaml` tolerava o par (cenário, critério). O atraso da F-001 podia ir de 54 min
para três horas e o badge continuaria dizendo "nenhuma regressão nova" (achado 1 do #115). Cada
entrada agora pode registrar `worse_than`/`better_than` sobre as chaves do `measured` do próprio
critério, e um valor que passe desse limite é reportado como `worsened` — que reprova o job, como
uma regressão nova ou uma falha que voltou a passar. A entrada da F-001 registra
`worst_delay_s: 5400` (90 min: os 69 min medidos mais margem para o sorteio de ruído).

## 7. O que ficou de fora deste PR

Vai para a [#94](https://github.com/RukasuDesuu/hotspot-guard/issues/94), porque muda contrato ou
pertence a um PR de gate:

- a configuração do detector (`TWIN_CUSUM_H`, σ, `TWIN_SAMPLE_LOG`) não vai para o evento
  `suite_start`, então uma run pode medir outro detector sem rastro no log (#111.3);
- o instante da injeção na perna `recorded` é suposto (`warmup + inject_at`), não lido da
  gravação — pré-requisito do Gate 4 → 5 (#111.6);
- compilação da planta por worker e `mkdtemp` órfão (#111.8);
- os negativos não são independentes dos positivos: todo cenário usa a mesma base de sementes, e o
  bloco correspondente da N-001 é o contrafactual pareado do positivo. A AUC pressupõe
  independência, e **essa ressalva precisa aparecer ao lado do número no artigo** (#112.6);
- `exposure_s` não é cortada no fim da run (sem efeito nas timelines de hoje) e a decisão do braço
  casado compara duração declarada com trecho pontuado (#112.4, #112.8);
- todo `Step` de toda semente volta pelo pool de processos, aquecimento incluído (#112.7);
- commit e versão da API vêm do checkout que **gera** o relatório, não da run: a correção é logar os
  dois no `suite_start` (#116.7);
- a matriz {3.11, 3.12} não vale para as baterias `slow` do nightly, e o cron roda toda noite mesmo
  sem commit novo (#115.5, #115.7).

E duas coisas que são de PR de gate, não deste: medir o **Gate 4 → 5** e o **Gate 5 → 6** (a Fase 6
abriu sem os dois, o que o README do #117 já declarava), e decidir o que o `make demo` deve tolerar
quando o Gate 6 for medido.

## 8. O nightly ainda não rodou

Conferido em 2026-12-11 18 h UTC: `total_count: 0` nas execuções do `suite-nightly.yml`, com o
workflow `active` e o cron em `17 6 * * *` — o horário de 06:17 UTC do dia do merge passou sem
execução (o merge foi às ~02:58 UTC). O badge segue sem respaldo, como o Polol8 apontou. Além do
conserto do grupo de concorrência (agendado e manual deixaram de se cancelar), as baterias `slow`
passaram a disparar também em `pull_request` nos arquivos que elas medem, para que a evidência do
Gate 3 → 4 não dependa de alguém lembrar de disparar o job.
