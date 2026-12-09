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
pandoc docs/artigo/artigo.md -o artigo.docx --reference-doc=Modelo_Artigo_Tecnico-Cientifico_IFSP-SJC.docx
```

A `--reference-doc` leva os estilos do modelo para a saída. Ainda assim, confira à mão no Word o
que o pandoc não garante: numeração das equações, legendas, notas de rodapé dos autores e a
contagem de páginas.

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
