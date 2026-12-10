#!/usr/bin/env bash
# Usage: node.sh start|stop <index>. Each node is capped with EVB_HEAP (default 768m).
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
WORK="${EVB_WORK:-$HERE/work}"
EVB_BESU_BIN="${EVB_BESU_BIN:-besu}"
cmd=$1; i=$2
P2P=$((30303 + i)); RPC=$((8545 + i))
if [ "$cmd" = start ]; then
  BOOT=""
  if [ "$i" != 0 ]; then
    PUB=$(cat "$WORK/node0/data/key.pub"); BOOT="--bootnodes=enode://${PUB#0x}@127.0.0.1:30303"
  fi
  # Besu maps BESU_* environment variables to CLI options, so drop any that are set (except BESU_OPTS)
  UNSET=$(env | grep -o "^BESU_[A-Z_]*" | grep -v "^BESU_OPTS$" | sed "s/^/-u /" || true)
  env $UNSET BESU_OPTS="-Xmx${EVB_HEAP:-768m}" ${EVB_TASKSET:-} nohup "$EVB_BESU_BIN" --data-path="$WORK/node$i/data" \
    --genesis-file="$WORK/networkFiles/genesis.json" $BOOT \
    --p2p-port=$P2P --rpc-http-enabled --rpc-http-api=ETH,NET,QBFT,ADMIN,TXPOOL --rpc-http-port=$RPC \
    --host-allowlist="*" --rpc-http-cors-origins="all" --min-gas-price=0 \
    --profile=ENTERPRISE --metrics-enabled=false --logging=WARN \
    > "$WORK/node$i.log" 2>&1 &
  echo $! > "$WORK/node$i.pid"
elif [ "$cmd" = stop ]; then
  if [ -f "$WORK/node$i.pid" ]; then kill "$(cat "$WORK/node$i.pid")" 2>/dev/null || true; rm -f "$WORK/node$i.pid"; fi
fi
