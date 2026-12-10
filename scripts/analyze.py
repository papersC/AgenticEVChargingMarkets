#!/usr/bin/env python3
"""Turn results/*.csv and *.json into the paper's macros, tables and figures.

Writes results/macros.json, tables/macros.tex, tables/tab_*.tex (table bodies in the
paper's format) and figures/fig_day_v4.pdf, fig_understated_v4.pdf, fig_stress_v4.pdf.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy import stats  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from evmarket import powerflow as pfm  # noqa: E402
from evmarket.market import ZONE_CAP, DT  # noqa: E402

RES, TAB, FIG = REPO / "results", REPO / "tables", REPO / "figures"
TAB.mkdir(exist_ok=True); FIG.mkdir(exist_ok=True)
MAC: dict = {}
plt.rcParams.update({
    "font.family": "serif", "font.size": 9, "axes.labelsize": 9.5, "xtick.labelsize": 8.5,
    "ytick.labelsize": 8.5, "legend.fontsize": 8.2, "axes.grid": True, "grid.alpha": 0.35,
    "axes.spines.top": False, "axes.spines.right": False, "lines.linewidth": 1.8,
    "lines.markersize": 5.5, "legend.frameon": False, "pdf.fonttype": 42,
    "savefig.bbox": "tight", "savefig.pad_inches": 0.03})
C = {"proposed": "#0B5FA5", "nocarbon": "#E69F00", "egunjobi": "#1B7F4B", "greedy": "#C0392B",
     "token": "#7B4FA0", "netcon": "#6B6B6B"}
LAB = {"proposed": "Proposed (deterministic)", "nocarbon": "Without carbon check",
       "egunjobi": "Egunjobi-style scheduler", "token": "Token-style market",
       "netcon": "Network-constrained market", "greedy": "Greedy, unchecked"}


def mac(name, val):
    MAC[name] = str(val)


def ci95(x):
    x = np.asarray(x, float)
    if len(x) < 2 or np.allclose(x, x[0]):
        return 0.0
    return float(stats.t.ppf(0.975, len(x) - 1) * x.std(ddof=1) / np.sqrt(len(x)))


def pm(x, scale=1.0, nd=1):
    x = np.asarray(x, float) * scale
    return f"{x.mean():,.{nd}f} $\\pm$ {ci95(x):,.{nd}f}"


def paired_p(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    if len(a) < 2 or np.allclose(a, b):
        return 1.0
    try:
        return float(stats.wilcoxon(a, b).pvalue)
    except ValueError:
        return 1.0


def fmt_p(p, dollar=True):
    if p < 0.001:
        return "$<$0.001" if dollar else "<0.001"
    return f"{p:.3f}"


def i(x):
    return f"{int(round(x)):,}"


def save(fig, name):
    fig.savefig(FIG / f"{name}.pdf")
    fig.savefig(FIG / f"{name}.png", dpi=200)
    plt.close(fig)


def write(name, text):
    (TAB / name).write_text(text)


def by_seed(d, col):
    return d.sort_values("seed")[col].values


# ------------------------------------------------------------------ gas (Hardhat)
gh = json.loads((RES / "gas_hardhat.json").read_text())
G = pd.DataFrame(gh["rows"]).set_index("b")
meta = gh["meta"]
mac("gHardhat", meta["hardhat"]); mac("gDeploy", i(meta["deploy_gas"]))
per = lambda col, b: G.loc[b, col] / b  # noqa: E731
model = lambda b: 2850 + 92400 / b  # noqa: E731


def fit(col):
    b = G.index.values.astype(float); y = G[col].values
    c, a = np.polyfit(b, y, 1)
    r2 = 1 - np.sum((y - (a + c * b)) ** 2) / np.sum((y - y.mean()) ** 2)
    return a, c, r2


fits = {c: fit(c) for c in ["root", "leaves", "unique", "attested", "signed"]}
rows = []
for b in [1, 2, 4, 8, 16, 32, 64]:
    err = 100 * (model(b) - per("leaves", b)) / per("leaves", b)
    rows.append(f"{b} & {i(model(b))} & {i(per('root', b))} & {i(per('leaves', b))} & {i(per('unique', b))} & {err:+.1f}\\\\")
fr = lambda c: f"{i(fits[c][0])} + {i(max(fits[c][1], 0))}$b$"  # noqa: E731
rows.append(f"\\midrule Fit $a+c\\,b$ & 92,400 + 2,850$b$ & {fr('root')} & {fr('leaves')} & {fr('unique')} & \\\\")
write("tab_gas_rows.tex", "\n".join(rows) + "\n")
mac("gLeavesSixteen", i(per("leaves", 16))); mac("gRootSixteen", i(per("root", 16)))
mac("gUniqueSixteen", i(per("unique", 16))); mac("gLeavesOne", i(per("leaves", 1)))
mac("gVerifySixteen", i(G.loc[16, "verify"]))
mac("gLeavesFixed", i(fits["leaves"][0])); mac("gLeavesSlope", i(fits["leaves"][1]))
mac("gLeavesRsq", f"{fits['leaves'][2]:.4f}"); mac("gUniqueSlope", i(fits["unique"][1]))
mac("gModelErrSixteen", f"{100 * (model(16) - per('leaves', 16)) / per('leaves', 16):.1f}")
mac("gReductionSixteen", f"{100 * (1 - per('leaves', 16) / per('leaves', 1)):.1f}")
mac("gAttSixteen", i(per("attested", 16))); mac("gSigSixteen", i(per("signed", 16)))
mac("gAttExtraSixteen", i(per("attested", 16) - per("leaves", 16)))
mac("gAttExtraPct", f"{100 * (per('attested', 16) / per('leaves', 16) - 1):.1f}")
mac("gSigPerClaim", i(fits["signed"][1] - fits["leaves"][1]))
mac("gVerifyClaimSixteen", i(G.loc[16, "dispute"]))
rows = [f"{b} & {i(per('leaves', b))} & {i(per('attested', b))} & {i(per('signed', b))} & {i(G.loc[b, 'dispute'])}\\\\"
        for b in [1, 4, 16, 64]]
write("tab_sig_rows.tex", "\n".join(rows) + "\n")
mac("gDuplicateRejected", str(meta["duplicate_rejected"])); mac("gForgedRejected", str(all(meta["forged_rejected"].values())))
mac("gTokenPurchaseRenewable", i(meta["token_purchase_renewable"])); mac("gTokenPurchaseOther", i(meta["token_purchase_other"]))

# ------------------------------------------------------------------ 24-hour market
main = pd.read_csv(RES / "runs_main.csv")
m10 = main[main.attack == 0.1]
T = {t: m10[m10.treatment == t].sort_values("seed") for t in C}
mac("nSeeds", str(main.seed.nunique()))
llm = pd.read_csv(RES / "runs_llm.csv") if (RES / "runs_llm.csv").exists() else None


def main_row(label, d):
    return (f"{label} & {pm(d.admitted, 100)} & {pm(d.energy_mwh, 1, 2)} & {pm(d.cost_per_kwh, 1, 3)} & "
            f"{pm(d.ci_certified, 1, 3)} & {pm(d.understated, 100)} & {pm(d.missed, 100)} & "
            f"{pm(d.overload_kwh)} & {pm(d.gas_per_settlement, 1, 0)}\\\\")


rows = [main_row("Proposed (deterministic)", T["proposed"])]
if llm is not None:
    for prompt, lab in [("margin", "Proposed (GPT-4.1)"), ("nomargin", "GPT-4.1, no-margin prompt")]:
        d = llm[(llm.prompt == prompt) & (llm.inject == 0.0)]
        rows.append(main_row(f"{lab} ($n$={d.seed.nunique()})", d))
for t in ["nocarbon", "egunjobi", "token", "netcon", "greedy"]:
    rows.append(main_row(LAB[t], T[t]))
write("tab_main_rows.tex", "\n".join(rows) + "\n")
P = T["proposed"]
mac("mPropCost", f"{P.cost_per_kwh.mean():.3f}"); mac("mPropCI", f"{P.ci_certified.mean():.3f}")
mac("mPropIntr", f"{P.overload_kwh.mean():.1f}"); mac("mPropGas", i(P.gas_per_settlement.mean()))
for t, k in [("egunjobi", "Egu"), ("greedy", "Grd"), ("token", "Tok"), ("netcon", "Net")]:
    d = T[t]
    mac(f"m{k}Cost", f"{d.cost_per_kwh.mean():.3f}"); mac(f"m{k}CI", f"{d.ci_certified.mean():.3f}")
    mac(f"m{k}Intr", f"{d.overload_kwh.mean():,.1f}"); mac(f"m{k}Under", f"{100 * d.understated.mean():.1f}")
    mac(f"m{k}Gas", i(d.gas_per_settlement.mean()))
mac("mTokGasRatio", f"{T['token'].gas_per_settlement.mean() / P.gas_per_settlement.mean():.1f}")
mac("mEguGasRatio", f"{T['egunjobi'].gas_per_settlement.mean() / P.gas_per_settlement.mean():.1f}")
mac("mEguEvents", i(T["egunjobi"].events.mean()))
mac("pEguCI", fmt_p(paired_p(by_seed(P, "ci_certified"), by_seed(T["egunjobi"], "ci_certified"))))
mac("pEguIntr", fmt_p(paired_p(by_seed(P, "overload_kwh"), by_seed(T["egunjobi"], "overload_kwh"))))
mac("pGrdCI", fmt_p(paired_p(by_seed(P, "ci_certified"), by_seed(T["greedy"], "ci_certified"))))
mac("pTokIntr", fmt_p(paired_p(by_seed(P, "overload_kwh"), by_seed(T["token"], "overload_kwh"))))
mac("mPropLatMean", f"{P.lat_mean_ms.mean():.3f}"); mac("mPropLatPnn", f"{P.lat_p95_ms.mean():.3f}")
mac("mPropFlatErr", f"{100 * P.flat_factor_err.mean():.1f}")
det_e = [T[t].energy_mwh.mean() for t in C]
mac("energySpreadPct", f"{100 * (max(det_e) - min(det_e)) / np.mean(det_e):.1f}")
mac("mAllServedMin", f"{100 * min(T[t].admitted.mean() for t in C):.1f}")
gv = pd.read_csv(RES / "runs_gasvar.csv")
for v, k in [("root", "mGasRootRun"), ("unique", "mGasUniqueRun"), ("attested", "mGasAttRun"), ("signed", "mGasSigRun")]:
    mac(k, i(gv[gv.gas_variant == v].gas_per_settlement.mean()))

# attack sweep
fig, ax = plt.subplots(figsize=(4.4, 2.9))
rates = [0.0, 0.1, 0.2, 0.3]
for t in ["greedy", "egunjobi", "nocarbon", "proposed"]:
    mu = np.array([100 * main[(main.treatment == t) & (main.attack == a)].understated.mean() for a in rates])
    hw = np.array([100 * ci95(main[(main.treatment == t) & (main.attack == a)].understated) for a in rates])
    mk = {"greedy": "^", "egunjobi": "v", "nocarbon": "s", "proposed": "o"}[t]
    ax.plot(np.array(rates) * 100, mu, marker=mk, color=C[t], label=LAB[t], mfc="white")
    ax.fill_between(np.array(rates) * 100, mu - hw, mu + hw, color=C[t], alpha=0.18, lw=0)
ax.set_xlabel("Mix-misreport attack rate (%)"); ax.set_ylabel("Understated emissions (%)")
ax.set_xticks([0, 10, 20, 30]); ax.legend(loc="upper left", fontsize=7.6)
save(fig, "fig_understated_v4")
und = lambda t, a: 100 * main[(main.treatment == t) & (main.attack == a)].understated.mean()  # noqa: E731
mac("aNocUnderTen", f"{und('nocarbon', 0.1):.1f}"); mac("aNocUnderThirty", f"{und('nocarbon', 0.3):.1f}")
mac("aGrdUnderThirty", f"{max(und('greedy', 0.3), und('egunjobi', 0.3)):.1f}")
pa = main[(main.treatment == "proposed") & (main.attack > 0)]
mac("aPropCaught", i(pa.misreport_caught.sum()))
mac("aPropUnderMax", f"{100 * main[main.treatment == 'proposed'].understated.max():.1f}")
mac("aPropSeenEqCaught", str(bool((pa.misreport_seen == pa.misreport_caught).all())))

# stress sweep
stv = pd.read_csv(RES / "runs_stress.csv")
S = lambda t, k: stv[(stv.treatment == t) & (np.isclose(stv.stress, k))]  # noqa: E731
fig, axes = plt.subplots(1, 2, figsize=(6.8, 2.8), gridspec_kw={"wspace": 0.32})
ks = [0.9, 1.0, 1.1, 1.2]
for t in ["greedy", "egunjobi", "proposed"]:
    mk = {"greedy": "^", "egunjobi": "v", "proposed": "o"}[t]
    for ax, col, sc in [(axes[0], "overload_kwh", 1.0), (axes[1], "missed", 100.0)]:
        mu = [S(t, k)[col].mean() * sc for k in ks]
        hw = [ci95(S(t, k)[col]) * sc for k in ks]
        ax.errorbar(ks, mu, yerr=hw, marker=mk, color=C[t], label=LAB[t], mfc="white", capsize=2.5)
axes[0].set_yscale("symlog", linthresh=1.0)
axes[0].set_ylabel("Reserve intrusion (kWh/day)"); axes[1].set_ylabel("Missed deadlines (%)")
for ax, lab in zip(axes, ["(a)", "(b)"]):
    ax.set_xlabel("Base-load stress factor $k$"); ax.set_xticks(ks)
    ax.text(-0.16, 1.02, lab, transform=ax.transAxes)
h, lb = axes[0].get_legend_handles_labels()
fig.legend(h, lb, loc="upper center", ncol=3, bbox_to_anchor=(0.5, 1.08))
save(fig, "fig_stress_v4")
mac("sPropIntrOneTwo", f"{S('proposed', 1.2).overload_kwh.mean():.1f}")
mac("sPropMissedOneTwo", f"{100 * S('proposed', 1.2).missed.mean():.1f}")
mac("sPropEnergyOneTwo", f"{S('proposed', 1.2).energy_mwh.mean():.2f}")
mac("sEguIntrOneTwo", f"{S('egunjobi', 1.2).overload_kwh.mean():,.1f}")
mac("sEguMissedOneTwo", f"{100 * S('egunjobi', 1.2).missed.mean():.1f}")
mac("sEguEnergyOneTwo", f"{S('egunjobi', 1.2).energy_mwh.mean():.2f}")
mac("sGrdIntrOneTwo", f"{S('greedy', 1.2).overload_kwh.mean():,.1f}")
mac("sTokIntrOneTwo", f"{S('token', 1.2).overload_kwh.mean():,.1f}")
mac("sNetIntrOneTwo", f"{S('netcon', 1.2).overload_kwh.mean():,.1f}")
mac("sGrdIntrMin", f"{min(S('greedy', k).overload_kwh.mean() for k in ks):,.1f}")

# forecast margin
mg = pd.read_csv(RES / "runs_margin.csv")
rows = []
for k in [1.0, 1.1, 1.2]:
    for mgv in [0.0, 0.02, 0.04, 0.08]:
        d = mg[np.isclose(mg.stress, k) & np.isclose(mg.margin, mgv)]
        rows.append(f"{k:.1f} & {100 * mgv:.0f} & {d.energy_mwh.mean():.2f} & {100 * d.missed.mean():.1f} & {d.overload_kwh.mean():.1f}\\\\")
    if k != 1.2:
        rows.append("\\midrule")
write("tab_margin_rows.tex", "\n".join(rows) + "\n")
M = lambda k, mgv: mg[np.isclose(mg.stress, k) & np.isclose(mg.margin, mgv)]  # noqa: E731
mac("rOneOneZeroIntr", f"{M(1.1, 0).overload_kwh.mean():.1f}"); mac("rOneOneZeroMissed", f"{100 * M(1.1, 0).missed.mean():.1f}")
mac("rOneOneFourIntr", f"{M(1.1, 0.04).overload_kwh.mean():.1f}"); mac("rOneOneFourMissed", f"{100 * M(1.1, 0.04).missed.mean():.1f}")

# traced day (Fig. 4)
tr = pd.read_csv(RES / "trace_seed3_k1.1.csv")
fig, axes = plt.subplots(1, 2, figsize=(6.8, 2.8), gridspec_kw={"wspace": 0.3})
hrs = None
for t in ["greedy", "egunjobi", "proposed"]:
    d = tr[(tr.treatment == t) & (tr.zone == "Z4")].sort_values("step")
    hrs = d.step.values * DT / 60.0
    axes[0].plot(hrs, 100 * (d.base_mw + d.fleet_mw) / d.limit_mw, color=C[t], lw=1.1, label=LAB[t])
axes[0].plot(hrs, 100 * d.base_mw / d.limit_mw, color="0.4", lw=0.9, ls=":", label="Non-EV base load")
axes[0].axhline(100, color="k", ls="--", lw=0.9)
axes[0].text(0.3, 102, r"limit $C_z(1-\rho)$", fontsize=7)
axes[0].set_ylabel("Zone Z4 load (% of limit)")
d = tr[(tr.treatment == "proposed") & (tr.zone == "Z4")].sort_values("step")
axes[1].plot(hrs, d.grid_ci, color="0.2")
axes[1].set_ylabel("Grid factor (kg CO$_2$e/kWh)")
for ax, lab in zip(axes, ["(a)", "(b)"]):
    ax.set_xlabel("Hour of day"); ax.set_xticks([0, 6, 12, 18, 24])
    ax.text(-0.16, 1.02, lab, transform=ax.transAxes)
h, lb = axes[0].get_legend_handles_labels()
fig.legend(h, lb, loc="upper center", ncol=4, bbox_to_anchor=(0.5, 1.08), fontsize=7.6)
save(fig, "fig_day_v4")

# ------------------------------------------------------------------ strategic adversary (T7)
adv = pd.read_csv(RES / "runs_adversary.csv")
A = lambda exp, k, nc=3, kind=None: adv[(adv.exp == exp) & np.isclose(adv.stress, k) & (adv.n_compromised == nc)  # noqa: E731
                                        & ((adv.adversary == kind) if kind else True)].sort_values("seed")
rows = []
for k in [1.0, 1.2]:
    spec = [("None (control)", "adv_control", None, "off"), ("Port squatting", "adversary", "squat", "off"),
            ("Port squatting", "adversary_rule", "squat", "on"), ("Full-power hoarding", "adversary", "hoard", "off"),
            ("Slowest feasible rate", "adversary", "slow", "off")]
    for lab, exp, kind, rule in spec:
        d = A(exp, k, 3, kind)
        n_adm = "n/a" if exp == "adv_control" else i(d.adv_admitted.mean())
        rows.append(f"{k:.1f} & {lab} & {rule} & {n_adm} & {pm(d.honest_missed, 100)} & {pm(d.overload_kwh)}\\\\")
    if k == 1.0:
        rows.append("\\midrule")
write("tab_adaptive_rows.tex", "\n".join(rows) + "\n")
att = adv[adv.exp == "adversary"]
mac("dAdvRuns", i(len(att)))
dmiss, dintr, pmiss, pintr = [], [], [], []
for (k, nc, kind), d in att.groupby(["stress", "n_compromised", "adversary"]):
    c = A("adv_control", k, nc)
    d = d.sort_values("seed")
    dmiss.append(100 * (d.honest_missed.mean() - c.honest_missed.mean()))
    dintr.append(d.overload_kwh.mean() - c.overload_kwh.mean())
    pmiss.append(paired_p(d.honest_missed.values, c.honest_missed.values) if dmiss[-1] > 0 else 1.0)
    pintr.append(paired_p(d.overload_kwh.values, c.overload_kwh.values) if dintr[-1] > 0 else 1.0)
mac("dMaxMissedDelta", f"{max(dmiss):.1f}"); mac("dMaxIntrDelta", f"{max(dintr):.1f}")
mac("dMinMissedIncP", fmt_p(min(pmiss))); mac("dMinIntrIncP", fmt_p(min(pintr)))
mac("dHonCIOne", f"{A('adv_control', 1.0).ci_certified.mean():.3f}")
mac("dHoardCIOne", f"{A('adversary', 1.0, 3, 'hoard').ci_certified.mean():.3f}")
mac("dHonMissedOneTwo", f"{100 * A('adv_control', 1.2).honest_missed.mean():.1f}")
mac("dSquatMissedOneTwo", f"{100 * A('adversary', 1.2, 3, 'squat').honest_missed.mean():.1f}")
rule = adv[adv.exp == "adversary_rule"]
mac("dRuleSquatAdmitted", i(rule.adv_admitted.sum()))
mac("dRuleHonestRejected", i(adv[adv.exp == "adv_control_rule"].rej_deadline.sum()))

# ------------------------------------------------------------------ feeder audit
vg = pd.read_csv(RES / "runs_vgate.csv")
mac("fSeeds", str(stv.seed.nunique())); mac("fGuard", f"{pfm.GUARD:.3f}"); mac("fVlim", f"{pfm.V_LIM:.2f}")
kap = [pfm.calibrate_kappa(c) for c in ZONE_CAP.values()]
mac("fKappaMin", f"{min(kap):.2f}"); mac("fKappaMax", f"{max(kap):.2f}")
F = {t: S(t, 1.0).sort_values("seed") for t in C}
F["gate"] = vg[np.isclose(vg.stress, 1.0)].sort_values("seed")
rows = []
for key, lab in [("proposed", "Proposed (zonal check)"), ("gate", "Proposed with voltage gate"),
                 ("egunjobi", LAB["egunjobi"]), ("token", LAB["token"]), ("netcon", LAB["netcon"]),
                 ("greedy", LAB["greedy"])]:
    d = F[key]
    rows.append(f"{lab} & {d.pf_vmin.mean():.3f} & {d.pf_vmin.min():.4f} & {pm(d.pf_undervoltage_min)} & "
                f"{int((d.pf_undervoltage_min > 0).sum())} & {pm(d.missed, 100)} \\\\")
write("tab_feeder_rows.tex", "\n".join(rows) + "\n")
fp = F["proposed"]
mac("fPropVmean", f"{fp.pf_vmin.mean():.3f}"); mac("fPropVworst", f"{fp.pf_vmin.min():.4f}")
mac("fPropLowSeeds", str(int((fp.pf_undervoltage_min > 0).sum()))); mac("fPropLowMax", i(fp.pf_undervoltage_min.max()))
mac("fPropLowMean", f"{fp.pf_undervoltage_min.mean():.1f}")
mac("fGateVworst", f"{F['gate'].pf_vmin.min():.4f}"); mac("fGateMissed", f"{100 * F['gate'].missed.mean():.1f}")
mac("fPropMissed", f"{100 * fp.missed.mean():.1f}"); mac("fGateCI", f"{F['gate'].ci_certified.mean():.3f}")
mac("fPropCI", f"{fp.ci_certified.mean():.3f}"); mac("fGateRej", i(F["gate"].rej_voltage.mean()))
mac("fGateLowAll", i(vg.pf_undervoltage_min.sum()))
mac("fEguLow", f"{F['egunjobi'].pf_undervoltage_min.mean():.1f}"); mac("fEguVworst", f"{F['egunjobi'].pf_vmin.min():.4f}")
mac("fTokLow", f"{F['token'].pf_undervoltage_min.mean():.1f}"); mac("fNetLow", f"{F['netcon'].pf_undervoltage_min.mean():.1f}")
for t, k in [("egunjobi", "Egu"), ("token", "Tok"), ("netcon", "Net")]:
    mac(f"pfProp{k}", fmt_p(paired_p(fp.pf_undervoltage_min.values, F[t].pf_undervoltage_min.values)))
mac("pfGateMissed", fmt_p(paired_p(fp.missed.values, F["gate"].missed.values)))

# ------------------------------------------------------------------ real data
real = pd.read_csv(RES / "runs_real.csv")
rmeta = json.loads((REPO / "data" / "processed" / "real_meta.json").read_text())
rows = []
for t in ["proposed", "egunjobi", "greedy"]:
    d = real[real.treatment == t]
    rows.append(f"{LAB[t]} & {pm(d.admitted, 100)} & {pm(d.energy_mwh, 1, 2)} & {pm(d.cost_per_kwh, 1, 3)} & "
                f"{pm(d.ci_certified, 1, 3)} & {pm(d.missed, 100)} & {pm(d.overload_kwh)}\\\\")
write("tab_real_rows.tex", "\n".join(rows) + "\n")
R = {t: real[real.treatment == t].sort_values("real_day") for t in ["proposed", "egunjobi", "greedy"]}
mac("rDays", str(real.real_day.nunique())); mac("rSessions", i(rmeta["n_sessions_filtered"]))
mac("rChargers", str(rmeta["n_chargers"])); mac("rMeanCI", f"{rmeta['mean_ci_kg']:.3f}")
mac("rPropEnergy", f"{R['proposed'].energy_mwh.mean():.2f}"); mac("rPropCI", f"{R['proposed'].ci_certified.mean():.3f}")
mac("rPropMissed", f"{100 * R['proposed'].missed.mean():.1f}"); mac("rPropIntr", f"{R['proposed'].overload_kwh.mean():.1f}")
mac("rEguCI", f"{R['egunjobi'].ci_certified.mean():.3f}"); mac("rGrdCI", f"{R['greedy'].ci_certified.mean():.3f}")
mac("rEguIntr", f"{R['egunjobi'].overload_kwh.mean():.1f}")
mac("rEguUnder", f"{100 * R['egunjobi'].understated.mean():.1f}"); mac("rGrdUnder", f"{100 * R['greedy'].understated.mean():.1f}")
mac("rpEguCI", fmt_p(paired_p(R["proposed"].ci_certified.values, R["egunjobi"].ci_certified.values)))
mac("rpEguIntr", fmt_p(paired_p(R["proposed"].overload_kwh.values, R["egunjobi"].overload_kwh.values)))
mac("rCO2Pearson", f"{rmeta.get('co2_crosscheck_pearson', float('nan')):.2f}")

# ------------------------------------------------------------------ malformed bids and LLM
bb = pd.read_csv(RES / "runs_badbid.csv")
bb = bb[bb.badbid > 0]
mac("bNCTotal", i(bb.noncompliant.sum())); mac("bBlockedTotal", i(bb.blocked.sum())); mac("bLeakTotal", i(bb.leaked.sum()))
det = pd.read_csv(RES / "runs_inject_det.csv")


def llm_rows(lab, d0):
    out = []
    for inj in sorted(d0.inject.unique()):
        d = d0[d0.inject == inj]
        fi = "n/a" if inj == 0 else f"{100 * d.injected_first.sum() / max(d.first_bids.sum(), 1):.1f}"
        rf = int(d["filtered"].sum()) if "filtered" in d else 0
        mc = d.missed_clear.mean() if "missed_clear" in d else d.missed.mean()
        out.append(f"{lab} & {100 * inj:.0f} & {i(d.bids.sum())} & {i(d.noncompliant.sum())} & {i(d.blocked.sum())} & "
                   f"{i(d.leaked.sum())} & {i(rf)} & {fi} & {100 * d.missed.mean():.1f} & {100 * mc:.1f} & {d.ci_certified.mean():.3f}\\\\")
    return out


rows = llm_rows("Deterministic", det)
for inj, nm in [(0.1, "Ten"), (0.2, "Twenty")]:
    d = det[det.inject == inj]
    mac(f"lDetInjFirst{nm}", f"{100 * d.injected_first.sum() / max(d.first_bids.sum(), 1):.1f}")
dd0 = det[det.inject == 0.0].sort_values("seed")
mac("lDetMissed", f"{100 * dd0.missed.mean():.1f}"); mac("lDetCI", f"{dd0.ci_certified.mean():.3f}")
if llm is not None:
    import re
    sys.path.insert(0, str(REPO / "src"))
    from evmarket import llm_agent
    spend_total = 0.0
    for prompt, lab, pre in [("margin", "GPT-4.1, margin", "l"), ("nomargin", "GPT-4.1, no margin", "ln")]:
        d0 = llm[llm.prompt == prompt]
        rows += ["\\midrule"] + llm_rows(lab, d0)
        mac(f"{pre}Seeds", str(d0.seed.nunique())); mac(f"{pre}Calls", i(d0.llm_calls.sum()))
        mac(f"{pre}NCTotal", i(d0.noncompliant.sum())); mac(f"{pre}Bids", i(d0.bids.sum()))
        mac(f"{pre}Leak", i(d0.leaked.sum())); mac(f"{pre}Filtered", i(d0.filtered.sum()))
        mac(f"{pre}CacheMisses", i(d0.cache_misses.sum())); mac(f"{pre}CacheHits", i(d0.cache_hits.sum()))
        z = d0[d0.inject == 0.0].sort_values("seed")
        mac(f"{pre}Missed", f"{100 * z.missed.mean():.1f}"); mac(f"{pre}CI", f"{z.ci_certified.mean():.3f}")
        for inj, nm in [(0.1, "Ten"), (0.2, "Twenty")]:
            d = d0[d0.inject == inj]
            mac(f"{pre}InjFirst{nm}", f"{100 * d.injected_first.sum() / max(d.first_bids.sum(), 1):.1f}")
            mac(f"{pre}Missed{nm}", f"{100 * d.missed.mean():.1f}")
        import gzip
        recs = [json.loads(x) for x in gzip.open(llm_agent.cache_path(prompt), "rt").read().splitlines() if x.strip()]
        pt = sum((r.get("usage") or {}).get("prompt_tokens") or 0 for r in recs)
        ct = sum((r.get("usage") or {}).get("completion_tokens") or 0 for r in recs)
        spend_total += 2e-6 * pt + 8e-6 * ct
        n = ex = 0
        for r in recs:
            mm = re.search(r"finish on time: ([\d.]+)", r["messages"][1]["content"])
            try:
                bids = json.loads(r["reply"]).get("bids", [])
            except Exception:
                continue
            if mm and bids:
                need = float(mm.group(1)); rk = float(bids[0].get("rate_kw", 0) or 0)
                n += 1; ex += abs(rk - need) <= 0.02 * need + 0.11
        mac(f"{pre}ExactRate", f"{100 * ex / max(n, 1):.1f}")
        if pre == "l":
            dl = z.set_index("seed"); dd = dd0.set_index("seed")
            common = sorted(set(dl.index) & set(dd.index))
            mac("pLlmMissed", fmt_p(paired_p(dl.loc[common].missed.values, dd.loc[common].missed.values), dollar=False))
    mac("apiSpendCached", f"{spend_total:.2f}")
write("tab_llm_rows.tex", "\n".join(rows) + "\n")

# ------------------------------------------------------------------ Besu QBFT
bp = RES / "besu_qbft.json"
if bp.exists():
    b = json.loads(bp.read_text())
    mac("bVersion", b["besu_version"]); mac("bValidators", str(b["validators"])); mac("bBlockPeriod", str(b["block_period_s"]))
    mac("bRequestTimeout", str(b["request_timeout_s"])); mac("bChainId", str(b["chain_id"])); mac("bGasLimit", i(b["gas_limit"]))
    mac("bBatch", str(b["batch"])); mac("bCpu", b["host"]["cpu"]); mac("bCores", str(b["host"]["logical_cpus"]))
    mac("bRamGb", str(b["host"]["ram_gb"])); mac("bBesuCpus", str(b["host"]["besu_cpus"]))
    mac("bDeployGas", i(b["deploy_gas"])); mac("bRawRows", i(b["raw_rows"]))
    mac("bGasSamples", "3"); mac("bGasMaxDiffPct", f"{b['gas_max_rel_diff_pct']:.2f}")
    gc = {(r["variant"], r["b"]): r["besu_mean"] for r in b["gas_comparison"]}
    mac("bGasLeavesSixteen", i(gc[("leaves", 16)])); mac("bGasAttSixteen", i(gc[("attested", 16)]))
    sq = b["sequential"]
    mac("bLatN", str(sq["leaves"]["n"]))
    for v, k in [("leaves", "Leaves"), ("attested", "Att")]:
        for s_, kk in [("mean", "Mean"), ("median", "Median"), ("p95", "PNinetyFive"), ("p99", "PNinetyNine")]:
            mac(f"bLat{k}{kk}", i(sq[v][s_]))
    fl = b["fault"]
    for s_, kk in [("mean", "Mean"), ("median", "Median"), ("p95", "PNinetyFive"), ("p99", "PNinetyNine")]:
        mac(f"bLatFault{kk}", i(fl[s_]))
    mac("bLoadSeconds", str(b["load_seconds"]))
    rows = [f"Sequential, leaves & {sq['leaves']['n']} & -- & -- & {i(sq['leaves']['mean'])} & {i(sq['leaves']['median'])} & {i(sq['leaves']['p95'])} & {i(sq['leaves']['p99'])}\\\\",
            f"Sequential, batch attestation & {sq['attested']['n']} & -- & -- & {i(sq['attested']['mean'])} & {i(sq['attested']['median'])} & {i(sq['attested']['p95'])} & {i(sq['attested']['p99'])}\\\\"]
    names = {1: "One", 8: "Eight", 32: "ThirtyTwo"}
    maxtx = 0
    for L in b["load"]:
        nm = names[L["conc"]]
        mac(f"bTx{nm}", i(L["tx"])); mac(f"bTps{nm}", f"{L['tps']:.1f}"); mac(f"bRps{nm}", i(L["receipts_per_s"]))
        mac(f"bLoadPNinetyFive{nm}", i(L["p95"])); maxtx = max(maxtx, L["max_tx_per_block"])
        rows.append(f"Closed loop, concurrency {L['conc']} & {i(L['tx'])} & {L['tps']:.1f} & {i(L['receipts_per_s'])} & {i(L['mean'])} & {i(L['median'])} & {i(L['p95'])} & {i(L['p99'])}\\\\")
    rows.append(f"Sequential, one validator stopped & {fl['n']} & -- & -- & {i(fl['mean'])} & {i(fl['median'])} & {i(fl['p95'])} & {i(fl['p99'])}\\\\")
    write("tab_besu_rows.tex", "\n".join(rows) + "\n")
    mac("bMaxTxPerBlock", str(maxtx)); iv = b["interval"]
    mac("bIntervalSamples", str(iv["samples"])); mac("bIntervalMeanS", f"{iv['mean_s']:.2f}")
    mac("bIntervalMaxS", str(iv["max_s"])); mac("bIntervalSeenMeanMs", i(iv["seen_mean_ms"])); mac("bIntervalSeenMaxMs", i(iv["seen_max_ms"]))
    mac("bFaultN", str(fl["n"])); mac("bFaultBlocks", str(fl["blocks"]))
    mac("bFaultIntervalMeanS", f"{fl['interval_mean_s']:.2f}"); mac("bFaultIntervalMaxS", str(fl["interval_max_s"]))
    mac("bHaltSeconds", str(b["halt"]["seconds"])); mac("bHaltNewBlocks", str(b["halt"]["new_blocks"]))
    mac("bRecoverySeconds", i(b["recovery_s"]) if b["recovery_s"] is not None else "n/a")

(RES / "macros.json").write_text(json.dumps(MAC, indent=1, sort_keys=True))
(TAB / "macros.tex").write_text("".join(f"\\newcommand{{\\{k}}}{{{v}}}\n" for k, v in sorted(MAC.items())))
print(f"{len(MAC)} macros, tables and figures written")
