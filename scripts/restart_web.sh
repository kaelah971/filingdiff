#!/bin/bash
cd "$(dirname "$0")/.." || exit 1
cd web || exit 1
for pid in $(pgrep -f "next start -p 3000"); do kill "$pid" 2>/dev/null; done
sleep 2
PATH="$HOME/node-v22.12.0-linux-x64/bin:$PATH" setsid nohup node node_modules/next/dist/bin/next start -p 3000 > ../web.log 2>&1 < /dev/null &
sleep 4
curl -s -o /dev/null -w "web:%{http_code}\n" http://127.0.0.1:3000/
