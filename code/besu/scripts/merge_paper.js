// Merges the Besu results into a copy of the manuscript. The input file is never modified.
// Usage: node scripts/merge_paper.js <path/to/main.tex> <path/to/output.tex>
// Every edit must match exactly once, otherwise the script stops without writing anything.
const fs = require("fs");
const path = require("path");
const OUT = path.join(__dirname, "..", "..", "out");
const [src, dst] = process.argv.slice(2);
if (!src || !dst) { console.error("usage: merge_paper.js <main.tex> <output.tex>"); process.exit(2); }
if (path.resolve(src) === path.resolve(dst)) { console.error("output must differ from input"); process.exit(2); }

let tex = fs.readFileSync(src, "utf8");
const eol = tex.includes("\r\n") ? "\r\n" : "\n";
tex = tex.replace(/\r\n/g, "\n");
const macros = fs.readFileSync(path.join(OUT, "results_besu_macros.tex"), "utf8").trim();
const table = fs.readFileSync(path.join(OUT, "tables", "tab_besu_qbft_v5.tex"), "utf8").trim();
const secFile = fs.readFileSync(path.join(OUT, "paper_besu_section.tex"), "utf8").replace(/\r\n/g, "\n");
const s0 = secFile.indexOf("\\subsection{Deployment on a permissioned EVM}");
const s1 = secFile.indexOf("% ----", s0);
if (s0 < 0 || s1 < 0) throw new Error("section text not found in paper_besu_section.tex");
const section = secFile.slice(s0, s1).trim().replace("\\input{tables/tab_besu_qbft_v5}", table);

const log = [];
function once(needle) {
  const n = tex.split(needle).length - 1;
  if (n !== 1) throw new Error(`expected exactly one match, found ${n}: ${needle.slice(0, 70)}`);
}
function replace(label, needle, repl) { once(needle); tex = tex.replace(needle, () => repl); log.push(label); }
function insertAfter(label, needle, text) { once(needle); tex = tex.replace(needle, () => needle + text); log.push(label); }
function insertBefore(label, needle, text) { once(needle); tex = tex.replace(needle, () => text + needle); log.push(label); }

insertBefore("preamble: Besu result macros", "\\begin{document}", macros + "\n\n");
insertBefore("new subsection before the 24-hour market comparison", "\\subsection{24-hour market comparison}", section + "\n\n");
replace("abstract: deployment sentence",
  "A Solidity anchor contract was measured on a local Hardhat network,",
  "A Solidity anchor contract was measured on a local Hardhat network and deployed on a four-validator Hyperledger Besu QBFT network,");
replace("contributions: evaluation list",
  "The evaluation covers Hardhat gas measurements, a 24-hour market",
  "The evaluation covers Hardhat gas measurements, a deployment on a four-validator Hyperledger Besu QBFT network, a 24-hour market");
insertAfter("setup: Besu deployment",
  "whereas the Egunjobi-style scheduler employs the HiGHS solver of SciPy.",
  " The contract was also deployed on a \\bValidators-validator Hyperledger Besu QBFT network (Section~\\ref{sec:besu}).");
replace("discussion: gas on a permissioned EVM",
  "A permissioned EVM may price execution differently, in which case the comparison applies to block space and verification time.",
  "On a permissioned Besu QBFT network with a zero base fee, gas use differed from the Hardhat values by at most \\bGasMaxDiffPct\\% (Section~\\ref{sec:besu}). In such a network, gas bounds block space and verification time rather than a fee.");
replace("limitations: fourth item",
  "Fourth, gas was measured on a local Hardhat network, and latency was measured in-process.",
  "Fourth, the permissioned deployment ran four validators on a single workstation, so the measured ledger latency excludes wide-area network delay, and the closed-loop load did not reach the capacity of the network.");
replace("future work: pilot",
  "A pilot of the Settlement Agent on a permissioned EVM testnet with a distribution-system operator is also planned.",
  "A pilot of the Settlement Agent on a geographically distributed permissioned network with a distribution-system operator is also planned.");
insertAfter("data availability: Besu material",
  "The repository contains the Python simulator, the Solidity anchor contract with its Hardhat measurement script and the figure scripts.",
  " The Besu network scripts and the benchmark are provided under \\texttt{code/besu}, and the per-transaction measurements (\\bRawRows\\ rows) are provided in \\texttt{code/out/besu\\_qbft\\_raw.csv}.");

fs.writeFileSync(dst, tex.replace(/\n/g, eol));
console.log("wrote", dst);
for (const l of log) console.log(" -", l);
