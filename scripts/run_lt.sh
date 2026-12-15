#!/bin/bash
cd "$(dirname "$0")" || exit 1
PATH="$HOME/node-v22.12.0-linux-x64/bin:$HOME/node-v22.12.0-linux-x64/lib/node_modules:$PATH"
while true; do
  lt --port 3000 --subdomain filingdiff >> lt.log 2>&1
  echo "[supervisor] lt exited $(date -Is), restarting in 3s" >> lt.log
  sleep 3
done
