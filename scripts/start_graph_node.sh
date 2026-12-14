#!/usr/bin/env bash
# Start a local HydraDB graph-node on bolt://127.0.0.1:7687 with data in ./.hydradb/store.
# Prefers a native ./bin/graph-node (extracted from the published image); falls back to Docker.
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
mkdir -p .hydradb/store .hydradb/cache .hydradb/tmp
[ -f .hydradb/auth-token ] || { head -c 24 /dev/urandom | base64 | tr -d '/+=' | head -c 32 > .hydradb/auth-token; chmod 600 .hydradb/auth-token; }
TOKEN="$(cat .hydradb/auth-token)"
BIN="$ROOT/bin/graph-node"
if [ -x "$BIN" ]; then
  export LD_LIBRARY_PATH="$ROOT/bin/lib:$LD_LIBRARY_PATH"
  setsid nohup env CLOUD_PROVIDER=local LOCAL_PATH="$ROOT/.hydradb/store" \
    GRAPH_DATA_CACHE_DIR="$ROOT/.hydradb/cache" GRAPH_USAGE_REPORT_ENABLED=false TMPDIR="$ROOT/.hydradb/tmp" \
    GRAPH_NAMESPACE=default GRAPH_ID=default GRAPH_CELL_ID=cell-0 GRAPH_CELLS=cell-0 GRAPH_NODE_ID=node-0 \
    GRAPH_ADVERTISED_BOLT_ADDR=127.0.0.1:7687 GRAPH_BOLT_NODE_ADDRESSES=node-0=127.0.0.1:7687 \
    GRAPH_AUTH_TOKEN_FILE="$ROOT/.hydradb/auth-token" GRAPH_ALLOW_PLAINTEXT=true \
    "$BIN" > .hydradb/node.log 2>&1 < /dev/null &
else
  docker rm -f hydradb >/dev/null 2>&1 || true
  docker run -d --name hydradb -p 127.0.0.1:7687:7687 -p 127.0.0.1:8443:8443 -p 127.0.0.1:9090:9090 \
    -v "$ROOT/.hydradb/store:/data" -v "$ROOT/.hydradb/auth-token:/run/secrets/auth-token:ro" \
    -e CLOUD_PROVIDER=local -e LOCAL_PATH=/data -e GRAPH_NAMESPACE=default -e GRAPH_ID=default \
    -e GRAPH_CELL_ID=cell-0 -e GRAPH_CELLS=cell-0 -e GRAPH_NODE_ID=node-0 \
    -e GRAPH_ADVERTISED_BOLT_ADDR=127.0.0.1:7687 -e GRAPH_BOLT_NODE_ADDRESSES=node-0=127.0.0.1:7687 \
    -e GRAPH_AUTH_TOKEN_FILE=/run/secrets/auth-token -e GRAPH_ALLOW_PLAINTEXT=true \
    ghcr.io/hydradb/hydradb:latest >/dev/null
fi
for i in $(seq 1 30); do
  curl -s -o /dev/null --max-time 2 http://127.0.0.1:9090/readyz && { echo "HydraDB ready on bolt://127.0.0.1:7687"; exit 0; }
  sleep 1
done
echo "HydraDB did not become ready; see .hydradb/node.log" >&2; exit 1
