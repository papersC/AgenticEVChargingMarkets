#!/usr/bin/env bash
# Creates a 4-validator QBFT network under $EVB_WORK (default besu/work).
# Requires EVB_BESU_BIN (path to the besu launcher) and a Java runtime that Besu accepts.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
WORK="${EVB_WORK:-$HERE/work}"
EVB_BESU_BIN="${EVB_BESU_BIN:-besu}"
rm -rf "$WORK" && mkdir -p "$WORK"
UNSET=$(env | grep -o "^BESU_[A-Z_]*" | grep -v "^BESU_OPTS$" | sed "s/^/-u /" || true)
env $UNSET "$EVB_BESU_BIN" operator generate-blockchain-config --config-file="$HERE/qbftConfigFile.json" \
  --to="$WORK/networkFiles" --private-key-file-name=key >/dev/null
ALLOC="$(node "$HERE/scripts/accounts.js")"
python3 - "$WORK/networkFiles/genesis.json" "$ALLOC" <<'PY'
import json, sys
p, alloc = sys.argv[1], json.loads(sys.argv[2])
g = json.load(open(p)); g["alloc"] = alloc
json.dump(g, open(p, "w"), indent=1)
PY
i=0
for d in $(ls "$WORK/networkFiles/keys" | sort); do
  mkdir -p "$WORK/node$i/data"
  cp "$WORK/networkFiles/keys/$d/key" "$WORK/networkFiles/keys/$d/key.pub" "$WORK/node$i/data/"
  i=$((i+1))
done
echo "network created in $WORK"
