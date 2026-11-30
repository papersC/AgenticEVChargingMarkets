"""Deterministic experiments of the 24 h market (no API calls)."""
import json, sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import pandas as pd
import market24 as m

OUT = Path(__file__).resolve().parents[1] / "out"
SEEDS = list(range(1, 21))
TREAT = ["proposed", "nocarbon", "egunjobi", "greedy", "token", "netcon"]


def job(a):
    kind, kw = a
    r = m.run(**kw)
    r["exp"] = kind
    return r


def jobs():
    J = []
    for sd in SEEDS:
        for tr in TREAT:
            for at in [0.0, 0.1, 0.2, 0.3]:
                J.append(("attack", dict(seed=sd, treatment=tr, attack=at)))
            for k in [0.9, 1.0, 1.1, 1.2]:
                J.append(("stress", dict(seed=sd, treatment=tr, attack=0.1, stress=k)))
        for bb in [0.0, 0.05, 0.1, 0.2]:
            J.append(("badbid", dict(seed=sd, treatment="proposed", badbid=bb)))
        for inj in [0.1, 0.2]:
            J.append(("inject_det", dict(seed=sd, treatment="proposed", inject=inj)))
        for mg in [0.0, 0.02, 0.04, 0.08]:
            for k in [1.0, 1.1, 1.2]:
                J.append(("margin", dict(seed=sd, treatment="proposed", attack=0.1, stress=k, margin=mg)))
        for var in ["root", "unique", "attested", "signed"]:
            J.append(("gasvar", dict(seed=sd, treatment="proposed", attack=0.1, gas_variant=var)))
        # adaptive in-schema adversary (v5): k compromised fleets, with and without
        # the deadline-feasibility rule; mode "honest" is the paired control arm
        for k in [1.0, 1.2]:
            for nf in [1, 2, 3]:
                for mode in ["honest", "squat", "hoard", "minfeas"]:
                    for fz in [False, True]:
                        J.append(("adaptive", dict(seed=sd, treatment="proposed", attack=0.1, stress=k,
                                                   adv_fleets=nf, adv_mode=mode, feas=fz)))
    return J


if __name__ == "__main__":
    J = jobs()
    with ProcessPoolExecutor(2) as ex:
        rows = list(ex.map(job, J, chunksize=8))
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "det_runs.csv", index=False)
    print(len(df), "runs")
