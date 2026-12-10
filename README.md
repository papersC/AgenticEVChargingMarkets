# AgenticEVChargingMarkets

Simulator, smart contracts, benchmark scripts and result files for the paper

> K. Almi'ani, M. Akoub, N. Ababneh and T. Alrawashdeh,
> **"Agentic EV Fleet Charging Markets with Auditable Carbon Attribution and
> Grid-Constraint Settlement"**, submitted to *Sustainable Energy, Grids and Networks* (Elsevier), 2026.

Five agents clear a time-stepped EV fleet charging market. Fleet agents bid for ports, the
Station Agent checks ports and the bid schema, the Grid Agent checks zonal headroom over the
planned session against a day-ahead forecast with a safety margin, the Carbon Agent binds each
session to the certified hourly mix with an HMAC and rejects misreported mixes, and the
Settlement Agent hashes receipts into Merkle batches that are anchored on an EVM ledger.

## Repository layout

```
src/evmarket/
  market.py       24-hour market: world generator, agents, gates (schema, Station, Grid, Carbon,
                  optional deadline-feasibility rule and voltage gate), Merkle ledger, the six
                  reference treatments and the T7 strategic adversary
  powerflow.py    IEEE 33-bus feeder (Baran & Wu 1989), AC backward/forward sweep, impedance
                  calibration to the zone capacity, LinDistFlow sensitivities for the voltage gate
  llm_agent.py    GPT-4.1 Fleet Agent with a prompt/reply cache (replay without API access)
  real_data.py    Zenodo download (checksum-verified) and preparation of the Barcelona case
contracts/
  contracts/SettlementAnchor.sol   root-only, leaves, uniqueness, batch attestation, signed claims,
                                   single receipt, schedule logging, membership and dispute checks
  contracts/LowCarbonToken.sol     token-style reference market (one purchase per session)
  scripts/measure_gas.js           Hardhat gas for batch sizes 1..64 -> results/gas_hardhat.json
besu/
  qbftConfigFile.json, scripts/    4-validator Hyperledger Besu QBFT network and benchmark
                                   (sequential, closed-loop load, one and two validators stopped)
scripts/
  run_experiments.py   all simulation experiments -> results/runs_*.csv
  analyze.py           results -> tables/macros.tex, tables/tab_*_rows.tex, figures/fig_*_v4.pdf
data/
  external/spain_energy_2019.csv   Spanish hourly generation by fuel and demand, 2019 (redistributed)
  llm_cache/*.jsonl.gz                cached GPT-4.1 prompts and replies (margin and no-margin prompts)
results/   gas, Besu and per-run simulation outputs (small CSV/JSON; committed)
tables/    LaTeX macros and table bodies in the format of the manuscript
figures/   fig_day_v4.pdf, fig_understated_v4.pdf, fig_stress_v4.pdf
tests/     unit tests (feeder data, sweep vs published case, Merkle padding, gates)
```

## Data

* **Barcelona charging sessions 2019** - Zenodo [10.5281/zenodo.5721233](https://doi.org/10.5281/zenodo.5721233)
  (Andrenacci, Karagulian and Genovese), CC BY 4.0. `python -m evmarket.real_data` downloads
  `Charge2019_EV_AMB.csv` into `data/raw/` (git-ignored), verifies its MD5 against Zenodo and writes
  the prepared Quick DC sessions, stations and daily profiles to `data/processed/`.
* **Spanish hourly CO2 intensity** (cross-check) - Zenodo [10.5281/zenodo.19006030](https://doi.org/10.5281/zenodo.19006030), CC BY 4.0,
  downloaded the same way; the Pearson correlation with the Turconi-based intensity is stored in
  `data/processed/real_meta.json`.
* **Spanish hourly generation by fuel and demand 2019** - redistributed in `data/external/`.
* **Emission factors** - midpoints of the life-cycle ranges of Turconi et al. (2013),
  doi:10.1016/j.rser.2013.08.013 (in `real_data.py`).
* The synthetic market (24 stations, 4 zones, 240 vehicles of 6 fleets) is generated from the seed.

## Reproducing the paper

Requirements: Linux, Python 3.11+ (tested with 3.13), Node.js 18+ (tested with 24) for Hardhat,
`taskset`, and for the Besu benchmark a Java 25 runtime (downloaded by `besu/scripts/fetch_besu.sh`
if the local Java is older). Internet access is needed for the Zenodo, npm and Besu downloads.

```bash
./reproduce.sh                 # everything (about 1 h with 4 workers, plus ~15 min for Besu)
SKIP_BESU=1 ./reproduce.sh     # keep the committed Besu results
WORKERS=2 ./reproduce.sh       # fewer simulation processes
```

Step by step:

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
export PYTHONPATH=$PWD/src
python -m evmarket.real_data                                     # data
(cd contracts && npm ci && npx hardhat run scripts/measure_gas.js) # gas
EVB_BESU_BIN=/path/to/besu ./besu/scripts/run_all.sh              # Besu QBFT benchmark
python scripts/run_experiments.py --workers 4                    # simulations
python scripts/analyze.py                                        # macros, tables, figures
pytest -q tests
```

### Experiments (`scripts/run_experiments.py`)

| Name | Runs | Content |
|---|---|---|
| `main` | 480 | 6 treatments x attack rate 0/10/20/30 % x 20 seeds |
| `stress` | 480 | 6 treatments x base-load stress k = 0.9/1.0/1.1/1.2 x 20 seeds (also feeds the feeder audit) |
| `margin` | 240 | forecast margin 0/2/4/8 % x k = 1.0/1.1/1.2 |
| `badbid` | 80 | malformed-bid sweep (T6) |
| `inject_det` | 60 | deterministic agent on the injected worlds of the LLM sweep |
| `gasvar` | 80 | root-only, uniqueness, batch attestation and signed-claim anchoring in the market |
| `adversary` | 1,440 | T7 strategic bidding (squat, hoard, slow) with 1-3 compromised fleets, paired controls, deadline-feasibility rule |
| `vgate` | 60 | proposed market with the voltage gate at k = 1.0/1.1/1.2 |
| `real` | 36 | Barcelona replay, 12 days x 3 treatments |
| `llm` | 30 | GPT-4.1 replay from the cache: margin and no-margin prompts x injection 0/10/20 % x seeds 1-5 |

Every run also performs the feeder-level AC power-flow audit (minimum voltage, undervoltage
zone-minutes). Results are deterministic given the seeds, except the decision latency
(`lat_*_ms`) and the Besu timings, which depend on the host.

### GPT-4.1 runs

`data/llm_cache/` holds every prompt and reply of the margin and no-margin sweeps for seeds 1-5
(injection 0, 10 and 20 %). `run_experiments.py` replays them without network access; a prompt
that is not in the cache makes the agent abstain and is counted in `cache_misses`. To extend the
sweep, set `LLM_LIVE=1`, `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY` (and optionally
`AZURE_OPENAI_API_VERSION`, `LLM_DEPLOYMENT`) and run with `--llm-seeds 20`; new replies are appended
to the cache. The filter-safe prompt variant (`prompt="filtersafe"`) is implemented but no cached
replies are included.

### Gas and ledger

Gas is measured, not modelled: `contracts/scripts/measure_gas.js` deploys the contracts on the
Hardhat network (Solidity 0.8.24, optimiser 200 runs, Cancun) and records three transactions per
variant and batch size. The simulator charges every anchoring transaction with these values
(`results/gas_hardhat.json`). The keys in the scripts (certifier, benchmark senders, HMAC key) are
deterministic public test values, not secrets.

### Besu benchmark

`besu/scripts/run_all.sh` creates a fresh 4-validator QBFT network (block period 1 s, request
timeout 4 s, chain id 1337, gas limit 30,000,000, zero base fee, Shanghai and Cancun from genesis),
deploys the anchor contract and measures gas (b = 1, 4, 16, 64), sequential latency (200 tx per
variant, b = 16), closed-loop load for 60 s at concurrency 1, 8 and 32, latency with one validator
stopped (50 tx), halting with two validators stopped (30 s) and recovery after restart. Nodes are
pinned with `taskset` (`EVB_TASKSET`) and limited to a 768 MB heap each.

## Citation

See `CITATION.cff`. Code: MIT licence (`LICENSE`). Data files keep their original licences.
