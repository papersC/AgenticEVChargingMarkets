# v6 additions (feeder-level power-flow audit and optional voltage gate)

- `feeder33.py`: IEEE 33-bus radial feeder (Baran and Wu, 12.66 kV), one per zone. The line
  impedances of a zone are scaled so that the nominal load pattern at the zone capacity gives
  0.95 pu at the weakest bus. Contains an AC backward/forward sweep (audit) and the simplified
  DistFlow estimate (voltage gate). `python feeder33.py` prints the nominal-case check
  (minimum voltage 0.913090 pu at bus 18, equal to the pandapower solution of `case33bw`).
- `market24.py`: new optional arguments `pf` (AC audit of the realised load), `vgate` (voltage
  gate in the Grid Agent) and `vguard` (voltage guard in pu). With the defaults the simulator
  is unchanged; `analyze_pf.py` asserts this against `det_runs.csv`.
- `run_pf.py`: 20 seeds, 480 runs, about 2 minutes on two cores. Output: `code/out/pf_runs.csv`.
- `analyze_pf.py`: writes `code/out/results_pf_macros.{tex,json}` and
  `code/out/tables/tab_pf_v6_rows.tex`.
- `code/out/gas_hardhat.json`: Hardhat measurements read by `market24.py` (was missing from the repository).

Not done: the GPT-4.1 runs were not repeated (the no-margin ablation still has 5 seeds).
