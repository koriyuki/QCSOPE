"""AC-08.4、08.6、08.7、08.8：FBQC 路線在 T1 上的端到端測試（L0 與只開啟部分 L1 損耗的裝置）。

AC-08.4, 08.6, 08.7, 08.8: end-to-end tests of the FBQC route on T1 (L0, and devices with only a few
L1 loss sources switched on, which keeps instrument extraction fast).

此目錄在 QCSOPE_FORBID_IDEAL=1 下執行：期望分布直接寫成解析值，不呼叫理想閘矩陣。
This directory runs under QCSOPE_FORBID_IDEAL=1: expected distributions are written as analytic values.
"""

from __future__ import annotations

import copy
import itertools
import json
import math
from typing import Any

import pytest
from fbqc_helpers import P2, bell, binomial_sigma, ghz3, p2_cached, p2_device, ry_wires

from qcsope.backends import VirtualBackend
from qcsope.backends.fbqc import abort_budget, run_t1
from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.mbqc import MBQCProgram, compile_mbqc
from qcsope.errors import CompileError
from qcsope.frontend import QuantumCircuit

#: L0 的 GHZ-3 預告機率（6 光子線性光學，1/32）與 type-II fusion 成功率 / L0 GHZ-3 herald probability
#: (six-photon linear optics, 1/32) and type-II fusion success probabilities.
P_HERALD_L0 = 1.0 / 32.0
P_FUSION_L0 = {"II": 0.5, "II_boosted": 0.75}


def _theory_success(prog: MBQCProgram) -> float:
    p = 1.0
    for r in prog.network.resource_states:
        p *= 1.0 - (1.0 - P_HERALD_L0) ** r.multiplexing
    for f in prog.network.fusions:
        p *= P_FUSION_L0[f.kind]
    return p


# ------------------------------------------------------------------------------------- AC-08.4
@pytest.mark.parametrize(("make", "keys"), [(bell, ("00", "11")), (ghz3, ("000", "111"))])
def test_ac_08_4_l0_counts_and_multiplexed_success(make: Any, keys: tuple[str, str]) -> None:
    vb = VirtualBackend(P2, preset="ideal", seed=11)
    prog = vb.compile(make(), CompileOptions(multiplexing=64))
    assert isinstance(prog, MBQCProgram)
    assert prog.predicted_shot_success == pytest.approx(_theory_success(prog), rel=1e-9)
    shots = 12000
    res = vb.run(prog, shots).result()
    counts = dict(res.counts)
    assert set(counts) <= set(keys)
    n = sum(counts.values())
    for k in keys:
        assert abs(counts.get(k, 0) / n - 0.5) < 5 * binomial_sigma(0.5, n), counts
    p = prog.predicted_shot_success
    assert abs(n / shots - p) < 5 * binomial_sigma(p, shots)
    man = res.manifest
    assert man["tier"] == "T1"
    assert man["route"] == "fbqc"
    assert man["multiplexing"] == 64
    assert man["accepted_fraction"] == pytest.approx(n / shots)
    assert sum(man["abort_budget"].values()) == pytest.approx(1.0 - n / shots)


# ------------------------------------------------------------------------------------- AC-08.6
def _with_long_line(d: dict[str, Any]) -> None:
    """加入 200 m 延遲線 / add a 200 m delay line."""
    c = copy.deepcopy(next(x for x in d["components"] if x["id"] == "dl_100m"))
    c["id"] = "dl_200m"
    c["design"]["length"] = {"value": 200, "unit": "m"}
    d["components"].append(c)
    d["fbqc"]["delay_lines"].append({"component": "dl_200m", "count": 4})


def _ff_device(io_latency_ns: float) -> Any:
    ov = {"dl_*.fidelity": "L1", "fpga0.design.io_latency": {"value": io_latency_ns, "unit": "ns"}}
    return p2_device("ideal", edit=_with_long_line, overrides=ov)


def test_ac_08_6_longer_feedforward_chain_costs_fidelity() -> None:
    """電子延遲鏈加長 → 延遲線變長 → 損耗增加 → 1 − total_failure 下降（單調）。
    A longer electronics chain → longer delay lines → more loss → lower 1 − total_failure."""
    rows = []
    for lat in (30.0, 60.0, 150.0):
        rd = _ff_device(lat)
        prog = compile_mbqc(ry_wires(1), rd, CompileOptions(multiplexing=64))
        sim = run_t1(prog, rd, 6000, seed=int(lat))
        delay_t = math.prod(prog.schedule.delay_transmission.values())
        rows.append(
            (prog.schedule.delay_length_m, prog.cost.photon_loss, 1.0 - prog.cost.total_failure, delay_t, sim)
        )
        assert prog.schedule.latency_s >= 3 * lat * 1e-9
        assert prog.cost.resources["delay_length_m"] == math.ceil(prog.schedule.delay_length_m)
    for a, b in itertools.pairwise(rows):
        assert b[0] >= a[0]
        assert b[1] >= a[1]
        assert b[2] <= a[2]
        assert b[3] <= a[3]
    assert rows[-1][0] > rows[0][0]
    assert rows[-1][2] < rows[0][2]
    # T1：延遲損耗以 erasure（loss）中止出現，比例隨鏈長增加 / T1 sees the delay loss as loss aborts
    loss_frac = [abort_budget(r[4]).get("loss", 0.0) for r in rows]
    assert loss_frac[-1] > loss_frac[0]
    # 違反截止時間 / deadline violation
    with pytest.raises(CompileError) as exc:
        compile_mbqc(ry_wires(1), _ff_device(600.0), CompileOptions(multiplexing=64))
    assert exc.value.code == "COMP-E041"


# ------------------------------------------------------------------------------------- AC-08.7
@pytest.mark.parametrize(("make", "target"), [(bell, 0.2), (ghz3, 0.08)])
def test_ac_08_7_auto_multiplexing_meets_target(make: Any, target: float) -> None:
    rd = p2_cached("ideal")
    prog = compile_mbqc(make(), rd, CompileOptions(multiplexing="auto", min_success_probability=target))
    p = prog.predicted_shot_success
    assert p >= target
    # 最小性：M − 1 達不到目標 / minimality: M − 1 misses the target
    smaller = compile_mbqc(make(), rd, CompileOptions(multiplexing=prog.multiplexing - 1))
    assert smaller.predicted_shot_success < target
    shots = 15000
    sim = run_t1(prog, rd, shots, seed=7)
    assert abs(sim.accepted_fraction - p) < 5 * binomial_sigma(p, shots)


# ------------------------------------------------------------------------------------- AC-08.8
def _h_circuit() -> QuantumCircuit:
    """H 在 CZ 之後（不會與製備的 J(0) 抵銷）/ an H after a CZ (does not cancel the preparation J(0))."""
    qc = QuantumCircuit(2, 2, name="h_after_cz")
    qc.h(0)
    qc.h(1)
    qc.cz(0, 1)
    qc.h(1)
    qc.measure(0, 0)
    qc.measure(1, 1)
    return qc


def test_ac_08_8_a_two_candidates_for_h_and_explain() -> None:
    prog = compile_mbqc(_h_circuit(), p2_cached("ideal"), CompileOptions(multiplexing=8))
    h_index = 3
    assert prog.logical_ir.ops[h_index].name == "h"
    alts = prog.plan.alternatives[h_index]
    assert len(alts) >= 2
    text = prog.plan.explain(h_index)
    assert "chosen" in text
    assert all(a.id in text for a in alts)
    doc = json.loads(json.dumps(prog.plan.to_json()))
    assert doc["pareto_front"]
    assert doc["program_cost"]["total_failure"] == pytest.approx(prog.cost.total_failure)


def _host_capable(d: dict[str, Any]) -> None:
    _with_long_line(d)
    c = copy.deepcopy(next(x for x in d["components"] if x["id"] == "dl_100m"))
    c["id"] = "dl_500m"
    c["design"]["length"] = {"value": 500, "unit": "m"}
    d["components"].append(c)
    d["fbqc"]["delay_lines"].append({"component": "dl_500m", "count": 4})


def test_ac_08_8_b_max_latency_excludes_long_feedforward() -> None:
    rd = p2_device("ideal", edit=_host_capable)
    free = compile_mbqc(ry_wires(1), rd, CompileOptions(multiplexing=8))
    ids = {c.id for alts in free.plan.alternatives.values() for c in alts}
    assert any("host" in i for i in ids), ids
    tight = compile_mbqc(ry_wires(1), rd, CompileOptions(multiplexing=8, max_latency=400e-9))
    ids_t = {c.id for alts in tight.plan.alternatives.values() for c in alts}
    assert ids_t
    assert not any("host" in i for i in ids_t)
    assert any("host" in p.id and "max_latency" in why for p, why in tight.plan.rejected)


def test_ac_08_8_c_lower_waveguide_loss_never_increases_failure() -> None:
    l1 = {
        "mxt*_mzi.fidelity": "L1",
        "mxe*_mzi.fidelity": "L1",
        "mxt*_ps.fidelity": "L1",
        "mxe*_pm.fidelity": "L1",
    }
    tf = []
    for loss in (2.0, 0.5, 0.1, 0.0):
        rd = p2_device("ideal", overrides={**l1, "wg_sin_925.loss": {"value": loss, "unit": "dB/cm"}})
        tf.append(compile_mbqc(bell(), rd, CompileOptions(multiplexing=32)).cost.total_failure)
    assert all(b <= a + 1e-15 for a, b in itertools.pairwise(tf)), tf
    assert tf[-1] < tf[0]


def test_ac_08_8_d_no_ancilla_never_boosted() -> None:
    prog = compile_mbqc(bell(), p2_cached("ideal"), CompileOptions(multiplexing=16, allow_ancilla=False))
    assert all(f.kind == "II" for f in prog.network.fusions)
    assert not any(c.cost.uses_ancilla for alts in prog.plan.alternatives.values() for c in alts)
    assert not prog.cost.uses_ancilla
    default = compile_mbqc(bell(), p2_cached("ideal"), CompileOptions(multiplexing=16))
    assert any(f.kind == "II_boosted" for f in default.network.fusions)


@pytest.mark.parametrize("make", [bell, lambda: ry_wires(1)])
def test_ac_08_8_e_predicted_cost_matches_t1(make: Any) -> None:
    ov = {"dl_*.fidelity": "L1", "mxt*_mzi.fidelity": "L1", "mxe*_mzi.fidelity": "L1"}
    rd = p2_device("ideal", overrides=ov)
    prog = compile_mbqc(make(), rd, CompileOptions(multiplexing=48))
    shots = 15000
    sim = run_t1(prog, rd, shots, seed=5)
    p = prog.cost.success_probability
    assert 0.0 < p < 1.0
    assert abs(sim.accepted_fraction - p) < 5 * binomial_sigma(p, shots)


def test_ac_08_8_f_infeasible_raises_e060() -> None:
    opts = CompileOptions(multiplexing=8, fusion_boosting=True, allow_ancilla=False)
    with pytest.raises(CompileError) as exc:
        compile_mbqc(bell(), p2_cached("ideal"), opts)
    assert exc.value.code == "COMP-E060"
    assert "allow_ancilla" in str(exc.value)
