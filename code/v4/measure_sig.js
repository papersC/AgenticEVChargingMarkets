const hre = require("hardhat");
const { ethers } = hre;
const crypto = require("crypto");
const fs = require("fs");
const rnd = () => "0x" + crypto.randomBytes(32).toString("hex");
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
  const cert = ethers.Wallet.createRandom();
  const rawSig = (digest) => cert.signingKey.sign(digest).serialized; // 65 bytes r|s|v
  const gasOf = async (txp) => Number((await (await txp).wait()).gasUsed);
  const C0 = await ethers.getContractFactory("SettlementAnchor");
  const c0 = await C0.deploy(); await c0.waitForDeployment();
  const C = await ethers.getContractFactory("SettlementAnchorSig");
  const c = await C.deploy(cert.address); await c.waitForDeployment();
  const dep = await ethers.provider.getTransactionReceipt(c.deploymentTransaction().hash);
  const addr = await c.getAddress();
  await gasOf(c0.anchorRoot(rnd(), 1));
  await gasOf(c.anchorRoot(rnd(), 1));
  const coder = ethers.AbiCoder.defaultAbiCoder();
  const rows = [];
  const REPS = 3;
  for (let b = 1; b <= 64; b++) {
    const acc = { leaves: 0, attested: 0, signed: 0, verify_claim: 0 };
    for (let r = 0; r < REPS; r++) {
      const leaves = Array.from({ length: b }, rnd);
      const { root, levels } = merkle(leaves);
      acc.leaves += await gasOf(c0.anchorLeaves(leaves));
      const dg = ethers.keccak256(coder.encode(["address", "bytes32", "uint32"], [addr, root, b]));
      acc.attested += await gasOf(c.anchorLeavesAttested(leaves, rawSig(dg)));
      let id = Number(await c.nBatches()) - 1;
      if ((await c.roots(id)) !== root) throw new Error("root mismatch (attested) b=" + b);
      const sigs = leaves.map(rawSig);
      const packed = "0x" + sigs.map((s) => s.slice(2)).join("");
      acc.signed += await gasOf(c.anchorLeavesSigned(leaves, packed));
      id = Number(await c.nBatches()) - 1;
      const k = b - 1; const pf = proof(levels, k);
      if (!(await c.verifyClaim(id, leaves[k], pf, k, sigs[k]))) throw new Error("claim check failed b=" + b);
      acc.verify_claim += Number(await c.verifyClaim.estimateGas(id, leaves[k], pf, k, sigs[k]));
    }
    for (const k in acc) acc[k] /= REPS;
    rows.push({ b, ...acc });
    if (b % 16 === 0 || b === 1) console.log("b", b, JSON.stringify(acc));
  }
  // negative checks: a forged signature must be rejected in all three paths
  const bad = ethers.Wallet.createRandom();
  const lv = Array.from({ length: 4 }, rnd);
  const { root, levels } = merkle(lv);
  const dg = ethers.keccak256(coder.encode(["address", "bytes32", "uint32"], [addr, root, 4]));
  let rejA = false, rejS = false;
  try { await (await c.anchorLeavesAttested(lv, bad.signingKey.sign(dg).serialized)).wait(); } catch (e) { rejA = true; }
  const good = lv.map(rawSig); good[2] = bad.signingKey.sign(lv[2]).serialized;
  try { await (await c.anchorLeavesSigned(lv, "0x" + good.map((s) => s.slice(2)).join(""))).wait(); } catch (e) { rejS = true; }
  await (await c.anchorLeavesAttested(lv, rawSig(dg))).wait();
  const id = Number(await c.nBatches()) - 1;
  const rejV = !(await c.verifyClaim(id, lv[1], proof(levels, 1), 1, bad.signingKey.sign(lv[1]).serialized));
  // token-style baseline: steady-state purchase gas
  const T = await ethers.getContractFactory("LowCarbonToken");
  const t = await T.deploy(); await t.waitForDeployment();
  const tdep = await ethers.provider.getTransactionReceipt(t.deploymentTransaction().hash);
  const sellers = Array.from({ length: 8 }, () => ethers.Wallet.createRandom().address);
  const buyers = Array.from({ length: 6 }, () => ethers.Wallet.createRandom().address);
  for (let i = 0; i < sellers.length; i++) await (await t.registerType(sellers[i], i % 2)).wait();
  for (const bu of buyers) await (await t.purchase(rnd(), sellers[1], bu, 1000)).wait(); // warm balances
  let low = 0, other = 0; const N = 60;
  for (let i = 0; i < N; i++) {
    low += await gasOf(t.purchase(rnd(), sellers[1 + 2 * (i % 4)], buyers[i % 6], 30000 + i));
    other += await gasOf(t.purchase(rnd(), sellers[2 * (i % 4)], buyers[i % 6], 30000 + i));
  }
  const meta = { hardhat: require("hardhat/package.json").version, solc: "0.8.24", optimizer_runs: 200,
    evm: "cancun", deploy_gas_sig: Number(dep.gasUsed), deploy_gas_token: Number(tdep.gasUsed), reps: REPS,
    forged_attestation_rejected: rejA, forged_claim_rejected: rejS, forged_dispute_rejected: rejV,
    token_purchase_lowcarbon: low / N, token_purchase_other: other / N };
  fs.writeFileSync("../out/gas_sig.json", JSON.stringify({ meta, rows }, null, 1));
  console.log(JSON.stringify(meta));
}
main().catch((e) => { console.error(e); process.exit(1); });
