// Network setup / start / stop for a local 4-validator Besu QBFT network (native processes).
// Usage: node scripts/net.js setup [--force] | start [i..] | stop [i..] | status | version
// Private keys are written to network/ (git-ignored) and are never printed.
const fs = require("fs");
const path = require("path");
const { spawn, execFileSync } = require("child_process");
const { ethers } = require("ethers");

const ROOT = path.join(__dirname, "..");
const NET = path.join(ROOT, "network");
const LOGS = path.join(ROOT, "logs");
const BESU_HOME = process.env.BESU_HOME || path.join(ROOT, "tools", "besu-26.11.3");
const JAVA_HOME = process.env.BESU_JAVA_HOME || path.join(ROOT, "tools", "jdk-25.0.5.1+2");
const JAVA = path.join(JAVA_HOME, "bin", process.platform === "win32" ? "java.exe" : "java");
// Besu is started by calling java directly with the same JVM options as the release's bin/besu(.bat)
// launcher (DEFAULT_JVM_OPTS of Besu 26.11.3) plus the heap limit below. This avoids cmd.exe quoting
// problems and gives one process per node.
const JVM_OPTS = (heap) => [
  "-Dvertx.disableFileCPResolving=true", "-XX:+ExitOnOutOfMemoryError", "-XX:-UseBASE64Intrinsics",
  "-XX:+UnlockDiagnosticVMOptions", "-XX:-ReduceAllocationMerges", `-Dbesu.home=${BESU_HOME}`,
  "-Dlog4j.shutdownHookEnabled=false", "-Dlog4j2.formatMsgNoLookups=true",
  "-Djava.util.logging.manager=org.apache.logging.log4j.jul.LogManager",
  "--add-opens", "java.base/sun.security.provider=ALL-UNNAMED", "--add-opens", "java.base/java.util=ALL-UNNAMED",
  "-Dio.netty.tryReflectionSetAccessible=true", "--add-exports", "java.base/jdk.internal.misc=ALL-UNNAMED",
  "--add-opens", "java.base/java.nio=ALL-UNNAMED", "--enable-native-access=ALL-UNNAMED",
  "-XX:MaxHeapFreeRatio=30", "-XX:MinHeapFreeRatio=10", "-XX:MaxGCPauseMillis=100", "-XX:+UseCompactObjectHeaders",
  "-XX:StartFlightRecording,settings=default.jfc", "-Xlog:jfr*=error", "--sun-misc-unsafe-memory-access=allow",
  heap, "-classpath", path.join(BESU_HOME, "lib", "*"), "org.hyperledger.besu.Besu",
];
const N = 4;
const CHAIN_ID = 1337;
const BLOCK_PERIOD_S = 1;
const REQUEST_TIMEOUT_S = 4;
const GAS_LIMIT = 30000000;
const JVM_HEAP = "-Xmx2g";
const rpcPort = (i) => 8544 + i; // 8545..8548
const p2pPort = (i) => 30302 + i; // 30303..30306
const rpcUrl = (i) => `http://127.0.0.1:${rpcPort(i)}`;
const env = () => ({ ...process.env, JAVA_HOME });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function besuSync(args) {
  return execFileSync(JAVA, [...JVM_OPTS("-Xmx1g"), ...args], { env: env(), cwd: NET_OR_ROOT(), encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });
}
function NET_OR_ROOT() { return fs.existsSync(LOGS) ? LOGS : (fs.mkdirSync(LOGS, { recursive: true }), LOGS); }
function version() {
  return besuSync(["--version"]).trim().split(/\r?\n/).pop().trim();
}

function setup(force) {
  if (fs.existsSync(NET)) {
    if (!force) throw new Error("network/ already exists; rerun with --force to regenerate (destroys chain data and keys)");
    fs.rmSync(NET, { recursive: true, force: true });
  }
  fs.mkdirSync(NET, { recursive: true });
  const deployer = ethers.Wallet.createRandom();
  fs.writeFileSync(path.join(NET, "deployer.key"), deployer.privateKey, { mode: 0o600 });
  const cfg = {
    genesis: {
      config: {
        chainId: CHAIN_ID,
        berlinBlock: 0,
        londonBlock: 0,
        shanghaiTime: 0,
        cancunTime: 0,
        zeroBaseFee: true,
        qbft: { blockperiodseconds: BLOCK_PERIOD_S, epochlength: 30000, requesttimeoutseconds: REQUEST_TIMEOUT_S },
      },
      nonce: "0x0",
      timestamp: "0x" + Math.floor(Date.now() / 1000).toString(16),
      gasLimit: "0x" + GAS_LIMIT.toString(16),
      difficulty: "0x1",
      mixHash: "0x63746963616c2062797a616e74696e65206661756c7420746f6c6572616e6365",
      coinbase: "0x0000000000000000000000000000000000000000",
      alloc: { [deployer.address.slice(2).toLowerCase()]: { balance: "0x" + (10n ** 24n).toString(16) } },
    },
    blockchain: { nodes: { generate: true, count: N } },
  };
  const cfgFile = path.join(NET, "qbftConfigFile.json");
  fs.writeFileSync(cfgFile, JSON.stringify(cfg, null, 2));
  const gen = path.join(NET, "gen");
  besuSync(["operator", "generate-blockchain-config", `--config-file=${cfgFile}`, `--to=${gen}`, "--private-key-file-name=key"]);
  fs.copyFileSync(path.join(gen, "genesis.json"), path.join(NET, "genesis.json"));
  const addrs = fs.readdirSync(path.join(gen, "keys")).sort();
  if (addrs.length !== N) throw new Error("expected " + N + " validator keys, got " + addrs.length);
  const enodes = [];
  addrs.forEach((a, k) => {
    const i = k + 1;
    const dir = path.join(NET, "node" + i);
    fs.mkdirSync(path.join(dir, "data"), { recursive: true });
    fs.copyFileSync(path.join(gen, "keys", a, "key"), path.join(dir, "key"));
    const pub = fs.readFileSync(path.join(gen, "keys", a, "key.pub"), "utf8").trim().replace(/^0x/, "");
    enodes.push(`enode://${pub}@127.0.0.1:${p2pPort(i)}`);
  });
  fs.rmSync(gen, { recursive: true, force: true });
  for (let i = 1; i <= N; i++) fs.writeFileSync(path.join(NET, "node" + i, "data", "static-nodes.json"), JSON.stringify(enodes, null, 1));
  fs.writeFileSync(path.join(NET, "network.json"), JSON.stringify({ validators: addrs, enodes, deployer: deployer.address, chainId: CHAIN_ID }, null, 1));
  console.log("genesis written; validators:", addrs.join(", "));
  console.log("deployer address:", deployer.address);
}

function pidOf(i) {
  if (process.platform !== "win32") {
    try { return execFileSync("lsof", ["-t", `-iTCP:${p2pPort(i)}`, "-sTCP:LISTEN"], { encoding: "utf8" }).trim().split("\n")[0] || null; } catch (e) { return null; }
  }
  let out = "";
  try { out = execFileSync("netstat", ["-ano", "-p", "TCP"], { encoding: "utf8" }); } catch (e) { return null; }
  for (const ln of out.split(/\r?\n/)) {
    const f = ln.trim().split(/\s+/);
    if (f.length >= 5 && f[3] === "LISTENING" && f[1].endsWith(":" + p2pPort(i))) return f[4];
  }
  return null;
}

function startNode(i) {
  if (pidOf(i)) return;
  fs.mkdirSync(LOGS, { recursive: true });
  const dir = path.join(NET, "node" + i);
  const args = [
    `--data-path=${path.join(dir, "data")}`,
    `--genesis-file=${path.join(NET, "genesis.json")}`,
    `--node-private-key-file=${path.join(dir, "key")}`,
    "--rpc-http-enabled", "--rpc-http-host=127.0.0.1", `--rpc-http-port=${rpcPort(i)}`,
    "--rpc-http-api=ETH,NET,WEB3,QBFT,ADMIN,TXPOOL", "--host-allowlist=*",
    "--p2p-host=127.0.0.1", `--p2p-port=${p2pPort(i)}`,
    "--discovery-enabled=false", // peers come from data/static-nodes.json (all four validators)
    "--sync-mode=FULL",
    "--min-gas-price=0",
    "--logging=INFO",
  ];
  const log = fs.openSync(path.join(LOGS, `node${i}.log`), "a");
  const cwd = path.join(dir, "data"); // JFR and other JVM side files land in the node's own folder
  const child = spawn(JAVA, [...JVM_OPTS(JVM_HEAP), ...args], { env: env(), cwd, detached: true, windowsHide: true, stdio: ["ignore", log, log] });
  child.unref();
}

function stopNode(i) {
  const pid = pidOf(i);
  if (!pid) return false;
  if (process.platform === "win32") execFileSync("taskkill", ["/PID", pid, "/T", "/F"], { stdio: "ignore" });
  else process.kill(Number(pid), "SIGKILL");
  return true;
}

async function rpc(i, method, params = []) {
  const r = await fetch(rpcUrl(i), { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }) });
  const j = await r.json();
  if (j.error) throw new Error(method + ": " + JSON.stringify(j.error));
  return j.result;
}

async function status() {
  const out = [];
  for (let i = 1; i <= N; i++) {
    const row = { node: i, pid: pidOf(i), block: null, peers: null };
    try { row.block = Number(await rpc(i, "eth_blockNumber")); row.peers = Number(await rpc(i, "net_peerCount")); } catch (e) { /* down */ }
    out.push(row);
  }
  return out;
}

async function waitReady(timeoutMs = 180000) {
  const t0 = Date.now();
  for (;;) {
    try {
      const st = await status();
      const vals = await rpc(1, "qbft_getValidatorsByBlockNumber", ["latest"]);
      if (st.every((s) => s.block !== null && s.block >= 3 && s.peers === N - 1) && vals.length === N) return { status: st, validators: vals };
    } catch (e) { /* not up yet */ }
    if (Date.now() - t0 > timeoutMs) throw new Error("network not ready after " + timeoutMs + " ms");
    await sleep(1000);
  }
}

module.exports = { N, CHAIN_ID, BLOCK_PERIOD_S, REQUEST_TIMEOUT_S, GAS_LIMIT, JVM_HEAP, NET, rpcUrl, rpc, startNode, stopNode, pidOf, status, waitReady, version, sleep };

if (require.main === module) {
  (async () => {
    const [cmd, ...rest] = process.argv.slice(2);
    const ids = rest.filter((x) => /^\d+$/.test(x)).map(Number);
    const all = ids.length ? ids : [1, 2, 3, 4];
    if (cmd === "version") console.log(version());
    else if (cmd === "setup") setup(rest.includes("--force"));
    else if (cmd === "start") {
      all.forEach(startNode);
      if (!ids.length) { const r = await waitReady(); console.log("ready:", JSON.stringify(r.status), "validators:", r.validators.length); }
    } else if (cmd === "stop") { for (const i of all) console.log("node", i, stopNode(i) ? "stopped" : "not running"); }
    else if (cmd === "status") console.log(JSON.stringify(await status()));
    else { console.error("usage: net.js setup [--force] | start [i..] | stop [i..] | status | version"); process.exit(2); }
  })().catch((e) => { console.error(e.message || e); process.exit(1); });
}
