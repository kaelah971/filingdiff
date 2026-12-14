#!/bin/bash
for pid in $(pgrep -f "uvicorn server.app:app"); do kill "$pid" 2>/dev/null; done
for pid in $(pgrep -f "run_api.sh"); do kill "$pid" 2>/dev/null; done
