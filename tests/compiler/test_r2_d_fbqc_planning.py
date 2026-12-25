"""D-01、D-02、D-04、D-05、D-06（第二輪）：多工度、硬限制與排程都以「排程後」的程式為準（spec §10.5、§10.6、§10.8）。

D-01, D-02, D-04, D-05, D-06 (round 2): the multiplexing, the hard limits and the timing all follow the
*scheduled* program (spec §10.5, §10.6, §10.8).
"""

from __future__ import annotations

import math
from collections import Counter
from functools import cache
from typing import Any

import pytest
from fbqc_helpers import REAL_ELECTRONICS, bell, binomial_sigma, p2_cached, p2_device

from qcsope.backends.fbqc import run_t1
from qcsope.compiler import CompileOptions
from qcsope.compiler.mbqc import MBQCProgram, compile_mbqc
from qcsope.errors import CompileError
from qcsope.frontend import QuantumCircuit

LINES = ("1m", "2m", "5m", "10m", "20m", "50m", "100m", "200m", "500m")
#: 真實的電子鏈與有損的光纖，其餘理想：延遲損耗是成功率唯一的未知數 / real electronics and lossy fibers on
#: an otherwise ideal device: delay loss is what the schedule adds to the success
LOSSY = {**REAL_ELECTRONICS, **{f"dl_{n}.fidelity": "L1" for n in LINES}}


@cache
def lossy(generators: int = 16384) -> Any:
    def edit(doc: dict[str, Any]) -> None:
        for g in doc["fbqc"]["generators"].values():
            g["count"] = generators

    return p2_device("ideal", overrides=LOSSY, edit=edit)


def ff_circuit() -> QuantumCircuit:
    return QuantumCircuit(2).ry(0.7, 0).cx(0, 1).ry(0.4, 1).measure_all()


def one_wire() -> QuantumCircuit:
    return QuantumCircuit(1).ry(0.7, 0).rx(0.3, 0).rz(0.4, 0).rx(0.7, 0).measure_all()


# ------------------------------------------------------------------------------------- D-01
@cache
def _success_by_m(generators: int) -> list[float]:
    """每個 M 編譯一次 / one compile per M."""
    return [
        compile_mbqc(one_wire(), lossy(generators), CompileOptions(multiplexing=m)).predicted_shot_success
        for m in range(1, 25)
    ]


@pytest.mark.parametrize("generators", [24, 16384])
@pytest.mark.parametrize("fraction", [0.4, 0.97])
def test_r2_d_01_auto_multiplexing_is_the_minimum_of_the_scheduled_success(
    generators: int, fraction: float
) -> None:
    """與逐一嘗試每個 M 的結果相同（24 個產生器時，大 M 會使組裝延後）/ equals trying every M in turn (with 24
    generators, a large M puts assemblies off)."""
    by_m = _success_by_m(generators)
    target = fraction * max(by_m)
    auto = compile_mbqc(one_wire(), lossy(generators), CompileOptions(min_success_probability=target))
    assert auto.multiplexing == next(m for m, p in enumerate(by_m, 1) if p >= target)
    assert auto.predicted_shot_success == pytest.approx(by_m[auto.multiplexing - 1], rel=1e-12)


def test_r2_d_01_a_reachable_target_compiles_in_spite_of_delay_loss() -> None:
    """以前 M 只看排程前的成本，然後以 COMP-E060 失敗（0.09935 < 0.1）/ M used to follow the cost before
    scheduling and then fail with COMP-E060 (0.09935 < 0.1)."""
    qc = QuantumCircuit(2).h(0).cx(0, 1).rx(0.3, 0).rx(0.4, 1).measure_all()
    auto = compile_mbqc(qc, lossy(), CompileOptions(min_success_probability=0.1))
    assert auto.predicted_shot_success >= 0.1
    below = compile_mbqc(qc, lossy(), CompileOptions(multiplexing=auto.multiplexing - 1))
    assert below.predicted_shot_success < 0.1


def test_r2_d_01_the_default_target_holds_after_scheduling() -> None:
    """未設定目標時為 0.5（spec §10.5）/ the target is 0.5 when unset (spec §10.5)."""
    qc = QuantumCircuit(1).rx(0.3, 0).rz(0.4, 0).measure_all()
    prog = compile_mbqc(qc, lossy())
    assert prog.predicted_shot_success >= 0.5
    below = compile_mbqc(qc, lossy(), CompileOptions(multiplexing=prog.multiplexing - 1))
    assert below.predicted_shot_success < 0.5
    with pytest.raises(CompileError) as ei:  # 最高 0.41 / 0.41 at best
        compile_mbqc(one_wire(), lossy())
    assert ei.value.code == "COMP-E030"


# ------------------------------------------------------------------------------------- D-02
@pytest.mark.parametrize(
    "objective", ["maximize_fidelity", "minimize_resources", "minimize_latency", "minimize_total_failure"]
)
@pytest.mark.parametrize("level", [0, 1])
def test_r2_d_02_the_objective_only_ranks_plans_that_reach_the_target(objective: Any, level: int) -> None:
    """Bell 態一般 fusion 最高 0.5、boosted 0.75，所以目標 0.6 需要 boosted fusion / a Bell state reaches 0.5
    at most with plain fusion and 0.75 with boosted, so a target of 0.6 takes boosted fusion."""
    opts = CompileOptions(
        min_success_probability=0.6, optimization_objective=objective, optimization_level=level
    )
    prog = compile_mbqc(bell(), p2_cached(), opts)
    assert prog.predicted_shot_success >= 0.6
    assert {f.kind for f in prog.network.fusions} == {"II_boosted"}
    with pytest.raises(CompileError):
        compile_mbqc(
            bell(),
            p2_cached(),
            CompileOptions(multiplexing=prog.multiplexing - 1, min_success_probability=0.6),
        )


def test_r2_d_02_cheap_plans_still_win_when_they_reach_the_target() -> None:
    opts = CompileOptions(
        min_success_probability=0.4, optimization_objective="minimize_resources", multiplexing=512
    )
    assert {f.kind for f in compile_mbqc(bell(), p2_cached(), opts).network.fusions} == {"II"}


# ------------------------------------------------------------------------------------- D-04
def _node_of_qubit(prog: MBQCProgram) -> dict[int, int]:
    return {q: r.node for r in prog.network.resource_states for q in r.qubits}


@pytest.mark.parametrize("preset", ["lossy", "literature_2026"])
def test_r2_d_04_photons_are_used_only_once_their_assembly_can_be_done(preset: str) -> None:
    dev = lossy() if preset == "lossy" else p2_cached("literature_2026")
    qc = QuantumCircuit(3).h(0).cx(0, 1).cx(1, 2).cx(0, 2).ry(0.3, 1).cz(0, 1).measure_all()
    prog = compile_mbqc(qc, dev, CompileOptions(multiplexing=64))
    net, sched, slot = prog.network, prog.schedule, prog.schedule.slot_s
    retries = {f.nodes[0]: f.retries for f in net.fusions if f.purpose == "merge"}
    assert max(retries.values()) > 1
    birth = {r.node: sched.birth_s[r.id] for r in net.resource_states}
    assert min(birth.values()) == 0.0
    # 組裝可能到第 R 次嘗試才成功 / the assembly may succeed at its R-th attempt only
    done = {v: t + (retries.get(v, 1) - 1) * slot for v, t in birth.items()}
    eps = 1e-6 * slot
    for m in net.measurements:
        assert m.node is not None
        assert sched.time_s[m.id] >= done[m.node] - eps
    # 模組峰值含每次重試的片段 / the module peaks count the pieces of every retry
    use: Counter[tuple[str, int]] = Counter()
    for r in net.resource_states:
        for j in range(retries.get(r.node, 1)):
            use[(f"generators.{r.kind}", round(sched.birth_s[r.id] / slot) + j)] += r.multiplexing
    for key in ("generators.ghz3", "generators.ghz3h"):
        assert sched.peak_modules[key] == max(n for (k, _s), n in use.items() if k == key)
    fired = {i.slot for i in prog.physical_ir.instructions if i.op == "trigger_source"}
    assert fired == {s for _k, s in use}
    # fusion 前先到的光子在延遲線中等到夥伴的組裝完成 / the earlier fusion photon waits in delay lines until
    # its partner's assembly is done
    delay = {d.component: d.delay_s for d in _lines(dev)}
    node_of = _node_of_qubit(prog)
    for f in net.fusions:
        a, b = f.qubits
        gap = done[node_of[a]] - done[node_of[b]]
        early = b if gap > 0 else a
        assert sum(delay[c] for c in sched.wait_line.get(early, ())) >= abs(gap) - eps


def _lines(dev: Any) -> Any:
    from qcsope.compiler.modules import inventory

    return inventory(dev.known()).delay_lines


def test_r2_d_04_the_prediction_counts_every_scheduled_delay() -> None:
    """T1 對每個光子抽樣損耗；接受率與預估相同 / T1 samples each photon's loss; it accepts as many shots as
    predicted."""
    dev = lossy()
    # 節點 0 的 CZ 節點度數為 3：兩個片段合併，可重試 / the CZ node of wire 0 has degree 3: two merged pieces,
    # which can be retried
    qc = QuantumCircuit(2).ry(0.7, 0).cz(0, 1).ry(0.4, 0).rx(0.3, 1).measure_all()
    prog = compile_mbqc(qc, dev, CompileOptions(multiplexing=64))
    assert any(f.retries > 1 for f in prog.network.fusions)
    assert prog.schedule.wait_line
    assert prog.cost.photon_loss > 0.0
    exact = run_t1(prog, dev, 50, seed=3, condition_on_fusions=True).accepted_fraction
    assert exact == pytest.approx(prog.predicted_shot_success, rel=1e-6)
    shots = 4000
    got = run_t1(prog, dev, shots, seed=4).accepted_fraction
    assert abs(got - prog.predicted_shot_success) < 5 * binomial_sigma(prog.predicted_shot_success, shots)


def test_r2_d_04_assemblies_wait_for_modules_instead_of_failing() -> None:
    """產生器剛好夠一個節點時仍可編譯，且任何時槽都不超過裝置數量 / with generators for one node at a time the
    program still compiles, and no slot uses more than the device has."""
    need = compile_mbqc(ff_circuit(), lossy(), CompileOptions(multiplexing=16))
    per_node = Counter((r.node, r.kind) for r in need.network.resource_states)
    count = 16 * max(per_node.values())
    assert max(need.schedule.peak_modules[f"generators.{k}"] for k in ("ghz3", "ghz3h")) > count
    tight = compile_mbqc(ff_circuit(), lossy(count), CompileOptions(multiplexing=16))
    assert tight.schedule.crowded
    assert not need.schedule.crowded
    assert max(tight.schedule.peak_modules[f"generators.{k}"] for k in ("ghz3", "ghz3h")) <= count
    assert tight.predicted_shot_success < need.predicted_shot_success


# ------------------------------------------------------------------------------------- D-05
def _with_lines(*lines: tuple[str, int], generators: int = 16384) -> Any:
    def edit(doc: dict[str, Any]) -> None:
        for g in doc["fbqc"]["generators"].values():
            g["count"] = generators
        doc["fbqc"]["delay_lines"] = [{"component": c, "count": n} for c, n in lines]

    return p2_device(edit=edit, overrides=REAL_ELECTRONICS)


def test_r2_d_05_a_full_line_is_replaced_by_the_next_longer_one() -> None:
    """多一條短線不會使電路無法編譯 / an extra short line never makes a circuit uncompilable."""
    qc = QuantumCircuit(2, 2).cx(1, 0).cz(0, 1).t(1).y(1).sdg(1).s(0).cz(0, 1).z(1).y(1)
    qc.measure(0, 0).measure(1, 1)
    long = (("dl_50m", 50), ("dl_100m", 50), ("dl_500m", 50))
    opts = CompileOptions(multiplexing=1)
    compile_mbqc(qc, _with_lines(*long), opts)
    prog = compile_mbqc(qc, _with_lines(("dl_20m", 1), *long), opts)
    assert prog.schedule.lines_used["dl_20m"] == 1
    assert any(c == "dl_50m" for c in prog.schedule.delay_line.values())
    slot = prog.schedule.slot_s
    for r in prog.schedule.ff_rules:  # 截止時間仍滿足 / the deadlines still hold
        assert r.latency_budget_s >= r.latency_s - 1e-6 * slot


def test_r2_d_05_fusion_photons_chain_free_lines_when_the_long_ones_are_full() -> None:
    """等待 fusion 的光子可多次通過延遲線：最長的線都被占用時改串接較短的空線 / a photon waiting for a fusion may
    pass several lines: with the longest one taken, shorter free ones are chained."""
    qc = QuantumCircuit(3).cz(0, 2).cz(2, 1).ry(0.7, 1).ry(0.7, 0).cz(2, 1).measure_all()
    dev = _with_lines(("dl_20m", 50), ("dl_50m", 50), ("dl_100m", 0), generators=32)
    sched = compile_mbqc(qc, dev, CompileOptions(multiplexing=16)).schedule
    assert any(len(chain) > 1 for chain in sched.wait_line.values())
    assert "dl_100m" not in sched.lines_used


# ------------------------------------------------------------------------------------- D-06
def test_r2_d_06_max_photon_loss_binds_the_scheduled_program() -> None:
    dev = lossy()
    free = compile_mbqc(one_wire(), dev, CompileOptions(multiplexing=64))
    worst = max(c.cost.photon_loss for c in free.plan.chosen)
    # 一個 feed-forward 跳躍（dl_20m）的損耗是排程前的估計 / one hop (dl_20m) is the estimate before scheduling
    hop = 1.0 - 10 ** (-0.02 * 20 / 1000 / 10)
    assert worst > hop
    for limit in (0.999 * worst, 0.5 * worst):
        with pytest.raises(CompileError) as ei:
            compile_mbqc(one_wire(), dev, CompileOptions(multiplexing=64, max_photon_loss=limit))
        assert ei.value.code == "COMP-E060"
        assert "max_photon_loss" in ei.value.message_en
    ok = compile_mbqc(one_wire(), dev, CompileOptions(multiplexing=64, max_photon_loss=1.001 * worst))
    assert max(c.cost.photon_loss for c in ok.plan.chosen) <= 1.001 * worst


def test_r2_d_06_another_path_is_tried_when_the_scheduled_one_violates_a_limit() -> None:
    """一般 fusion 的計畫排程後超過損耗限制；boosted fusion 的重試較少、緩衝較短，因此符合 / the plan with
    plain fusion exceeds the loss limit once scheduled; boosted fusion retries less, buffers less and
    meets it."""
    dev = lossy()
    qc = QuantumCircuit(2).rz(0.78, 0).ry(1.84, 1).cx(0, 1).rz(2.38, 0).measure_all()
    base = CompileOptions(multiplexing=128, optimization_objective="maximize_fidelity")
    free = compile_mbqc(qc, dev, base)
    limit = 0.9999 * max(c.cost.photon_loss for c in free.plan.chosen)
    other = compile_mbqc(
        qc,
        dev,
        CompileOptions(multiplexing=128, optimization_objective="maximize_fidelity", max_photon_loss=limit),
    )
    assert max(c.cost.photon_loss for c in other.plan.chosen) <= limit
    assert [c.id for c in other.plan.chosen] != [c.id for c in free.plan.chosen]
    assert math.isfinite(other.cost.log_success)
