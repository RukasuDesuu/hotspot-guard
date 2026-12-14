# Artigo técnico-científico

Esta pasta é onde o artigo do entregável é escrito. Os requisitos que ele tem de cumprir estão em
[`../requisitos-entrega.md`](../requisitos-entrega.md); aqui está o rascunho e as regras de formato.

## Por que o rascunho é Markdown e não `.docx`

O formato que vale na entrega é o `.docx` do modelo oficial, em
`01 - Template com identificação` na
[pasta do Drive](https://drive.google.com/drive/folders/1LfMbF1rrXGRid7NW9YTXp93qu1QBiJoe).
Esse arquivo não é versionado aqui: é um binário de ~1,1 MB cujo diff é ilegível, e a cópia do
Drive é a autoritativa — uma cópia no repositório viraria uma segunda verdade na primeira vez que o
professor atualizar o modelo.

O que está versionado é o texto, em [`artigo.md`](artigo.md), que segue a estrutura, a ordem das
seções e a numeração do modelo. A conversão para o `.docx` é o último passo, quando o conteúdo
estiver fechado:

```bash
python3 docs/artigo/converter.py docs/artigo/artigo.md artigo.docx \
  --reference-doc Modelo_Artigo_Tecnico-Cientifico_IFSP-SJC.docx
```

O `converter.py` chama o pandoc e corrige três coisas do modelo que não saem dele: centraliza o
título do artigo sem centralizar os demais títulos de nível 1, põe nas tabelas o fio de cima, o fio
sob o cabeçalho e o de baixo, e alinha a lista de referências à esquerda (ABNT NBR 6023). Ele
também estica as tabelas até a largura útil da página: o pandoc fixa a grade em 7 920 twips, a
largura que ele supõe para o texto, e quem honra a grade em vez da marca de 100 % deixa a tabela
estreita e quebra palavra ao meio.

O `-f markdown-implicit_figures` que ele passa não é enfeite: sem ele o pandoc repete o texto
alternativo de cada imagem como uma segunda legenda, abaixo da figura.

A largura de cada coluna vem do número de traços da linha separadora da tabela no `.md`, em
proporção: uma coluna mais estreita que a sua maior palavra quebra a palavra ao meio, e é por isso
que as separadoras não são `|---|---|`. Conte uns dois caracteres de folga por lado, para o recuo
da célula, e mais um terço para o que estiver em fonte monoespaçada.

A `--reference-doc` leva os estilos do modelo para a saída. Ainda assim, confira à mão no Word o
que nem o pandoc nem o script garantem: a numeração das equações à direita, o rodapé com o número
da página (é um campo, e nenhuma API o insere) e a contagem de páginas.

A versão identificada sai da às cegas por [`identificar.py`](identificar.py), que troca a
assinatura pelos nomes, escreve as notas de rodapé de identificação e devolve o endereço do
repositório na declaração de disponibilidade dos dados. O e-mail institucional dos alunos não é
versionado: vem em `--contatos <arquivo>`, uma linha `Autor 1=email` por autor, da ficha oficial na
pasta 04 do Drive. Sem o arquivo, o e-mail sai como lacuna visível.

## Regras de formato do modelo

| Elemento | Formato |
|---|---|
| Papel e margens | A4; margens de 2,5 cm |
| Corpo | Times New Roman 11 ou 12; justificado; espaçamento 1,15 a 1,5 |
| Título | Times New Roman 12, negrito, centralizado, maiúsculas |
| Identificação dos autores | Times New Roman 10, justificado, em nota de rodapé |
| Seções | Numeradas (1, 1.1, 1.1.1), negrito |
| Figuras e tabelas | Numeradas, com legenda e fonte, citadas no texto antes de aparecerem; ≥ 300 dpi |
| Equações | Centralizadas, numeradas à direita |
| Números | Vírgula decimal, espaço como separador de milhar, unidades do SI |
| Referências | ABNT NBR 6023; citações pela NBR 10520 |

Distribuição de páginas sugerida pelo modelo, sobre o total de 15 a 25:

| Seção | Páginas |
|---|---|
| Cabeçalho, resumo, abstract e destaques | 1 a 2 |
| 1 Introdução | 2 a 3 |
| 2 Objetivos | 0,5 |
| 3 Fundamentação teórica | 3 a 4 |
| 4 Materiais e Métodos | 5 a 8 |
| 5 Resultados e Discussão | 3 a 5 |
| 6 Conclusão | 1 |
| Contribuição dos autores e declarações | 0,5 |
| Referências | 1 a 2 |

**O edital do evento ou da revista de destino vence estas regras.** O modelo diz isso
explicitamente, porque as regras mudam a cada edição.

## Figuras

| Figura | Arquivo | Origem |
|---|---|---|
| 1 – Diagrama de blocos | `figuras/figura-1-diagrama-blocos.png` | desenhada por `figuras/figura-1-diagrama-blocos.py` |
| 2 – Atraso de detecção | `../validation/metrics-5-3/detection-delay.png` | saída da medição da tarefa 5.3 |
| 3 – Curvas ROC | `../validation/metrics-5-3/roc.png` | saída da medição da tarefa 5.3 |

As três saem em 300 dpi, que é o mínimo do modelo, e são também os arquivos que vão soltos para a
pasta `02 - Fotos e figuras de alta resolução` do entregável.

A Figura 1 é gerada por script, e não desenhada à mão, porque cada caixa dela nomeia um módulo do
repositório: quando um módulo muda, o diff do script mostra o que a figura passou a afirmar.
Regerar:

```bash
cd docs/artigo/figuras && python3 figura-1-diagrama-blocos.py figura-1-diagrama-blocos.png
```

As Figuras 2 e 3 não são copiadas para cá de propósito: elas são a saída direta de
`suite/run_suite.py --metrics-dir`, e uma cópia viraria uma segunda verdade na primeira vez que a
medição for refeita. O `.md` as referencia pelo caminho de `docs/validation/`. Por virem da
ferramenta de medição, os eixos delas trazem ponto decimal e um título embutido; a legenda abaixo
de cada uma, no artigo, é que carrega o número e o título em português.

A largura de cada figura é fixada no próprio `.md` (`{width=...}`), porque sem isso o pandoc as
insere no tamanho nativo e o artigo estoura o limite de 25 páginas.

## Dados dos autores

A parte versionável da ficha de dados — identificação do projeto, autoria e estado do checklist —
está em [`ficha-dados.md`](ficha-dados.md). CPF, celular e e-mail pessoal **não** entram neste
repositório, que é público: existem só na cópia do Drive.

## Como editar

- Um parágrafo por bloco, com as linhas quebradas em torno de 100 colunas: o diff fica legível e
  o comentário de revisão aponta uma linha curta o bastante para localizar a frase. Não insira
  quebra de linha com valor semântico — a quebra é só de largura.
- `[ ]` marca lacuna. Nenhum colchete pode sobrar no `.docx` final.
- Todo número que entra no texto vem de um arquivo do repositório, citado no comentário
  `<!-- fonte: ... -->` ao lado. Se o número mudar no repositório, o comentário diz onde conferir.
- Na versão de submissão às cegas, os nomes dos autores, a instituição e o câmpus saem. O rascunho
  já é escrito assim: usa "Autor 1", "Autor 2" e não cita o IFSP no corpo.
