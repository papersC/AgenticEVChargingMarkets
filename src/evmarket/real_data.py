"""Download and prepare the real-data case (Barcelona Quick DC sessions, Spanish hourly mix).

Sources
  - EV sessions: Zenodo 10.5281/zenodo.5721233 (Andrenacci et al.), CC BY 4.0
  - Spanish hourly generation by fuel and demand, 2019: redistributed in data/external/
  - Emission factors: midpoints of the life-cycle GHG ranges of Turconi et al. (2013)
  - Cross-check: Spanish hourly CO2 intensity, Zenodo 10.5281/zenodo.19006030, CC BY 4.0
"""
from __future__ import annotations

import hashlib
import json
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
RAW = REPO / "data" / "raw"
EXT = REPO / "data" / "external"
PROC = REPO / "data" / "processed"

ZENODO = {
    "Charge2019_EV_AMB.csv": ("5721233", "Charge2019_EV_AMB.csv"),
    "CO2_Spain_2014_2020.csv": ("19006030",
                                "CO2AsociadoGeneraciónT.Real_2014-2020_res_horaria_CO2AsociadoGeneraciónT.csv"),
}
EF_G_PER_KWH = {"coal": 855.0, "gas": 490.0, "nuclear": 19.0, "hydro": 11.0, "solar": 48.0, "wind": 12.0}


def download():
    RAW.mkdir(parents=True, exist_ok=True)
    for local, (rec, remote) in ZENODO.items():
        dst = RAW / local
        meta = json.loads(urllib.request.urlopen(f"https://zenodo.org/api/records/{rec}").read())
        f = next(x for x in meta["files"] if x["key"] == remote)
        if not dst.exists():
            urllib.request.urlretrieve(f["links"]["self"], dst)
        algo, digest = f["checksum"].split(":")
        got = hashlib.new(algo, dst.read_bytes()).hexdigest()
        if got != digest:
            raise RuntimeError(f"checksum mismatch for {local}")
        print(f"{local}: ok ({algo} {digest})")


def load_sessions() -> pd.DataFrame:
    ev = pd.read_csv(RAW / "Charge2019_EV_AMB.csv", sep=";", encoding="latin1")
    ev["start_dt"] = pd.to_datetime(
        ev["START TIME"].astype(str) + " " + ev["ora"].astype(str).str.zfill(2) + ":"
        + ev["Mins"].astype(str).str.zfill(2), dayfirst=True, errors="coerce")
    ev["energy_kwh"] = pd.to_numeric(ev["CONSUMPTION (kWh)"], errors="coerce")
    ev["dwell_min"] = pd.to_numeric(ev["DURATION (min)"], errors="coerce")
    ev["port_kw"] = pd.to_numeric(ev["Pmax"], errors="coerce").fillna(pd.to_numeric(ev["AvPower"], errors="coerce"))
    ev["charger"] = ev["CHARGING POINT"].astype(str)
    ev["quick"] = ev["Charger"].astype(str).str.lower().eq("quick")
    f = ev[ev.start_dt.notna() & ev.quick & ev.energy_kwh.between(0.5, 80.0)
           & ev.dwell_min.between(10.0, 240.0) & ev.port_kw.between(20.0, 350.0)].copy()
    f = f[f.energy_kwh <= f.port_kw * f.dwell_min / 60.0 * 1.05].copy()   # physically feasible
    f["date"] = f.start_dt.dt.normalize()
    return f


def load_spain_grid() -> pd.DataFrame:
    sp = pd.read_csv(EXT / "spain_energy_2019.csv")
    sp["datetime"] = pd.to_datetime(sp["datetime"], utc=True).dt.tz_convert("Europe/Madrid")
    fuels = list(EF_G_PER_KWH)
    gen = sp[fuels].sum(axis=1).clip(lower=1.0)
    sp["ci_kg_kwh"] = sum(sp[k] * EF_G_PER_KWH[k] for k in fuels) / gen / 1000.0
    sp["demand_mw"] = sp["power_demand"]
    sp["hour"] = sp["datetime"].dt.hour
    sp["date"] = sp["datetime"].dt.normalize().dt.tz_localize(None)
    return sp[sp["datetime"].dt.year == 2019].copy()


def pick_days(sessions: pd.DataFrame, n: int = 12, seed: int = 7) -> list:
    """n calendar days with at least 60 Quick sessions, stratified by quarter."""
    rng = np.random.default_rng(seed)
    counts = sessions.groupby("date").size()
    by_q = {q: [] for q in range(1, 5)}
    for d in counts[counts >= 60].index:
        by_q[((d.month - 1) // 3) + 1].append(d)
    picked = []
    for q in range(1, 5):
        picked.extend(sorted(rng.choice(sorted(by_q[q]), size=n // 4, replace=False)))
    return [pd.Timestamp(d).strftime("%Y-%m-%d") for d in picked]


def station_table(sessions: pd.DataFrame) -> pd.DataFrame:
    """Quick DC sites draw from the grid (hourly intensity); the documented on-site solar site is renewable.
    Grid sites carry alternating mixed/fossil labels only as the attack surface of the Carbon Agent."""
    rows = []
    zones = ["Z1", "Z2", "Z3", "Z4"]
    labels = ["mixed", "fossil"]
    for i, (chg, g) in enumerate(sorted(sessions.groupby("charger"), key=lambda x: x[0])):
        solar = ("sant andreu" in chg.lower()) or ("solar" in chg.lower())
        rows.append({"sid": "", "charger": chg, "zone": zones[i % 4],
                     "mix": "renewable" if solar else labels[i % 2], "ports": 2,
                     "port_kw": float(np.median(g["port_kw"])), "price0": float(0.14 + 0.01 * (i % 3)),
                     "use_grid_ci": 0 if solar else 1})
    if not any(r["mix"] == "renewable" for r in rows):
        rows.insert(0, {"sid": "", "charger": "FLNR Sant Andreu da la Barca: Pg. Rafael de Casanova FGC",
                        "zone": "Z1", "mix": "renewable", "ports": 2, "port_kw": 7.0, "price0": 0.16,
                        "use_grid_ci": 0})
    for i, r in enumerate(rows):
        r["sid"] = f"R{i:02d}"
    return pd.DataFrame(rows)


def crosscheck_ci(spain: pd.DataFrame) -> dict:
    """Pearson correlation of the Turconi-based hourly intensity with the REE hourly CO2 series
    (t CO2/MWh, Zenodo 10.5281/zenodo.19006030) over 2019."""
    p = RAW / "CO2_Spain_2014_2020.csv"
    if not p.exists():
        return {}
    co2 = pd.read_csv(p, encoding="latin1")
    co2["value"] = pd.to_numeric(co2["value"].astype(str).str.replace(",", "."), errors="coerce")
    co2["datetime"] = pd.to_datetime(co2["datetime"], utc=True)
    a = spain.assign(key=spain["datetime"].dt.tz_convert("UTC").dt.floor("h"))
    m = a.merge(co2.rename(columns={"datetime": "key"})[["key", "value"]], on="key", how="inner")
    return {"co2_crosscheck_hours": int(len(m)),
            "co2_crosscheck_pearson": float(m["ci_kg_kwh"].corr(m["value"])),
            "co2_crosscheck_mean_ree": float(m["value"].mean())}


def prepare():
    PROC.mkdir(parents=True, exist_ok=True)
    sessions = load_sessions()
    spain = load_spain_grid()
    days = pick_days(sessions)
    stations = station_table(sessions)
    sess = sessions[sessions["date"].isin(set(pd.to_datetime(days)))].copy()
    profiles = {}
    for d in days:
        g = spain[spain["date"] == pd.Timestamp(d)].sort_values("datetime")
        hourly = g.groupby(g["datetime"].dt.hour).agg(ci_kg_kwh=("ci_kg_kwh", "mean"),
                                                      demand_mw=("demand_mw", "mean"))
        hourly = hourly.reindex(range(24)).interpolate().bfill().ffill()
        profiles[d] = {"ci": [float(x) for x in hourly["ci_kg_kwh"]],
                       "demand": [float(x) for x in hourly["demand_mw"]]}
    meta = {"n_sessions_filtered": int(len(sessions)), "n_chargers": int(len(stations)),
            "n_quick_chargers": int((stations["use_grid_ci"] == 1).sum()), "days": days,
            "ef_g_per_kwh": EF_G_PER_KWH, "mean_ci_kg": float(spain["ci_kg_kwh"].mean()),
            "sessions_per_day": {d: int((sess["date"] == pd.Timestamp(d)).sum()) for d in days},
            "station_mix_counts": stations["mix"].value_counts().to_dict(), **crosscheck_ci(spain)}
    out = sess[["start_dt", "date", "charger", "energy_kwh", "dwell_min", "port_kw", "quick"]].copy()
    out["date"] = out["date"].dt.strftime("%Y-%m-%d")
    out.to_csv(PROC / "real_sessions_sampled.csv", index=False)
    stations.to_csv(PROC / "real_stations.csv", index=False)
    (PROC / "real_day_profiles.json").write_text(json.dumps({"days": days, "profiles": profiles}, indent=1))
    (PROC / "real_meta.json").write_text(json.dumps(meta, indent=1))
    print(json.dumps({k: meta[k] for k in ["days", "n_sessions_filtered", "n_chargers", "mean_ci_kg"]}, indent=1))
    return meta


if __name__ == "__main__":
    download()
    prepare()
