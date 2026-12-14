#!/bin/bash
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/web" || exit 1
# Next renames its process to "next-server (vX)" — match by working directory, not by name.
for p in $(pgrep -f "next-server|next start" 2>/dev/null); do
  [ "$(readlink /proc/$p/cwd 2>/dev/null)" = "$ROOT/web" ] && kill -9 "$p" 2>/dev/null
done
sleep 2
PATH="$HOME/node-v22.12.0-linux-x64/bin:$PATH" setsid nohup node node_modules/next/dist/bin/next start -p 3000 > ../web.log 2>&1 < /dev/null &
sleep 4
curl -s -o /dev/null -w "web:%{http_code}\n" http://127.0.0.1:3000/
