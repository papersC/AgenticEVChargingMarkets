import hashlib
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from evmarket import market as m  # noqa: E402
from evmarket import powerflow as pf  # noqa: E402

HAS_GAS = (Path(__file__).resolve().parents[1] / "results" / "gas_hardhat.json").exists()


def test_feeder_data_totals():
    assert pf.P_NOM.sum() == pytest.approx(3.715)
    assert pf.Q_NOM.sum() == pytest.approx(2.300)


def test_sweep_matches_published_case33bw():
    v = pf.sweep(pf.P_NOM[:, None], pf.Q_NOM[:, None])
    assert v.min() == pytest.approx(0.9131, abs=1e-4)    # Baran and Wu, bus 18


def test_kappa_calibration_hits_limit():
    for cap in m.ZONE_CAP.values():
        k = pf.calibrate_kappa(cap)
        assert pf.nominal_vmin(cap, k) == pytest.approx(pf.V_LIM, abs=1e-6)


def test_lindistflow_is_conservative_estimate_of_sweep():
    fd = pf.Feeder(2.0)
    p = pf.P_SHARE * 1.5
    v_lin = 1 - (fd.rp @ p + fd.xp @ (p * pf.Q_RATIO))
    v_ac = pf.sweep(p[:, None], (p * pf.Q_RATIO)[:, None], fd.kappa)[:, 0]
    assert np.max(np.abs(v_lin - v_ac)) < 0.01


def test_merkle_matches_contract_padding():
    leaves = [hashlib.sha256(bytes([i])).hexdigest() for i in range(3)]
    a, b, c = (bytes.fromhex(x) for x in leaves)
    l1 = hashlib.sha256(a + b).digest(); l2 = hashlib.sha256(c + c).digest()
    assert m.Ledger.merkle(leaves) == hashlib.sha256(l1 + l2).hexdigest()


def test_planned_rate_capped_by_port():
    v = m.Vehicle("v", "F0", 0, 12, 75, 0.2, 0.9, True, need=52.5)
    s = m.Station("S00", "Z1", "renewable", 2, 50.0, 0.16)
    assert m.planned_rate(v, s, 0) == 50.0
    v.deadline = 288
    assert m.planned_rate(v, s, 0) == pytest.approx(52.5 * 60 / (288 * 5) * 1.15)


@pytest.mark.skipif(not HAS_GAS, reason="run contracts/scripts/measure_gas.js first")
def test_proposed_market_gates():
    r = m.run(seed=2, treatment="proposed", attack=0.2, badbid=0.2)
    assert r["understated"] == 0.0                      # G1: no misreported session settled
    assert r["leaked"] == 0                             # G6: no non-compliant bid admitted
    assert r["misreport_seen"] == r["misreport_caught"]
    assert r["duplicates"] == 0


@pytest.mark.skipif(not HAS_GAS, reason="run contracts/scripts/measure_gas.js first")
def test_carbon_trusting_market_understates():
    r = m.run(seed=2, treatment="nocarbon", attack=0.3)
    assert r["understated"] > 0.05


@pytest.mark.skipif(not HAS_GAS, reason="run contracts/scripts/measure_gas.js first")
def test_deadline_rule_blocks_squatting():
    r = m.run(seed=1, treatment="proposed", attack=0.1, adversary="squat", n_compromised=3, deadline_rule=True)
    assert r["adv_admitted"] == 0


@pytest.mark.skipif(not HAS_GAS, reason="run contracts/scripts/measure_gas.js first")
def test_llm_replay_and_gates():
    from evmarket import llm_agent
    st = {}
    r = m.run(seed=1, treatment="llm", attack=0.1, llm=llm_agent.make_agent(1, "margin", st))
    assert st.get("cache_misses", 0) == 0 and st["cache_hits"] > 0     # replayed from the cache
    assert r["leaked"] == 0 and r["understated"] == 0.0
