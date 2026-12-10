// Measures gas of every anchoring variant for batch sizes 1..64 on the Hardhat network.
// Writes ../results/gas_hardhat.json. Leaves are deterministic pseudo-random 32-byte values.
const hre = require("hardhat");
const { ethers } = hre;
const crypto = require("crypto");
const fs = require("fs");
const path = require("path");

let ctr = 0;
const rnd = () => "0x" + crypto.createHash("sha256").update("leaf-" + ctr++).digest("hex");
// Deterministic, publicly known test key for the certifier (not a secret).
const CERT_KEY = "0x" + crypto.createHash("sha256").update("ev-market-test-certifier").digest("hex");

function merkle(leaves) {
  let lv = leaves.map((x) => Buffer.from(x.slice(2), "hex"));
  const levels = [lv];
  while (lv.length > 1) {
    const nx = [];
    for (let i = 0; i < lv.length; i += 2) {
      const a = lv[i], b = i + 1 < lv.length ? lv[i + 1] : lv[i];
      nx.push(crypto.createHash("sha256").update(Buffer.concat([a, b])).digest());
    }
    lv = nx; levels.push(lv);
  }
  return { root: "0x" + lv[0].toString("hex"), levels };
}
function proof(levels, idx) {
  const p = [];
  for (const lv of levels.slice(0, -1)) {
    const sib = idx ^ 1;
    const node = sib < lv.length ? lv[sib] : lv[idx];
    p.push("0x" + node.toString("hex")); idx >>= 1;
  }
  return p;
}

async function main() {
  const cert = new ethers.Wallet(CERT_KEY);
  const forger = new ethers.Wallet("0x" + crypto.createHash("sha256").update("forger").digest("hex"));
  const sign = (w, m) => w.signMessage(ethers.getBytes(m));
  const C = await ethers.getContractFactory("SettlementAnchor");
  const c = await C.deploy(cert.address); await c.waitForDeployment();
  const dep = await ethers.provider.getTransactionReceipt(c.deploymentTransaction().hash);
  const T = await ethers.getContractFactory("LowCarbonToken");
  const [owner] = await ethers.getSigners();
  const tok = await T.deploy(owner.address); await tok.waitForDeployment();
  const gasOf = async (txp) => Number((await (await txp).wait()).gasUsed);
  await gasOf(c.anchorRoot(rnd(), 1));          // warm-up: non-zero head (steady state)
  const REPS = 3;
  const rows = [];
  for (let b = 1; b <= 64; b++) {
    const acc = { root: 0, leaves: 0, unique: 0, attested: 0, signed: 0, single: 0, schedule: 0, verify: 0, dispute: 0 };
    for (let r = 0; r < REPS; r++) {
      const leaves = Array.from({ length: b }, rnd);
      const sids = Array.from({ length: b }, rnd);
      const { root, levels } = merkle(leaves);
      acc.root += await gasOf(c.anchorRoot(root, b));
      acc.leaves += await gasOf(c.anchorLeaves(leaves));
      const id = Number(await c.nBatches()) - 1;
      if ((await c.roots(id)) !== root) throw new Error("root mismatch at b=" + b);
      const k = b - 1; const pf = proof(levels, k);
      if (!(await c.verify(id, leaves[k], pf, k))) throw new Error("proof failed b=" + b);
      acc.verify += Number(await c.verify.estimateGas(id, leaves[k], pf, k));
      acc.unique += await gasOf(c.anchorLeavesUnique(leaves, sids));
      acc.attested += await gasOf(c.anchorLeavesAttested(leaves, await sign(cert, root)));
      const sigs = []; for (const l of leaves) sigs.push(await sign(cert, l));
      acc.signed += await gasOf(c.anchorLeavesSigned(leaves, sigs));
      const sid2 = Number(await c.nBatches()) - 1;
      if (!(await c.disputeClaim(sid2, leaves[k], pf, k, sigs[k]))) throw new Error("dispute failed b=" + b);
      acc.dispute += Number(await c.disputeClaim.estimateGas(sid2, leaves[k], pf, k, sigs[k]));
      acc.single += await gasOf(c.anchorSingle(leaves[0]));
      acc.schedule += await gasOf(c.logSchedule(root, b));
    }
    for (const k in acc) acc[k] /= REPS;
    rows.push({ b, ...acc });
    if (b % 8 === 0) console.log("b", b, JSON.stringify(acc));
  }
  // G4: duplicate session identifier is rejected
  let dupRejected = false;
  const s = rnd();
  await (await c.anchorLeavesUnique([rnd()], [s])).wait();
  try { await (await c.anchorLeavesUnique([rnd()], [s])).wait(); } catch (e) { dupRejected = true; }
  // forged signatures are rejected in all three signature paths
  const L = [rnd(), rnd()]; const { root: R2, levels: lv2 } = merkle(L);
  let forged = { attested: false, signed: false, dispute: false };
  try { await (await c.anchorLeavesAttested(L, await sign(forger, R2))).wait(); } catch (e) { forged.attested = true; }
  try { await (await c.anchorLeavesSigned(L, [await sign(forger, L[0]), await sign(cert, L[1])])).wait(); } catch (e) { forged.signed = true; }
  await (await c.anchorLeavesSigned(L, [await sign(cert, L[0]), await sign(cert, L[1])])).wait();
  const idL = Number(await c.nBatches()) - 1;
  forged.dispute = !(await c.disputeClaim(idL, L[0], proof(lv2, 0), 0, await sign(forger, L[0])));
  // token-style reference market: one purchase per session
  const st = ethers.id("S00"), st2 = ethers.id("S01");
  await (await tok.registerStation(st, 1)).wait();
  await (await tok.registerStation(st2, 2)).wait();
  await gasOf(tok.purchase(st, rnd(), 1000));   // warm-up
  let tokRen = 0, tokOther = 0;
  for (let r = 0; r < REPS; r++) { tokRen += await gasOf(tok.purchase(st, rnd(), 25000)); tokOther += await gasOf(tok.purchase(st2, rnd(), 25000)); }
  const meta = {
    hardhat: require("hardhat/package.json").version, solc: "0.8.24", optimizer_runs: 200, evm: "cancun",
    deploy_gas: Number(dep.gasUsed), reps: REPS, duplicate_rejected: dupRejected, forged_rejected: forged,
    token_purchase_renewable: tokRen / REPS, token_purchase_other: tokOther / REPS,
  };
  const out = path.resolve(__dirname, "../../results/gas_hardhat.json");
  fs.writeFileSync(out, JSON.stringify({ meta, rows }, null, 1));
  console.log(JSON.stringify(meta));
}
main().catch((e) => { console.error(e); process.exit(1); });
