// Benchmark of SettlementAnchorSig on the local 4-validator Besu QBFT network.
// Every number written by this script is measured in this run. Nothing is estimated.
// Usage: node scripts/bench.js            (network must already be running: node scripts/net.js start)
// Env overrides for smoke tests only: LAT_N, LOAD_S, FAULT_N, HALT_S, OUT_SUFFIX.
const fs = require("fs");
const os = require("os");
const path = require("path");
const crypto = require("crypto");
const { execFileSync } = require("child_process");
const { ethers } = require("ethers");
const net = require("./net.js");

const ROOT = path.join(__dirname, "..");
const OUT = path.join(ROOT, "..", "out");
const SUFFIX = process.env.OUT_SUFFIX || "";
const LAT_N = Number(process.env.LAT_N || 200);
const LOAD_S = Number(process.env.LOAD_S || 60);
const FAULT_N = Number(process.env.FAULT_N || 50);
const HALT_S = Number(process.env.HALT_S || 30);
const B = 16;
const GAS_BS = [1, 4, 16, 64];
const GAS_REPS = 3;
const LEVELS = [1, 8, 32];
const TX_GAS_LIMIT = 400000;
const POLL_MS = 10;
const RPC_NODE = 1; // all transactions are submitted to, and receipts read from, validator 1
const sleep = net.sleep;
const now = () => performance.now();

const rnd = () => "0x" + crypto.randomBytes(32).toString("hex");
// Same tree as code/v4/measure_sig.js: SHA-256, odd level padded by duplicating its last node.
function merkleRoot(leaves) {
  let lv = leaves.map((x) => Buffer.from(x.slice(2), "hex"));
  while (lv.length > 1) {
    const nx = [];
    for (let i = 0; i < lv.length; i += 2) {
      const a = lv[i], b = i + 1 < lv.length ? lv[i + 1] : lv[i];
      nx.push(crypto.createHash("sha256").update(Buffer.concat([a, b])).digest());
    }
    lv = nx;
  }
  return "0x" + lv[0].toString("hex");
}

let rpcId = 0;
async function rpc(method, params = [], node = RPC_NODE) {
  const r = await fetch(net.rpcUrl(node), { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ jsonrpc: "2.0", id: ++rpcId, method, params }) });
  const j = await r.json();
  if (j.error) throw new Error(method + ": " + JSON.stringify(j.error));
  return j.result;
}

// ---- statistics (percentiles use linear interpolation between order statistics, i.e. NumPy default) ----
const mean = (a) => a.reduce((s, x) => s + x, 0) / a.length;
function pct(a, p) {
  const s = [...a].sort((x, y) => x - y);
  const h = (s.length - 1) * p, lo = Math.floor(h), hi = Math.ceil(h);
  return s[lo] + (s[hi] - s[lo]) * (h - lo);
}
const r3 = (x) => Math.round(x * 1000) / 1000;
const latStats = (a) => ({ n: a.length, mean_ms: r3(mean(a)), median_ms: r3(pct(a, 0.5)), p95_ms: r3(pct(a, 0.95)), p99_ms: r3(pct(a, 0.99)), min_ms: r3(Math.min(...a)), max_ms: r3(Math.max(...a)) });

// ---- block watcher: one poller resolves all pending transactions from block receipts ----
const blocks = []; // { number, timestamp, seen (perf ms), seenEpoch, txs, gasUsed }
const waiters = new Map(); // txHash -> { resolve, reject }
let watching = true, lastSeen = -1, watcherError = null;
async function watcher() {
  lastSeen = Number(await rpc("eth_blockNumber"));
  while (watching) {
    try {
      const bn = Number(await rpc("eth_blockNumber"));
      for (let n = lastSeen + 1; n <= bn; n++) {
        const tag = "0x" + n.toString(16);
        const [blk, recs] = await Promise.all([rpc("eth_getBlockByNumber", [tag, false]), rpc("eth_getBlockReceipts", [tag])]);
        const t = now();
        blocks.push({ number: n, timestamp: Number(blk.timestamp), seen: t, seenEpoch: Date.now(), txs: blk.transactions.length, gasUsed: Number(blk.gasUsed) });
        for (const rc of recs || []) {
          const w = waiters.get(rc.transactionHash);
          if (w) { waiters.delete(rc.transactionHash); w.resolve({ t, status: Number(rc.status), gasUsed: Number(rc.gasUsed), block: n }); }
        }
        lastSeen = n;
      }
    } catch (e) { watcherError = e; /* node may be briefly unreachable; keep polling */ }
    await sleep(POLL_MS);
  }
}

// ---- transactions ----
let chainId;
const rows = []; // raw per-transaction rows
function makeSender(wallet, nonce) { return { wallet, nonce }; }
async function sendTx(sender, to, data, tag, timeoutMs = 180000) {
  const tx = { type: 0, chainId, nonce: sender.nonce, to, data, gasLimit: TX_GAS_LIMIT, gasPrice: 0, value: 0 };
  const signed = await sender.wallet.signTransaction(tx);
  const hash = ethers.keccak256(signed);
  let timer;
  const p = new Promise((resolve, reject) => {
    waiters.set(hash, { resolve, reject });
    timer = setTimeout(() => { waiters.delete(hash); reject(new Error("timeout waiting for receipt " + hash)); }, timeoutMs);
  });
  const submitEpoch = Date.now();
  const t0 = now(); // latency clock starts immediately before eth_sendRawTransaction
  await rpc("eth_sendRawTransaction", [signed]);
  sender.nonce++;
  const rc = await p;
  clearTimeout(timer);
  if (rc.status !== 1) throw new Error("transaction reverted: " + hash);
  const row = { experiment: tag.experiment, variant: tag.variant, concurrency: tag.concurrency, submit_ms: submitEpoch, latency_ms: r3(rc.t - t0), gasUsed: rc.gasUsed, block: rc.block, tDone: rc.t };
  if (tag.record !== false) rows.push(row);
  return row;
}

function javaVersion() {
  const { spawnSync } = require("child_process");
  const java = path.join(process.env.BESU_JAVA_HOME || path.join(ROOT, "tools", "jdk-25.0.5.1+2"), "bin", "java");
  const r = spawnSync(java, ["-version"], { encoding: "utf8" });
  return (r.stderr || r.stdout || "").trim().split(/\r?\n/).join(" | ");
}
function machine() {
  const cpus = os.cpus();
  let physical = null, osCaption = null;
  if (process.platform === "win32") {
    try {
      const out = execFileSync("powershell", ["-NoProfile", "-Command", "(Get-CimInstance Win32_Processor | Measure-Object NumberOfCores -Sum).Sum; (Get-CimInstance Win32_OperatingSystem).Caption"], { encoding: "utf8" }).trim().split(/\r?\n/);
      physical = Number(out[0]); osCaption = out[1].trim();
    } catch (e) { /* leave null */ }
  }
  return { cpu_model: cpus[0].model.trim(), logical_cores: cpus.length, physical_cores: physical, ram_gb: r3(os.totalmem() / 2 ** 30), os: (osCaption || os.type()) + " " + os.release() + " (" + os.arch() + ")", node_js: process.version };
}

async function main() {
  const tStart = new Date();
  const besuVersion = net.version();
  const ready = await net.waitReady();
  chainId = Number(await rpc("eth_chainId"));
  const genesis = JSON.parse(fs.readFileSync(path.join(net.NET, "genesis.json"), "utf8"));
  const head0 = await rpc("eth_getBlockByNumber", ["latest", false]);
  const chain = {
    chain_id: chainId,
    block_gas_limit: Number(head0.gasLimit),
    base_fee_per_gas: Number(head0.baseFeePerGas),
    min_gas_price: Number(await rpc("eth_gasPrice")),
    shanghai_active_from_genesis: genesis.config.shanghaiTime === 0 && head0.withdrawalsRoot !== undefined && head0.withdrawalsRoot !== null,
    cancun_active_from_genesis: genesis.config.cancunTime === 0 && head0.parentBeaconBlockRoot !== undefined && head0.parentBeaconBlockRoot !== null,
    validators_in_set: ready.validators.length,
    peers_per_node: ready.status.map((s) => s.peers),
  };
  console.log("besu", besuVersion, JSON.stringify(chain));
  watcher();

  const deployer = new ethers.Wallet(fs.readFileSync(path.join(net.NET, "deployer.key"), "utf8").trim());
  const dep = makeSender(deployer, Number(await rpc("eth_getTransactionCount", [deployer.address, "latest"])));
  const cert = ethers.Wallet.createRandom(); // fresh certifier, key kept in memory only
  const art = JSON.parse(fs.readFileSync(path.join(ROOT, "artifacts", "contracts", "SettlementAnchorSig.sol", "SettlementAnchorSig.json"), "utf8"));
  const iface = new ethers.Interface(art.abi);
  const coder = ethers.AbiCoder.defaultAbiCoder();

  // deploy
  const initcode = ethers.concat([art.bytecode, coder.encode(["address"], [cert.address])]);
  const depSigned = await deployer.signTransaction({ type: 0, chainId, nonce: dep.nonce, data: initcode, gasLimit: 3000000, gasPrice: 0 });
  const depHash = ethers.keccak256(depSigned);
  const depP = new Promise((resolve) => waiters.set(depHash, { resolve }));
  await rpc("eth_sendRawTransaction", [depSigned]); dep.nonce++;
  const depRc = await depP;
  if (depRc.status !== 1) throw new Error("deployment failed");
  const addr = (await rpc("eth_getTransactionReceipt", [depHash])).contractAddress;
  const onchainCert = coder.decode(["address"], await rpc("eth_call", [{ to: addr, data: iface.encodeFunctionData("certifier") }, "latest"]))[0];
  if (onchainCert.toLowerCase() !== cert.address.toLowerCase()) throw new Error("certifier mismatch");
  console.log("deployed at", addr, "gas", depRc.gasUsed);

  const dataLeaves = (b) => iface.encodeFunctionData("anchorLeaves", [Array.from({ length: b }, rnd)]);
  const dataAttested = (b) => {
    const leaves = Array.from({ length: b }, rnd);
    const digest = ethers.keccak256(coder.encode(["address", "bytes32", "uint32"], [addr, merkleRoot(leaves), b]));
    return iface.encodeFunctionData("anchorLeavesAttested", [leaves, cert.signingKey.sign(digest).serialized]);
  };
  const build = { anchorLeaves: dataLeaves, anchorLeavesAttested: dataAttested };

  // warm-up, as in measure_sig.js (first write to head / nBatches is not part of any measurement)
  await sendTx(dep, addr, iface.encodeFunctionData("anchorRoot", [rnd(), 1]), { record: false });

  // fund sender accounts (fresh keys, memory only)
  const maxC = Math.max(...LEVELS);
  const senders = Array.from({ length: maxC }, () => makeSender(ethers.Wallet.createRandom(), 0));
  for (const s of senders) {
    const signed = await deployer.signTransaction({ type: 0, chainId, nonce: dep.nonce++, to: s.wallet.address, value: ethers.parseEther("1"), gasLimit: 21000, gasPrice: 0 });
    await rpc("eth_sendRawTransaction", [signed]);
  }
  for (let k = 0; ; k++) {
    const bal = BigInt(await rpc("eth_getBalance", [senders[maxC - 1].wallet.address, "latest"]));
    if (bal > 0n) break;
    if (k > 300) throw new Error("funding not mined");
    await sleep(200);
  }
  console.log("funded", maxC, "sender accounts");

  // ---- 5a gas check ----
  const ref = JSON.parse(fs.readFileSync(path.join(OUT, "gas_sig.json"), "utf8"));
  const gasRows = [];
  let maxRel = 0;
  for (const b of GAS_BS) {
    const refRow = ref.rows.find((r) => r.b === b);
    const o = { b, samples_per_variant: GAS_REPS };
    for (const [variant, key] of [["anchorLeaves", "leaves"], ["anchorLeavesAttested", "attested"]]) {
      const g = [];
      for (let r = 0; r < GAS_REPS; r++) g.push((await sendTx(dep, addr, build[variant](b), { experiment: "gas_b" + b, variant, concurrency: 1 })).gasUsed);
      const m = mean(g), rel = Math.abs(m - refRow[key]) / refRow[key];
      maxRel = Math.max(maxRel, rel);
      o[key] = { besu_gas_samples: g, besu_mean_gas: r3(m), hardhat_gas: refRow[key], rel_diff: rel };
    }
    gasRows.push(o);
    console.log("gas b", b, JSON.stringify(o));
  }

  // ---- 5b latency ----
  const latency = {};
  for (const variant of ["anchorLeaves", "anchorLeavesAttested"]) {
    const l = [];
    for (let i = 0; i < LAT_N; i++) l.push((await sendTx(dep, addr, build[variant](B), { experiment: "latency", variant, concurrency: 1 })).latency_ms);
    latency[variant] = latStats(l);
    console.log("latency", variant, JSON.stringify(latency[variant]));
  }

  // ---- 5c throughput (closed loop) + 5d block intervals during load ----
  const intervalStats = (bl) => {
    const hdr = [], seen = [];
    for (let i = 1; i < bl.length; i++) { hdr.push(bl[i].timestamp - bl[i - 1].timestamp); seen.push(bl[i].seen - bl[i - 1].seen); }
    return {
      blocks: bl.length, intervals: hdr.length,
      header_timestamp_mean_s: r3(mean(hdr)), header_timestamp_max_s: Math.max(...hdr),
      client_observed_mean_ms: r3(mean(seen)), client_observed_max_ms: r3(Math.max(...seen)),
    };
  };
  const throughput = [];
  const loadBlocks = [];
  for (const c of LEVELS) {
    for (const s of senders.slice(0, c)) s.nonce = Number(await rpc("eth_getTransactionCount", [s.wallet.address, "latest"]));
    const t0 = now(), deadline = t0 + LOAD_S * 1000;
    const done = [];
    await Promise.all(senders.slice(0, c).map(async (s) => {
      while (now() < deadline) done.push(await sendTx(s, addr, dataLeaves(B), { experiment: "throughput", variant: "anchorLeaves", concurrency: c }));
    }));
    const tEnd = now();
    const inWindow = done.filter((d) => d.tDone <= deadline);
    const bl = blocks.filter((b) => b.seen >= t0 && b.seen <= deadline);
    loadBlocks.push(...bl);
    const lv = {
      concurrency: c, window_s: LOAD_S, variant: "anchorLeaves", batch_size: B,
      committed_tx_in_window: inWindow.length,
      tx_completed_after_window: done.length - inWindow.length,
      tx_per_s: r3(inWindow.length / LOAD_S),
      settled_receipts_per_s: r3((inWindow.length * B) / LOAD_S),
      latency: latStats(inWindow.map((d) => d.latency_ms)),
      p95_latency_ms: r3(pct(inWindow.map((d) => d.latency_ms), 0.95)),
      max_tx_in_one_block: Math.max(...bl.map((b) => b.txs)),
      block_interval: intervalStats(bl),
      drain_ms_after_window: r3(tEnd - deadline),
    };
    throughput.push(lv);
    console.log("throughput", JSON.stringify(lv));
  }
  // intervals are computed inside each load window only (not across the gaps between levels)
  const allHdr = [], allSeen = [];
  {
    let k = 0;
    for (const lv of throughput) {
      const n = lv.block_interval.blocks; const bl = loadBlocks.slice(k, k + n); k += n;
      for (let i = 1; i < bl.length; i++) { allHdr.push(bl[i].timestamp - bl[i - 1].timestamp); allSeen.push(bl[i].seen - bl[i - 1].seen); }
    }
  }
  const finality = {
    note: "QBFT has immediate finality: a block is final when committed, so the block interval is the finality cadence. Intervals are taken between consecutive blocks inside the three load windows.",
    samples: allHdr.length,
    header_timestamp_mean_s: r3(mean(allHdr)), header_timestamp_max_s: Math.max(...allHdr),
    client_observed_mean_ms: r3(mean(allSeen)), client_observed_max_ms: r3(Math.max(...allSeen)),
  };
  console.log("finality", JSON.stringify(finality));

  // ---- 5e fault test ----
  const fault = {};
  net.stopNode(4);
  await sleep(5000);
  dep.nonce = Number(await rpc("eth_getTransactionCount", [deployer.address, "latest"]));
  const bStartF = lastSeen, iStartF = blocks.length;
  const fl = [];
  for (let i = 0; i < FAULT_N; i++) fl.push((await sendTx(dep, addr, dataLeaves(B), { experiment: "fault_3of4", variant: "anchorLeaves", concurrency: 1 })).latency_ms);
  const fBlocks = blocks.slice(iStartF);
  fault.one_validator_stopped = {
    stopped_node: 4, running_validators: 3, validators_in_set: (await rpc("qbft_getValidatorsByBlockNumber", ["latest"])).length,
    peers_of_node1: Number(await rpc("net_peerCount")),
    variant: "anchorLeaves", batch_size: B, latency: latStats(fl),
    blocks_committed_during_test: lastSeen - bStartF, blocks_still_commit: lastSeen > bStartF && fl.length === FAULT_N,
    block_interval: intervalStats(fBlocks),
  };
  console.log("fault 3/4", JSON.stringify(fault.one_validator_stopped));

  net.stopNode(3);
  await sleep(3000); // let any block already in flight land before the observation window
  const h0 = Number(await rpc("eth_blockNumber")); const tH = now();
  let hMax = h0;
  while (now() - tH < HALT_S * 1000) { await sleep(1000); hMax = Math.max(hMax, Number(await rpc("eth_blockNumber"))); }
  fault.two_validators_stopped = {
    stopped_nodes: [3, 4], running_validators: 2, observation_s: r3((now() - tH) / 1000),
    block_at_start: h0, block_at_end: hMax, new_blocks: hMax - h0, chain_halted: hMax === h0,
  };
  console.log("fault 2/4", JSON.stringify(fault.two_validators_stopped));

  const tR = now();
  net.startNode(3); net.startNode(4);
  let recovered = false;
  while (now() - tR < 600000) {
    const st = await net.status();
    const bn = Number(await rpc("eth_blockNumber"));
    if (bn > hMax + 2 && st.every((s) => s.block !== null && s.peers === 3 && Math.abs(s.block - bn) <= 2)) { recovered = true; break; }
    await sleep(500);
  }
  const tRec = now() - tR;
  let post = null;
  if (recovered) {
    dep.nonce = Number(await rpc("eth_getTransactionCount", [deployer.address, "latest"]));
    post = await sendTx(dep, addr, dataLeaves(B), { experiment: "post_restart", variant: "anchorLeaves", concurrency: 1 });
  }
  fault.restart = { restarted_nodes: [3, 4], recovered, time_to_all_4_synced_and_producing_s: r3(tRec / 1000), tx_committed_after_restart: !!post, node_status: await net.status() };
  console.log("restart", JSON.stringify(fault.restart));

  watching = false;
  const nBatches = Number(coder.decode(["uint256"], await rpc("eth_call", [{ to: addr, data: iface.encodeFunctionData("nBatches") }, "latest"]))[0]);

  // ---- outputs ----
  const csv = ["experiment,variant,concurrency,submit_ms,latency_ms,gasUsed,block"];
  for (const r of rows) csv.push([r.experiment, r.variant, r.concurrency, r.submit_ms, r.latency_ms, r.gasUsed, r.block].join(","));
  fs.writeFileSync(path.join(OUT, `besu_qbft_raw${SUFFIX}.csv`), csv.join("\n") + "\n");
  const srcHashes = JSON.parse(fs.readFileSync(path.join(ROOT, "contracts", "SOURCES.sha256.json"), "utf8"));
  const result = {
    meta: {
      date: tStart.toISOString(), finished: new Date().toISOString(),
      besu_version: besuVersion, besu_release: "26.11.3 (official release zip from github.com/hyperledger/besu)",
      java: javaVersion(),
      consensus: "QBFT", fork: "cancun", evm_version_compiled: "cancun", solc: "0.8.24", optimizer_runs: 200,
      node_count: net.N, validator_count: net.N, block_period_s: net.BLOCK_PERIOD_S, qbft_request_timeout_s: net.REQUEST_TIMEOUT_S,
      deployment: "4 native Besu processes on one Windows host (127.0.0.1), not Docker; JVM heap limit " + net.JVM_HEAP + " per node",
      chain, machine: machine(),
      contract: "SettlementAnchorSig", contract_address: addr, deploy_gas: depRc.gasUsed, hardhat_deploy_gas: ref.meta.deploy_gas_sig,
      source_sha256: srcHashes, batches_anchored_on_chain: nBatches,
      method: {
        client: "single Node.js process, raw signed legacy transactions (gasPrice 0) via HTTP JSON-RPC to validator 1",
        latency: "time from just before eth_sendRawTransaction to the moment the client has read the receipt of the including block (1 confirmation; QBFT blocks are final)",
        receipt_detection: `one poller calls eth_blockNumber every ${POLL_MS} ms and reads eth_getBlockReceipts for each new block`,
        percentiles: "linear interpolation between order statistics",
        latency_sequential: "transactions sent one at a time; each is submitted right after the previous receipt, so submissions are phase-locked to block arrival",
        throughput: `closed loop, one funded sender account per concurrency slot, ${LOAD_S} s window; only transactions whose receipt was read inside the window are counted`,
        leaves: "random 32-byte values; Merkle tree and attestation digest built as in code/v4/measure_sig.js",
      },
      raw_rows: rows.length, raw_file: `besu_qbft_raw${SUFFIX}.csv`,
    },
    gas_check: { batch_sizes: GAS_BS, samples_per_cell: GAS_REPS, reference: "code/out/gas_sig.json", largest_relative_difference: maxRel, largest_relative_difference_pct: r3(maxRel * 100), rows: gasRows },
    latency: { batch_size: B, samples_per_variant: LAT_N, anchorLeaves: latency.anchorLeaves, anchorLeavesAttested: latency.anchorLeavesAttested },
    throughput: { batch_size: B, variant: "anchorLeaves", window_s: LOAD_S, levels: throughput },
    finality,
    fault_test: fault,
  };
  fs.writeFileSync(path.join(OUT, `besu_qbft${SUFFIX}.json`), JSON.stringify(result, null, 1) + "\n");
  console.log("wrote", path.join(OUT, `besu_qbft${SUFFIX}.json`), "rows", rows.length, watcherError ? "(watcher saw transient RPC errors)" : "");
}
main().then(() => process.exit(0)).catch((e) => { console.error(e); process.exit(1); });
