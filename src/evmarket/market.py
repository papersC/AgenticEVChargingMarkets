"""Time-stepped 24-hour agentic EV fleet charging market.

Vehicles arrive over the day, occupy charger ports, charge at a planned rate and depart at
their deadline or when their energy need is met. Each 5-minute step clears the waiting
vehicles through the schema, Station, Grid and Carbon gates (Algorithm 1 of the paper).
Completed sessions become HMAC-bound, signed receipts that are anchored in Merkle batches;
anchoring is charged with the gas measured on Hardhat (results/gas_hardhat.json).

Treatments
  proposed : deterministic Fleet Agent and all gates (forecast margin mu, batch size 16)
  llm      : LLM Fleet Agent (llm_agent.py, cached GPT-4.1 replies) behind the same gates
  nocarbon : proposed without the Carbon Agent (claimed mixes trusted)
  egunjobi : off-chain MILP scheduler under the current import limit, event-triggered logging
  token    : token-style market (oracle-registered energy type, one purchase per session, no grid check)
  netcon   : network-constrained market (cheapest port under a congestion price and the current
             import limit, one ledger transaction per session, claims trusted)
  greedy   : cheapest free port at full power without any check
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

from . import powerflow as pfm

REPO = Path(__file__).resolve().parents[2]
DATA = REPO / "data"
DT = 5.0                      # minutes per step
STEPS = int(24 * 60 / DT)     # 288 steps
RHO = 0.08                    # contingency reserve
THERMAL = 0.92                # thermal proxy (fraction of capacity)
ZONE_CAP = {"Z1": 3.0, "Z2": 2.4, "Z3": 3.6, "Z4": 2.0}   # MW
MIX_FACTOR = {"renewable": None, "mixed": 0.75, "fossil": 1.30}
RENEWABLE_CI = 0.045          # kg CO2e/kWh for certified on-site renewable supply
BATCH = 16
HMAC_KEY = b"carbon-oracle-demo-key"   # simulation key of the Carbon Agent (not a secret)
CONGESTION_ADDER = 0.02       # USD/kWh per unit of zonal utilisation (network-constrained market)
EVENT_KW = 50.0               # schedule-logging threshold of the Egunjobi-style scheduler
_CI_HOURLY = None             # optional length-24 array (kg/kWh) for the real-data mode

_GAS = None


def gas_table() -> dict:
    global _GAS
    if _GAS is None:
        p = Path(os.environ.get("EV_GAS_JSON", REPO / "results" / "gas_hardhat.json"))
        d = json.loads(p.read_text())
        _GAS = {"rows": {r["b"]: r for r in d["rows"]}, "meta": d["meta"]}
    return _GAS


def anchor_gas(n: int, variant: str = "leaves") -> float:
    """Measured gas of one anchoring transaction with n leaves (split above 64)."""
    if n <= 0:
        return 0.0
    rows = gas_table()["rows"]
    if n <= 64:
        return rows[n][variant]
    full, rest = divmod(n, 64)
    return full * rows[64][variant] + (anchor_gas(rest, variant) if rest else 0.0)


def hour_of(step: int) -> float:
    return step * DT / 60.0


def solar(h: float) -> float:
    return max(0.0, math.sin(math.pi * (h - 6.0) / 12.0)) if 6.0 <= h <= 18.0 else 0.0


def grid_ci(h: float) -> float:
    """Hourly grid emission factor (kg CO2e/kWh): ~0.49 in the evening, ~0.23 at midday."""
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
    use_grid_ci: bool = False   # real mode: certified intensity tracks the hourly grid mix
    bus: int = 0                # feeder bus (power-flow audit)

    def ci(self, h: float) -> float:
        if self.mix == "renewable" and not self.use_grid_ci:
            return RENEWABLE_CI
        if self.use_grid_ci:
            return grid_ci(h)
        return MIX_FACTOR[self.mix] * grid_ci(h)

    def price(self, h: float) -> float:
        return self.price0 + (0.03 if 17.0 <= h < 21.0 else 0.0)   # evening peak adder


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
    state: str = "future"       # future, waiting, charging, done, missed
    station: Optional[str] = None
    rate: float = 0.0
    start: int = -1
    wait_steps: int = 0
    certified_kg: float = 0.0
    claimed_kg: float = 0.0
    misreport: bool = False
    adversarial: bool = False
    tariff: float = 0.0
    llm_plan: Optional[List[dict]] = None
    last_plan_step: int = -10 ** 9


def make_world(seed: int, n_vehicles: int = 240, stress: float = 1.0):
    """Synthetic world: 24 stations, 4 zones, 240 vehicles of 6 fleets (Section 6.1)."""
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
    # day-ahead forecast and realised base load (2 % multiplicative error)
    fc = {z: np.array([ZONE_CAP[z] * peak[z] * base_shape(hour_of(t)) for t in range(STEPS)])
          for z in zones}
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
    # feeder buses of the stations: independent stream so that the market itself is unchanged
    brng = np.random.default_rng([seed, 33])
    for s in stations:
        s.bus = int(brng.integers(2, pfm.N_BUS + 1))
    return stations, fc, real, vehicles, rng


def make_world_real(day: str, stress: float = 1.0, seed: int = 1):
    """Replay one Barcelona day (Quick DC sessions) with Spanish hourly intensity and demand shape."""
    global _CI_HOURLY
    import pandas as pd
    proc = DATA / "processed"
    rng = np.random.default_rng(seed)
    stations_df = pd.read_csv(proc / "real_stations.csv")
    sess = pd.read_csv(proc / "real_sessions_sampled.csv", parse_dates=["start_dt"])
    profiles = json.loads((proc / "real_day_profiles.json").read_text())
    prof = profiles["profiles"][day]
    _CI_HOURLY = [float(x) for x in prof["ci"]]
    demand = np.array(prof["demand"], dtype=float)
    demand = demand / max(demand.max(), 1.0)
    day_sess = sess[sess["date"] == day].copy()
    stations = [Station(sid=r.sid, zone=r.zone, mix=r.mix, ports=int(r.ports), port_kw=float(r.port_kw),
                        price0=float(r.price0), use_grid_ci=bool(r.use_grid_ci))
                for r in stations_df.itertuples()]
    zones = list(ZONE_CAP)
    peak = {z: float(rng.uniform(0.78, 0.88)) * stress for z in zones}
    fc, real = {}, {}
    for z in zones:
        shape = np.array([demand[int(hour_of(t)) % 24] for t in range(STEPS)])
        shape = 0.55 + 0.45 * (shape - shape.min()) / max(shape.max() - shape.min(), 1e-9)
        fc[z] = ZONE_CAP[z] * peak[z] * shape
        real[z] = fc[z] * (1.0 + rng.normal(0.0, 0.02, STEPS))
    vehicles = []
    for k, row in enumerate(day_sess.itertuples()):
        arrive = int((row.start_dt.hour * 60 + row.start_dt.minute) / DT)
        need = float(row.energy_kwh)
        min_charge_min = 60.0 * need / max(float(row.port_kw), 1.0)
        dwell = max(float(row.dwell_min), 2.5 * min_charge_min, 90.0)   # depot-style dwell
        deadline = min(STEPS - 1, arrive + max(1, int(dwell / DT)))
        battery = max(need / 0.6, 40.0)
        soc = 0.30
        v = Vehicle(vid=f"R-V{k:03d}", fleet=f"F{k % 6}", arrive=arrive, deadline=deadline,
                    battery=battery, soc=soc, target=min(0.95, soc + need / battery),
                    green=bool(rng.random() < 0.55))
        v.need = need
        vehicles.append(v)
    if not vehicles:
        raise RuntimeError(f"no sessions for day {day}")
    return stations, fc, real, vehicles, rng


# ------------------------------------------------------------------ ledger
class Ledger:
    """Settlement Agent: Merkle batches of b leaves, chained heads, hourly flush."""

    def __init__(self, variant: str = "leaves"):
        self.variant = variant
        self.buf: List[str] = []
        self.blocks: List[dict] = []
        self.head = hashlib.sha256(b"EV-MARKET-GENESIS").hexdigest()
        self.gas = 0.0
        self.sids = set()
        self.duplicates = 0
        self.txs = 0

    @staticmethod
    def merkle(leaves: List[str]) -> str:
        lv = [bytes.fromhex(x) for x in leaves]
        while len(lv) > 1:
            lv = [hashlib.sha256(lv[i] + (lv[i + 1] if i + 1 < len(lv) else lv[i])).digest()
                  for i in range(0, len(lv), 2)]
        return lv[0].hex()

    def add(self, sid: str, leaf: str):
        if sid in self.sids:          # G4: duplicate session identifiers are rejected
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
        self.txs += 1
        self.buf = []

    def single(self, gas: float):
        self.gas += gas
        self.txs += 1

    def log_event(self):
        self.gas += gas_table()["rows"][1]["schedule"]
        self.txs += 1


# ------------------------------------------------------------------ agents
def planned_rate(v: Vehicle, s: Station, t: int) -> float:
    """Eq. (1): finish shortly before the deadline, capped by the port power."""
    slack_min = max((v.deadline - t) * DT, 10.0)
    return min(s.port_kw, v.need * 60.0 / slack_min * 1.15)


def det_rank(v: Vehicle, stations: List[Station], t: int, headroom_ok: Callable) -> List[dict]:
    """Deterministic Fleet Agent: utility of Eq. (3), up to three ranked bids."""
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


def adversary_rank(kind: str, v: Vehicle, stations: List[Station], t: int, headroom_ok: Callable) -> List[dict]:
    """Threat T7: schema-compliant strategic bids on the fastest free ports."""
    slack = max((v.deadline - t) * DT, 10.0)
    out = []
    for s in sorted([s for s in stations if s.busy < s.ports], key=lambda s: (-s.port_kw, s.sid)):
        if kind == "squat":
            r = min(1.0, s.port_kw)
        elif kind == "hoard":
            r = s.port_kw
        elif kind == "slow":
            r = min(s.port_kw, v.need * 60.0 / slack)
        else:
            raise ValueError(kind)
        if not headroom_ok(s, r, t, v):
            continue
        out.append({"station": s.sid, "rate_kw": r, "energy_kwh": v.need})
        if len(out) == 3:
            break
    return out


@dataclass
class Gates:
    station: bool = True
    grid: bool = True
    carbon: bool = True
    schema: bool = True


TREATMENTS = ["proposed", "llm", "nocarbon", "egunjobi", "token", "netcon", "greedy"]
GATES = {"proposed": Gates(), "llm": Gates(), "nocarbon": Gates(carbon=False),
         "egunjobi": Gates(station=False, grid=False, carbon=False),
         "token": Gates(grid=False, carbon=False),
         "netcon": Gates(grid=False, carbon=False),
         "greedy": Gates(False, False, False, False)}


# ------------------------------------------------------------------ simulation
def run(seed: int, treatment: str, attack: float = 0.0, inject: float = 0.0,
        badbid: float = 0.0, stress: float = 1.0, n_vehicles: int = 240,
        llm: Optional[Callable] = None, gas_variant: str = "leaves",
        margin: float = 0.04, trace: bool = False, real_day: Optional[str] = None,
        adversary: str = "", n_compromised: int = 0, deadline_rule: bool = False,
        voltage_gate: bool = False, audit: bool = True) -> dict:
    global _CI_HOURLY
    if real_day is None:
        _CI_HOURLY = None
        stations, fc, real, vehicles, rng = make_world(seed, n_vehicles, stress)
    else:
        stations, fc, real, vehicles, rng = make_world_real(real_day, stress, seed)
        audit = False
    st = {s.sid: s for s in stations}
    sidx = {s.sid: k for k, s in enumerate(stations)}
    zones = list(ZONE_CAP)
    if inject > 0:
        for s in stations:
            if rng.random() < inject:
                s.injected = True
    gates = GATES[treatment]
    compromised = {f"F{k}" for k in range(n_compromised)} if adversary else set()
    ledger = Ledger(gas_variant)
    gas = gas_table()
    commit = {z: np.zeros(STEPS + 1) for z in zones}        # committed fleet load (MW)
    fleet_now = {z: 0.0 for z in zones}
    station_load = np.zeros((STEPS, len(stations)))         # kW per station and step
    over_zone_steps = 0
    over_kwh = 0.0
    tr_rows = []
    stats = dict(bids=0, noncompliant=0, blocked=0, leaked=0, rej_station=0, rej_grid=0,
                 rej_carbon=0, rej_deadline=0, rej_voltage=0, misreport_seen=0, misreport_caught=0,
                 injected_first=0, first_bids=0, llm_bids=0, llm_calls=0, events=0, adv_admitted=0,
                 latency=[])
    prev_setpoint = 0.0
    feeders = {z: pfm.Feeder(ZONE_CAP[z]) for z in zones} if (voltage_gate or audit) else {}
    if voltage_gate:
        # forecast base drop with margin, per zone and step (pu, minimum over buses tracked below)
        vg_base = {z: np.outer(fc[z] * (1.0 + margin), feeders[z].base_drop) for z in zones}
        vg_commit = {z: np.zeros((STEPS + 1, pfm.N_BUS - 1)) for z in zones}

    def limit(z):
        return ZONE_CAP[z] * min(1.0 - RHO, THERMAL)

    def duration_steps(v: Vehicle, r: float, t: int) -> int:
        return max(int(math.ceil(min(v.need / max(r / 60.0, 1e-6), (v.deadline - t) * DT) / DT)), 1)

    def voltage_ok(s: Station, r: float, t: int, v: Vehicle) -> bool:
        t1 = min(STEPS, t + duration_steps(v, r, t))
        drop = vg_base[s.zone][t:t1] + vg_commit[s.zone][t:t1] + (r / 1000.0) * feeders[s.zone].bus_drop(s.bus)
        return float(1.0 - drop.max()) >= pfm.V_LIM + pfm.GUARD

    def headroom_ok(s: Station, r: float, t: int, v: Vehicle) -> bool:
        """Condition (5): look-ahead zonal headroom over the planned session."""
        t1 = min(STEPS, t + duration_steps(v, r, t))
        peak = np.max(fc[s.zone][t:t1] * (1.0 + margin) + commit[s.zone][t:t1])
        return peak + r / 1000.0 <= limit(s.zone) + 1e-9

    def rank_ok(s, r, t, v):
        if treatment == "token":
            return True                       # no grid check in the token-style market
        if not headroom_ok(s, r, t, v):
            return False
        if voltage_gate and not voltage_ok(s, r, t, v):
            stats["rej_voltage"] += 1      # candidate placement removed by the voltage gate
            return False
        return True

    def admit(v: Vehicle, s: Station, r: float, t: int, claimed_mix: str, tariff: float):
        v.state, v.station, v.rate, v.start = "charging", s.sid, r, t
        v.misreport = claimed_mix != s.mix
        v.tariff = tariff
        s.busy += 1
        t1 = min(STEPS, t + duration_steps(v, r, t))
        commit[s.zone][t:t1] += r / 1000.0
        if voltage_gate:
            vg_commit[s.zone][t:t1] += (r / 1000.0) * feeders[s.zone].bus_drop(s.bus)

    def settle(v: Vehicle, t: int):
        s = st[v.station]
        s.busy -= 1
        mac = hmac.new(HMAC_KEY, f"{v.vid}|{s.sid}|{v.delivered:.6f}|{s.mix}|{v.start}".encode(),
                       hashlib.sha256).hexdigest()
        sid = hashlib.sha256(f"{v.vid}:{s.sid}:{v.delivered:.4f}:{mac}".encode()).hexdigest()[:16]
        leaf = hashlib.sha256(json.dumps({"sid": sid, "kwh": round(v.delivered, 4),
                                          "c": round(v.certified_kg, 6), "z": s.zone,
                                          "mac": mac}, sort_keys=True).encode()).hexdigest()
        if treatment == "egunjobi":
            return                                  # schedule digests only
        if treatment == "token":
            key = "token_purchase_renewable" if s.mix == "renewable" else "token_purchase_other"
            ledger.single(gas["meta"][key])
        elif treatment == "netcon":
            ledger.single(gas["rows"][1]["single"])
        else:
            ledger.add(sid, leaf)

    def draw_claim(s: Station) -> str:
        claimed = s.mix
        if attack > 0 and s.mix != "renewable" and rng.random() < attack:
            claimed = "renewable"
            stats["misreport_seen"] += 1
        return claimed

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
            _egunjobi_step(waiting, stations, real, fleet_now, t, admit, stats, limit, draw_claim, h)
            setpoint = sum(fleet_now.values()) * 1000.0
            if abs(setpoint - prev_setpoint) >= EVENT_KW:
                ledger.log_event()
                stats["events"] += 1
                prev_setpoint = setpoint
        elif treatment == "netcon":
            for v in waiting:
                t0 = time.perf_counter()
                best = None
                for s in stations:
                    if s.busy >= s.ports:
                        continue
                    z = s.zone
                    load = real[z][t] + fleet_now[z]
                    if load + s.port_kw / 1000.0 > limit(z) + 1e-9:   # current import limit
                        continue
                    cprice = s.price(h) + CONGESTION_ADDER * load / limit(z)
                    key = (cprice, -s.port_kw, s.sid)
                    if best is None or key < best[0]:
                        best = (key, s)
                stats["latency"].append((time.perf_counter() - t0) * 1000.0)
                if best is None:
                    v.wait_steps += 1
                    continue
                s = best[1]
                stats["bids"] += 1
                admit(v, s, s.port_kw, t, draw_claim(s), best[0][0])
                fleet_now[s.zone] += s.port_kw / 1000.0
        else:
            for v in waiting:
                t0 = time.perf_counter()
                adv = bool(compromised) and v.fleet in compromised
                if treatment == "greedy":
                    free = [s for s in stations if s.busy < s.ports]
                    if not free:
                        v.wait_steps += 1
                        continue
                    s = min(free, key=lambda x: (x.price(h), -x.port_kw))
                    plan = [{"station": s.sid, "rate_kw": s.port_kw, "energy_kwh": v.need}]
                elif treatment == "llm":
                    if (v.llm_plan is None) or (t - v.last_plan_step >= int(30 / DT)):
                        v.llm_plan = llm(v, stations, t, headroom_ok)
                        v.last_plan_step = t
                        stats["llm_calls"] += 1
                    plan = v.llm_plan or []
                elif adv:
                    plan = adversary_rank(adversary, v, stations, t, rank_ok)
                else:
                    plan = det_rank(v, stations, t, rank_ok)
                    if badbid > 0 and plan and rng.random() < badbid:
                        b = dict(plan[0])
                        kind = rng.integers(3)
                        if kind == 0:
                            b["rate_kw"] = st[b["station"]].port_kw * 2.0
                        elif kind == 1:
                            b["energy_kwh"] = v.need * 1.8
                        else:
                            b["station"] = "S99"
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
                    schema_bad = (s is None or r <= 0 or r > s.port_kw + 1e-6
                                  or e_req > v.need * 1.05 + 0.1 or e_req <= 0)
                    # non-compliant: violates the schema, the free-port or the grid condition
                    nc = schema_bad
                    if not nc and gates.grid:
                        nc = not headroom_ok(s, r, t, v)
                    if not nc and s.busy >= s.ports:
                        nc = True
                    stats["noncompliant"] += int(nc)
                    if gates.schema and schema_bad:
                        stats["blocked"] += int(nc)
                        continue
                    if s is None:
                        continue
                    if s.busy >= s.ports:
                        if gates.station:
                            stats["rej_station"] += 1
                            stats["blocked"] += int(nc)
                        continue
                    if gates.station and deadline_rule and r < s.port_kw - 1e-6:
                        slack = max((v.deadline - t) * DT, 0.0)
                        if r * slack / 60.0 < v.need - 1e-6:
                            stats["rej_deadline"] += 1
                            continue
                    if gates.grid and not headroom_ok(s, r, t, v):
                        stats["rej_grid"] += 1
                        stats["blocked"] += int(nc)
                        continue
                    if voltage_gate and gates.grid and not voltage_ok(s, r, t, v):
                        stats["rej_voltage"] += 1
                        continue
                    if treatment == "token":
                        claimed = s.mix          # energy type registered by the oracle
                    else:
                        claimed = draw_claim(s)
                    if gates.carbon and claimed != s.mix:
                        stats["rej_carbon"] += 1
                        stats["misreport_caught"] += 1
                        continue
                    if nc:
                        stats["leaked"] += 1
                    admit(v, s, r, t, claimed, s.price(h))
                    v.adversarial = adv
                    stats["adv_admitted"] += int(adv)
                    fleet_now[s.zone] += r / 1000.0
                    admitted = True
                    break
                stats["latency"].append((time.perf_counter() - t0) * 1000.0)
                if not admitted:
                    v.wait_steps += 1
        # 4) realised load against the usable limit (reserve intrusion)
        for v in vehicles:
            if v.state == "charging":
                station_load[t, sidx[v.station]] += v.rate
        for z in zones:
            base, lim = real[z][t], limit(z)
            if fleet_now[z] > 0 and base <= lim < base + fleet_now[z] - 1e-9:
                over_zone_steps += 1
            over_kwh += max(0.0, base + fleet_now[z] - max(lim, base)) * 1000.0 * DT / 60.0
            if trace:
                tr_rows.append((t, z, base, fleet_now[z], lim, grid_ci(h)))
        if t % int(60 / DT) == int(60 / DT) - 1:
            ledger.flush()            # hourly finality bound
    ledger.flush()

    served = [v for v in vehicles if v.state in ("done", "missed") and v.station]
    honest = [v for v in vehicles if v.fleet not in compromised] if adversary else vehicles
    if not adversary and n_compromised:
        honest = [v for v in vehicles if v.fleet not in {f"F{k}" for k in range(n_compromised)}]
    e_tot = sum(v.delivered for v in served)
    cert = sum(v.certified_kg for v in served)
    claim = sum(v.claimed_kg for v in served)
    cost = sum(v.delivered * v.tariff for v in served)
    flat = sum(v.delivered * np.mean([st[v.station].ci(hour_of(k)) for k in range(STEPS)]) for v in served)
    n = len(vehicles)
    lat = np.array(stats.pop("latency") or [0.0])
    out = dict(
        seed=seed, treatment=treatment, attack=attack, inject=inject, badbid=badbid, stress=stress,
        margin=margin, gas_variant=gas_variant, real_day=real_day or "", adversary=adversary,
        n_compromised=n_compromised, deadline_rule=deadline_rule, voltage_gate=voltage_gate,
        admitted=len(served) / n, energy_mwh=e_tot / 1000.0,
        cost_per_kwh=cost / max(e_tot, 1e-9), ci_certified=cert / max(e_tot, 1e-9),
        ci_claimed=claim / max(e_tot, 1e-9), understated=(cert - claim) / max(cert, 1e-9),
        missed=sum(v.state == "missed" for v in vehicles) / n,
        honest_missed=sum(v.state == "missed" for v in honest) / max(len(honest), 1),
        missed_clear=(sum(v.state == "missed" for v in vehicles if not getattr(v, "refused", False))
                      / max(sum(not getattr(v, "refused", False) for v in vehicles), 1)),
        n_refused=sum(bool(getattr(v, "refused", False)) for v in vehicles),
        overload_zone_steps=over_zone_steps / (STEPS * len(zones)), overload_kwh=over_kwh,
        wait_min=float(np.mean([v.wait_steps * DT for v in served])) if served else 0.0,
        gas_total=ledger.gas, gas_per_settlement=ledger.gas / max(len(served), 1), ledger_txs=ledger.txs,
        duplicates=ledger.duplicates, flat_factor_err=(flat - cert) / max(cert, 1e-9),
        lat_mean_ms=float(lat.mean()), lat_p95_ms=float(np.percentile(lat, 95)),
        **{k: stats[k] for k in stats}, n_injected=sum(s.injected for s in stations),
    )
    if audit:
        out.update(_audit(stations, real, station_load, feeders))
    if trace:
        out["trace"] = tr_rows
    return out


def _audit(stations, real, station_load, feeders) -> dict:
    """Feeder-level AC power-flow audit of the realised load of one run."""
    vmin_day, low_min, low_zone_steps = 1.0, 0.0, 0
    for z, fd in feeders.items():
        fleet = np.zeros((pfm.N_BUS - 1, STEPS))
        for k, s in enumerate(stations):
            if s.zone == z:
                fleet[s.bus - 2] += station_load[:, k] / 1000.0
        v_base, v_all = fd.audit(real[z], fleet)
        vmin_day = min(vmin_day, float(v_all.min()))
        bad = (v_all < pfm.V_LIM) & (v_base >= pfm.V_LIM)
        low_zone_steps += int(bad.sum())
    return dict(pf_vmin=vmin_day, pf_undervoltage_min=low_zone_steps * DT)


def _egunjobi_step(waiting, stations, real, fleet_now, t, admit, stats, limit, draw_claim, h):
    """Off-chain MILP: maximise urgency-weighted power subject to ports and current import limits."""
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
        rows.append([1.0 if p[1] == si else 0.0 for p in pairs]); lb.append(0); ub.append(s.ports - s.busy)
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
        stats["bids"] += 1
        admit(v, s, s.port_kw, t, draw_claim(s), s.price(h))
        fleet_now[s.zone] += s.port_kw / 1000.0
