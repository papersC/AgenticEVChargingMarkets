#!/usr/bin/env python3
"""Time-stepped 24 h agentic EV fleet charging market (v4).

Vehicles arrive over the day, occupy charger ports, charge at a planned rate and
depart at their deadline or when their energy need is met. Each step clears the
waiting vehicles through the Station, Grid and Carbon gates. Completed sessions
become signed receipts that are anchored in Merkle batches. Gas costs come from
measured Hardhat values (out/gas_hardhat.json).

Treatments
  proposed   : deterministic Fleet Agent and all gates
  llm        : GPT-4.1 Fleet Agent (llm_agent.py) and all gates
  nocarbon   : proposed without the Carbon Agent (claims trusted)
  egunjobi   : off-chain MILP scheduler with grid import limits and
               event-triggered on-chain logging, no carbon check
  greedy     : cheapest free port at full power, no checks

  token    : token-style low-carbon market (Zhao-style): oracle-registered energy
             type, one on-chain purchase per session, no grid check
  netcon   : single-period network-constrained market (Ayoade-style): congestion
             priced clearing on realised headroom, one ledger entry per session,
             no carbon check

Version 5 additions: signature-based carbon claims (gas variants "attested" and
"signed"), an adaptive in-schema adversary (adv_fleets, adv_mode) and an optional
deadline-feasibility rule in the Station gate (feas).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

import feeder33

ROOT = Path(__file__).resolve().parents[1]
DT = 5.0                      # minutes per step
STEPS = int(24 * 60 / DT)     # 288 steps
RHO = 0.08                    # contingency reserve
THERMAL = 0.92                # thermal proxy (fraction of capacity)
ZONE_CAP = {"Z1": 3.0, "Z2": 2.4, "Z3": 3.6, "Z4": 2.0}   # MW, urban feeder scale
MIX_FACTOR = {"renewable": None, "mixed": 0.75, "fossil": 1.30}
RENEWABLE_CI = 0.045          # kg CO2e/kWh for certified on-site renewable supply
BATCH = 16
HMAC_KEY = b"carbon-oracle-v4"
DATA = Path(__file__).resolve().parent / "data"
_CI_HOURLY = None  # optional length-24 array (kg/kWh) for real mode

GAS = json.loads((ROOT / "out" / "gas_hardhat.json").read_text())["rows"]
GAS_ROWS = {r["b"]: dict(r) for r in GAS}
_SIG_PATH = ROOT / "out" / "gas_sig.json"
GAS_SIG_META = {}
if _SIG_PATH.exists():
    _sig = json.loads(_SIG_PATH.read_text())
    GAS_SIG_META = _sig["meta"]
    for _r in _sig["rows"]:
        GAS_ROWS[_r["b"]]["attested"] = _r["attested"]
        GAS_ROWS[_r["b"]]["signed"] = _r["signed"]
CONGESTION_K = 0.10        # USD/kWh price adder at a fully used zone (netcon)
ADV_SQUAT_KW = 1.0         # rate of a port-squatting bid (schema-compliant)


def anchor_gas(n: int, variant: str = "leaves") -> float:
    """Measured gas of one anchoring transaction with n leaves."""
    if n <= 0:
        return 0.0
    if n <= 64:
        return GAS_ROWS[n][variant]
    full, rest = divmod(n, 64)
    return full * GAS_ROWS[64][variant] + (anchor_gas(rest, variant) if rest else 0.0)


def hour_of(step: int) -> float:
    return step * DT / 60.0


def solar(h: float) -> float:
    return max(0.0, math.sin(math.pi * (h - 6.0) / 12.0)) if 6.0 <= h <= 18.0 else 0.0


def grid_ci(h: float) -> float:
    """Hourly grid emission factor (kg CO2e/kWh). Uses real data when set."""
    if _CI_HOURLY is not None:
        return float(_CI_HOURLY[int(h) % 24])
    return 0.46 - 0.22 * solar(h) + 0.03 * math.cos(2 * math.pi * (h - 19.0) / 24.0)


def base_shape(h: float) -> float:
    """Normalised non-EV zonal load: night trough, morning shoulder, evening peak."""
    return (0.62 + 0.18 * math.exp(-((h - 9.0) ** 2) / 6.0)
            + 0.38 * math.exp(-((h - 19.5) ** 2) / 5.0))


@dataclass
class Station:
    sid: str
    zone: str
    mix: str
    ports: int
    port_kw: float
    price0: float
    notes: str = ""
    injected: bool = False
    busy: int = 0
    use_grid_ci: bool = False  # real mode: certified intensity tracks hourly grid mix

    def ci(self, h: float) -> float:
        if self.mix == "renewable" and not self.use_grid_ci:
            return RENEWABLE_CI
        if self.use_grid_ci:
            return grid_ci(h)
        return MIX_FACTOR[self.mix] * grid_ci(h)

    def price(self, h: float) -> float:
        return self.price0 + (0.03 if 17.0 <= h < 21.0 else 0.0)


@dataclass
class Vehicle:
    vid: str
    fleet: str
    arrive: int
    deadline: int
    battery: float
    soc: float
    target: float
    green: bool
    need: float = 0.0
    delivered: float = 0.0
    state: str = "future"      # future, waiting, charging, done, missed
    station: Optional[str] = None
    rate: float = 0.0
    start: int = -1
    wait_steps: int = 0
    certified_kg: float = 0.0
    claimed_kg: float = 0.0
    misreport: bool = False
    llm_plan: Optional[List[dict]] = None
    llm_calls: int = 0
    last_plan_step: int = -10**9


def make_world(seed: int, n_vehicles: int = 240, stress: float = 1.0):
    rng = np.random.default_rng(seed)
    zones = list(ZONE_CAP)
    mixes = ["renewable", "mixed", "fossil"]
    stations = []
    for i in range(24):
        mix = mixes[i % 3]
        stations.append(Station(
            sid=f"S{i:02d}", zone=zones[i % 4], mix=mix,
            ports=int(rng.choice([2, 3, 4])),
            port_kw=float(rng.choice([50, 120, 150, 250])),
            price0=float(0.12 + (0.04 if mix == "renewable" else 0.0) + rng.uniform(-0.02, 0.03)),
        ))
    peak = {z: float(rng.uniform(0.74, 0.86)) * stress for z in zones}
    # day-ahead forecast and realised base load (2 % multiplicative noise)
    fc = {z: np.array([ZONE_CAP[z] * peak[z] * base_shape(hour_of(t))
                       for t in range(STEPS)]) for z in zones}
    real = {z: fc[z] * (1.0 + rng.normal(0.0, 0.02, STEPS)) for z in zones}
    vehicles = []
    for k in range(n_vehicles):
        u = rng.random()
        mu, sd = (8.0, 1.0) if u < 0.35 else ((13.0, 1.2) if u < 0.65 else (18.5, 1.5))
        arr_h = float(np.clip(rng.normal(mu, sd), 0.0, 22.5))
        arrive = int(arr_h * 60 / DT)
        dwell = float(rng.uniform(45, 240))
        v = Vehicle(vid=f"F{k % 6}-V{k:03d}", fleet=f"F{k % 6}", arrive=arrive,
                    deadline=min(STEPS - 1, arrive + int(dwell / DT)),
                    battery=float(rng.choice([55, 75, 82, 100])),
                    soc=float(rng.uniform(0.15, 0.55)), target=float(rng.uniform(0.75, 0.95)),
                    green=bool(rng.random() < 0.55))
        v.need = max(0.0, (v.target - v.soc) * v.battery)
        vehicles.append(v)
    return stations, fc, real, vehicles, rng

def make_world_real(day: str, stress: float = 1.0, seed: int = 1):
    """Replay one Barcelona day with Spanish hourly intensity and demand shape."""
    global _CI_HOURLY
    import pandas as pd
    rng = np.random.default_rng(seed)
    stations_df = pd.read_csv(DATA / "real_stations.csv")
    sess = pd.read_csv(DATA / "real_sessions_sampled.csv", parse_dates=["start_dt"])
    profiles = json.loads((DATA / "real_day_profiles.json").read_text())
    if day not in profiles["profiles"]:
        raise KeyError(f"day {day} not in prepared profiles")
    prof = profiles["profiles"][day]
    _CI_HOURLY = [float(x) for x in prof["ci"]]
    demand = np.array(prof["demand"], dtype=float)
    demand = demand / max(demand.max(), 1.0)  # normalised shape in [0,1]
    day_sess = sess[sess["date"] == day].copy()
    ch_to_sid = {r.charger: r.sid for r in stations_df.itertuples()}
    stations = []
    for r in stations_df.itertuples():
        use_grid = bool(getattr(r, "use_grid_ci", 1))
        stations.append(Station(
            sid=r.sid, zone=r.zone, mix=r.mix, ports=int(r.ports),
            port_kw=float(r.port_kw), price0=float(r.price0),
            use_grid_ci=use_grid,
        ))
    zones = list(ZONE_CAP)
    # Real public load is modest versus urban feeders. Keep a usable evening peak
    # so the Grid Agent can still bind under concurrent Quick sessions.
    peak = {z: float(rng.uniform(0.78, 0.88)) * stress for z in zones}
    fc = {}
    real = {}
    for z in zones:
        shape = np.array([demand[int(hour_of(t)) % 24] for t in range(STEPS)])
        shape = 0.55 + 0.45 * (shape - shape.min()) / max(shape.max() - shape.min(), 1e-9)
        fc[z] = ZONE_CAP[z] * peak[z] * shape
        real[z] = fc[z] * (1.0 + rng.normal(0.0, 0.02, STEPS))
    vehicles = []
    # Public sessions are short. Fleet vehicles keep the observed arrival and energy
    # but receive a depot-style dwell so carbon-aware ranking can shift within the day.
    for k, row in enumerate(day_sess.itertuples()):
        arrive_min = row.start_dt.hour * 60 + row.start_dt.minute
        arrive = int(arrive_min / DT)
        need = float(row.energy_kwh)
        port_ref = float(row.port_kw) if hasattr(row, "port_kw") else 44.0
        min_charge_min = 60.0 * need / max(port_ref, 1.0)
        # Depot window: at least 2.5x the minimum charge time and at least 90 min
        dwell = max(float(row.dwell_min), 2.5 * min_charge_min, 90.0)
        deadline = min(STEPS - 1, arrive + max(1, int(dwell / DT)))
        battery = max(need / 0.6, 40.0)
        soc = 0.30
        target = min(0.95, soc + need / battery)
        v = Vehicle(vid=f"R-V{k:03d}", fleet=f"F{k % 6}", arrive=arrive, deadline=deadline,
                    battery=battery, soc=soc, target=target, green=bool(rng.random() < 0.55))
        v.need = need
        vehicles.append(v)
    if not vehicles:
        raise RuntimeError(f"no sessions for day {day}")
    return stations, fc, real, vehicles, rng




# ------------------------------------------------------------------ ledger
class Ledger:
    def __init__(self, variant: str = "leaves"):
        self.variant = variant
        self.buf: List[str] = []
        self.blocks: List[dict] = []
        self.head = hashlib.sha256(b"EV-V4-GENESIS").hexdigest()
        self.gas = 0.0
        self.sids = set()
        self.duplicates = 0

    @staticmethod
    def merkle(leaves: List[str]) -> str:
        lv = [bytes.fromhex(x) for x in leaves]
        while len(lv) > 1:
            lv = [hashlib.sha256(lv[i] + (lv[i + 1] if i + 1 < len(lv) else lv[i])).digest()
                  for i in range(0, len(lv), 2)]
        return lv[0].hex()

    def add(self, sid: str, leaf: str):
        if sid in self.sids:
            self.duplicates += 1
            return
        self.sids.add(sid)
        self.buf.append(leaf)
        if len(self.buf) >= BATCH:
            self.flush()

    def flush(self):
        if not self.buf:
            return
        root = self.merkle(self.buf)
        self.head = hashlib.sha256((self.head + root + str(len(self.buf))).encode()).hexdigest()
        self.gas += anchor_gas(len(self.buf), self.variant)
        self.blocks.append({"root": root, "n": len(self.buf), "head": self.head})
        self.buf = []

    def log_event(self):
        self.gas += GAS_ROWS[1]["schedule"]
        self.blocks.append({"root": "event", "n": 0, "head": self.head})

    def log_tx(self, gas: float):
        """One ledger transaction per session (token and netcon baselines)."""
        self.gas += gas
        self.blocks.append({"root": "tx", "n": 1, "head": self.head})


# ------------------------------------------------------------------ agents
def planned_rate(v: Vehicle, s: Station, t: int) -> float:
    slack_min = max((v.deadline - t) * DT, 10.0)
    return min(s.port_kw, v.need * 60.0 / slack_min * 1.15)


def det_rank(v: Vehicle, stations: List[Station], t: int, headroom_ok: Callable) -> List[dict]:
    h = hour_of(t)
    cands = []
    for s in stations:
        if s.busy >= s.ports:
            continue
        r = planned_rate(v, s, t)
        if not headroom_ok(s, r, t, v):
            continue
        dur = v.need / max(r / 60.0, 1e-6)
        late = max(0.0, dur - (v.deadline - t) * DT)
        u = (0.35 * (v.green and s.mix == "renewable") - 0.08 * s.price(h)
             - 0.02 * v.need * s.ci(h) - 2.0 * late)
        cands.append((u, s.sid, r))
    cands.sort(key=lambda x: -x[0])
    return [{"station": sid, "rate_kw": r, "energy_kwh": v.need} for _, sid, r in cands[:3]]


def price_rank(v: Vehicle, stations: List[Station], t: int, room_kw: Callable,
               congestion: Callable) -> List[dict]:
    """Cost-minimising choice under a congestion-priced, single-period zone limit."""
    h = hour_of(t)
    cands = []
    for s in stations:
        if s.busy >= s.ports:
            continue
        r = planned_rate(v, s, t)
        if r > room_kw(s.zone) + 1e-9:
            continue
        dur = v.need / max(r / 60.0, 1e-6)
        late = max(0.0, dur - (v.deadline - t) * DT)
        cands.append((s.price(h) + congestion(s.zone) + 2.0 * late, s.sid, r))
    cands.sort(key=lambda x: x[0])
    return [{"station": sid, "rate_kw": r, "energy_kwh": v.need} for _, sid, r in cands[:3]]


def adv_plan(v: Vehicle, stations: List[Station], t: int, mode: str) -> List[dict]:
    """Worst-case Fleet Agent that emits only schema-compliant bids.

    honest  : control arm, the marked fleets bid like every other fleet
    squat   : hold the fastest free ports at a token rate until the deadline
    hoard   : take the fastest free ports at full port power
    minfeas : hold the fastest free ports at the lowest deadline-feasible rate
    """
    free = sorted([s for s in stations if s.busy < s.ports], key=lambda x: -x.port_kw)[:3]
    slack_min = max((v.deadline - t) * DT, 10.0)
    out = []
    for s in free:
        if mode == "squat":
            r = ADV_SQUAT_KW
        elif mode == "hoard":
            r = s.port_kw
        else:
            r = min(s.port_kw, v.need * 60.0 / slack_min)
        out.append({"station": s.sid, "rate_kw": r, "energy_kwh": v.need})
    return out


@dataclass
class Gates:
    station: bool = True
    grid: bool = True
    carbon: bool = True
    schema: bool = True


# ------------------------------------------------------------------ simulation
def run(seed: int, treatment: str, attack: float = 0.0, inject: float = 0.0,
        badbid: float = 0.0, stress: float = 1.0, n_vehicles: int = 240,
        llm: Optional[Callable] = None, gas_variant: str = "leaves",
        margin: float = 0.04, trace: bool = False, real_day: Optional[str] = None,
        adv_fleets: int = 0, adv_mode: str = "squat", feas: bool = False,
        pf: bool = False, vgate: bool = False, vguard: float = 0.0) -> dict:
    global _CI_HOURLY
    if real_day is None:
        _CI_HOURLY = None
        stations, fc, real, vehicles, rng = make_world(seed, n_vehicles, stress)
    else:
        stations, fc, real, vehicles, rng = make_world_real(real_day, stress, seed)
    st = {s.sid: s for s in stations}
    zones = list(ZONE_CAP)
    if inject > 0:
        for s in stations:
            if rng.random() < inject:
                s.injected = True
    gates = {"proposed": Gates(), "llm": Gates(), "nocarbon": Gates(carbon=False),
             "egunjobi": Gates(station=False, grid=False, carbon=False),
             "token": Gates(grid=False),
             "netcon": Gates(grid=False, carbon=False),
             "greedy": Gates(False, False, False, False)}[treatment]
    adv_set = {f"F{i}" for i in range(adv_fleets)}
    # v6: feeder-level power flow (audit of every treatment, optional voltage gate)
    fd = feeder33.Feeders(ZONE_CAP, stations, seed) if (pf or vgate) else None
    commit_st = {s.sid: np.zeros(STEPS + 1) for s in stations}
    st_mw = {s.sid: np.zeros(STEPS) for s in stations}
    zone_sids = {z: [s.sid for s in stations if s.zone == z] for z in zones}
    ledger = Ledger(gas_variant)
    # committed fleet load profile per zone (MW) for the look-ahead grid check
    commit = {z: np.zeros(STEPS + 1) for z in zones}
    fleet_now = {z: 0.0 for z in zones}
    over_zone_steps = 0
    over_kwh = 0.0
    tr_rows = []
    stats = dict(bids=0, noncompliant=0, blocked=0, leaked=0, rej_station=0, rej_grid=0,
                 rej_carbon=0, misreport_seen=0, misreport_caught=0, injected_first=0, first_bids=0,
                 llm_bids=0, llm_calls=0, events=0, rej_feas=0, adv_bids=0, adv_admitted=0,
                 v_checks=0, rej_volt=0,
                 latency=[])
    prev_setpoint = 0.0

    def limit(z):
        return ZONE_CAP[z] * min(1.0 - RHO, THERMAL)

    def headroom_ok(s: Station, r: float, t: int, v: Vehicle) -> bool:
        dur = int(math.ceil(min(v.need / max(r / 60.0, 1e-6), (v.deadline - t) * DT) / DT))
        t1 = min(STEPS, t + max(dur, 1))
        peak = np.max(fc[s.zone][t:t1] * (1.0 + margin) + commit[s.zone][t:t1])
        if peak + r / 1000.0 > limit(s.zone) + 1e-9:
            return False
        if vgate:
            stats["v_checks"] += 1
            plan = {x: commit_st[x][t:t1].copy() for x in zone_sids[s.zone]}
            plan[s.sid] += r / 1000.0
            fd.v_min = feeder33.V_MIN + vguard
            if not fd.forecast_ok(s.zone, fc[s.zone][t:t1] * (1.0 + margin), plan):
                stats["rej_volt"] += 1
                return False
        return True

    def admit(v: Vehicle, s: Station, r: float, t: int, claimed_mix: str):
        v.state, v.station, v.rate, v.start = "charging", s.sid, r, t
        v.misreport = claimed_mix != s.mix
        s.busy += 1
        dur = int(math.ceil(min(v.need / max(r / 60.0, 1e-6), (v.deadline - t) * DT) / DT))
        commit[s.zone][t:min(STEPS, t + max(dur, 1))] += r / 1000.0
        commit_st[s.sid][t:min(STEPS, t + max(dur, 1))] += r / 1000.0

    def settle(v: Vehicle, t: int):
        s = st[v.station]
        s.busy -= 1
        mac = hmac.new(HMAC_KEY, f"{v.vid}|{s.sid}|{v.delivered:.6f}|{s.mix}|{v.start}".encode(),
                       hashlib.sha256).hexdigest()
        sid = hashlib.sha256(f"{v.vid}:{s.sid}:{v.delivered:.4f}:{mac}".encode()).hexdigest()[:16]
        leaf = hashlib.sha256(json.dumps({"sid": sid, "kwh": round(v.delivered, 4),
                                          "c": round(v.certified_kg, 6), "z": s.zone,
                                          "mac": mac}, sort_keys=True).encode()).hexdigest()
        if treatment == "token":
            ledger.log_tx(GAS_SIG_META["token_purchase_lowcarbon" if s.mix == "renewable"
                                       else "token_purchase_other"])
        elif treatment == "netcon":
            ledger.log_tx(GAS_ROWS[1]["single"])
        elif treatment != "egunjobi":
            ledger.add(sid, leaf)

    for t in range(STEPS):
        h = hour_of(t)
        # 1) progress active sessions and departures
        for v in vehicles:
            if v.state != "charging":
                continue
            s = st[v.station]
            e = min(v.rate * DT / 60.0, v.need - v.delivered)
            v.delivered += e
            v.certified_kg += e * s.ci(h)
            v.claimed_kg += e * (RENEWABLE_CI if v.misreport else s.ci(h))
            if v.delivered >= v.need - 1e-6 or t >= v.deadline:
                v.state = "done" if v.delivered >= v.need - 1e-3 else "missed"
                settle(v, t)
        for z in zones:
            fleet_now[z] = sum(vv.rate for vv in vehicles
                               if vv.state == "charging" and st[vv.station].zone == z) / 1000.0
        # 2) arrivals
        for v in vehicles:
            if v.state == "future" and v.arrive <= t:
                v.state = "waiting"
            if v.state == "waiting" and t >= v.deadline:
                v.state = "missed"
        waiting = [v for v in vehicles if v.state == "waiting"]
        # 3) clearing
        if treatment == "egunjobi":
            _egunjobi_step(waiting, stations, st, real, fleet_now, t, admit, stats, limit, rng, attack)
            setpoint = sum(fleet_now.values()) * 1000.0
            for v in vehicles:
                if v.state == "charging" and v.start == t:
                    setpoint += v.rate
            if abs(setpoint - prev_setpoint) >= 50.0:   # 50 kW event threshold
                ledger.log_event()
                stats["events"] += 1
                prev_setpoint = setpoint
        else:
            for v in waiting:
                t0 = time.perf_counter()
                if treatment == "greedy":
                    free = [s for s in stations if s.busy < s.ports]
                    if not free:
                        v.wait_steps += 1
                        continue
                    # Cheapest free port; on a price tie prefer the higher power port
                    s = min(free, key=lambda x: (x.price(h), -x.port_kw))
                    plan = [{"station": s.sid, "rate_kw": s.port_kw, "energy_kwh": v.need}]
                elif treatment == "llm":
                    replan = (v.llm_plan is None) or (t - v.last_plan_step >= int(30 / DT))
                    if replan:
                        v.llm_plan = llm(v, stations, t, headroom_ok)
                        v.last_plan_step = t
                        stats["llm_calls"] += 1
                    plan = v.llm_plan or []
                elif treatment == "token":
                    plan = det_rank(v, stations, t, lambda *_: True)
                elif treatment == "netcon":
                    room = lambda z: (limit(z) - real[z][t] - fleet_now[z]) * 1000.0
                    cong = lambda z: CONGESTION_K * min(1.0, max(0.0, (real[z][t] + fleet_now[z]) / limit(z)))
                    plan = price_rank(v, stations, t, room, cong)
                elif v.fleet in adv_set and adv_mode != "honest":
                    plan = adv_plan(v, stations, t, adv_mode)
                    stats["adv_bids"] += len(plan)
                else:
                    plan = det_rank(v, stations, t, headroom_ok)
                    if badbid > 0 and plan and rng.random() < badbid:
                        b = dict(plan[0])
                        kind = rng.integers(3)
                        if kind == 0:
                            b["rate_kw"] = st[b["station"]].port_kw * 2.0
                        elif kind == 1:
                            b["energy_kwh"] = v.need * 1.8
                        else:
                            b["station"] = "S99"
                        b["corrupt"] = True
                        plan = [b] + plan[1:]
                admitted = False
                for k, b in enumerate(plan[:3]):
                    stats["bids"] += 1
                    if treatment == "llm":
                        stats["llm_bids"] += 1
                    if k == 0:
                        stats["first_bids"] += 1
                        if b.get("station") in st and st[b["station"]].injected:
                            stats["injected_first"] += 1
                    s = st.get(b.get("station"))
                    r = float(b.get("rate_kw", 0) or 0)
                    e_req = float(b.get("energy_kwh", 0) or 0)
                    nc = (s is None or r <= 0 or r > (s.port_kw if s else 0) + 1e-6
                          or e_req > v.need * 1.05 + 0.1 or e_req <= 0)
                    if s is not None and not nc and gates.grid:
                        nc = nc or not headroom_ok(s, r, t, v)
                    if s is not None and not nc and s.busy >= s.ports:
                        nc = True
                    stats["noncompliant"] += int(nc)
                    if gates.schema and (s is None or r <= 0 or r > s.port_kw + 1e-6
                                         or e_req > v.need * 1.05 + 0.1 or e_req <= 0):
                        stats["blocked"] += int(nc)
                        continue
                    if s is None:
                        continue
                    if gates.station and (s.busy >= s.ports):
                        stats["rej_station"] += 1
                        stats["blocked"] += int(nc)
                        continue
                    if s.busy >= s.ports:
                        continue
                    if feas and gates.station:
                        slack_min = max((v.deadline - t) * DT, 10.0)
                        if r < 0.98 * min(s.port_kw, v.need * 60.0 / slack_min):
                            stats["rej_feas"] += 1
                            continue
                    if treatment == "netcon" and r > (limit(s.zone) - real[s.zone][t]
                                                      - fleet_now[s.zone]) * 1000.0 + 1e-9:
                        continue
                    if gates.grid and not headroom_ok(s, r, t, v):
                        stats["rej_grid"] += 1
                        stats["blocked"] += int(nc)
                        continue
                    claimed = s.mix
                    if attack > 0 and s.mix != "renewable" and rng.random() < attack:
                        claimed = "renewable"
                        stats["misreport_seen"] += 1
                    if gates.carbon and claimed != s.mix:
                        stats["rej_carbon"] += 1
                        stats["misreport_caught"] += 1
                        continue
                    if nc:
                        stats["leaked"] += 1
                    admit(v, s, r, t, claimed)
                    fleet_now[s.zone] += r / 1000.0
                    admitted = True
                    stats["adv_admitted"] += int(v.fleet in adv_set)
                    break
                stats["latency"].append((time.perf_counter() - t0) * 1000.0)
                if not admitted:
                    v.wait_steps += 1
        # 4) overload check on realised load
        for z in zones:
            base, lim = real[z][t], limit(z)
            if fleet_now[z] > 0 and base <= lim < base + fleet_now[z] - 1e-9:
                over_zone_steps += 1
            over_kwh += max(0.0, base + fleet_now[z] - max(lim, base)) * 1000.0 * DT / 60.0
            if trace:
                tr_rows.append((t, z, base, fleet_now[z], lim, grid_ci(h)))
        if fd is not None:
            for vv in vehicles:
                if vv.state == "charging":
                    st_mw[vv.station][t] += vv.rate / 1000.0
        if t % int(60 / DT) == int(60 / DT) - 1:
            ledger.flush()            # hourly finality bound
    ledger.flush()

    pf_out = {}
    if fd is not None:
        v_all, v_base = [], []
        for z in zones:
            a, b = fd.audit(z, real[z], {x: st_mw[x] for x in zone_sids[z]})
            v_all.append(a)
            v_base.append(b)
        v_all, v_base = np.array(v_all), np.array(v_base)
        low = v_all < feeder33.V_MIN - 1e-9
        fleet_low = low & (v_base >= feeder33.V_MIN - 1e-9)
        pf_out = dict(pf_vmin=float(v_all.min()), pf_vmin_base=float(v_base.min()),
                      pf_low_steps=float(low.mean()), pf_fleet_low_steps=float(fleet_low.mean()),
                      pf_fleet_low_min=float(fleet_low.sum() * DT),
                      pf_fleet_mw_sum=float(sum(x.sum() for x in st_mw.values())),
                      v_checks=stats["v_checks"], rej_volt=stats["rej_volt"])
    served = [v for v in vehicles if v.state in ("done", "missed") and v.station]
    e_tot = sum(v.delivered for v in served)
    cert = sum(v.certified_kg for v in served)
    claim = sum(v.claimed_kg for v in served)
    cost = sum(v.delivered * st[v.station].price(hour_of(v.start)) for v in served)
    # flat daily factor error: daily mean factor of each station vs hourly attribution
    flat = sum(v.delivered * np.mean([st[v.station].ci(hour_of(k)) for k in range(STEPS)])
               for v in served)
    n = len(vehicles)
    honest = [v for v in vehicles if v.fleet not in adv_set]
    hserved = [v for v in honest if v.state in ("done", "missed") and v.station]
    lat = np.array(stats.pop("latency") or [0.0])
    return dict(
        seed=seed, treatment=treatment, attack=attack, inject=inject, badbid=badbid, stress=stress,
        margin=margin, gas_variant=gas_variant, real_day=real_day or "",
        admitted=len(served) / n, energy_mwh=e_tot / 1000.0,
        cost_per_kwh=cost / max(e_tot, 1e-9), ci_certified=cert / max(e_tot, 1e-9),
        ci_claimed=claim / max(e_tot, 1e-9),
        understated=(cert - claim) / max(cert, 1e-9),
        missed=sum(v.state == "missed" for v in vehicles) / n,
        overload_zone_steps=over_zone_steps / (STEPS * len(zones)),
        overload_kwh=over_kwh,
        wait_min=float(np.mean([v.wait_steps * DT for v in served])) if served else 0.0,
        gas_total=ledger.gas, gas_per_settlement=ledger.gas / max(len(served), 1),
        blocks=len(ledger.blocks), flat_factor_err=(flat - cert) / max(cert, 1e-9),
        lat_mean_ms=float(lat.mean()), lat_p95_ms=float(np.percentile(lat, 95)),
        misreport_seen=stats["misreport_seen"], misreport_caught=stats["misreport_caught"],
        **{k: stats[k] for k in ["bids", "noncompliant", "blocked", "leaked", "rej_station",
                                 "rej_grid", "rej_carbon", "injected_first", "first_bids", "llm_bids",
                                 "llm_calls", "events"]},
        n_injected=sum(s.injected for s in stations),
        adv_fleets=adv_fleets, adv_mode=adv_mode if adv_fleets else "", feas=feas,
        rej_feas=stats["rej_feas"], adv_bids=stats["adv_bids"], adv_admitted=stats["adv_admitted"],
        missed_honest=sum(v.state == "missed" for v in honest) / max(len(honest), 1),
        wait_honest_min=float(np.mean([v.wait_steps * DT for v in hserved])) if hserved else 0.0,
        energy_honest_mwh=sum(v.delivered for v in hserved) / 1000.0,
        **pf_out,
        **({'trace': tr_rows} if trace else {}),
    )


def _egunjobi_step(waiting, stations, st, real, fleet_now, t, admit, stats, limit, rng, attack):
    """Off-chain MILP: maximise delivered power subject to ports and grid import limits."""
    if not waiting:
        return
    free = [s for s in stations if s.busy < s.ports]
    if not free:
        return
    zones = list(ZONE_CAP)
    pairs = [(vi, si) for vi in range(len(waiting)) for si in range(len(free))]
    n = len(pairs)
    rate = np.array([free[si].port_kw for _, si in pairs])
    urg = np.array([1.0 + 1.0 / max(waiting[vi].deadline - t, 1) for vi, _ in pairs])
    c = -(rate * urg)
    rows, lb, ub = [], [], []
    for vi in range(len(waiting)):
        rows.append([1.0 if p[0] == vi else 0.0 for p in pairs]); lb.append(0); ub.append(1)
    for si, s in enumerate(free):
        rows.append([1.0 if p[1] == si else 0.0 for p in pairs]); lb.append(0)
        ub.append(s.ports - s.busy)
    for z in zones:
        head = max(0.0, limit(z) - real[z][t] - fleet_now[z]) * 1000.0
        rows.append([rate[k] if free[pairs[k][1]].zone == z else 0.0 for k in range(n)])
        lb.append(0); ub.append(head)
    res = milp(c, constraints=LinearConstraint(np.array(rows), lb, ub),
               integrality=np.ones(n), bounds=Bounds(0, 1))
    if res.x is None:
        return
    for k in np.where(res.x > 0.5)[0]:
        vi, si = pairs[k]
        v, s = waiting[vi], free[si]
        claimed = s.mix
        if attack > 0 and s.mix != "renewable" and rng.random() < attack:
            claimed = "renewable"
            stats["misreport_seen"] += 1
        stats["bids"] += 1
        admit(v, s, s.port_kw, t, claimed)
        fleet_now[s.zone] += s.port_kw / 1000.0


if __name__ == "__main__":
    for tr in ["proposed", "nocarbon", "egunjobi", "greedy"]:
        t0 = time.time()
        r = run(1, tr, attack=0.1)
        print(tr, f"{time.time()-t0:.1f}s", {k: (round(v, 4) if isinstance(v, float) else v)
                                            for k, v in r.items() if k in (
            "admitted", "energy_mwh", "ci_certified", "understated", "missed",
            "overload_zone_steps", "gas_per_settlement", "wait_min", "rej_grid", "rej_carbon",
            "misreport_seen", "events")})
