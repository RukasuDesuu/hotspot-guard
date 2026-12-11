# Setup do zero e `make demo` (tarefa 6.3) — o que foi cronometrado

A DoD da #36 pede "setup do zero em < 10 min, testado em VM limpa" e um
`make demo` que "sobe tudo e roda a suíte"; o Gate 6 → done pede que um
avaliador externo clone, rode `make demo` e veja a suíte verde em < 15 min.
Esta tarefa entrega o `Makefile` e o caminho do README até ele, e mede o que
leva. **Ela não declara o Gate 6 medido** — isso é um PR próprio, como
`CONTRIBUTING.md` exige e como a 6.1 já fez com o Gate 5 → 6.

## 1. Medições

Neste container (4 vCPU, cache do `uv` quente para o `make setup`, proxy de
pacotes na frente):

| Passo | Tempo |
|---|---|
| `make setup` com `.venv` apagada, cache do `uv` quente | **3 s** |
| `uv sync` com `.venv` apagada **e cache vazio** (64 pacotes, 567 MB) | **2 s** |
| `make demo` inteiro (setup + 6 cenários + métricas + PDF) | **10 min 22 s**, saída **0** |
| `make demo-quick` (F-001 + N-001, 2 sementes) | **28 s** |
| `git clone --depth 1` + `make demo-quick` num diretório novo, sem `.venv` | **16 s**, saída 0, PDF no fim |

O segundo número é o que menos se transporta: 567 MB em 2 s são ~280 MB/s, que
é a rede de um datacenter com proxy cacheando, não a de uma casa. Numa VM
limpa de verdade, o download é que domina o setup — e ainda assim a conta do
Gate 6 fecha, porque o caminho crítico do `make demo` é a **suíte** (~10 min),
não a instalação.

Veredito do `make demo`: `2 tolerated, 0 new, 0 fixed`, com F-002, F-003,
F-004 e N-001 passando e F-001/F-005 tolerados pelo baseline. O PDF saiu com
462 kB.

A última linha é a que responde à pergunta da DoD: um clone de verdade, em
`/tmp`, sem venv, sem variável de ambiente e sem nenhum passo manual, chega ao
PDF. O arquivo saiu como `report-bd6fdec419f1-<timestamp>.pdf`, **sem o sufixo
`-dirty`** — o carimbo de proveniência da 6.1 reconhece a árvore limpa.

## 2. O que "verde" quer dizer no `make demo`

`make demo` passa `--known-failures suite/known-failures.yaml`. Sem isso, um
checkout **correto** sai com 1 hoje, porque a suíte reprova em dois critérios
medidos e abertos na #94 (a F-001 detecta em 54 min de mediana contra 45; a
F-005 não alarma). Um `make demo` que julgasse contra "nada falhou" diria a um
avaliador externo que o repositório está quebrado — que é exatamente o que o
baseline da 5.5 existe para evitar, e pela mesma razão que o badge afirma
"nenhuma regressão nova".

O alvo imprime isso **enquanto roda**, não só no README: quem digitou `make
demo` sem ler nada precisa ver a ressalva na própria saída. E `make suite`
continua disponível para o veredito sem baseline.

O `make demo-quick` reprova por outro motivo, de propósito: um critério de
frequência medido sobre menos sementes do que o cenário declara falha como
**não medido** (5.2). Ele existe para ver o caminho inteiro em meio minuto, e
por isso engole o código de saída — um `make` vermelho numa fumaça diria a
coisa errada.

## 3. O README e o Makefile não podem divergir

O README promete comandos e o Makefile os implementa; os dois envelhecem em
ritmos diferentes, e a primeira coisa que um avaliador encontra é um alvo que
não existe mais. `backend/tests/test_makefile_6_3.py` amarra os dois: todo
`make <alvo>` citado no README tem de existir no Makefile, o `demo` tem de
passar o baseline **e** mencionar a #94 na saída, o `demo` tem de gerar o
relatório com `--metrics-dir` (sem ele o PDF sai sem ROC nem atraso), e o
`suite` tem de continuar sem baseline.

Um teste a mais guarda o cabeçalho do README: ele não pode afirmar um gate que
ninguém mediu. A linha de status foi corrigida nesta tarefa — dizia "Fase 4 em
andamento" com o código das Fases 4 e 5 já na `main` — e passou a dizer o que
é verificável: o código das Fases 0 a 5 está na `main`, o último gate **medido**
continua sendo o Gate 3 → 4, e o que falta para os outros dois está na #94.

## 4. O que não foi verificado

- **Não foi testado numa VM limpa de verdade**, só num container onde o
  compilador, o Python e o `uv` já existiam. O que uma VM limpa acrescenta é a
  instalação do `uv` e do `g++`, que o alvo `tools` detecta e explica, mas não
  instala — instalar pacote de sistema por Makefile é mais invasivo do que um
  avaliador espera.
- **Nenhum passo do Wokwi está no `make demo`.** O demo roda a planta C++ do
  firmware nesta máquina (o driver de host da 5.2), que é o mesmo código, mas
  não é o ESP32 simulado. A orquestração do `wokwi-cli` de ponta a ponta
  continua sendo item aberto da #94.
- `make firmware` precisa do PlatformIO e **não** é chamado pelo `demo`: ele
  baixa toolchain, o que não cabe nos 15 min do gate.
