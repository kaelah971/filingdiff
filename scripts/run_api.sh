#!/bin/bash
cd "$(dirname "$0")/.." || exit 1
while true; do
  .venv/bin/python -m uvicorn server.app:app --host 127.0.0.1 --port 8000 >> api.log 2>&1
  echo "[supervisor] api exited $(date -Is); restarting in 2s" >> api.log
  sleep 2
done
