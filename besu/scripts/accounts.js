// Deterministic, publicly known test accounts for the local benchmark network (not secrets).
const crypto = require("crypto");
const { ethers } = require("../../contracts/node_modules/ethers");
const N_SENDERS = 33;
const key = (i) => "0x" + crypto.createHash("sha256").update("besu-bench-sender-" + i).digest("hex");
const wallets = () => Array.from({ length: N_SENDERS }, (_, i) => new ethers.Wallet(key(i)));
module.exports = { key, wallets, N_SENDERS };
if (require.main === module) {
  // print alloc JSON for the genesis file
  const alloc = {};
  for (const w of wallets()) alloc[w.address.toLowerCase().slice(2)] = { balance: "0x" + (10n ** 24n).toString(16) };
  process.stdout.write(JSON.stringify(alloc));
}
