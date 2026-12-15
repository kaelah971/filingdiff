#!/bin/bash
for p in $(pgrep -f "lt --port 3000"); do kill -9 "$p" 2>/dev/null; done
for p in $(pgrep -f "run_lt.sh"); do kill -9 "$p" 2>/dev/null; done
for p in $(pgrep -f "localtunnel"); do kill -9 "$p" 2>/dev/null; done
sleep 2
pgrep -af "lt --port|localtunnel" | grep -v pgrep || echo "no tunnels running"
