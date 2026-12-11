# Contribuindo

Este documento descreve **como o trabalho entra na `main`**. O que construir está em
[`docs/spec-twin-transformador.md`](docs/spec-twin-transformador.md); como construir, em
[`docs/plano-twin-transformador.md`](docs/plano-twin-transformador.md).

## Resumo

```bash
gh issue develop 12 --name feat/12-nome-curto --base main --checkout   # branch a partir da issue
# ... trabalha, commita ...
git fetch origin && git rebase origin/main                             # antes de abrir o PR
git push --force-with-lease
gh pr create --fill
```

Merge é **squash**, feito pelo GitHub. Merge commit e rebase-merge estão desligados no repo.

## Branches

Uma issue, uma branch, um PR. Nome no formato `<tipo>/<nº da issue>-<slug>`:

| Tipo | Quando |
|---|---|
| `feat/` | funcionalidade nova (a maioria das tarefas do WBS) |
| `fix/` | correção de comportamento errado |
| `test/` | trabalho cujo entregável é teste (ex.: `test/7-integration-3600-samples`) |
| `docs/` | documentação |
| `chore/` | build, dependências, limpeza |
| `ci/` | workflows do GitHub Actions |

Crie a branch com `gh issue develop <nº>` em vez de `git checkout -b`. O comando registra o vínculo
branch ↔ issue no GitHub, e com isso o PR fecha a issue no merge e o cartão anda sozinho no
[Project](https://github.com/users/RukasuDesuu/projects/1). O número no nome não é decoração: é o que
sustenta esse vínculo.

**Sempre parta da `main`.** Não crie branch a partir de outra branch de feature — o squash reescreve
o commit da base no merge, e a branch derivada passa a carregar mudanças que já estão na `main` com
outro hash, o que produz conflitos artificiais.

## Rebase

### Por que rebase e não merge

A `main` exige que a branch esteja **atualizada com a main** antes do merge
(`strict_required_status_checks_policy`), para que o CI que aprovou o PR seja o CI do código que de
fato vai entrar. Como merge commit está desligado, a única forma de atualizar é rebase.

O efeito colateral bom: o histórico da `main` fica linear, um commit por PR, cada um vinculado a uma
issue. Dá para ler `git log` como a lista de tarefas concluídas.

### Como

```bash
git fetch origin
git rebase origin/main
```

Se houver conflito, o rebase para no commit problemático:

```bash
# edite os arquivos em conflito, depois:
git add <arquivos>
git rebase --continue

# para desistir e voltar ao estado anterior ao rebase:
git rebase --abort
```

Depois de um rebase, a sua branch foi reescrita e diverge do remoto. Publique com:

```bash
git push --force-with-lease
```

**Use `--force-with-lease`, nunca `--force`.** A diferença importa quando alguém mais empurrou algo
para a sua branch: `--force` sobrescreve o trabalho da outra pessoa em silêncio; `--force-with-lease`
recusa o push e avisa. Force-push na sua própria branch de feature é normal e esperado — na `main` é
bloqueado pelo ruleset (`non_fast_forward`).

### Configuração recomendada

```bash
git config pull.rebase true          # git pull passa a rebasear em vez de criar merge commit
git config rebase.autoStash true     # guarda e devolve trabalho não commitado durante o rebase
```

### O que nunca rebasear

Não rebaseie a `main` nem qualquer branch que outra pessoa já tenha usado como base. Rebase reescreve
hashes; fazer isso em histórico compartilhado obriga todo mundo a consertar o clone na mão.

## Commits

Mensagem no imperativo, em português, explicando **por quê** quando o motivo não for óbvio pelo diff:

```
Adiciona RK4 de passo fixo na planta térmica

dt = 1 s escolhido após verificar |λ_max·dt| = 0.41 < 2 para os
parâmetros nominais — margem suficiente sem custo de CPU no ESP32.

Refs #1
```

Commits intermediários na sua branch podem ser bagunçados: o squash junta tudo num só no merge. O que
precisa estar bem escrito é o **título do PR**, porque é ele que vira a mensagem do commit na `main`.

## Pull requests

Abra o PR contra a `main`. Para o merge liberar, o ruleset **main protegida** exige:

| Regra | O que significa |
|---|---|
| 1 aprovação | Alguém além de quem escreveu precisa ler |
| `backend (3.11)`, `backend (3.12)`, `firmware` verdes | Os três jobs do CI |
| Branch atualizada com a `main` | Rebase, conforme acima |
| Threads de review resolvidas | Nenhum comentário aberto |
| Review descartada em novo push | Push depois da aprovação exige nova aprovação |

Use `Closes #<nº>` no corpo do PR para a issue fechar junto com o merge. A branch é apagada
automaticamente; localmente, limpe com `git fetch --prune`.

Se o PR ficar pronto mas faltar CI, `gh pr merge --auto --squash` agenda o merge para quando os
checks passarem.

As baterias de minutos (`pytest -m slow`: a bateria do Gate 3 → 4, o Monte Carlo de 40 sementes dos
intervalos de 95 % em `test_identify.py` e o fuzzing de σ da 5.4) e a suíte de sistema **não** rodam
nos três jobs de push desde a tarefa 5.5 — rodam em `suite-nightly.yml`. Desde a revisão do #115 as
baterias também disparam em `pull_request`, quando o PR toca os arquivos que elas medem
(identificação, planta, sensores, detector, cenários), então o Gate 3 → 4 não depende mais de alguém
lembrar. Para rodar a suíte inteira num branch, use a aba **Actions → Suite (nightly) → Run
workflow**. O badge da suíte no README só lê as execuções agendadas, então nem o dispatch nem o
disparo por PR mexem nele.

## Definition of Done

Vale para todo PR ([plano](docs/plano-twin-transformador.md) §7):

1. `ruff` e `clang-format` passam; `mypy --strict` limpo no backend.
2. Cobertura ≥ 80 % nas linhas novas.
3. Comentário explica o **porquê**, não o quê.
4. CI verde.
5. Mudança em contrato de API → bump de versão + entrada no `CHANGELOG.md`.
6. Nenhum `TODO`/`FIXME` sem issue vinculada.

Além disso ([plano](docs/plano-twin-transformador.md) §8): se algo quebrou e não havia log ou métrica
que mostrasse o problema, adicione a instrumentação **antes** de consertar.

## Fases e gates

O trabalho é organizado em fases (milestones), cada uma fechada por um **gate**: um critério objetivo
e mensurável, descrito na descrição do milestone. Uma fase não abre antes de o gate anterior passar.

**Não altere um critério de gate no mesmo PR que implementa a funcionalidade que ele mede.** Quando um
gate não passa, existem dois caminhos — consertar o sistema ou afrouxar o critério — e o segundo é
mais barato e some no diff. Se o critério realmente estiver errado, isso é um PR separado, com a
justificativa técnica no corpo, revisado por si só.

Isso vale em especial para: os limiares `k` e `h` do CUSUM, as tolerâncias dos testes estatísticos
(KS, IC 95 %), o `dt` da integração e o limite de condicionamento `cond(J^T J)`.

## Ambiente local

Setup de backend e firmware está no [README](README.md). Testes com ruído usam
`np.random.default_rng(seed)` com seed explícita — nunca RNG global, para que uma falha seja
reproduzível.
