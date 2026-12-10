#!/usr/bin/env bash
# End-to-end reproduction: environment, data, gas measurement, Besu benchmark, simulations,
# analysis and tests. Set SKIP_BESU=1 to keep the committed Besu results.
# CPU use: simulations run with WORKERS (default 4) processes; Besu nodes are pinned with taskset
# to EVB_BESU_CPUS (default 4-7).
set -euo pipefail
cd "$(dirname "$0")"
WORKERS="${WORKERS:-4}"
EVB_BESU_VERSION="${EVB_BESU_VERSION:-26.11.3}"
EVB_BESU_CPUS="${EVB_BESU_CPUS:-4-7}"

python3 -m venv .venv
. .venv/bin/activate
pip install -q -r requirements.txt
export PYTHONPATH="$PWD/src"

# 1) real data (Zenodo download, checksum-verified) and preprocessing
python -m evmarket.real_data

# 2) Hardhat gas measurements -> results/gas_hardhat.json
( cd contracts && npm ci --no-audit --no-fund && npx hardhat compile && npx hardhat run scripts/measure_gas.js )

# 3) Besu QBFT deployment benchmark -> results/besu_qbft.json, results/besu_qbft_raw.csv
if [ "${SKIP_BESU:-0}" != 1 ]; then
  ./besu/scripts/fetch_besu.sh "$EVB_BESU_VERSION"
  export EVB_BESU_BIN="$PWD/tools/besu-$EVB_BESU_VERSION/bin/besu" EVB_WORK="$PWD/besu/work"
  [ -d tools/jre ] && export JAVA_HOME="$PWD/tools/jre" PATH="$PWD/tools/jre/bin:$PATH"
  export EVB_TASKSET="taskset -c $EVB_BESU_CPUS" EVB_CPUS="$EVB_BESU_CPUS" EVB_BESU_VERSION="$EVB_BESU_VERSION"
  ./besu/scripts/run_all.sh
fi

# 4) simulations -> results/runs_*.csv
python scripts/run_experiments.py --workers "$WORKERS"

# 5) macros, tables and figures -> tables/, figures/
python scripts/analyze.py

# 6) tests
pytest -q tests
