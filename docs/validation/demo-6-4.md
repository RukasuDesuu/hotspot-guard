# Vídeo demo de 3 minutos (tarefa 6.4) — roteiro, medições e limitações

Artefato da [issue #37](https://github.com/RukasuDesuu/hotspot-guard/issues/37) (WBS 6.4,
entregável da spec §10): [`docs/demo/hotspot-guard-demo.mp4`](../demo/hotspot-guard-demo.mp4).
Gerado por `make demo-video` (código em `backend/src/twin/demo_video.py` e
`backend/src/twin/demo_capture.py`, palco em [`docs/demo/stage/`](../demo/stage/)).

## 1. Especificação do vídeo

| Propriedade | Valor medido (`ffprobe`) |
|---|---|
| Arquivo | `docs/demo/hotspot-guard-demo.mp4` |
| Duração | `03:12` (192 s, 11 520 quadros) |
| Resolução / FPS | `1920 × 1080`, 60 fps constantes; capturado a `3840 × 2160` e reduzido (Lanczos) |
| Codec | H.264 High, nível 4.2 (`libx264`, CRF 16, `preset veryslow`, `aq-mode=3:deblock=-1,-1`) |
| Cor | `yuv420p`, BT.709, faixa limitada; `moov` no início (`+faststart`) |
| Áudio | narração em pt-BR gravada por voz humana, AAC-LC mono 48 kHz, 128 kbit/s nominais, normalizada a −16 LUFS (medido: −16,1 LUFS integrados, LRA 6,5 LU) |
| Tamanho | `16,78 MiB` (17 599 484 bytes) |
| Código gravado | commit `dcb4da7` (planta, backend e página do painel); o gerador entra no commit seguinte |

O primeiro corte (commits `8d437f3` e `dcb4da7`) era `1280 × 720`, 15 fps, ~228 kbit/s em
`libopenh264` Constrained Baseline: texto mole e o vermelho do card crítico borrado. O script que o
produziu não foi commitado, então este vídeo não é uma recodificação dele — é uma gravação nova,
com o gerador no repositório.

## 2. Como foi gravado

Três etapas, para que o vídeo possa ser refeito sem reexecutar o cenário (`record`, depois
`capture`, `narrate` e `encode`):

1. **Gravação** (`twin.demo_video.record`, ~10 s).
   - **Planta:** o C++ do firmware compilado no host (`twin.host_plant`, o mesmo de `make demo`):
     `plant.cpp`, `load_profile.cpp` e a tabela `effect_of` de `fault_inject.h`, via
     `plant_trajectory 298.15 --fault 154800.0 151200.0 1.4 1.0 1.0 0.0 1.0`. Ruído gaussiano
     σ = 0,3 K por canal, `seed = 7`, fixada antes da gravação (a mesma do primeiro corte).
   - **Backend:** `twin.api:app` real num uvicorn local, recebendo por HTTP **todas** as
     2 581 amostras de t = 0 a 43 h, uma a cada 60 s de planta, que é a cadência do firmware.
     Decimar zeraria o CUSUM (`CUSUM_RESET_GAP_S`). `GET /health` e `GET /twin/state` foram
     lidos no mesmo servidor, em t = 40,50 h.
   - **Sessão:** ativada por `suite_run.activate_nominal_fit`, o caminho da suíte de sistema.
     `POST /twin/identify` precisa das rotas `/trial` do ESP32, que uma gravação no host não
     tem. A gravação recusa rodar com qualquer `TWIN_*` no ambiente (exceto `TWIN_LOG_LEVEL`):
     o vídeo mostra o detector com os valores do repositório (k = 0,5, h = 12, 2h = 24).
2. **Captura** (`twin.demo_capture`).
   - **Painel:** a página de `firmware/src/dashboard_view.cpp`, extraída byte a byte, **sem
     alteração** de HTML, CSS ou JS, em Chromium headless com tema escuro e locale pt-BR.
     Chart.js 4.4.1 vem do tarball do npm, conferido pela integridade publicada, no lugar do CDN
     (a mesma troca de `firmware/tools/panel_latency.mjs`).
   - **Relógio:** o gravador segura o timer de 750 ms em que o laço de polling da página dorme e
     o solta uma vez por amostra gravada. Cada soltura é um `poll()` real da página — fetch,
     card, gráficos — e o quadro seguinte sai determinístico. Na bancada a página pergunta a
     cada 0,75 s contra uma amostra por segundo, então também lá vê todas as amostras.
   - **`/data`:** um espelho de `dashboard_format_data` alimentado pelas respostas gravadas,
     com `sent_ok`, o histograma de RTT (baldes de 5 ms, `RttHistogram` de `twin_wire.cpp`) e
     `backlog = 0`. O gerador extrai do C++ o conjunto de chaves do formatador e falha se o
     espelho divergir dele.
   - **Palco:** slides e painel lateral desenhados por `docs/demo/stage/` a partir da gravação.
     Todo número na tela é campo de `recording.json` ou citação de um arquivo do repositório.
     Cada quadro é função pura do instante; só os quadros que mudam viram screenshot.
3. **Narração** (`twin.demo_video.narration` + `twin.demo_capture.narrate --voice-dir`, ~1 s).
   - **Voz:** gravada por uma pessoa, uma tomada por fala, em
     [`docs/demo/voice/`](../demo/voice/) (`fala01.flac` … `fala12.flac`, FLAC sem perda,
     48 kHz mono, 4,8 MiB no total), com microfone USB em ambiente doméstico.
   - **Limpeza:** cada tomada passa por passa-altas em 80 Hz e redução de ruído por FFT contra o
     piso medido de −47 dBFS (que cai para ~−51 dBFS), e o silêncio das pontas é cortado a
     −40 dBFS. O encode normaliza a trilha inteira, como antes.
   - **Texto:** escrito para o ouvido, com os números lidos da gravação, como nos slides: os
     atrasos, o h e o 2h, o CUSUM em 43 h, a vida consumida, as amostras.
   - **A voz está presa à gravação:** a pessoa leu os números desta gravação.
     `docs/demo/voice/falas.txt` guarda o texto de cada tomada, e o gerador recusa as tomadas se
     o roteiro mudar, por exemplo se uma nova gravação mover o `warning` de +22 para +23 min.
     Nesse caso, a fala tem que ser regravada (ou o vídeo regerado com o Piper, abaixo).
   - **Tempo:** cada fala tem uma janela dentro da sua cena. Uma fala que não cabe na janela é
     erro e pede outra tomada; a voz nunca é acelerada só para caber. A mais apertada é a da
     injeção: 6,2 s numa janela de 7,8 s.
   - **Alternativa sintética:** `make demo-video VOICE_DIR=` narra com o Piper 1.9.1, TTS neural
     offline, com a voz `pt_BR-faber-medium` (revisão fixada de `rhasspy/piper-voices`,
     conferida por sha256), a 0,92 do tempo da voz. Esse caminho relê os números de cada nova
     gravação, e para ele algumas grafias seguem o que o fonemizador lê: "dezoito horas" e não
     "18:00", "cússum" para CUSUM, "É S P 32" para ESP32.

## 3. Roteiro e instantes

| Capítulo | Tempo | Conteúdo |
|---|---|---|
| Abertura | `00:00 – 00:10` | Objetivo (IEC 60076-7:2018, 25 MVA ONAN/ONAF) e os três blocos: planta, twin e detecção, painel e validação. |
| 1. Arquitetura e circuito | `00:10 – 00:26` | Fiação real de `wokwi/diagram.json` (ESP32 DevKit v1, SSD1306 `0x3C` em D21/D22, LEDs em D2/D4/D5/D18 com os rótulos do diagrama) e o fluxo planta → backend com os parâmetros nominais lidos de `/twin/state`. Diz o que o firmware **não** faz: OLED e LEDs de estado não são acionados; D2 pisca a 1 Hz como heartbeat (`main.cpp`). |
| 2. Backend e sessão | `00:26 – 00:45` | Respostas reais de `GET /health` e `GET /twin/state?session_id=demo-f001` (sem `confidence_95` e `candidate`, por espaço), como a sessão foi ativada e desde quando a detecção está armada. |
| 3. Operação nominal | `00:45 – 01:20` | Painel do firmware de 40,50 h a 42,00 h (16:30 → 18:00), aberto uma hora antes para o gráfico não começar vazio. Resíduo dentro da banda ±1,96 σ e CUSUM próximo de zero. |
| 4. Injeção da F-001 | `01:20 – 01:28` | A rota da bancada (`POST /fault/inject` com `X-Fault-Token`, corpo `{"type": "F-001"}`) e o que esta gravação executou de fato (a linha de comando da planta). Nenhuma resposta HTTP inventada. |
| 4. Detecção | `01:28 – 02:30` | F-001 ativa de 42,00 h a 43,00 h. `warning` em **+22 min** com aproximação de câmera no card, `critical` em **+29 min** com aproximação no CUSUM, depois o crítico sustentado. |
| 5. Resultados da suíte | `02:30 – 02:48` | ROC e atraso de [`metrics-5-3/`](metrics-5-3/) e o resultado desta gravação **ao lado da condição da suíte**: a F-001 às 06:00 tem mediana de 54 min contra os 45 min da spec §9 e reprova, em aberto no #94. N-001 com 0,30 falso alarme por 30 dias ([`sigma-fuzz-5-4.md`](sigma-fuzz-5-4.md)). |
| 6. Reprodutibilidade | `02:48 – 03:12` | `make demo`, `make demo-quick`, `docker compose up -d`, `make demo-video` e a nota de transparência. |

## 4. Medições desta gravação

| Grandeza | Valor |
|---|---|
| Amostras enviadas a `POST /twin/step` | 2 581 (t = 0 a 43 h), todas 200 |
| RTT mediano (localhost) | 2,6 ms; o painel mostra "RTT p50 5 ms", o limite do balde de 5 ms |
| Detecção armada | desde t = 12,50 h (carência de 5·τ_o = 45 000 s após a ativação) |
| Carga na injeção → uma hora depois | 0,88 → 1,00 p.u. (rampa do fim de tarde) |
| `warning` | t = 42,37 h (18:22), **+22 min**, CUSUM 12,37 ≥ h = 12, hipótese `cooling_loss` |
| `critical` | t = 42,48 h (18:29), **+29 min**, CUSUM 25,72 ≥ 2h = 24, hipótese `cooling_loss` |
| CUSUM em t = 43,00 h | 112,30, `critical` sustentado |
| Vida consumida | 2,98 h em t = 40,50 h; 3,29 h em t = 43,00 h |

Os atrasos ficam nas medianas da calibração da 4.3 para a F-001 às 18:00 (22 min até `warning`,
30 min até `critical`, [`alarm-4-3.md`](alarm-4-3.md)). 18:00 é a hora favorável ao detector,
porque a carga sobe na hora seguinte; às 06:00, a condição da suíte, a mediana é 54 min e o
critério da spec §9 reprova. O vídeo diz isso no capítulo 5, para não sugerir que +22 min é o
comportamento típico.

## 5. O que esta gravação cobre — e o que ela não cobre

- **Coberto:** o modelo térmico do firmware (o mesmo C++), o backend real por HTTP com todos os
  passos, o detector, o alarme, a hipótese e a vida útil com os valores do repositório, e a
  página do painel sem alteração. Todos os números, curvas, bandas, alarmes e hipóteses na tela
  vêm dessas respostas.
- **Não coberto:**
  - **Wokwi:** a interface do simulador. `wokwi-cli` e `WOKWI_CLI_TOKEN` não estavam disponíveis.
  - **Cliente do ESP32:** o `twin_client` (retry, timeout, anel offline). Os POSTs saem de
    `httpx` no host, e o RTT de localhost não diz nada sobre o link WiFi.
  - **Formatador do `/data`:** o C++ não rodou. O que serviu o `/data` foi o espelho descrito na
    seção 2.
  - **Identificação:** `POST /twin/identify` não rodou; a sessão foi ativada como na suíte.
  - **OLED e LEDs de estado:** o firmware ainda não os aciona, e por isso o vídeo não os mostra.
- **Correções em relação ao primeiro corte:**
  - O painel lateral "HARDWARE ESP32 · PINOS" mostrava texto no OLED e os LEDs D2/D4/D5
    seguindo o alarme, comportamento que o firmware não tem. Foi trocado por dados reais: a
    planta, a resposta de `/twin/step` com o medidor de CUSUM e o log HTTP da gravação.
  - O slide da injeção mostrava uma resposta de `/fault/inject` (`{"effect": {...}}`) que não é
    a de `format_status` (`fault_inject.cpp`). Agora mostra a requisição da bancada e a linha de
    comando executada.
  - O aviso "Visão parcial" da página do painel, que o primeiro corte escondia, aparece, porque
    a página entra sem alteração.
  - Os números foram medidos de novo: `warning` +22 min (antes +25), `critical` +29 min (antes
    +30), CUSUM em 43 h de 112,30 (antes 111,32).

## 6. Como regerar

```bash
make demo-video          # gravação + captura + encode, escreve docs/demo/hotspot-guard-demo.mp4
```

- **Requisitos:** o que `make setup` instala, um compilador C++ (para a planta), Chromium ou
  Chrome (`CHROMIUM=/caminho`), ffmpeg com `libx264` (`FFMPEG=/caminho`) e rede na primeira vez,
  para baixar o tarball do Chart.js (e, com `VOICE_DIR=`, o Piper pelo `uv tool run` e a voz,
  ~60 MB). Os arquivos de
  trabalho ficam em `.demo/video/`: a gravação, os quadros distintos, o `ffconcat`, a narração e o
  cache.
- **Tempo medido nesta máquina (12 núcleos):**
  - **Total:** 7 min 28 s de ponta a ponta.
  - **Por etapa:** gravação em ~10 s; captura de 1 240 quadros distintos em 300 s; encode em
    137 s.
  - **Disco:** os quadros de 3840 × 2160 ocupam 1,6 GB em `.demo/video/frames/`.
- **Reprodutibilidade:** duas execuções dão os mesmos eventos (mesmos instantes, CUSUM e vida),
  e os quadros dos slides saem idênticos byte a byte. Mudam só os valores medidos ao vivo: os
  RTTs do log HTTP e a porta do uvicorn no capítulo 2. Por isso o MP4 não é idêntico bit a bit
  entre execuções.
- **Verificação do encode:** os 11 520 quadros do `ffconcat` foram conferidos um a um contra a
  imagem que cada um deve mostrar (md5 por quadro), sem nenhum desvio. O `ffprobe` do arquivo
  final dá H.264 High 4.2, `1920 × 1080`, `60/1`, 11 520 quadros, 192,000 s, BT.709 nas três tags.
- **Etapas avulsas:** `python -m twin.demo_capture record|capture|narrate|encode`
  (`--no-narration` codifica sem voz; `narrate --voice-dir docs/demo/voice` usa as tomadas
  gravadas, e sem `--voice-dir` usa o Piper). `capture --at 113`
  grava só o quadro daquele instante; `encode --excerpt 105:135 --crf 18` recodifica um trecho
  para comparar ajustes sem recapturar.

## 7. Transcrição da narração

O gerador escreve o mesmo texto em `.demo/video/narration.txt` a cada execução. O texto abaixo é
o roteiro desta gravação, na grafia de `docs/demo/voice/falas.txt`. A pessoa que gravou leu a
versão natural ("ESP32", "CUSUM", "make demo", números por extenso):

| Início | Fala |
|---|---|
| 0,6 s | Este é o Hotspot Guard: um gêmeo digital térmico de transformador, que observa a planta e alarma quando o desvio se sustenta. |
| 10,8 s | O É S P 32 integra a planta térmica e envia cada amostra ao backend, que roda o modelo nominal em paralelo e só observa. O display e os LEDs estão ligados no circuito, mas o firmware ainda não os aciona. |
| 26,8 s | Estas são respostas reais do backend. A sessão foi ativada como na suíte de sistema, e a detecção está armada desde 12,5 horas de simulação. Foram 2581 amostras, uma por minuto de planta. |
| 46,0 s | À esquerda, a página real do painel embarcado, sem nenhuma alteração. Óleo e hotspot medidos acompanham a previsão do twin. |
| 62,0 s | O resíduo fica dentro da banda de um vírgula noventa e seis sigma, que vem de quinhentas simulações de Monte Carlo, e o cússum não acumula: operação nominal, sem alarme. |
| 80,6 s | Às dezoito horas, injetamos a falha F-001, o ventilador queimado: a constante térmica do óleo sobe 40 por cento. |
| 89,0 s | O twin segue com o modelo nominal. A planta esquenta mais devagar do que ele prevê, o resíduo sai da banda, e o cússum começa a acumular. No gráfico de baixo, quem sobe é o cússum negativo, tracejado: o medido fica abaixo do previsto. |
| 112,2 s | 22 minutos depois da falha, o cússum passa de agá igual a 12: alarme de atenção, com a hipótese de perda parcial de refrigeração. |
| 125,4 s | Aos 29 minutos, ele cruza dois agá, 24: o alarme passa a crítico, e a hipótese se mantém. |
| 136,4 s | Uma hora depois da falha, o alarme crítico continua, e o cússum já passa de 112. A vida consumida do isolamento, pela lei de Arrhenius, chega a 3,29 horas. |
| 150,8 s | Às dezoito horas a carga sobe e ajuda o detector. Na suíte automatizada, a mesma falha às seis da manhã leva cinquenta e quatro minutos em mediana, acima do prazo da especificação. |
| 168,8 s | Tudo é reproduzível: meique demo roda a suíte e gera o relatório, e meique demo vídeo refaz este vídeo, da gravação à codificação. As limitações desta gravação estão na nota de validação. Obrigado por assistir. |

## 8. Diferença em relação ao vídeo curto de 30 s

Conforme [`docs/requisitos-entrega.md`](../requisitos-entrega.md) §3, este vídeo de ~3 min é o
demo técnico do repositório (WBS 6.4); o vídeo de até 30 s da subpasta 03 é um artefato separado
de submissão.
