#!/bin/bash
cd "$(dirname "$0")" || exit 1
export PATH="$HOME/node-v22.12.0-linux-x64/bin:$HOME/node-v22.12.0-linux-x64/lib/node_modules:$PATH"
for p in $(pgrep -f "lt --port 3000"); do kill -9 "$p" 2>/dev/null; done
for p in $(pgrep -f "bash run_lt.sh"); do kill -9 "$p" 2>/dev/null; done
sleep 1
setsid nohup bash run_lt.sh > /dev/null 2>&1 < /dev/null &
sleep 6
tail -3 lt.log
