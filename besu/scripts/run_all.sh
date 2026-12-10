#!/usr/bin/env bash
# Fresh 4-validator QBFT network -> benchmark -> shutdown. Needs EVB_BESU_BIN (and Java >= 25).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
"$HERE/setup_network.sh"
for i in 0 1 2 3; do "$HERE/node.sh" start $i; sleep 2; done
sleep 30
trap 'for i in 0 1 2 3; do "$HERE/node.sh" stop $i; done' EXIT
node "$HERE/bench.js"
