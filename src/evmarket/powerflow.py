"""IEEE 33-bus radial feeder (Baran and Wu, 1989), backward/forward sweep and LinDistFlow.

Each market zone is mapped to one 33-bus feeder at 12.66 kV. The line impedances of the
feeder are scaled by one factor kappa so that the nominal load pattern, scaled to the zone
capacity C_z, puts the weakest bus exactly at the lower voltage limit (0.95 pu).
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np

V_LIM = 0.95
GUARD = 0.005
KV = 12.66
S_BASE_MVA = 1.0
Z_BASE = KV ** 2 / S_BASE_MVA  # ohm

# (from, to, R ohm, X ohm), buses numbered 1..33, bus 1 is the substation
LINES = [
    (1, 2, 0.0922, 0.0470), (2, 3, 0.4930, 0.2511), (3, 4, 0.3660, 0.1864), (4, 5, 0.3811, 0.1941),
    (5, 6, 0.8190, 0.7070), (6, 7, 0.1872, 0.6188), (7, 8, 0.7114, 0.2351), (8, 9, 1.0300, 0.7400),
    (9, 10, 1.0440, 0.7400), (10, 11, 0.1966, 0.0650), (11, 12, 0.3744, 0.1238), (12, 13, 1.4680, 1.1550),
    (13, 14, 0.5416, 0.7129), (14, 15, 0.5910, 0.5260), (15, 16, 0.7463, 0.5450), (16, 17, 1.2890, 1.7210),
    (17, 18, 0.7320, 0.5740), (2, 19, 0.1640, 0.1565), (19, 20, 1.5042, 1.3554), (20, 21, 0.4095, 0.4784),
    (21, 22, 0.7089, 0.9373), (3, 23, 0.4512, 0.3083), (23, 24, 0.8980, 0.7091), (24, 25, 0.8960, 0.7011),
    (6, 26, 0.2030, 0.1034), (26, 27, 0.2842, 0.1447), (27, 28, 1.0590, 0.9337), (28, 29, 0.8042, 0.7006),
    (29, 30, 0.5075, 0.2585), (30, 31, 0.9744, 0.9630), (31, 32, 0.3105, 0.3619), (32, 33, 0.3410, 0.5302),
]
# bus: (P kW, Q kvar)
LOADS = {
    2: (100, 60), 3: (90, 40), 4: (120, 80), 5: (60, 30), 6: (60, 20), 7: (200, 100), 8: (200, 100),
    9: (60, 20), 10: (60, 20), 11: (45, 30), 12: (60, 35), 13: (60, 35), 14: (120, 80), 15: (60, 10),
    16: (60, 20), 17: (60, 20), 18: (90, 40), 19: (90, 40), 20: (90, 40), 21: (90, 40), 22: (90, 40),
    23: (90, 50), 24: (420, 200), 25: (420, 200), 26: (60, 25), 27: (60, 25), 28: (60, 20),
    29: (120, 70), 30: (200, 600), 31: (150, 70), 32: (210, 100), 33: (60, 40),
}
N_BUS = 33  # including the substation
P_NOM = np.array([LOADS.get(b, (0, 0))[0] for b in range(2, N_BUS + 1)], float) / 1000.0  # MW, buses 2..33
Q_NOM = np.array([LOADS.get(b, (0, 0))[1] for b in range(2, N_BUS + 1)], float) / 1000.0
P_SHARE = P_NOM / P_NOM.sum()
Q_RATIO = Q_NOM / P_NOM


@lru_cache(maxsize=None)
def _matrices():
    """BIBC (branch x load bus) and the path resistance/reactance matrices (pu)."""
    n = N_BUS - 1
    parent = {to: fr for fr, to, _, _ in LINES}
    r = np.zeros(n); x = np.zeros(n)
    for fr, to, R, X in LINES:
        r[to - 2] = R / Z_BASE; x[to - 2] = X / Z_BASE
    bibc = np.zeros((n, n))  # branch k (ending at bus k+2) carries the current of bus j if j is downstream
    for j in range(2, N_BUS + 1):
        b = j
        while b != 1:
            bibc[b - 2, j - 2] = 1.0
            b = parent[b]
    rp = bibc.T @ np.diag(r) @ bibc
    xp = bibc.T @ np.diag(x) @ bibc
    return bibc, r, x, rp, xp


def sweep(p_mw: np.ndarray, q_mvar: np.ndarray, kappa: float = 1.0, iters: int = 30,
          tol: float = 1e-9) -> np.ndarray:
    """AC backward/forward sweep. p, q have shape (32, T) for buses 2..33. Returns |V| (32, T)."""
    bibc, r, x, _, _ = _matrices()
    z = kappa * (r + 1j * x)
    dlf = bibc.T @ np.diag(z) @ bibc
    s = (p_mw + 1j * q_mvar) / S_BASE_MVA
    v = np.ones_like(s, dtype=complex)
    for _ in range(iters):
        i_load = np.conj(s / v)
        v_new = 1.0 - dlf @ i_load
        if np.max(np.abs(v_new - v)) < tol:
            v = v_new
            break
        v = v_new
    return np.abs(v)


def nominal_vmin(total_mw: float, kappa: float) -> float:
    p = (P_SHARE * total_mw)[:, None]
    return float(sweep(p, p * Q_RATIO[:, None], kappa).min())


@lru_cache(maxsize=None)
def calibrate_kappa(cap_mw: float, vlim: float = V_LIM) -> float:
    """Impedance scale at which the nominal load pattern at cap_mw gives vlim at the weakest bus."""
    lo, hi = 0.05, 10.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if nominal_vmin(cap_mw, mid) > vlim:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


class Feeder:
    """One calibrated feeder for a zone, with LinDistFlow sensitivities for the voltage gate."""

    def __init__(self, cap_mw: float):
        self.cap = cap_mw
        self.kappa = calibrate_kappa(cap_mw)
        _, _, _, rp, xp = _matrices()
        self.rp = self.kappa * rp
        self.xp = self.kappa * xp
        # voltage drop per MW of base load spread by the nominal pattern (pu per MW)
        self.base_drop = self.rp @ P_SHARE + self.xp @ (P_SHARE * Q_RATIO)

    def bus_drop(self, bus: int) -> np.ndarray:
        """LinDistFlow drop (pu per MW) of a unity-power-factor load at bus (2..33)."""
        return self.rp[:, bus - 2].copy()

    def audit(self, base_mw: np.ndarray, fleet_bus_mw: np.ndarray):
        """AC sweep of base only and base plus fleet. base_mw (T,), fleet_bus_mw (32, T)."""
        p0 = P_SHARE[:, None] * base_mw[None, :]
        q0 = p0 * Q_RATIO[:, None]
        v_base = sweep(p0, q0, self.kappa).min(axis=0)
        v_all = sweep(p0 + fleet_bus_mw, q0, self.kappa).min(axis=0)
        return v_base, v_all
