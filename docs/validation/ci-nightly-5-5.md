# Tarefa 5.5 — a suíte no CI: o que foi medido

Tarefa 5.5 da Fase 5 ([#33](https://github.com/RukasuDesuu/hotspot-guard/issues/33)): tirar a suíte
de sistema e as baterias longas do caminho de todo push, rodá-las uma vez por noite com artefatos,
e pôr um badge de saúde da suíte no README. O workflow é
[`.github/workflows/suite-nightly.yml`](../../.github/workflows/suite-nightly.yml), o baseline de
falhas conhecidas é [`suite/known-failures.yaml`](../../suite/known-failures.yaml) e o código que o
lê é `backend/src/twin/known_failures.py`.

Este documento registra as medições e, sobretudo, **o que esta tarefa não consegue demonstrar antes
do merge**.

## 1. O custo que saiu do push (#89)

| Perna | Antes (`pytest -q`) | Depois (`pytest -q -m "not slow"`) |
|---|---|---|
| backend 3.11 | 16 min 03 (run 44655498534) | sem a bateria do gate e sem o fuzzing de σ |
| backend 3.12 | 12 min 27 (mesma run) | idem |

Nesta máquina, no head da 5.5: `pytest -q` completo são ~20 min; `pytest -q -m "not slow"` são
**6 min 22** (729 passed, 12 skipped, **23 deselected**).

E medido no próprio GitHub, na run 48700218821 do PR da 5.5 (head `e1c70a5`): **backend 3.11 em
4 min 29 e backend 3.12 em 5 min 50**, contra os 16 min 03 e 12 min 27 da #89 — de volta aos ~6 min
que o job custava antes de a bateria do gate entrar, e com ~18 min de runner por push devolvidos.
O job de firmware, que a 5.5 não toca, levou 1 min 12.

Os números "antes" são os da própria [#89](https://github.com/RukasuDesuu/hotspot-guard/issues/89),
medidos depois que a bateria de 20 ajustes do Gate 3 → 4 entrou com o #84: o job de backend passou
de ~6 min para 12–16 min **nas duas pernas da matriz**, a cada push, por um resultado que só muda
quando `identify.py`, a planta ou os sensores mudam. Local, nesta máquina, a bateria do gate custou
5 min 01 (20 ajustes, 8,4 s a 30,9 s cada) e o fuzzing de σ da 5.4 custa 1 min 17 com 4 jobs.

O que é marcado `slow` hoje: `tests/test_gate_3_4.py` (dois testes), `tests/test_identify.py` (o
ensaio completo do firmware) e `tests/test_sigma_fuzz_5_4.py`. É a opção 1 da #89 — job próprio, e
`-m "not slow"` na matriz —, com o `workflow_dispatch` do workflow noturno devolvendo a bateria a
um branch quando o PR mexe no que ela mede.

## 2. A suíte inteira pelo caminho do job noturno

Execução nesta máquina, exatamente o comando do workflow (`--log`, `--metrics-dir`,
`--known-failures suite/known-failures.yaml`), 2026-12-11, no branch da 5.5:

```
wall_s 662.95   (11 min 03)       331,25 dias simulados      6 cenários
FAIL F-001  detection_delay: warning em 69 min no pior caso (54 min de mediana) contra 45 min
FAIL F-005  alarm_reached: critical em 0/20 sementes
PASS F-002, F-003, F-004, N-001
known failures (suite/known-failures.yaml): 2 tolerated, 0 new, 0 fixed
EXIT=0
```

Ou seja: **o job noturno nasce verde, com as duas falhas conhecidas nomeadas em voz alta**. As
métricas da 5.3 saíram iguais às publicadas (AUC 0,895 na F-001 no prazo e 1,000 sem ele; 1,000 em
F-002/F-003/F-004; 0,574 na F-005; FPR 0 em 3 200 blocos nominais; 0 episódios em 100 dias
pontuados na N-001), o que é mais uma reprodução independente de `metrics-5-3.md`. Artefatos da
run: 36 KB de log JSONL e 564 KB de CSV/PNG (`metrics-summary.csv`, `detection-delay.csv`,
`roc.csv` e os dois PNGs de 300 dpi).

## 3. Por que o badge não é "a suíte está verde"

A suíte reprova hoje em dois critérios, e nenhum dos dois é consertável dentro da Fase 5: a F-001
leva 54 min de mediana contra os 45 min da spec §9 — o detector **vê** a falha (AUC 1,000 sem
prazo), o que não combina com o prazo é a injeção às 06 h (`alarm-4-3.md` §3) — e a F-005 não
alarma porque planta e twin integram a mesma EDO a partir do mesmo K reportado
(`diagnosis-4-4.md`). Os dois são itens em aberto na
[#94](https://github.com/RukasuDesuu/hotspot-guard/issues/94).

Um job cujo único veredito fosse "a suíte reprovou" nasceria vermelho e ficaria vermelho: a próxima
regressão de verdade seria **indistinguível** da noite anterior, e é justamente o sinal que o badge
deveria dar. Por isso o veredito noturno é comparado com um baseline nominal. As regras, e o que
cada uma impede:

| Situação | Resultado | Por quê |
|---|---|---|
| Falha listada no baseline | tolerada, exit 0 | é dívida já medida, rastreada e impressa |
| Falha **não** listada | exit 1 | é a regressão que o badge existe para pegar |
| Falha listada que **volta a passar** | exit 1, "tire do baseline" | senão a linha vira permissão permanente |
| Entrada cujo critério o cenário não declara mais | exit 1 | o YAML mudou embaixo do baseline |
| Cenário que a execução não avaliou | nem tolerada nem corrigida | `--scenario F-002` não opina sobre a F-001 |
| Cenário que terminou sem nenhum critério | exit 1 (`<id>/*`) | não medir nada nunca pode ler como tolerado |
| Sem `--known-failures` | exit 0/1/2 da 5.2, inalterado | o baseline é do job noturno, não do runner |

Três coisas que o baseline **não** faz, de propósito:

1. **Não silencia.** Toda falha continua impressa com o seu número e registrada no log estruturado
   (linha `criterion`), tolerada ou não; o baseline acrescenta a linha `known_failures` e muda o
   código de saída, nada mais.
2. **Não aceita tolerância anônima.** Cada entrada exige `issue` e `reason` não vazios — o defeito
   da [#79](https://github.com/RukasuDesuu/hotspot-guard/issues/79) lido ao contrário: uma
   tolerância que ninguém rastreia é só uma barra mais baixa.
3. **Não espera a madrugada para se trair.** O baseline é conferido contra os cenários do
   repositório por um teste que roda no job de push (`test_known_failures_5_5.py`), então um
   critério renomeado custa segundos para aparecer, e não uma noite.

## 4. O que esta tarefa não demonstra

- **O workflow noturno não foi executado pelo GitHub.** `workflow_dispatch` só é exposto para
  workflow que já esteja no branch default, então o arquivo não pode ser disparado do branch do
  PR. O que foi exercitado é (a) a execução completa da suíte com o baseline nesta máquina, pelo
  mesmo comando, e (b) testes que leem os dois YAMLs de workflow e afirmam o que o split depende
  (push deseleciona `slow`, o noturno roda `-m slow`, o noturno passa o baseline do repositório,
  os uploads são `if: always()`). **A prova que falta é a primeira execução agendada, na noite
  seguinte ao merge** — se ela não aparecer na aba Actions, o `cron` é o suspeito, não o runner.
- **O badge fica "no status" até a primeira execução agendada.** Ele filtra `event=schedule` de
  propósito: um `workflow_dispatch` num branch qualquer não deve mexer no badge do README. O preço
  é uma janela de até um dia depois do merge em que o badge não tem o que mostrar.
- **O custo do job de push depois da mudança não foi medido no GitHub por esta tarefa** — o CI do
  próprio PR é a primeira medição, e é com ela que a #89 deve ser fechada.
- **Nada aqui mede o detector.** A 5.5 move execução; os números são todos da 5.2, da 5.3 e da 5.4.
- **O Gate 5 → 6 continua não passando** (AUC 0,895 na F-001 contra 0,95). O baseline registra a
  dívida; não a paga.
