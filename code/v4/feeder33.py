#!/usr/bin/env python3
"""Feeder-level power-flow model for the zonal market (v6).

Each zone is mapped to one IEEE 33-bus radial feeder (Baran and Wu, 12.66 kV).
The line impedances of a zone are scaled by one factor so that the nominal load
pattern at the zone capacity C_z yields exactly the lower voltage limit V_MIN at
the weakest bus. The zone capacity is therefore the hosting limit of the feeder
for evenly spread load, and the audit measures what a single zonal number misses
when charging load is concentrated at a few buses.

Two solvers are provided:
  ac_vmin   : backward/forward sweep AC power flow, vectorised over time steps
              (used to audit the realised load of every treatment)
  lin_vmin  : LinDistFlow voltage estimate (used by the optional voltage gate of
              the Grid Agent on the forecast load)
"""
from __future__ import annotations

import numpy as np

V_KV = 12.66
S_BASE_MVA = 1.0
Z_BASE = V_KV ** 2 / S_BASE_MVA          # ohm
V_MIN = 0.95
N_BUS = 33

# (from, to, r_ohm, x_ohm), bus 0 is the substation
LINES = [(0, 1, 0.0922, 0.047), (1, 2, 0.493, 0.2511), (2, 3, 0.366, 0.1864),
         (3, 4, 0.3811, 0.1941), (4, 5, 0.819, 0.707), (5, 6, 0.1872, 0.6188),
         (6, 7, 0.7114, 0.2351), (7, 8, 1.03, 0.74), (8, 9, 1.044, 0.74),
         (9, 10, 0.1966, 0.065), (10, 11, 0.3744, 0.1238), (11, 12, 1.468, 1.155),
         (12, 13, 0.5416, 0.7129), (13, 14, 0.591, 0.526), (14, 15, 0.7463, 0.545),
         (15, 16, 1.289, 1.721), (16, 17, 0.732, 0.574), (1, 18, 0.164, 0.1565),
         (18, 19, 1.5042, 1.3554), (19, 20, 0.4095, 0.4784), (20, 21, 0.7089, 0.9373),
         (2, 22, 0.4512, 0.3083), (22, 23, 0.898, 0.7091), (23, 24, 0.896, 0.7011),
         (5, 25, 0.203, 0.1034), (25, 26, 0.2842, 0.1447), (26, 27, 1.059, 0.9337),
         (27, 28, 0.8042, 0.7006), (28, 29, 0.5075, 0.2585), (29, 30, 0.9744, 0.963),
         (30, 31, 0.3105, 0.3619), (31, 32, 0.341, 0.5302)]

# nominal bus loads (kW, kvar)
LOADS = {1: (100, 60), 2: (90, 40), 3: (120, 80), 4: (60, 30), 5: (60, 20), 6: (200, 100),
         7: (200, 100), 8: (60, 20), 9: (60, 20), 10: (45, 30), 11: (60, 35), 12: (60, 35),
         13: (120, 80), 14: (60, 10), 15: (60, 20), 16: (60, 20), 17: (90, 40), 18: (90, 40),
         19: (90, 40), 20: (90, 40), 21: (90, 40), 22: (90, 50), 23: (420, 200),
         24: (420, 200), 25: (60, 25), 26: (60, 25), 27: (60, 20), 28: (120, 70),
         29: (200, 600), 30: (150, 70), 31: (210, 100), 32: (60, 40)}

PARENT = np.zeros(N_BUS, dtype=int)
Z_PU = np.zeros(N_BUS, dtype=complex)        # impedance of the branch feeding each bus
for _f, _t, _r, _x in LINES:
    PARENT[_t] = _f
    Z_PU[_t] = complex(_r, _x) / Z_BASE
assert all(PARENT[i] < i for i in range(1, N_BUS))

P_NOM = np.zeros(N_BUS)
Q_NOM = np.zeros(N_BUS)
for _b, (_p, _q) in LOADS.items():
    P_NOM[_b], Q_NOM[_b] = _p / 1000.0, _q / 1000.0      # MW, Mvar
P_SHARE = P_NOM / P_NOM.sum()                 # share of zonal active base load per bus
Q_PER_P = Q_NOM / P_NOM.sum()                 # reactive load per MW of zonal base load

# path matrices of LinDistFlow: A[i, j] = impedance shared by the paths to i and j
_path = [set() for _ in range(N_BUS)]
for _i in range(1, N_BUS):
    _path[_i] = _path[PARENT[_i]] | {_i}
R_LIN = np.array([[sum(Z_PU[k].real for k in _path[i] & _path[j]) for j in range(N_BUS)]
                  for i in range(N_BUS)])
X_LIN = np.array([[sum(Z_PU[k].imag for k in _path[i] & _path[j]) for j in range(N_BUS)]
                  for i in range(N_BUS)])


def ac_vmin(p_mw: np.ndarray, q_mvar: np.ndarray, kappa: float = 1.0, iters: int = 40):
    """AC backward/forward sweep. p_mw, q_mvar: arrays [T, N_BUS]. Returns the
    voltage magnitudes [T, N_BUS] in per unit (substation at 1.0 pu)."""
    s = (np.atleast_2d(p_mw) + 1j * np.atleast_2d(q_mvar)) / S_BASE_MVA
    z = Z_PU * kappa
    v = np.ones_like(s)
    for _ in range(iters):
        i_br = np.conj(s / v)                    # load currents, then branch currents
        for b in range(N_BUS - 1, 0, -1):
            i_br[:, PARENT[b]] += i_br[:, b]
        v_new = np.ones_like(s)
        for b in range(1, N_BUS):
            v_new[:, b] = v_new[:, PARENT[b]] - z[b] * i_br[:, b]
        done = np.max(np.abs(v_new - v)) < 1e-10
        v = v_new
        if done:
            break
    return np.abs(v)


def lin_vmin(p_mw: np.ndarray, q_mvar: np.ndarray, kappa: float = 1.0) -> float:
    """LinDistFlow estimate of the lowest bus voltage over all rows of p, q."""
    drop = (np.atleast_2d(p_mw) @ R_LIN.T + np.atleast_2d(q_mvar) @ X_LIN.T) * kappa / S_BASE_MVA
    return float(np.sqrt(np.maximum(1.0 - 2.0 * drop, 0.0)).min())


def calibrate(cap_mw: float, v_min: float = V_MIN) -> float:
    """Impedance scale at which the nominal load pattern at cap_mw gives v_min."""
    p, q = P_SHARE * cap_mw, Q_PER_P * cap_mw
    lo, hi = 0.01, 20.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if ac_vmin(p, q, mid).min() > v_min:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


class Feeders:
    """One calibrated 33-bus feeder per zone and a seeded station placement."""

    def __init__(self, zone_cap: dict, stations, seed: int, v_min: float = V_MIN):
        self.v_min = v_min
        self.kappa = {z: calibrate(c, v_min) for z, c in zone_cap.items()}
        rng = np.random.default_rng(10_000 + seed)      # independent of the market stream
        self.bus = {}
        for z in zone_cap:
            sids = [s.sid for s in stations if s.zone == z]
            buses = rng.choice(np.arange(1, N_BUS), size=len(sids), replace=False)
            for sid, b in zip(sids, buses):
                self.bus[sid] = int(b)

    def loads(self, base_mw: np.ndarray, st_mw: dict):
        """Bus loads [T, N_BUS] from a zonal base-load series and station series."""
        base_mw = np.atleast_1d(base_mw)
        p = np.outer(base_mw, P_SHARE)
        q = np.outer(base_mw, Q_PER_P)
        for sid, series in st_mw.items():
            p[:, self.bus[sid]] += series           # chargers at unity power factor
        return p, q

    def audit(self, zone: str, base_mw: np.ndarray, st_mw: dict):
        """AC audit of one zone. Returns (vmin per step with fleet, without fleet)."""
        p, q = self.loads(base_mw, st_mw)
        v_all = ac_vmin(p, q, self.kappa[zone]).min(axis=1)
        p0, q0 = self.loads(base_mw, {})
        v_base = ac_vmin(p0, q0, self.kappa[zone]).min(axis=1)
        return v_all, v_base

    def forecast_ok(self, zone: str, base_fc_mw: np.ndarray, st_mw: dict) -> bool:
        p, q = self.loads(base_fc_mw, st_mw)
        return lin_vmin(p, q, self.kappa[zone]) >= self.v_min - 1e-9


if __name__ == "__main__":
    v = ac_vmin(P_NOM, Q_NOM)
    print("nominal case: min voltage %.6f pu at bus %d" % (v.min(), int(v.argmin()) + 1))
    print("LinDistFlow estimate: %.6f pu" % lin_vmin(P_NOM, Q_NOM))
    for cap in (2.0, 2.4, 3.0, 3.6):
        k = calibrate(cap)
        print("C_z = %.1f MW: kappa = %.4f, check %.6f" % (
            cap, k, ac_vmin(P_SHARE * cap, Q_PER_P * cap, k).min()))
