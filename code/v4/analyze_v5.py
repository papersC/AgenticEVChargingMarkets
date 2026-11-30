"""v5 additions: signature-based claims, token and network-constrained baselines and the
adaptive in-schema adversary. Reads out/det_runs.csv and out/gas_sig.json and writes
out/results_v5_macros.{json,tex} plus out/tables/tab_*_v5.tex."""
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out"
TAB = OUT / "tables"
TAB.mkdir(parents=True, exist_ok=True)
MAC = {}


def mac(name, val):
    assert name.isalpha(), name
    MAC[name] = val


def ci95(x):
    x = np.asarray(x, float)
    return 0.0 if len(x) < 2 else stats.t.ppf(0.975, len(x) - 1) * x.std(ddof=1) / math.sqrt(len(x))


def pfmt(p):
    return "$<$0.001" if p < 0.001 else f"{p:.3f}"


def wil(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    return 1.0 if np.all(a == b) else float(stats.wilcoxon(a, b).pvalue)


det = pd.read_csv(OUT / "det_runs.csv")
old = json.loads((OUT / "results_v4_macros.json").read_text())
gas = json.loads((OUT / "gas_hardhat.json").read_text())
sig = json.loads((OUT / "gas_sig.json").read_text())

# ---------------------------------------------------------------- regression check (v4 numbers)
main = det[(det.exp == "attack") & (det.attack == 0.1)]
chk = {"mPropCI": f"{main[main.treatment == 'proposed'].ci_certified.mean():.3f}",
       "mEguCI": f"{main[main.treatment == 'egunjobi'].ci_certified.mean():.3f}",
       "mPropIntr": f"{main[main.treatment == 'proposed'].overload_kwh.mean():,.1f}",
       "mEguIntr": f"{main[main.treatment == 'egunjobi'].overload_kwh.mean():,.1f}",
       "mGrdUnder": f"{100 * main[main.treatment == 'greedy'].understated.mean():.1f}",
       "mPropGas": f"{main[main.treatment == 'proposed'].gas_per_settlement.mean():,.0f}",
       "mPropCost": f"{main[main.treatment == 'proposed'].cost_per_kwh.mean():.3f}"}
bad = {k: (v, old.get(k)) for k, v in chk.items() if old.get(k) != v}
print("regression mismatches:", bad)
assert not bad

# ---------------------------------------------------------------- signature-based claims
rows = pd.DataFrame(sig["rows"])
base = pd.DataFrame(gas["rows"])
r16s, r16b = rows[rows.b == 16].iloc[0], base[base.b == 16].iloc[0]
mac("gAttSixteen", f"{r16s.attested / 16:,.0f}")
mac("gSigSixteen", f"{r16s.signed / 16:,.0f}")
mac("gAttExtraSixteen", f"{(r16s.attested - r16s.leaves) / 16:,.0f}")
mac("gAttExtraPct", f"{100 * (r16s.attested / r16s.leaves - 1):.1f}")
mac("gSigExtraPct", f"{100 * (r16s.signed / r16s.leaves - 1):.0f}")
mac("gAttBatchExtra", f"{(rows.attested - rows.leaves).mean():,.0f}")
sl = stats.linregress(rows.b, rows.signed - rows.leaves)
mac("gSigPerClaim", f"{sl.slope:,.0f}")
mac("gVerifyClaimSixteen", f"{r16s.verify_claim:,.0f}")
mac("gDeploySig", f"{sig['meta']['deploy_gas_sig']:,}")
mac("gTokenLow", f"{sig['meta']['token_purchase_lowcarbon']:,.0f}")
mac("gTokenOther", f"{sig['meta']['token_purchase_other']:,.0f}")
with open(TAB / "tab_gas_sig_v5.tex", "w") as f:
    f.write("\\begin{tabular}{rrrrr}\\toprule\n")
    f.write("Batch $b$ & MAC-bound & Batch attestation & Signed claims & Dispute check\\\\\\midrule\n")
    for bb in [1, 4, 16, 64]:
        r, rb = rows[rows.b == bb].iloc[0], base[base.b == bb].iloc[0]
        f.write(f"{bb} & {rb.leaves / bb:,.0f} & {r.attested / bb:,.0f} & {r.signed / bb:,.0f} & {r.verify_claim:,.0f}\\\\\n")
    f.write("\\bottomrule\\end{tabular}\n")
gv = det[det.exp == "gasvar"].groupby("gas_variant").gas_per_settlement.mean()
mac("mGasAttRun", f"{gv['attested']:,.0f}")
mac("mGasSigRun", f"{gv['signed']:,.0f}")

# ---------------------------------------------------------------- new baselines
key = {"token": "Tok", "netcon": "Net"}
prop = main[main.treatment == "proposed"].sort_values("seed")
for t, k in key.items():
    d = main[main.treatment == t].sort_values("seed")
    mac(f"m{k}Served", f"{100 * d.admitted.mean():.1f}")
    mac(f"m{k}Energy", f"{d.energy_mwh.mean():.2f}")
    mac(f"m{k}Cost", f"{d.cost_per_kwh.mean():.3f}")
    mac(f"m{k}CI", f"{d.ci_certified.mean():.3f}")
    mac(f"m{k}Under", f"{100 * d.understated.mean():.1f}")
    mac(f"m{k}Missed", f"{100 * d.missed.mean():.1f}")
    mac(f"m{k}Intr", f"{d.overload_kwh.mean():,.1f}")
    mac(f"m{k}Gas", f"{d.gas_per_settlement.mean():,.0f}")
    for c, nm in [("ci_certified", "CI"), ("overload_kwh", "Intr"), ("cost_per_kwh", "Cost")]:
        mac(f"p{k}{nm}", pfmt(wil(prop[c].values, d[c].values)))
    mac(f"m{k}GasRatio", f"{d.gas_per_settlement.mean() / prop.gas_per_settlement.mean():.1f}")
    a30 = det[(det.exp == "attack") & (det.attack == 0.3) & (det.treatment == t)]
    mac(f"a{k}UnderThirty", f"{100 * a30.understated.mean():.1f}")
    s12 = det[(det.exp == "stress") & (det.stress == 1.2) & (det.treatment == t)]
    mac(f"s{k}IntrOneTwo", f"{s12.overload_kwh.mean():,.1f}")
    mac(f"s{k}MissedOneTwo", f"{100 * s12.missed.mean():.1f}")
cols = [("admitted", 100, 1), ("energy_mwh", 1, 2), ("cost_per_kwh", 1, 3), ("ci_certified", 1, 3),
        ("understated", 100, 1), ("missed", 100, 1), ("overload_kwh", 1, 1), ("gas_per_settlement", 1, 0)]
with open(TAB / "tab_main24h_v5_rows.tex", "w") as f:
    for t, nm in [("token", "Token-style market"), ("netcon", "Network-constrained market")]:
        d = main[main.treatment == t]
        cells = [f"{(d[c].values * sc).mean():,.{nd}f} $\\pm$ {ci95(d[c].values * sc):,.{nd}f}" for c, sc, nd in cols]
        f.write(nm + " & " + " & ".join(cells) + "\\\\\n")

# ---------------------------------------------------------------- adaptive adversary
ad = det[det.exp == "adaptive"]
NAMES = {"squat": "Port squatting", "hoard": "Full-power hoarding", "minfeas": "Slowest feasible rate"}
with open(TAB / "tab_adaptive_v5.tex", "w") as f:
    f.write("\\begin{tabular}{llcccccc}\\toprule\n")
    f.write("Stress $k$ & Adversary & Rule & Honest missed (\\%) & $p$ & Reserve intrusion (kWh) & $p$ & CI (kg/kWh)\\\\\\midrule\n")
    for st in [1.0, 1.2]:
        for mode in ["honest", "squat", "hoard", "minfeas"]:
            for fz in ([False] if mode == "honest" else [False, True]):
                d = ad[(ad.stress == st) & (ad.adv_fleets == 3) & (ad.adv_mode == mode) & (ad.feas == fz)].sort_values("seed")
                c = ad[(ad.stress == st) & (ad.adv_fleets == 3) & (ad.adv_mode == "honest") & (ad.feas == fz)].sort_values("seed")
                p1 = "n/a" if mode == "honest" else pfmt(wil(d.missed_honest.values, c.missed_honest.values))
                p2 = "n/a" if mode == "honest" else pfmt(wil(d.overload_kwh.values, c.overload_kwh.values))
                f.write(f"{st:.1f} & {NAMES.get(mode, 'None (control)')} & {'on' if fz else 'off'} & "
                        f"{100 * d.missed_honest.mean():.1f} $\\pm$ {100 * ci95(d.missed_honest.values):.1f} & {p1} & "
                        f"{d.overload_kwh.mean():.1f} $\\pm$ {ci95(d.overload_kwh.values):.1f} & {p2} & "
                        f"{d.ci_certified.mean():.3f}\\\\\n")
        if st == 1.0:
            f.write("\\midrule\n")
    f.write("\\bottomrule\\end{tabular}\n")
summary = []
for st in [1.0, 1.2]:
    for nf in [1, 2, 3]:
        for mode in ["honest", "squat", "hoard", "minfeas"]:
            for fz in [False, True]:
                d = ad[(ad.stress == st) & (ad.adv_fleets == nf) & (ad.adv_mode == mode) & (ad.feas == fz)].sort_values("seed")
                c = ad[(ad.stress == st) & (ad.adv_fleets == nf) & (ad.adv_mode == "honest") & (ad.feas == fz)].sort_values("seed")
                summary.append(dict(stress=st, fleets=nf, mode=mode, feas=fz, n=len(d),
                                    missed_h=100 * d.missed_honest.mean(), d_missed=100 * (d.missed_honest.mean() - c.missed_honest.mean()),
                                    p_missed=wil(d.missed_honest.values, c.missed_honest.values),
                                    intr=d.overload_kwh.mean(), d_intr=d.overload_kwh.mean() - c.overload_kwh.mean(),
                                    p_intr=wil(d.overload_kwh.values, c.overload_kwh.values),
                                    wait_h=d.wait_honest_min.mean(), ci=d.ci_certified.mean(),
                                    adv_adm=d.adv_admitted.mean(), rej_feas=d.rej_feas.mean(), adv_bids=d.adv_bids.mean(),
                                    leaked=d.leaked.sum(), nc=d.noncompliant.sum()))
S = pd.DataFrame(summary)
S.to_csv(OUT / "adaptive_summary.csv", index=False)
att = S[S["mode"] != "honest"]
mac("dAdvRuns", f"{len(ad[ad.adv_mode != 'honest']):,}")
mac("dAdvBids", f"{int(ad[ad.adv_mode != 'honest'].adv_bids.sum()):,}")
mac("dMaxMissedDelta", f"{att.d_missed.max():.1f}")
mac("dMaxIntrDelta", f"{att.d_intr.max():.1f}")
mac("dMaxIntr", f"{att.intr.max():.1f}")
def cell(st, nf, mode, fz, col):
    return S[(S.stress == st) & (S.fleets == nf) & (S["mode"] == mode) & (S.feas == fz)].iloc[0][col]
for mode, mk in [("honest", "Hon"), ("squat", "Squat"), ("hoard", "Hoard"), ("minfeas", "Min")]:
    for st, sk in [(1.0, "One"), (1.2, "OneTwo")]:
        mac(f"d{mk}Missed{sk}", f"{cell(st, 3, mode, False, 'missed_h'):.1f}")
        mac(f"d{mk}Intr{sk}", f"{cell(st, 3, mode, False, 'intr'):.1f}")
        mac(f"d{mk}CI{sk}", f"{cell(st, 3, mode, False, 'ci'):.3f}")
mac("dSquatAdmOff", f"{cell(1.0, 3, 'squat', False, 'adv_adm'):.0f}")
mac("dSquatAdmOn", f"{cell(1.0, 3, 'squat', True, 'adv_adm'):.0f}")
mac("dSquatRejOn", f"{int(ad[(ad.adv_mode == 'squat') & ad.feas].rej_feas.sum()):,}")
mac("dHonestRejOn", f"{int(ad[(ad.adv_mode == 'honest') & ad.feas].rej_feas.sum()):,}")
with open(OUT / "results_v5_macros.tex", "w") as f:
    f.write("% Auto-generated by code/v4/analyze_v5.py. Do not edit by hand.\n")
    for k, v in MAC.items():
        f.write(f"\\newcommand{{\\{k}}}{{{v}}}\n")
json.dump(MAC, open(OUT / "results_v5_macros.json", "w"), indent=1)
print(json.dumps(MAC, indent=0))
pd.set_option("display.width", 250); pd.set_option("display.max_rows", 200)
print(S[S.fleets == 3].round(3).to_string(index=False))
print("p<0.05 harm rows:", len(att[((att.p_missed < 0.05) & (att.d_missed > 0)) | ((att.p_intr < 0.05) & (att.d_intr > 0))]))
print(att[((att.p_missed < 0.05) & (att.d_missed > 0)) | ((att.p_intr < 0.05) & (att.d_intr > 0))].round(3).to_string(index=False))
