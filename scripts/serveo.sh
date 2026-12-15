#!/bin/bash
cd "$(dirname "$0")/.." || exit 1
pkill -f "ssh .*serveo.net" 2>/dev/null
sleep 1
setsid nohup ssh -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=20 -o ServerAliveCountMax=3 \
  -o ExitOnForwardFailure=yes -R filingdiff:80:127.0.0.1:3000 serveo.net \
  > serveo.log 2>&1 < /dev/null &
sleep 8
tail -20 serveo.log
