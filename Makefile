# Entry point of the repository (WBS 6.3). `make` alone lists what there is.
#
# The Gate 6 -> done criterion is "an external evaluator clones the repo, runs
# `make demo` and sees the suite green in under 15 min", so `demo` has to be
# the whole path from a fresh clone: dependencies, the six scenarios of spec
# §9 against the real C++ plant, the metrics of 5.3 and the PDF report of 6.1.
#
# What "green" means here is `suite/known-failures.yaml`, and the target says
# so when it runs: the suite does **not** pass today, in two criteria that are
# measured, written down and open on the #94 (F-001 detects in 54 min of median
# against the 45 min of spec §9; F-005 never alarms). The baseline tolerates
# exactly those two, by name and with the issue that tracks each — a third
# failure, or one of those two starting to pass, still fails the run. Running
# without the baseline is `make suite`.

SHELL := /bin/bash
.DEFAULT_GOAL := help

UV ?= uv
PY := $(UV) run --project backend
DEMO_DIR ?= .demo
REPORT_DIR ?= suite/reports
# The suite drives the firmware's own plant, compiled on this machine; this is
# the same variable `twin.host_plant` reads.
CXX ?= c++

.PHONY: help tools setup demo demo-quick demo-video demo-live suite report serve test lint firmware clean

help: ## Listar os alvos
	@echo "Twin Trafo — alvos disponíveis:"
	@grep -E '^[a-z-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[1m%-12s\033[0m %s\n", $$1, $$2}'
	@echo
	@echo "Comece por: make demo   (clone -> suíte -> relatório, 10 min 22 s medidos)"

tools: ## Conferir se o uv e um compilador C++ estão presentes
	@command -v $(UV) >/dev/null || { \
		echo "uv não encontrado. Instale: curl -LsSf https://astral.sh/uv/install.sh | sh"; \
		exit 1; }
	@command -v $(CXX) >/dev/null || command -v g++ >/dev/null || { \
		echo "Nenhum compilador C++ encontrado. A suíte roda a planta do firmware nesta"; \
		echo "máquina, então precisa de um: apt install g++ (ou xcode-select --install)."; \
		exit 1; }
	@echo "ok: uv e compilador C++ presentes"

setup: tools ## Instalar as dependências do backend (uv sync)
	$(UV) sync --project backend --all-groups

demo: setup ## Clone -> suíte completa -> métricas -> relatório PDF (~10 min)
	@mkdir -p $(DEMO_DIR) $(REPORT_DIR)
	@echo
	@echo "==> Suíte de sistema (6 cenários da spec §9, ~11 min nesta máquina)."
	@echo "    'verde' aqui é contra suite/known-failures.yaml: a F-001 e a F-005"
	@echo "    reprovam hoje, estão medidas e abertas na #94, e são toleradas uma a"
	@echo "    uma. Qualquer outra falha — ou uma dessas voltando a passar — reprova."
	$(PY) python suite/run_suite.py \
		--log $(DEMO_DIR)/run.jsonl \
		--metrics-dir $(DEMO_DIR)/metrics \
		--known-failures suite/known-failures.yaml
	@echo
	@echo "==> Relatório da run (tarefa 6.1)."
	$(PY) python suite/report_gen.py $(DEMO_DIR)/run.jsonl \
		--metrics-dir $(DEMO_DIR)/metrics --out $(REPORT_DIR)
	@echo
	@echo "Pronto. O log está em $(DEMO_DIR)/run.jsonl, as métricas e os PNG de"
	@echo "300 dpi em $(DEMO_DIR)/metrics, e o PDF em $(REPORT_DIR)."
	@echo "Para servi-lo: TWIN_REPORT_DIR=$(REPORT_DIR) make serve"

demo-quick: setup ## O mesmo caminho em ~1 min, com 2 cenários e 2 sementes (não é veredito)
	@mkdir -p $(DEMO_DIR) $(REPORT_DIR)
	@echo "==> Fumaça: F-001 + N-001 com 2 sementes. Reprova de propósito —"
	@echo "    um critério de frequência medido sobre menos sementes do que o"
	@echo "    cenário declara falha como não medido (5.2). Serve para ver o"
	@echo "    caminho inteiro funcionando, não para julgar o detector."
	@# `|| true`: reprovar é o resultado esperado aqui, e um `make` vermelho
	@# numa fumaça diria a coisa errada a quem está só conferindo o caminho.
	$(PY) python suite/run_suite.py --scenario F-001 --scenario N-001 --seeds 2 \
		--log $(DEMO_DIR)/run.jsonl --metrics-dir $(DEMO_DIR)/metrics --quiet || true
	$(PY) python suite/report_gen.py $(DEMO_DIR)/run.jsonl \
		--metrics-dir $(DEMO_DIR)/metrics --out $(REPORT_DIR)

suite: setup ## A suíte sem o baseline: sai 0 só se tudo passar (hoje, não passa)
	$(PY) python suite/run_suite.py --log $(DEMO_DIR)/run.jsonl

report: setup ## Regerar o PDF a partir da última run do `make demo`
	$(PY) python suite/report_gen.py $(DEMO_DIR)/run.jsonl \
		--metrics-dir $(DEMO_DIR)/metrics --out $(REPORT_DIR)

# The 6.4 video is a recording of the real plant and backend, not an edit: this
# runs the scenario again, captures the firmware's page in headless Chromium and
# encodes docs/demo/hotspot-guard-demo.mp4. Work files go to $(DEMO_DIR)/video.
# The narration is the recorded takes in docs/demo/voice, one per line of the
# script; VOICE_DIR= (empty) falls back to the Piper voice.
VOICE_DIR ?= docs/demo/voice
demo-video: setup ## Regerar o vídeo demo da 6.4 (precisa de Chromium e ffmpeg)
	$(PY) python -m twin.demo_capture all --work-dir $(DEMO_DIR)/video \
		--out docs/demo/hotspot-guard-demo.mp4 $(if $(VOICE_DIR),--voice-dir $(VOICE_DIR))

# For a screen recording: the same plant, twin and page as demo-video, but live.
# F injects F-001, Q stops; LIVE_ARGS passes options (--rate 4, --start 16:30,
# --fault-at 18:00, --no-browser).
demo-live: setup ## Demonstração ao vivo para gravar a tela (F injeta a F-001)
	$(PY) python -m twin.demo_live $(LIVE_ARGS)

serve: setup ## Subir o backend em http://localhost:8000 (com /report/latest)
	TWIN_REPORT_DIR=$(REPORT_DIR) $(PY) uvicorn twin.api:app --reload

test: setup ## Testes rápidos do backend (os mesmos de todo push)
	$(PY) pytest -q -m "not slow"

lint: setup ## ruff + mypy --strict, como na CI
	$(PY) ruff check backend
	cd backend && $(UV) run mypy src

firmware: ## Build e testes de host do firmware (precisa de PlatformIO)
	cd firmware && pio run && pio test -e native

clean: ## Apagar os artefatos do demo
	rm -rf $(DEMO_DIR) $(REPORT_DIR)
