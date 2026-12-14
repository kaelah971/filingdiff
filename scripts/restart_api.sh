#!/bin/bash
cd "$(dirname "$0")/.." || exit 1
for pid in $(pgrep -f "uvicorn server.app:app"); do kill "$pid" 2>/dev/null; done
for pid in $(pgrep -f "bash scripts/run_api.sh"); do kill "$pid" 2>/dev/null; done
sleep 1
setsid nohup bash scripts/run_api.sh > /dev/null 2>&1 < /dev/null &
sleep 6
curl -s -m 15 http://127.0.0.1:8000/api/health
echo
