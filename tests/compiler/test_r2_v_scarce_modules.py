"""V-01、V-02（第二輪覆核）：模組很少的裝置上的多工求解與 fusion 排程（spec §10.5、§10.8）。

V-01, V-02 (review of round 2): solving for the multiplexing and placing fusions on a device with few
modules (spec §10.5, §10.8).
"""

from __future__ import annotations

import math
from functools import cache
from typing import Any

import pytest
from fbqc_helpers import REAL_ELECTRONICS, p2_device

from qcsope.backends.fbqc import run_t1
from qcsope.compiler import CompileOptions
from qcsope.compiler.mbqc import MBQCProgram, compile_mbqc
from qcsope.compiler.modules import inventory
from qcsope.errors import CompileError
from qcsope.frontend import QuantumCircuit

LINES = ("1m", "2m", "5m", "10m", "20m", "50m", "100m", "200m", "500m")
#: 真實的電子鏈與有損的光纖，其餘理想 / real electronics and lossy fibers on an otherwise ideal device
LOSSY = {**REAL_ELECTRONICS, **{f"dl_{n}.fidelity": "L1" for n in LINES}}


@cache
def device(generators: int = 16384, fusions: int = 256, lines: int = 8) -> Any:
    def edit(doc: dict[str, Any]) -> None:
        fbqc = doc["fbqc"]
        for g in fbqc["generators"].values():
            g["count"] = generators
        for f in fbqc["fusion"].values():
            f["count"] = fusions
        for d in fbqc["delay_lines"]:
            d["count"] = lines

    return p2_device("ideal", overrides=LOSSY, edit=edit)


def two_cx() -> QuantumCircuit:
    """有一個會重試的節點；它的合併 fusion 與節點間的 fusion 同時需要 4 個模組 / one retried node, whose merges
    and the fusions between nodes need 4 modules at once."""
    return QuantumCircuit(2).rz(0.9, 0).cx(0, 1).rz(0.42, 0).cx(0, 1).measure_all()


def one_cz() -> QuantumCircuit:
    return QuantumCircuit(2).ry(0.7, 0).cz(0, 1).ry(0.4, 0).rx(0.3, 1).measure_all()


def success(qc: QuantumCircuit, dev: Any, **options: Any) -> float:
    """不可行時為 0 / 0 when infeasible."""
    try:
        return compile_mbqc(qc, dev, CompileOptions(**options)).predicted_shot_success
    except CompileError:
        return 0.0


@cache
def at(m: int, fusions: int) -> MBQCProgram:
    return compile_mbqc(two_cx(), device(100, fusions), CompileOptions(multiplexing=m))


# ------------------------------------------------------------------------------------- V-01
@pytest.mark.parametrize("target", [0.0031, 0.0248])
def test_r2_v_01_auto_finds_the_smallest_m_on_a_device_with_three_fusion_modules(target: float) -> None:
    """以前為 COMP-E030，訊息是 M = 1 的 / used to be COMP-E030, with the message of M = 1."""
    auto = compile_mbqc(two_cx(), device(100, 3), CompileOptions(min_success_probability=target))
    m = auto.multiplexing
    assert auto.predicted_shot_success >= target
    assert at(m, 3).predicted_shot_success == pytest.approx(auto.predicted_shot_success, rel=1e-12)
    assert at(m - 1, 3).predicted_shot_success < target


def test_r2_v_01_a_window_of_feasible_m_inside_one_stage_count_is_found() -> None:
    """M ≤ 33 的重試緩衝超過損耗限制，M ≥ 51 用太多光源：這一級（33…64）兩端都不可行 / at M ≤ 33 (down to where the
    success is tiny) the retry buffers exceed the loss limit and M ≥ 51 takes too many sources, so both
    ends of the stage count 33 … 64 are infeasible."""
    limits: dict[str, Any] = {"max_photon_loss": 0.105, "max_resources": {"sources": 4000}}
    dev, target = device(lines=16), 0.002

    def works(m: int) -> bool:
        return success(one_cz(), dev, multiplexing=m, min_success_probability=target, **limits) >= target

    auto = compile_mbqc(one_cz(), dev, CompileOptions(min_success_probability=target, **limits))
    assert not works(33)
    assert not works(64)
    assert 34 < auto.multiplexing < 50
    assert works(auto.multiplexing)
    assert not works(auto.multiplexing - 1)


def test_r2_v_01_a_limit_that_forces_a_worse_path_at_a_larger_m_does_not_hide_the_smaller_one() -> None:
    """264 個偵測器：M = 9 用 boosted fusion 達到目標；M = 10 只容得下一般 fusion，成功率較低；更大的 M 都不可行 / 264
    detectors: M = 9 reaches the target with boosted fusion, M = 10 leaves room for plain fusion only, with
    less success, and no larger M is feasible."""
    qc = QuantumCircuit(1).rx(1.9, 0).rx(0.62, 0).ry(1.25, 0).ry(2.84, 0).ry(1.15, 0).measure_all()
    limits: dict[str, Any] = {"max_photon_loss": 0.02, "max_resources": {"detectors": 264}}
    at_9, at_10 = (success(qc, device(), multiplexing=m, **limits) for m in (9, 10))
    assert at_9 > 0.0015 > at_10 > 0.0
    auto = compile_mbqc(qc, device(), CompileOptions(min_success_probability=0.0015, **limits))
    assert auto.multiplexing == 9


def test_r2_v_01_auto_equals_trying_every_m_with_one_fusion_module() -> None:
    dev = device(16, 1)
    by_m = {m: success(one_cz(), dev, multiplexing=m, fusion_boosting=True) for m in range(1, 17)}
    for fraction in (0.01, 0.5, 1.0):
        target = fraction * max(by_m.values())
        auto = compile_mbqc(
            one_cz(), dev, CompileOptions(min_success_probability=target, fusion_boosting=True)
        )
        assert auto.multiplexing == min(m for m, p in by_m.items() if p >= target)


def test_r2_v_01_an_unreachable_target_is_reported_as_such() -> None:
    """程式可以編譯、只是達不到目標時，不回報 M = 1 的資源錯誤 / when the program compiles but misses the target,
    the error is not about the resources at M = 1."""
    with pytest.raises(CompileError) as ei:
        compile_mbqc(two_cx(), device(100, 3), CompileOptions(min_success_probability=0.05))
    assert ei.value.code == "COMP-E030"
    assert "cannot reach the target success 0.05" in ei.value.message_en


# ------------------------------------------------------------------------------------- V-02
def test_r2_v_02_a_fusion_waits_for_a_free_module() -> None:
    """節點間的 fusion 與重試中的組裝搶模組時延後，兩個光子都在延遲線中等待，損耗計入預估與 T1 / a fusion between
    nodes that competes with a retried assembly is put off; both photons wait in delay lines, and the
    prediction and T1 count the loss."""
    free, tight = at(20, 4), at(20, 3)
    assert free.schedule.peak_modules["fusion.II_boosted"] == 4
    assert not free.schedule.crowded
    assert tight.schedule.peak_modules["fusion.II_boosted"] == 3
    assert tight.schedule.crowded

    def both_wait(p: MBQCProgram) -> list[int]:
        return [f.id for f in p.network.fusions if all(q in p.schedule.wait_line for q in f.qubits)]

    assert both_wait(free) == []
    (put_off,) = both_wait(tight)
    delay = {d.component: d.delay_s for d in inventory(device(100, 3).known()).delay_lines}
    ready, slot = tight.schedule.ready_s, tight.schedule.slot_s
    owner = {q: r.id for r in tight.network.resource_states for q in r.qubits}
    qubits = tight.network.fusions[put_off].qubits
    last = max(ready[owner[q]] for q in qubits)
    for q in qubits:
        held = sum(delay[c] for c in tight.schedule.wait_line[q])
        assert held >= last + slot - ready[owner[q]] - 1e-6 * slot
    # 其餘都理想，所以成功率之比就是多出的光纖損耗 / all else is ideal, so the ratio of the successes is the
    # added fiber loss
    assert tight.predicted_shot_success < free.predicted_shot_success

    def fiber(p: MBQCProgram) -> float:
        return math.prod(p.schedule.wait_transmission.values()) * math.prod(
            p.schedule.delay_transmission.values()
        )

    ratio = tight.predicted_shot_success / free.predicted_shot_success
    assert ratio == pytest.approx(fiber(tight) / fiber(free), rel=1e-9)
    t1 = run_t1(tight, device(100, 3), 20, seed=3, condition_on_fusions=True).accepted_fraction
    assert t1 == pytest.approx(tight.predicted_shot_success, rel=1e-6)


def test_r2_v_02_one_module_serves_every_fusion_in_turn() -> None:
    progs = [at(20, n) for n in (1, 2, 3, 4)]
    for n, p in enumerate(progs, 1):
        assert p.schedule.peak_modules["fusion.II_boosted"] <= n
        slot = p.schedule.slot_s
        for r in p.schedule.ff_rules:  # 截止時間仍滿足 / the deadlines still hold
            assert r.latency_budget_s >= r.latency_s - 1e-6 * slot
    by_modules = [p.predicted_shot_success for p in progs]
    assert by_modules == sorted(by_modules)
    assert by_modules[0] < by_modules[-1]
