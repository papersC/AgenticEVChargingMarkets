#!/usr/bin/env python3
"""Run every simulation experiment of the paper and write one CSV per experiment to results/.

Usage: python scripts/run_experiments.py [--workers 4] [--only main,stress,...] [--seeds 20]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from evmarket import market as m  # noqa: E402
from evmarket import llm_agent  # noqa: E402

RES = REPO / "results"
BASE = ["proposed", "nocarbon", "egunjobi", "token", "netcon", "greedy"]
STRESS = [0.9, 1.0, 1.1, 1.2]


def job(args):
    exp, kw = args
    r = m.run(**kw)
    r["exp"] = exp
    r.pop("trace", None)
    return r


def llm_job(args):
    exp, prompt, kw = args
    stats = {}
    r = m.run(llm=llm_agent.make_agent(kw["seed"], prompt, stats), **kw)
    r.update(exp=exp, prompt=prompt, cache_hits=stats.get("cache_hits", 0),
             cache_misses=stats.get("cache_misses", 0), filtered=stats.get("filtered", 0),
             parse_errors=stats.get("parse_errors", 0))
    return r


def experiments(seeds):
    E = {}
    E["main"] = [("main", dict(seed=s, treatment=t, attack=a)) for s in seeds for t in BASE
                 for a in [0.0, 0.1, 0.2, 0.3]]
    E["stress"] = [("stress", dict(seed=s, treatment=t, attack=0.1, stress=k)) for s in seeds for t in BASE
                   for k in STRESS]
    E["margin"] = [("margin", dict(seed=s, treatment="proposed", attack=0.1, stress=k, margin=mg))
                   for s in seeds for k in [1.0, 1.1, 1.2] for mg in [0.0, 0.02, 0.04, 0.08]]
    E["badbid"] = [("badbid", dict(seed=s, treatment="proposed", badbid=b)) for s in seeds
                   for b in [0.0, 0.05, 0.1, 0.2]]
    E["inject_det"] = [("inject_det", dict(seed=s, treatment="proposed", inject=i, attack=0.1 if i == 0 else 0.0))
                       for s in seeds for i in [0.0, 0.1, 0.2]]
    E["gasvar"] = [("gasvar", dict(seed=s, treatment="proposed", attack=0.1, gas_variant=g)) for s in seeds
                   for g in ["root", "unique", "attested", "signed"]]
    adv = []
    for s in seeds:
        for k in STRESS:
            for nc in [1, 2, 3]:
                adv.append(("adv_control", dict(seed=s, treatment="proposed", attack=0.1, stress=k, n_compromised=nc)))
                adv.append(("adv_control_rule", dict(seed=s, treatment="proposed", attack=0.1, stress=k,
                                                     n_compromised=nc, deadline_rule=True)))
                for kind in ["squat", "hoard", "slow"]:
                    adv.append(("adversary", dict(seed=s, treatment="proposed", attack=0.1, stress=k,
                                                  adversary=kind, n_compromised=nc)))
                adv.append(("adversary_rule", dict(seed=s, treatment="proposed", attack=0.1, stress=k,
                                                   adversary="squat", n_compromised=nc, deadline_rule=True)))
    E["adversary"] = adv
    E["vgate"] = [("vgate", dict(seed=s, treatment="proposed", attack=0.1, stress=k, voltage_gate=True))
                  for s in seeds for k in [1.0, 1.1, 1.2]]
    days = json.loads((REPO / "data" / "processed" / "real_day_profiles.json").read_text())["days"]
    E["real"] = [("real", dict(seed=1000 + i, treatment=t, attack=0.1, real_day=d))
                 for i, d in enumerate(days) for t in ["proposed", "egunjobi", "greedy"]]
    return E


def llm_experiments(llm_seeds):
    J = []
    for prompt in ["margin", "nomargin"]:
        for s in llm_seeds:
            for inj in [0.0, 0.1, 0.2]:
                J.append(("llm", prompt, dict(seed=s, treatment="llm", inject=inj, attack=0.1 if inj == 0 else 0.0)))
    return J


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--llm-seeds", type=int, default=5, help="seeds with cached GPT-4.1 replies")
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    seeds = list(range(1, a.seeds + 1))
    RES.mkdir(exist_ok=True)
    E = experiments(seeds)
    only = [x for x in a.only.split(",") if x]
    with ProcessPoolExecutor(a.workers) as ex:
        for name, J in E.items():
            if only and name not in only:
                continue
            t0 = time.time()
            rows = list(ex.map(job, J, chunksize=2))
            pd.DataFrame(rows).to_csv(RES / f"runs_{name}.csv", index=False)
            print(f"{name}: {len(rows)} runs in {time.time() - t0:.0f} s", flush=True)
        if not only or "llm" in only:
            t0 = time.time()
            rows = list(ex.map(llm_job, llm_experiments(list(range(1, a.llm_seeds + 1)))))
            pd.DataFrame(rows).to_csv(RES / "runs_llm.csv", index=False)
            print(f"llm: {len(rows)} runs in {time.time() - t0:.0f} s", flush=True)
    # one traced day for Fig. 4 (seed 3, stress 1.1)
    if not only or "trace" in only:
        tr = []
        for t in ["proposed", "egunjobi", "greedy"]:
            r = m.run(seed=3, treatment=t, attack=0.1, stress=1.1, trace=True)
            tr += [dict(treatment=t, step=s, zone=z, base_mw=b, fleet_mw=f, limit_mw=l, grid_ci=c)
                   for s, z, b, f, l, c in r["trace"]]
        pd.DataFrame(tr).to_csv(RES / "trace_seed3_k1.1.csv", index=False)
        print("trace written")


if __name__ == "__main__":
    main()
