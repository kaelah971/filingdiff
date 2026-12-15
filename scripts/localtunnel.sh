#!/bin/bash
cd "$(dirname "$0")" || exit 1
PATH="$HOME/node-v22.12.0-linux-x64/bin:$PATH"
setsid nohup npx --yes localtunnel --port 3000 --subdomain filingdiff > lt.log 2>&1 < /dev/null &
sleep 14
tail -6 lt.log
