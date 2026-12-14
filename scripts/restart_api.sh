#!/bin/bash
cd ~/filingdiff
for pid in $(pgrep -f "uvicorn server.app:app"); do kill $pid 2>/dev/null; done
sleep 1
setsid nohup .venv/bin/python -m uvicorn server.app:app --host 127.0.0.1 --port 8000 > api.log 2>&1 < /dev/null &
