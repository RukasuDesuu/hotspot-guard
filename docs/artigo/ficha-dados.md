# Ficha de dados dos autores — parte pública

A ficha que vale na entrega é o `.docx` em `04 - Ficha de dados e checklist`, na
[pasta do Drive](https://drive.google.com/drive/folders/1LfMbF1rrXGRid7NW9YTXp93qu1QBiJoe).
Este arquivo guarda só a parte dela que pode ser versionada, para não se perder entre revisões: a
identificação do projeto, a autoria e o estado do checklist.

**O que não entra aqui, e não deve entrar:** CPF, celular e e-mail pessoal. Este repositório é
público. Esses três campos existem só na cópia do Drive, que é restrita ao grupo. Nome, afiliação e
autoria ficam, porque já são públicos no histórico de commits e na lista de contribuidores do
próprio repositório.

## 1. Identificação do projeto

| Campo | Preenchimento |
|---|---|
| Título do projeto | Gêmeo digital de um transformador de potência ONAN para detecção de falhas incipientes por CUSUM sobre o resíduo térmico |
| Grande área (CNPq) | Engenharias |
| Área | Engenharia Elétrica |
| Subárea | Sistemas Elétricos de Potência |
| Área secundária | Engenharia Elétrica — Eletrônica Industrial, Sistemas e Controles Eletrônicos |
| Evento / revista alvo | **a definir** — o edital do destino vence as regras de formato do modelo |
| Repositório | <https://github.com/RukasuDesuu/hotspot-guard> |

A ficha original traz, no campo de identificação, o título do projeto do ROV: é resíduo do modelo
que o grupo usa para todos os projetos, e tem de ser corrigido na cópia do Drive.

## 2. Autoria

A ordem abaixo é uma **proposta**, derivada do histórico do repositório; a ordem de autoria é
decisão do grupo e do orientador. O orientador é sempre o último autor.

| # | Autor | Nome de citação | ORCID | Lattes | GitHub | Commits na `main` |
|---|---|---|---|---|---|---|
| 1 | Lucas Camargo Ekroth | EKROTH, L. C. | 0009-0004-5589-7860 | [3250286243236473](https://busca-cv-lattes.cnpq.br/curriculo/3250286243236473) | `RukasuDesuu` | 13 |
| 2 | César Kerber | KERBER, C. | 0009-0002-3987-0575 | [8702615252166014](https://busca-cv-lattes.cnpq.br/curriculo/8702615252166014) | `Kerbec04` | 20 |
| 3 | Paulo Rangel | RANGEL, P. | 0009-0008-6492-0339 | [9284296094660951](https://busca-cv-lattes.cnpq.br/curriculo/9284296094660951) | `Polol8` | 5 |
| 4 | Valdeci Donizete Gonçalves | GONÇALVES, V. D. | 0009-0006-0188-4540 | [0152260110100348](http://lattes.cnpq.br/0152260110100348) | — | — |

Afiliação dos três alunos: Graduando em Engenharia de Controle e Automação, IFSP, Câmpus São José
dos Campos. Do orientador: Professor Titular, IFSP, Câmpus São José dos Campos.

Os nomes vieram do histórico de commits e podem estar abreviados: cada autor tem de confirmar o
nome completo e o nome de citação, que precisa ser idêntico no artigo, no ORCID e no Lattes.

A contagem de commits mede volume, não contribuição: o bootstrap do repositório, a definição do
modelo físico e a coordenação do trabalho não aparecem nela. Ela está aqui como evidência, não como
critério.

E-mail do orientador, conforme a ficha oficial: `valdecidgoncalves@ifsp.edu.br`.

### O que cada autor fez

Levantado do histórico da `main` em 2026-12-04, por arquivos tocados e por título de PR. É esta
tabela que alimenta a seção "Contribuição dos autores" do artigo.

| Autor | Trabalho |
|---|---|
| Lucas Camargo Ekroth | Bootstrap do repositório e da integração contínua; planta térmica IEC 60076-7 com RK4 de passo fixo no firmware; camada de sensores com ruído gaussiano e viés; perfil diário de carga embarcado em memória de programa; modelo do gêmeo no backend (`model.py`, LSODA); estimador de vida consumida por integração de V(θ_h); Gate 2 → 3; documentação de processo e de estado do projeto |
| César Kerber | Contrato de `POST /twin/step` e instrumentação (log JSON e `/metrics`); persistência do estado por sessão em SQLite; ligação do gêmeo ao passo e cálculo do resíduo; `GET /twin/state`; painel HTML embarcado; toda a identificação paramétrica (ensaio degrau + PRBS, mínimos quadrados TRF, limites físicos, covariância e IC, `POST /twin/identify`, qualificação ±10 %, bateria de 20 sementes do Gate 3 → 4 e intervalos simultâneos); banda de incerteza por Monte Carlo e CUSUM bilateral |
| Paulo Rangel | Cliente HTTP embarcado com tempo limite e repetição exponencial; buffer circular offline de 300 amostras e drenagem do backlog; harness do Gate 1 → 2 com 3 600 amostras, log Parquet, medição de deriva e tempo de ida e volta |
| Valdeci Donizete Gonçalves | Orientação técnica, revisão crítica e aprovação da versão final |

## 3. Estado do checklist da ficha

Nenhum item pode ser marcado ainda.

| Item | Estado em 2026-12-04 |
|---|---|
| 1. Artigo no template (15 a 25 páginas) | Em andamento — rascunho em [`artigo.md`](artigo.md) |
| 2. Grafia dos nomes conferida | Pendente — depende do nome de citação de cada aluno |
| 3. Figuras em alta resolução | Pendente — subpasta 02 vazia |
| 4. Vídeo de até 30 s | Pendente — subpasta 03 vazia |
| 5. ORCID e Lattes ativos | Pronto — ORCID e Lattes dos três informados; conferir se cada currículo está atualizado |
| 6. Dados pessoais completos | Pendente — só na cópia do Drive |

## 4. O que ainda falta, e de onde vem

| Falta | Onde se obtém |
|---|---|
| Confirmação do nome completo e do nome de citação | Cada autor; tem de ser igual no artigo, no ORCID e no Lattes |
| CPF, celular e e-mail institucional | Só na cópia do Drive — não versionar |
| Evento ou revista de destino | Decisão do grupo com o orientador; define formato e padrão de referências |
| Ordem de autoria | Decisão do grupo com o orientador |
| Resultados de detecção (F-001…F-005, N-001, ROC) | Fase 5 do plano, ainda não executada |
