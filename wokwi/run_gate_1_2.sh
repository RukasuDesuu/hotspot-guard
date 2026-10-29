#!/usr/bin/env bash
# Gate 1 -> 2 (tarefa 1.7): roda a planta no Wokwi enviando ao backend local por
# 3600 amostras (1 h de relógio) e julga o resultado com twin.link_report.
#
# Pré-requisitos: uv, PlatformIO, wokwi-cli e WOKWI_CLI_TOKEN no ambiente.
#
# Rede (risco do plano §5): o firmware usa por default
# http://host.wokwi.internal:8000, que só alcança esta máquina se a simulação
# tiver o gateway privado do Wokwi. Se não alcançar, exponha o backend por um
# túnel e rebuilde apontando para ele:
#   TWIN_BACKEND_URL=https://<túnel>/twin/step wokwi/run_gate_1_2.sh
#
# Tempo: o firmware e o --timeout do wokwi-cli contam tempo SIMULADO; o backend
# carimba as amostras com o relógio da máquina. Se a simulação headless rodar
# abaixo de 100 % do tempo real, a folga do timeout encolhe e o link_report
# acusa drift sem bug no firmware — confira a velocidade que o wokwi-cli
# informa (em serial/console) antes de investigar o loop da planta.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${OUT:-$ROOT/wokwi/.wokwi/gate-$(date +%Y%m%dT%H%M%S)}"
SAMPLES="${SAMPLES:-3600}"
# Folga de 2 min sobre a duração nominal: WiFi + 1º handshake + drenagem final.
# Em tempo simulado (ver acima).
TIMEOUT_MS=$(( (SAMPLES + 120) * 1000 ))
mkdir -p "$OUT"

: "${WOKWI_CLI_TOKEN:?defina WOKWI_CLI_TOKEN (https://wokwi.com/dashboard/ci)}"

if [[ -n "${TWIN_BACKEND_URL:-}" ]]; then
  export PLATFORMIO_BUILD_FLAGS="-DTWIN_BACKEND_URL=\\\"$TWIN_BACKEND_URL\\\""
fi
(cd "$ROOT/firmware" && pio run -e esp32dev)

# uvicorn direto do .venv, sem `uv run` no meio: o flush final do Parquet
# depende do SIGINT chegar ao uvicorn, e assim o PID guardado é o dele.
(cd "$ROOT/backend" && uv sync --quiet)
TWIN_SAMPLE_LOG="$OUT/samples.parquet" \
  "$ROOT/backend/.venv/bin/uvicorn" --app-dir "$ROOT/backend/src" twin.api:app \
  --host 0.0.0.0 --port 8000 >"$OUT/backend.log" 2>&1 &
BACKEND_PID=$!
# SIGINT, não SIGKILL: o lifespan do FastAPI precisa rodar para gravar o último
# lote do Parquet.
trap 'kill -INT $BACKEND_PID 2>/dev/null; wait $BACKEND_PID 2>/dev/null || true' EXIT
up=0
for _ in $(seq 50); do
  curl -fs http://127.0.0.1:8000/health >/dev/null && up=1 && break
  sleep 0.2
done
if [ "$up" -ne 1 ]; then
  echo "ERRO: o backend não subiu em 10 s; ver $OUT/backend.log." >&2
  exit 1
fi

# Pré-voo de 1 s contra 1 h de run: sem Content-Length na resposta, o firmware
# lê até o timeout do stream (~1 s por amostra, ver twin_client.cpp) e o gate
# reprova só no RTT, com perda 0 e drift OK. Vai pelo mesmo host (túnel
# incluído) que o firmware usa, mas em /health: um POST em /twin/step entraria
# no Parquet e furaria a grade de `t` que o link_report verifica.
URL="${TWIN_BACKEND_URL:-http://127.0.0.1:8000/twin/step}"
PROBE_URL="${URL%/twin/step}/health"
# Conexão e header separados: com o túnel fora do ar, "sem Content-Length"
# mandaria procurar o problema no lugar errado.
if ! HEADERS=$(curl -fsS -o /dev/null -D - "$PROBE_URL"); then
  echo "ERRO: $PROBE_URL não respondeu; o firmware não alcançaria o backend por esse host." >&2
  exit 1
fi
if ! grep -qi '^content-length:' <<<"$HEADERS"; then
  echo "ERRO: $PROBE_URL responde sem Content-Length; o RTT do firmware ficaria em ~1 s." >&2
  exit 1
fi

wokwi-cli --timeout "$TIMEOUT_MS" --serial-log-file "$OUT/serial.log" "$ROOT/wokwi" || true

kill -INT $BACKEND_PID
wait $BACKEND_PID 2>/dev/null || true
trap - EXIT

uv run --project "$ROOT/backend" python -m twin.link_report "$OUT/samples.parquet" \
  --expected "$SAMPLES" --serial "$OUT/serial.log" | tee "$OUT/report.txt"
