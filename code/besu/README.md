# Besu QBFT measurement of `SettlementAnchorSig`

Measures `code/v4/SettlementAnchorSig.sol` on a local 4-validator Hyperledger Besu QBFT network.
Results: `code/out/besu_qbft.json` (summary) and `code/out/besu_qbft_raw.csv` (one row per transaction).

## What is run

| Item | Value |
|---|---|
| Client | Hyperledger Besu 26.11.3, official release zip from github.com/hyperledger/besu (SHA-256 checked against the published `.sha256`) |
| Java | Eclipse Temurin JDK 25.0.5.1+2 (portable zip, not installed system-wide). Besu 26.11.3 is built for Java 25 |
| Network | 4 validators, QBFT, all on 127.0.0.1 as native processes (not Docker) |
| Genesis | chainId 1337, block period 1 s, request timeout 4 s, gas limit 30,000,000, `zeroBaseFee`, Berlin/London at block 0, Shanghai and Cancun at time 0 |
| Node flags | `--min-gas-price=0 --sync-mode=FULL --discovery-enabled=false` (peers from `static-nodes.json`), JVM heap `-Xmx2g` per node |
| Compiler | solc 0.8.24, optimizer 200 runs, evmVersion cancun (Hardhat 2.22.17) |
| Ports | RPC 8545 to 8548, P2P 30303 to 30306 |

## Files

- `scripts/compile.js`: copies the two contracts from `code/v4` into `contracts/` and compiles them. Writes their SHA-256 to `contracts/SOURCES.sha256.json`.
- `scripts/net.js`: network setup (`besu operator generate-blockchain-config`), start, stop, status.
- `scripts/bench.js`: the whole workload and both output files.
- `network/` (git-ignored): genesis, validator keys, deployer key, chain data. Keys are never printed.
- `logs/` (git-ignored): one log per node, and `bench_run.log`.
- `tools/` (git-ignored): the Besu release and the JDK.

## Reproduce

Requirements: Node.js 22, `curl`, `unzip`. Commands are for Git Bash on Windows and run from `code/besu/`.
On Linux or macOS, take the matching Temurin JDK 25 archive and set `BESU_JAVA_HOME` and `BESU_HOME`.

```bash
# 1. Node dependencies and contracts
npm install
npm run compile

# 2. Besu 26.11.3 and a portable JDK 25
mkdir -p tools && cd tools
curl -LO https://github.com/hyperledger/besu/releases/download/26.11.3/besu-26.11.3.zip
curl -LO https://github.com/hyperledger/besu/releases/download/26.11.3/besu-26.11.3.zip.sha256
sha256sum besu-26.11.3.zip && cat besu-26.11.3.zip.sha256     # must match
unzip -q besu-26.11.3.zip
curl -L -o jdk25.zip "https://github.com/adoptium/temurin25-binaries/releases/download/jdk-25.0.5.1%2B2/OpenJDK25U-jdk_x64_windows_hotspot_25.0.5.1_2.zip"
unzip -q jdk25.zip
cd ..
node scripts/net.js version        # besu/v26.11.3/windows-x86_64/openjdk-java-25

# 3. Fresh network: genesis, 4 validator keys, one funded deployer
node scripts/net.js setup          # add --force to wipe an existing network/
node scripts/net.js start          # returns when all 4 nodes have 3 peers and 4 validators are in the set

# 4. Benchmark (about 15 minutes); writes ../out/besu_qbft.json and ../out/besu_qbft_raw.csv
node scripts/bench.js

# 5. Stop all nodes
node scripts/net.js stop
```

## Manuscript inputs

```bash
node scripts/make_paper.js
```

Reads `../out/besu_qbft.json` and writes, with no hand-typed numbers:

- `../out/results_besu_macros.tex` (and `.json`): one LaTeX macro per reported value.
- `../out/tables/tab_besu_qbft_v5.tex`: the latency and throughput table.
- `../out/paper_besu_section.tex`: the new subsection, the sentences to replace elsewhere in the manuscript, and a BibTeX entry for Besu.

Other commands: `node scripts/net.js status`, `node scripts/net.js stop 4`, `node scripts/net.js start 4`.

## Workload (all in `scripts/bench.js`)

Leaves are random 32-byte values. The Merkle root and the attestation digest are built as in
`code/v4/measure_sig.js`. Batch size is 16 unless stated. Transactions are legacy type with gas price 0.

1. Deploy `SettlementAnchorSig` with a fresh certifier address, then one `anchorRoot` warm-up (not measured).
2. Gas check: b in {1, 4, 16, 64}, 3 transactions each of `anchorLeaves` and `anchorLeavesAttested`, compared with `code/out/gas_sig.json`.
3. Latency: 200 `anchorLeaves`, then 200 `anchorLeavesAttested`, one at a time.
4. Throughput: closed loop for 60 s at concurrency 1, 8 and 32, one funded sender account per slot, `anchorLeaves`.
5. Block interval inside the three load windows.
6. Fault test: stop validator 4, send 50 `anchorLeaves`; stop validator 3, watch the block number for 30 s; restart both.

## How the numbers are taken

- Latency is the time from just before `eth_sendRawTransaction` to the moment the client has read the receipt
  of the including block (1 confirmation; a QBFT block is final when committed).
- Receipts are detected by one poller: `eth_blockNumber` every 10 ms, then `eth_getBlockReceipts` for each new block.
  Latency therefore has a resolution of about 10 ms plus one RPC round trip.
- All transactions go to validator 1 over HTTP JSON-RPC from a single Node.js process on the same machine.
- Percentiles use linear interpolation between order statistics.
- Sequential latency: each transaction is submitted right after the previous receipt, so submissions are
  phase-locked to block arrival and latency is close to one block period.
- Throughput counts only transactions whose receipt was read inside the 60 s window.
  A closed loop at concurrency C cannot exceed about C transactions per block.
- Block intervals are given twice: from header timestamps (1 s resolution) and from client-observed arrival times (ms).
- Stopping a validator is a hard kill of its process (crash fault).

## Notes

- The Besu Docker image was not used: Docker Desktop failed to start on the measurement machine. The official
  release zip is the same client.
- The nodes are started by calling `java` directly with the same JVM options as the release's `bin/besu.bat`
  (`DEFAULT_JVM_OPTS`), plus the heap limit. Passing `--bootnodes` on Windows failed in this version
  ("Illegal char <:>"), so peers are listed in `static-nodes.json` and discovery is off.
- Smoke test with short phases, written to separate files:
  `LAT_N=5 LOAD_S=8 FAULT_N=6 HALT_S=8 OUT_SUFFIX=_smoke node scripts/bench.js`
