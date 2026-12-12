# Vídeo demo de 3 minutos (tarefa 6.4) — roteiro, medições e limitações

Artefato da [issue #37](https://github.com/RukasuDesuu/hotspot-guard/issues/37) (WBS 6.4,
entregável da spec §10): [`docs/demo/hotspot-guard-demo.mp4`](../demo/hotspot-guard-demo.mp4).

## 1. Especificação do vídeo

| Propriedade | Valor medido (`ffprobe`) |
|---|---|
| Arquivo | `docs/demo/hotspot-guard-demo.mp4` |
| Duração | `03:12` (192 s) |
| Resolução / FPS | `1280 × 720`, 15 fps |
| Codec / Pixel format | H.264 (`avc1`, `libopenh264`), `yuv420p`, `moov` no início (`+faststart`) |
| Tamanho | `5,24 MiB` (5 491 197 bytes) |
| Commit base da gravação | `3f5bdd5` |

## 2. Roteiro e instantes

| Capítulo | Tempo | Conteúdo |
|---|---|---|
| 1. Abertura e arquitetura | `00:00 – 00:26` | Visão geral do projeto (IEC 60076-7:2018, 25 MVA ONAF), diagrama de fluxo planta → twin e pinagem real de `wokwi/diagram.json` (ESP32 DevKit v1, SSD1306 I²C em D21/D22 e 4 LEDs em D2/D4/D5/D18). |
| 2. Backend e sessão qualificada | `00:26 – 00:46` | Respostas reais de `GET /health` e `GET /twin/state?session_id=demo-f001` (parâmetros nominais, revisão qualificada, banda `σ_r ≈ 0,30 K`, `detection_eligible: true`, limiares `k = 0,5`, `h = 12,0`, `2h = 24,0`). |
| 3. Operação nominal no painel embarcado | `00:46 – 01:22` | Página HTML real do firmware (`firmware/src/dashboard_view.cpp`, Chart.js 4.4.1) em `t = 40,50 h → 42,00 h` sob o perfil diário ONS: curvas de óleo e hotspot sobrepostas, resíduo dentro da banda `±1,96 σ`, CUSUM próximo de zero, card verde `Sem alarme` e LED `D5 ok`. |
| 4. Injeção de `F-001` e detecção | `01:22 – 02:30` | Injeção de `F-001` (ventilador queimado: $\tau_o \times 1{,}4 = 12\,600\,\text{s}$) às `18:00` (`t = 42,00 h`) durante a rampa noturna de carga. O resíduo sai da banda `±1,96 σ`, o CUSUM cruza $h = 12$ em **+25 min** (`t = 42,42 h`, `score = 13,45`, card laranja `Atenção: desvio sustentado`, LED `D4 warn`, hipótese `perda parcial de refrigeração`) e cruza $2h = 24$ em **+30 min** (`t = 42,50 h`, `score = 24,22`, card vermelho `Crítico: desvio sustentado`, LED `D2 alarm`), seguindo sustentado até `t = 43,00 h` (`CUSUM = 111,32`). |
| 5. Métricas da suíte | `02:30 – 02:48` | Figuras originais de 300 dpi de [`docs/validation/metrics-5-3/`](metrics-5-3/) (curva ROC e atraso de detecção por cenário), taxa de falso alarme da N-001 (`0,30/30 dias`) e vida útil acumulada no ensaio (`3,29 h` em 43 h simuladas). |
| 6. Reprodutibilidade e protocolo | `02:48 – 03:12` | Comandos `make demo`, `make demo-quick` e `docker compose up -d`, mais a declaração explícita do que esta captura cobre e do que não cobre. |

## 3. O que esta gravação cobre — e o que ela não cobre

- **Coberto ao vivo:** todos os números, curvas térmicas, banda preditiva `±1,96 σ`, acumuladores CUSUM, transições `none → warning → critical` e classificação `cooling_loss` foram calculados ao vivo pelo backend real (`twin.api:app`, `POST /twin/step`) com ruído gaussiano `σ = 0,3 K` (`seed = 7`) e renderizados pela página HTML real extraída de `firmware/src/dashboard_view.cpp` (Chart.js 4.4.1) em Google Chrome headless.
- **Não coberto:** `wokwi-cli` e PlatformIO não estavam instalados no ambiente headless usado para gravar o vídeo, então a planta térmica (mesmas equações IEC 60076-7 e o mesmo perfil ONS de `firmware/tools/gen_load_profile.py`) rodou no host, sem a interface interativa do simulador Wokwi. O painel lateral espelha o mapeamento real de pinos de `wokwi/diagram.json` (`D2`, `D4`, `D5`, `D18` e OLED `0x3C`) a partir das respostas de `/twin/step`.
- **Diferença em relação ao vídeo curto de 30 s:** conforme [`docs/requisitos-entrega.md`](../requisitos-entrega.md) §3, este vídeo de ~3 min é o demo técnico do repositório (WBS 6.4); o vídeo de até 30 s da subpasta 03 é um artefato separado de submissão.
