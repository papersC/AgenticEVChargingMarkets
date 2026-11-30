"""Feeder-level power-flow experiments (v6, no API calls).

Every treatment is replayed with the AC audit of feeder33.py. The proposed market
is also run with the optional voltage gate of the Grid Agent (vgate).
Output: code/out/pf_runs.csv (20 seeds, 480 runs)."""
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import pandas as pd
import market24 as m

OUT = Path(__file__).resolve().parents[1] / "out"
SEEDS = list(range(1, 21))
TREAT = ["proposed", "nocarbon", "egunjobi", "greedy", "token", "netcon"]
STRESS = [1.0, 1.1, 1.2]


def job(kw):
    label = kw.pop("label")
    r = m.run(**kw)
    r["label"] = label
    r["vgate"] = kw.get("vgate", False)
    r["vguard"] = kw.get("vguard", 0.0)
    return r


def jobs():
    J = []
    for sd in SEEDS:
        for k in STRESS:
            for tr in TREAT:
                J.append(dict(label=tr, seed=sd, treatment=tr, attack=0.1, stress=k, pf=True))
            J.append(dict(label="proposed_vgate", seed=sd, treatment="proposed", attack=0.1,
                          stress=k, pf=True, vgate=True))
            J.append(dict(label="proposed_vgate_guard", seed=sd, treatment="proposed", attack=0.1,
                          stress=k, pf=True, vgate=True, vguard=0.005))
    return J


if __name__ == "__main__":
    J = jobs()
    with ProcessPoolExecutor(2) as ex:
        rows = list(ex.map(job, J, chunksize=4))
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "pf_runs.csv", index=False)
    print(len(df), "runs")
