// Copies the two contracts from code/v4 (read-only) into code/besu/contracts and compiles them.
const fs = require("fs");
const path = require("path");
const crypto = require("crypto");
const { execSync } = require("child_process");
const root = path.join(__dirname, "..");
const src = path.join(root, "..", "v4");
fs.mkdirSync(path.join(root, "contracts"), { recursive: true });
const hashes = {};
for (const f of ["SettlementAnchor.sol", "SettlementAnchorSig.sol"]) {
  const buf = fs.readFileSync(path.join(src, f));
  fs.writeFileSync(path.join(root, "contracts", f), buf);
  hashes[f] = crypto.createHash("sha256").update(buf).digest("hex");
}
fs.writeFileSync(path.join(root, "contracts", "SOURCES.sha256.json"), JSON.stringify(hashes, null, 1));
execSync("npx hardhat compile --force", { cwd: root, stdio: "inherit" });
console.log("sources", JSON.stringify(hashes));
