# v5 additions (signature-based claims, two reference markets, strategic adversary)

Files in `code/v4/`:

- `SettlementAnchorSig.sol`: batch attestation, signed claims and a dispute check on top of `SettlementAnchor.sol`.
- `LowCarbonToken.sol`: per-session token purchase used by the token-style reference market.
- `measure_sig.js`: Hardhat measurement of the three claim variants and the token purchase.
  Place the two contracts under `contracts/`, then run `npx hardhat run measure_sig.js`.
  Output: `code/out/gas_sig.json` (Hardhat 2.22.17, solc 0.8.24, optimizer 200 runs, Cancun).
- `market24.py`: new treatments `token` and `netcon`, gas variants `attested` and `signed`,
  the strategic adversary (`adv_fleets`, `adv_mode` in honest/squat/hoard/minfeas) and the
  deadline-feasibility rule (`feas`). `market24_v4_orig.py` is the unchanged v4 simulator.
- `run_det.py`: 20 seeds, 2,360 runs, about 3 minutes on two cores. Output: `code/out/det_runs.csv`.
- `analyze_v5.py`: checks that the v4 numbers are unchanged, then writes
  `code/out/results_v5_macros.{tex,json}`, `code/out/adaptive_summary.csv` and
  `code/out/tables/tab_*_v5*.tex`.

Deployment on a permissioned EVM: done in `code/besu/` (4-validator Hyperledger Besu 26.11.3 QBFT network).
Outputs: `code/out/besu_qbft.json`, `code/out/besu_qbft_raw.csv`, and for the manuscript
`code/out/results_besu_macros.{tex,json}`, `code/out/tables/tab_besu_qbft_v5.tex` and
`code/out/paper_besu_section.tex` (written by `node code/besu/scripts/make_paper.js`).
The gas tables still use the Hardhat measurements.

Not done:
The GPT-4.1 runs were not repeated. The strategic adversary is scripted.
