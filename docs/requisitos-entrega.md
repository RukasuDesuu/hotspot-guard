# Requisitos de entrega

O entregável final do projeto não é o repositório: é a pasta do Drive
[**Projeto2 - Gêmeo digital de transformador**](https://drive.google.com/drive/folders/1LfMbF1rrXGRid7NW9YTXp93qu1QBiJoe),
do grupo de pesquisa do Prof. Valdeci Donizete Gonçalves (IFSP-SJC). O repositório é o
trabalho que sustenta o artigo; o artigo é o que será submetido.

Este documento é a leitura dos requisitos feita em **2026-12-04** a partir dos dois arquivos
que a pasta continha nessa data. As regras de formatação de um edital mudam a cada edição, e a
própria ficha pede que se confira o edital do evento ou da revista de destino — quando houver
divergência, **o edital vence este documento**, e este documento é que deve ser corrigido.

O rascunho do artigo e as regras de formato estão em [`artigo/`](artigo/) — veja
[`artigo/README.md`](artigo/README.md) para o fluxo de conversão para o `.docx` do modelo.

## O que a pasta do Drive espera

A pasta tem quatro subpastas. Em 2026-12-04, duas estavam vazias:

| Subpasta | Conteúdo esperado | Estado em 2026-12-04 |
|---|---|---|
| `01 - Template com identificação` | o artigo preenchido | contém só o modelo em branco, `Modelo_Artigo_Tecnico-Cientifico_IFSP-SJC.docx` |
| `02 - Fotos e figuras de alta resolução` | cada figura do artigo, solta, em alta resolução | vazia |
| `03 - Vídeo curto (até 30s) - anexos e apêndices` | o vídeo de apresentação e os apêndices | vazia |
| `04 - Ficha de dados e checklist` | a ficha preenchida | contém a ficha, com só o bloco do orientador preenchido |

A ficha é também o checklist de conferência: é ela que o professor usa para aceitar a entrega.

## 1. Artigo (subpasta 01)

1. **Extensão:** 15 a 25 páginas, incluindo as referências, no template oficial. A distribuição
   sugerida pelo modelo é 1–2 páginas de cabeçalho e resumo, 2–3 de introdução, 0,5 de objetivos,
   3–4 de fundamentação, 5–8 de materiais e métodos, 3–5 de resultados, 1 de conclusão, 0,5 de
   contribuições e declarações, 1–2 de referências.
2. **Formatação:** A4, margens 2,5 cm; corpo em Times New Roman 11 ou 12, justificado, espaçamento
   1,15 a 1,5; título em 12, negrito, centralizado, maiúsculas; seções numeradas (1, 1.1, 1.1.1)
   em negrito; identificação dos autores em Times New Roman 10.
3. **Estrutura obrigatória, nesta ordem:** título (até três linhas, dizendo o que foi feito e
   como) → autores com ORCID em nota de rodapé → área do conhecimento CNPq (grande área
   Engenharias, área Engenharia Elétrica, subárea Sistemas Elétricos de Potência) → resumo → palavras-chave → título em
   inglês, abstract e keywords → destaques → 1 Introdução → 2 Objetivos → 3 Fundamentação teórica →
   4 Materiais e Métodos → 5 Resultados e Discussão → 6 Conclusão → Contribuição dos autores →
   Declarações finais → Referências.
4. **Resumo:** um único parágrafo de 150 a 250 palavras, sem citações, figuras ou equações, na
   ordem contexto → problema → objetivo → método → resultado principal **com número** → conclusão.
   De 3 a 6 palavras-chave, em minúsculas, separadas por ponto e vírgula, sem repetir palavras do
   título. O abstract e as keywords são tradução fiel, escritos por último.
5. **Destaques:** de 3 a 5 frases de até 85 caracteres, cada uma com uma contribuição ou resultado.
6. **Objetivos:** um objetivo geral em uma frase com verbo no infinitivo e de 3 a 6 objetivos
   específicos mensuráveis. **Cada objetivo específico precisa ter um resultado correspondente na
   Seção 5** — este é o requisito que amarra o artigo ao que o repositório mediu.
7. **Fundamentação:** só a teoria usada na Seção 4, em subseções na ordem dos subsistemas, com as
   equações que serão usadas e cada variável explicada com sua unidade; fecha com 3 a 5 trabalhos
   relacionados e o que este faz de diferente.
8. **Materiais e Métodos:** a maior seção, dividida por subsistema, cada uma no encadeamento
   requisito → decisão de projeto → cálculo → como foi construído → figura. Escrita no passado e na
   voz passiva. Sem resultados: aqui só entra *como* o ensaio foi feito, com local, instrumentos e
   número de repetições. Código completo vai em apêndice ou no repositório, nunca no corpo.
9. **Resultados e Discussão:** na mesma ordem dos ensaios descritos na Seção 4, cada um no
   encadeamento dado → o que mostra, com números → por quê → comparação com o requisito ou com a
   literatura. O que não funcionou entra também, com a causa provável. Gráfico para dado no tempo,
   tabela para valor pontual, nunca o mesmo dado nos dois.
10. **Figuras, tabelas e equações:** numeradas, com legenda e fonte, citadas no texto antes de
    aparecerem; imagens com no mínimo 300 dpi; equações centralizadas e numeradas à direita, com
    unidades do SI. Números com vírgula decimal e espaço como separador de milhar.
11. **Referências:** mínimo de 10, ABNT NBR 6023 com citações pela NBR 10520 — ou IEEE, com citação
    numérica, se a revista exigir. Pelo menos metade de livros e artigos de periódico dos últimos
    10 anos. Normas e datasheets contam, e a IEC 60076-7 é citação obrigatória aqui. Toda referência
    citada no texto e toda citação na lista.
12. **Contribuição dos autores:** papéis da taxonomia CRediT por autor, mais uma frase do que cada
    um executou. Todo autor precisa de pelo menos um papel.
13. **Declarações finais:** conflito de interesses, disponibilidade dos dados — onde o link do
    repositório entra — e a declaração sobre uso de ferramentas de IA generativa. Esta última não é
    opcional para este projeto: parte do código foi escrita com assistência de IA, e a declaração
    tem de dizer a ferramenta e a finalidade.
14. **Versão de submissão às cegas:** sem nomes, sem instituição, sem câmpus e sem pessoas citadas
    no texto. Os nomes voltam só na versão final aprovada.
15. **Limpeza do template:** todos os blocos "O que escrever" e todos os exemplos do projeto ROV
    apagados, e nenhum colchete `[ ]` sem preencher. O modelo foi escrito em cima de um projeto de
    veículo subaquático; um número do exemplo que sobre no texto é um erro factual.

## 2. Figuras (subpasta 02)

16. Toda imagem, gráfico e foto usada no artigo salva **também** solta nesta subpasta, em alta
    resolução (≥ 300 dpi).

## 3. Vídeo e apêndices (subpasta 03)

17. Um vídeo de apresentação do projeto de **no máximo 30 segundos**.

    Atenção: a [spec](spec-twin-transformador.md) §10 e a Fase 6 do
    [plano](plano-twin-transformador.md) pedem um vídeo demo de **3 minutos** com link no README.
    São dois artefatos distintos e nenhum substitui o outro — o de 3 min documenta o projeto para
    quem clona o repositório, o de 30 s é material de submissão.

## 4. Ficha de dados (subpasta 04)

18. Um bloco preenchido por aluno, com nome completo sem abreviações, primeiro nome para o sistema
    de submissão, último sobrenome / nome de citação, como o nome aparece no artigo, CPF, e-mail,
    celular com DDD, afiliação como estudante, ORCID de 16 dígitos e link do Lattes atualizado.
19. A grafia dos nomes no artigo tem de ser idêntica à da ficha, e idêntica à do ORCID e do Lattes.
20. O campo de identificação do projeto na ficha ainda traz o título do projeto ROV, resíduo do
    modelo: tem de ser corrigido para o título deste trabalho.
21. Os seis itens do checklist da Seção 4 da ficha marcados antes de avisar o professor.

## Como o repositório atende a isso

O conteúdo técnico das Seções 3, 4 e 5 já está medido e versionado:

| Seção do artigo | Onde está no repositório |
|---|---|
| 3 Fundamentação | modelo IEC 60076-7 em [`spec`](spec-twin-transformador.md) §4; CUSUM de Page em §8; lei de Arrhenius/Montsinger |
| 4 Materiais e Métodos | planta RK4 no `firmware/`; twin LSODA em `backend/src/twin/model.py`; identificação por mínimos quadrados em `identify.py`; ensaio degrau + PRBS em `trial_signal.cpp`; injeção de falhas em `POST /fault/inject` no painel do firmware; detector em `detect.py`; alarme em `alarm.py`; hipótese de falha em `diagnose.py` |
| 4.9 Procedimento dos ensaios | bateria de 20 seeds em `backend/tests/test_gate_3_4.py`; constantes do detector em [`validation/cusum-4-2.md`](validation/cusum-4-2.md); calibração de h = 12 e da histerese em [`validation/alarm-4-3.md`](validation/alarm-4-3.md); árvore da hipótese e acerto medido em [`validation/diagnosis-4-4.md`](validation/diagnosis-4-4.md) |
| 5 Resultados — identificação | medição aprovada do Gate 3 → 4 em [`CLAUDE.md`](../CLAUDE.md) (PR #84, `0ef064a`): 20/20 dentro dos ICs simultâneos de 95 %, cond(JᵀJ) entre 3,79e6 e 4,38e6, RMS de 0,296 a 0,305 K contra os 0,3 K injetados. [`validation/gate-3-4.md`](validation/gate-3-4.md) guarda a revisão de protocolo e a medição reprovada de 17/20 nos ICs marginais |
| Declarações | link do repositório como disponibilidade dos dados |

O que **ainda não existe** e o artigo vai cobrar é a Fase 5: F-001…F-005 detectadas dentro do
tempo especificado, a taxa de falso alarme de N-001 e a curva ROC ([spec](spec-twin-transformador.md)
§9 e §12). Sem esses números a Seção 5 fica sem os resultados de detecção, que são a tese do
trabalho. O relatório automático por run da Fase 6 (6.1) é o que produz a maior parte deles de uma
vez, e por isso vale como insumo do artigo, não só como entregável do repositório.
