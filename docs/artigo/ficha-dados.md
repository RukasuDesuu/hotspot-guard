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
| Título do projeto | Gêmeo digital de um transformador de potência para detecção de falhas incipientes por CUSUM sobre o resíduo térmico |
| Grande área (CNPq) | Engenharias |
| Área | Engenharia Elétrica |
| Subárea | Sistemas Elétricos de Potência |
| Área secundária | Engenharia Elétrica — Eletrônica Industrial, Sistemas e Controles Eletrônicos |
| Evento / revista alvo | **a definir** — o edital do destino vence as regras de formato do modelo |
| Repositório | <https://github.com/RukasuDesuu/hotspot-guard> |

A ficha original traz, no campo de identificação, o título do projeto do ROV: é resíduo do modelo
que o grupo usa para todos os projetos, e tem de ser corrigido na cópia do Drive.

## 2. Autoria

A ordem de autoria foi definida pelo grupo em 2026-12-04. O orientador é o último autor.

| # | Autor | Nome de citação | ORCID | Lattes | GitHub | Commits na `main` |
|---|---|---|---|---|---|---|
| 1 | Paulo Ricardo Rotband Rangel | RANGEL, P. R. R. | 0009-0008-6492-0339 | [9284296094660951](https://busca-cv-lattes.cnpq.br/curriculo/9284296094660951) | `Polol8` | 5 |
| 2 | Lucas Camargo Ekroth | EKROTH, L. C. | 0009-0004-5589-7860 | [3250286243236473](https://busca-cv-lattes.cnpq.br/curriculo/3250286243236473) | `RukasuDesuu` | 16 |
| 3 | César Henrique Almeida Kerber | KERBER, C. H. A. | 0009-0002-3987-0575 | [8702615252166014](https://busca-cv-lattes.cnpq.br/curriculo/8702615252166014) | `Kerbec04` | 20 |
| 4 | Valdeci Donizete Gonçalves | GONÇALVES, V. D. | 0009-0006-0188-4540 | [0152260110100348](http://lattes.cnpq.br/0152260110100348) | — | — |

Afiliação dos três alunos: Graduando em Engenharia de Controle e Automação, IFSP, Câmpus São José
dos Campos. Do orientador: Professor Titular, IFSP, Câmpus São José dos Campos.

Os nomes completos e os nomes de citação foram confirmados pelos autores em 2026-12-04, na ficha
oficial; a grafia aqui tem de continuar idêntica à do artigo, à do ORCID e à do Lattes.

A contagem de commits mede volume, não contribuição: o bootstrap do repositório, a definição do
modelo físico e a coordenação do trabalho não aparecem nela. Ela está aqui como evidência do que
cada um fez, e não como critério de ordem — a ordem é a que o grupo definiu.

E-mail institucional do orientador, que a ficha oficial pede para o autor correspondente e que já é
público na página do câmpus: `valdecidgoncalves@ifsp.edu.br`. O e-mail *pessoal* de qualquer autor,
como os outros dados de contato, fica só na cópia do Drive.

### O que cada autor fez

Levantado do histórico da `main` em 2026-12-09 (`200a595`), por arquivos tocados e por título de PR. É esta
tabela que alimenta a seção "Contribuição dos autores" do artigo.

| Autor | Trabalho |
|---|---|
| Paulo Ricardo Rotband Rangel | Cliente HTTP embarcado com tempo limite e repetição exponencial; buffer circular offline de 300 amostras e drenagem do backlog; harness do Gate 1 → 2 com 3 600 amostras, log Parquet, medição de deriva e tempo de ida e volta |
| Lucas Camargo Ekroth | Bootstrap do repositório e da integração contínua; planta térmica IEC 60076-7 com RK4 de passo fixo no firmware; camada de sensores com ruído gaussiano e viés; perfil diário de carga embarcado em memória de programa; modelo do gêmeo no backend (`model.py`, LSODA); estimador de vida consumida por integração de V(θ_h); Gate 2 → 3; máquina de estados de alarme com histerese e calibração do limiar do CUSUM (`alarm.py`, [`validation/alarm-4-3.md`](../validation/alarm-4-3.md)); árvore de decisão da hipótese de falha e calibração dos seus limiares (`diagnose.py`, [`validation/diagnosis-4-4.md`](../validation/diagnosis-4-4.md)); injeção de falhas autenticada no painel do firmware (`POST /fault/inject`); documentação de processo e de estado do projeto |
| César Henrique Almeida Kerber | Contrato de `POST /twin/step` e instrumentação (log JSON e `/metrics`); persistência do estado por sessão em SQLite; ligação do gêmeo ao passo e cálculo do resíduo; `GET /twin/state`; painel HTML embarcado; toda a identificação paramétrica (ensaio degrau + PRBS, mínimos quadrados TRF, limites físicos, covariância e IC, `POST /twin/identify`, qualificação ±10 %, bateria de 20 sementes do Gate 3 → 4 e intervalos simultâneos); banda de incerteza por Monte Carlo e CUSUM bilateral |
| Valdeci Donizete Gonçalves | Orientação técnica, revisão crítica e aprovação da versão final |

## 3. Estado do checklist da ficha

Três dos seis itens já estão fechados; os outros três dependem de material que ainda não existe.

| Item | Estado em 2026-12-09 |
|---|---|
| 1. Artigo no template (15 a 25 páginas) | Em andamento — rascunho em [`artigo.md`](artigo.md) |
| 2. Grafia dos nomes conferida | Pronto — nome completo e nome de citação confirmados pelos três |
| 3. Figuras em alta resolução | Pronto — as quatro figuras do artigo estão na subpasta 02, em 300 dpi |
| 4. Vídeo de até 30 s | Pronto — `hotspot-guard-demo-30s.mp4` na subpasta 03 |
| 5. ORCID e Lattes ativos | Pronto — ORCID e Lattes dos três informados; conferir se cada currículo está atualizado |
| 6. Dados pessoais completos | Pronto — preenchidos na ficha do Drive; fora deste repositório |

## 4. O que ainda falta, e de onde vem

| Falta | Onde se obtém |
|---|---|
| Evento ou revista de destino | Decisão do grupo com o orientador; define formato e padrão de referências |
| E-mail institucional dos três alunos | Com cada um; é o que falta nas notas de rodapé da versão identificada |
| Agradecimentos, se houver | Decisão do grupo; o modelo os deixa opcionais |
| Conferir no IEEE Xplore a ordem dos autores de Radakovic (2025) e Souza (2024) | Comentário na lista de referências |

O texto, as quatro figuras, o abstract e as equações numeradas estão fechados; o que resta na lista
acima não depende de escrita.
