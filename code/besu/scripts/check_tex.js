// Static checks of a merged manuscript (no LaTeX needed): balance of braces and environments,
// duplicate labels, duplicate \newcommand names, undefined Besu macros and unresolved \ref targets.
// Usage: node scripts/check_tex.js <file.tex>
const fs = require("fs");
const tex = fs.readFileSync(process.argv[2], "utf8");
const body = tex.split("\n").map((l) => l.replace(/(^|[^\\])%.*$/, "$1")).join("\n"); // strip comments
let depth = 0, minDepth = 0;
for (let i = 0; i < body.length; i++) {
  if (body[i] === "\\") { i++; continue; }
  if (body[i] === "{") depth++;
  if (body[i] === "}") { depth--; minDepth = Math.min(minDepth, depth); }
}
const count = (re) => (body.match(re) || []).length;
const envs = {};
for (const m of body.matchAll(/\\(begin|end)\{([A-Za-z*]+)\}/g)) envs[m[2]] = (envs[m[2]] || 0) + (m[1] === "begin" ? 1 : -1);
const dup = (arr) => [...new Set(arr.filter((x, i) => arr.indexOf(x) !== i))];
const labels = [...body.matchAll(/\\label\{([^}]+)\}/g)].map((m) => m[1]);
const refs = [...body.matchAll(/\\(?:eq)?ref\{([^}]+)\}/g)].map((m) => m[1]);
const defs = [...body.matchAll(/\\(?:re)?newcommand\{\\([A-Za-z]+)\}/g)].map((m) => m[1]);
const usedB = [...new Set([...body.matchAll(/\\(b[A-Z][A-Za-z]*)/g)].map((m) => m[1]))];
const report = {
  brace_depth_at_end: depth, brace_depth_min: minDepth,
  unbalanced_environments: Object.entries(envs).filter(([, v]) => v !== 0),
  duplicate_labels: dup(labels),
  duplicate_newcommands: dup(defs),
  unresolved_refs: [...new Set(refs.filter((r) => !labels.includes(r)))],
  undefined_besu_macros: usedB.filter((u) => !defs.includes(u)),
  besu_macros_used: usedB.length,
  dollar_signs_even: count(/(^|[^\\])\$/g) % 2 === 0,
};
console.log(JSON.stringify(report, null, 1));
const bad = depth !== 0 || minDepth < 0 || report.unbalanced_environments.length || report.duplicate_labels.length || report.duplicate_newcommands.length || report.unresolved_refs.length || report.undefined_besu_macros.length || !report.dollar_signs_even;
process.exit(bad ? 1 : 0);
