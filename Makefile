# FilingDiff — reproducible benchmark + app.
# `make eval` reruns every reported number on FinanceBench's 150 open-source questions (4 arms).
VENV ?= .venv
ifeq ($(OS),Windows_NT)
PY := $(VENV)/Scripts/python.exe
else
PY := $(VENV)/bin/python
endif

.PHONY: setup download parse ingest db-up db-down eval eval-temporal api web app

setup:
	python3 -m venv $(VENV) || python -m venv $(VENV)
	$(PY) -m pip install -r requirements.txt
	cd web && npm ci

download:
	$(PY) scripts/download_pdfs.py

parse:
	$(PY) scripts/parse_financebench.py

# HydraDB graph-node (Bolt 127.0.0.1:7687). Uses ./bin/graph-node if present (extracted from ghcr.io/hydradb/hydradb),
# otherwise the published container image (requires Docker). Data persists in .hydradb/store.
db-up:
ifeq ($(OS),Windows_NT)
	wsl -d Ubuntu -- bash scripts/start_graph_node.sh
else
	bash scripts/start_graph_node.sh
endif

ingest: 
	$(PY) scripts/ingest_hydradb.py --resume --batch 220
	$(PY) scripts/ingest_temporal_facts.py

ingest-neon:
	$(PY) scripts/ingest_neon.py

eval: 
	$(PY) scripts/run_eval.py --output results/eval_report.json

eval-temporal:
	$(PY) scripts/eval_temporal.py

api:
	$(PY) -m uvicorn server.app:app --host 127.0.0.1 --port 8000

app:
	cd web && npm run dev
