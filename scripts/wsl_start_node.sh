#!/usr/bin/env bash
HOME_DIR=$(eval echo ~)
cd "$HOME_DIR/filingdiff" || exit 1
export LD_LIBRARY_PATH="$HOME_DIR/filingdiff/lib:$LD_LIBRARY_PATH"
pkill -f filingdiff/graph-node 2>/dev/null || true; sleep 1
mkdir -p cache tmp .hydradb/store
nohup env LD_LIBRARY_PATH="$LD_LIBRARY_PATH" CLOUD_PROVIDER=local LOCAL_PATH="$HOME_DIR/filingdiff/.hydradb/store" \
  GRAPH_DATA_CACHE_DIR="$HOME_DIR/filingdiff/cache" GRAPH_USAGE_REPORT_ENABLED=false TMPDIR="$HOME_DIR/filingdiff/tmp" \
  GRAPH_NAMESPACE=default GRAPH_ID=default GRAPH_CELL_ID=cell-0 GRAPH_CELLS=cell-0 GRAPH_NODE_ID=node-0 \
  GRAPH_ADVERTISED_BOLT_ADDR=127.0.0.1:7687 GRAPH_BOLT_NODE_ADDRESSES=node-0=127.0.0.1:7687 \
  GRAPH_AUTH_TOKEN_FILE="$HOME_DIR/filingdiff/.hydradb/auth-token" GRAPH_ALLOW_PLAINTEXT=true \
  ./graph-node > node.log 2>&1 &
sleep 6
curl -s -o /dev/null -w "readyz_inside_wsl:%{http_code}\n" --max-time 5 http://127.0.0.1:9090/readyz || true
grep -c 'listeners started' node.log
