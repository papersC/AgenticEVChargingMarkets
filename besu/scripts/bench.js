// Benchmark of the anchor contract on the local 4-validator Besu QBFT network.
// Writes ../results/besu_qbft.json (summary) and ../results/besu_qbft_raw.csv (one row per tx).
// Node control (fault test) uses scripts/node.sh, so EVB_BESU_BIN / EVB_WORK must be set.
const path = require("path");
const fs = require("fs");
const os = require("os");
const crypto = require("crypto");
const { execFileSync } = require("child_process");
const { ethers } = require("../../contracts/node_modules/ethers");
const { wallets } = require("./accounts");

const ROOT = path.resolve(__dirname, "../..");
const RPC = (i) => `http://127.0.0.1:${8545 + i}`;
const art = (name) => JSON.parse(fs.readFileSync(
  path.join(ROOT, `contracts/artifacts/contracts/${name}.sol/${name}.json`)));
const CERT_KEY = "0x" + crypto.createHash("sha256").update("ev-market-test-certifier").digest("hex");
const LOAD_S = Number(process.env.EVB_LOAD_SECONDS || 60);
const SEQ_N = Number(process.env.EVB_SEQ_N || 200);
const FAULT_N = Number(process.env.EVB_FAULT_N || 50);
const HALT_S = Number(process.env.EVB_HALT_SECONDS || 30);
const B = 16;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const now = () => Number(process.hrtime.bigint() / 1000000n);
let ctr = 0;
const rnd = () => "0x" + crypto.createHash("sha256").update("besu-leaf-" + ctr++).digest("hex");
const node = (cmd, i) => execFileSync(path.join(__dirname, "node.sh"), [cmd, String(i)], { stdio: "inherit" });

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
const pct = (a, p) => { const s = [...a].sort((x, y) => x - y); const k = (s.length - 1) * p / 100; const f = Math.floor(k), c = Math.ceil(k); return s[f] + (s[c] - s[f]) * (k - f); };
const stats = (a) => ({ n: a.length, mean: a.reduce((x, y) => x + y, 0) / a.length, median: pct(a, 50), p95: pct(a, 95), p99: pct(a, 99) });

async function main() {
  const provider = new ethers.JsonRpcProvider(RPC(0), undefined, { staticNetwork: true, batchMaxCount: 1 });
  const W = wallets().map((w) => w.connect(provider));
  const cert = new ethers.Wallet(CERT_KEY);
  const chainId = Number((await provider.getNetwork()).chainId);
  const nonces = await Promise.all(W.map((w) => provider.getTransactionCount(w.address, "pending")));
  const raw = [];

  async function waitReceipt(hash, timeoutMs = 120000) {
    const t0 = now();
    while (now() - t0 < timeoutMs) {
      const r = await provider.send("eth_getTransactionReceipt", [hash]);
      if (r) return r;
      await sleep(20);
    }
    throw new Error("receipt timeout " + hash);
  }
  // send one signed tx and wait for its receipt; returns latency and gas
  async function sendTx(k, to, data, gasLimit, exp, variant, b, conc) {
    const tx = { to, data, nonce: nonces[k]++, gasLimit, gasPrice: 0n, chainId, type: 0 };
    const signed = await W[k].signTransaction(tx);
    const t0 = now();
    const hash = await provider.send("eth_sendRawTransaction", [signed]);
    const rc = await waitReceipt(hash);
    const lat = now() - t0;
    if (rc.status !== "0x1") throw new Error("tx failed " + hash);
    const row = { exp, variant, b, conc, t_send_ms: t0, latency_ms: lat, gas: Number(rc.gasUsed), block: Number(rc.blockNumber) };
    raw.push(row);
    return row;
  }

  // deploy
  const A = art("SettlementAnchor");
  const fac = new ethers.ContractFactory(A.abi, A.bytecode);
  const depTx = await fac.getDeployTransaction(cert.address);
  const signedDep = await W[0].signTransaction({ ...depTx, nonce: nonces[0]++, gasLimit: 3000000n, gasPrice: 0n, chainId, type: 0 });
  const depHash = await provider.send("eth_sendRawTransaction", [signedDep]);
  const depRc = await waitReceipt(depHash);
  const addr = depRc.contractAddress;
  const iface = new ethers.Interface(A.abi);
  console.log("deployed", addr, "gas", Number(depRc.gasUsed));
  await sendTx(0, addr, iface.encodeFunctionData("anchorRoot", [rnd(), 1]), 200000n, "warmup", "root", 1, 1);

  const leavesData = (b) => iface.encodeFunctionData("anchorLeaves", [Array.from({ length: b }, rnd)]);
  const attData = async (b) => {
    const L = Array.from({ length: b }, rnd);
    const sig = await cert.signMessage(ethers.getBytes(merkleRoot(L)));
    return iface.encodeFunctionData("anchorLeavesAttested", [L, sig]);
  };
  const GL = 2000000n;

  // 1) gas comparison with Hardhat
  const hh = JSON.parse(fs.readFileSync(path.join(ROOT, "results/gas_hardhat.json")));
  const hrow = Object.fromEntries(hh.rows.map((r) => [r.b, r]));
  const gasCmp = [];
  for (const b of [1, 4, 16, 64]) {
    for (const [variant, mk] of [["leaves", async () => leavesData(b)], ["attested", () => attData(b)]]) {
      const g = [];
      for (let r = 0; r < 3; r++) g.push((await sendTx(0, addr, await mk(), GL, "gas", variant, b, 1)).gas);
      const mean = g.reduce((x, y) => x + y, 0) / g.length;
      gasCmp.push({ b, variant, besu_mean: mean, hardhat: hrow[b][variant], rel_diff_pct: 100 * Math.abs(mean - hrow[b][variant]) / hrow[b][variant] });
    }
  }
  console.log("gas comparison done");

  // 2) sequential latency
  const seq = {};
  for (const [variant, mk] of [["leaves", async () => leavesData(B)], ["attested", () => attData(B)]]) {
    const lat = [];
    for (let k = 0; k < SEQ_N; k++) lat.push((await sendTx(0, addr, await mk(), GL, "sequential", variant, B, 1)).latency_ms);
    seq[variant] = stats(lat);
    console.log("sequential", variant, JSON.stringify(seq[variant]));
  }

  // block observer: client-side arrival of new heads
  const seen = [];
  let observing = false;
  async function observe() {
    let last = await provider.getBlockNumber();
    while (observing) {
      const n = await provider.getBlockNumber();
      if (n > last) { for (let x = last + 1; x <= n; x++) seen.push({ n: x, t: now() }); last = n; }
      await sleep(10);
    }
  }

  // 3) closed-loop load with C concurrent senders
  const loads = [];
  const intervalsS = [];
  const seenGapsMs = [];
  for (const C of [1, 8, 32]) {
    const tEnd = now() + LOAD_S * 1000;
    const lat = [];
    seen.length = 0; observing = true; const obs = observe();
    const b0 = await provider.getBlockNumber();
    await Promise.all(Array.from({ length: C }, async (_, j) => {
      const k = 1 + j;
      while (now() < tEnd) lat.push((await sendTx(k, addr, leavesData(B), GL, "load", "leaves", B, C)).latency_ms);
    }));
    observing = false; await obs;
    const b1 = await provider.getBlockNumber();
    let maxTx = 0;
    const ts = [];
    for (let x = b0 + 1; x <= b1; x++) {
      const blk = await provider.getBlock(x);
      ts.push(Number(blk.timestamp)); maxTx = Math.max(maxTx, blk.transactions.length);
    }
    for (let x = 1; x < ts.length; x++) intervalsS.push(ts[x] - ts[x - 1]);
    for (let x = 1; x < seen.length; x++) seenGapsMs.push(seen[x].t - seen[x - 1].t);
    const s = stats(lat);
    loads.push({ conc: C, tx: lat.length, tps: lat.length / LOAD_S, receipts_per_s: lat.length * B / LOAD_S, ...s, max_tx_per_block: maxTx });
    console.log("load", C, JSON.stringify(loads[loads.length - 1]));
  }

  // 4) one validator stopped
  node("stop", 3);
  await sleep(2000);
  const fb0 = await provider.getBlockNumber();
  const flat = [];
  for (let k = 0; k < FAULT_N; k++) flat.push((await sendTx(0, addr, leavesData(B), GL, "fault", "leaves", B, 1)).latency_ms);
  const fb1 = await provider.getBlockNumber();
  const fts = [];
  for (let x = fb0; x <= fb1; x++) fts.push(Number((await provider.getBlock(x)).timestamp));
  const fint = fts.slice(1).map((t, x) => t - fts[x]);
  const fault = { ...stats(flat), blocks: fb1 - fb0, interval_mean_s: fint.reduce((x, y) => x + y, 0) / fint.length, interval_max_s: Math.max(...fint) };
  console.log("fault", JSON.stringify(fault));

  // 5) two validators stopped: the chain must halt (no fork)
  node("stop", 2);
  await sleep(3000);
  const h0 = await provider.getBlockNumber();
  await sleep(HALT_S * 1000);
  const h1 = await provider.getBlockNumber();
  const halt = { seconds: HALT_S, new_blocks: h1 - h0 };
  console.log("halt", JSON.stringify(halt));

  // 6) recovery: restart both and wait until all four nodes agree and the head advances
  const tR = now();
  node("start", 2); node("start", 3);
  const P = [0, 1, 2, 3].map((i) => new ethers.JsonRpcProvider(RPC(i), undefined, { staticNetwork: true }));
  let recovered = null;
  while (now() - tR < 600000) {
    try {
      const ns = await Promise.all(P.map((p) => p.getBlockNumber()));
      if (Math.min(...ns) === Math.max(...ns) && ns[0] > h1) { recovered = (now() - tR) / 1000; break; }
    } catch (e) { /* node still starting */ }
    await sleep(500);
  }
  console.log("recovered after", recovered, "s");

  const cpu = os.cpus();
  const summary = {
    besu_version: process.env.EVB_BESU_VERSION || "unknown", validators: 4, block_period_s: 1, request_timeout_s: 4,
    chain_id: chainId, gas_limit: 30000000, batch: B, deploy_gas: Number(depRc.gasUsed),
    host: { cpu: cpu[0].model.trim(), logical_cpus: cpu.length, ram_gb: Math.round(os.totalmem() / 2 ** 30), besu_cpus: process.env.EVB_CPUS || process.env.EVB_CPUS || "all" },
    gas_comparison: gasCmp, gas_max_rel_diff_pct: Math.max(...gasCmp.map((r) => r.rel_diff_pct)),
    sequential: seq, load_seconds: LOAD_S, load: loads,
    interval: { samples: intervalsS.length, mean_s: intervalsS.reduce((x, y) => x + y, 0) / intervalsS.length, max_s: Math.max(...intervalsS),
      seen_mean_ms: seenGapsMs.reduce((x, y) => x + y, 0) / seenGapsMs.length, seen_max_ms: Math.max(...seenGapsMs) },
    fault, halt, recovery_s: recovered, raw_rows: raw.length,
  };
  fs.writeFileSync(path.join(ROOT, "results/besu_qbft.json"), JSON.stringify(summary, null, 1));
  const cols = Object.keys(raw[0]);
  fs.writeFileSync(path.join(ROOT, "results/besu_qbft_raw.csv"), [cols.join(",")].concat(raw.map((r) => cols.map((c) => r[c]).join(","))).join("\n") + "\n");
  console.log("done", raw.length, "rows");
  process.exit(0);
}
main().catch((e) => { console.error(e); process.exit(1); });
