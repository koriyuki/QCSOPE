"""SPEC-ENG-016：P4.5 單 qubit 路徑搜尋（spec §10.6 路徑 A／B）。

SPEC-ENG-016: P4.5 single-qubit route search (paths A and B of spec §10.6).
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from fbqc_helpers import p2_cached

import qcsope.compiler.entry as entry
from qcsope.backends import VirtualBackend
from qcsope.compiler import (
    CompiledProgram,
    CompileOptions,
    MBQCProgram,
    compile,
    compile_mbqc,
    route_cost,
    select_single_qubit_route,
)
from qcsope.compiler.compile import compile_circuit
from qcsope.compiler.plan import CostVector, objective_score
from qcsope.errors import CompileError
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device

ROOT = Path(__file__).resolve().parents[2]
NOTE = "P4.5 single-qubit route search"


def _h() -> QuantumCircuit:
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.measure(0, 0)
    return qc


def test_spec_eng_016_direct_route_has_known_model_cost() -> None:
    rd = load_device(ROOT / "devices/photonic/p1_small.qhdl.yaml").realize(1)
    prog = compile(_h(), rd)
    assert isinstance(prog, CompiledProgram)
    cost = route_cost(prog)
    assert cost is not None
    # 已知模型：發射 × 路由 × 偵測效率 / known model: emission × routing × detection. D-07：原為 0.4865，把
    # 兩個探測器都點擊的 shot（T0 精確分布的 ``invalid`` = 9.19e-4）算成成功；現在是精確分布中「恰好一個點擊」
    # 的補數 1 − 0.253722 − 0.259188 = 0.487089 / it was 0.4865, which counted shots with both detectors
    # clicking (``invalid`` = 9.19e-4 in the exact T0 distribution) as successes; it is now the complement of
    # "exactly one click" in that distribution, 1 − 0.253722 − 0.259188 = 0.487089
    exact = VirtualBackend(rd.device, fabrication="known").exact(prog)
    assert cost.photon_loss == pytest.approx(1.0 - exact["0"] - exact["1"], abs=1e-6)
    assert cost.photon_loss == pytest.approx(0.487089, abs=1e-6)
    assert cost.failure_prob == 0.0
    assert 0.0 <= cost.infidelity < 1e-6
    # 只有直接路徑可選時不加註記 / no note when only the direct path exists.
    assert not any(NOTE in d for d in prog.diagnostics)


def test_spec_eng_016_single_qubit_on_fbqc_device_uses_mbqc() -> None:
    rd = p2_cached()
    with pytest.raises(CompileError) as ei:
        compile_circuit(_h().to_ir(), rd, CompileOptions())
    assert ei.value.code == "COMP-E020"
    prog = compile(_h(), rd, CompileOptions(multiplexing=4))
    assert isinstance(prog, MBQCProgram)
    note = [d for d in prog.diagnostics if NOTE in d]
    assert len(note) == 1
    assert "direct: infeasible (COMP-E020)" in note[0]
    assert note[0].endswith("-> mbqc")
    # 強制直接路徑仍報錯 / forcing the direct route still raises.
    with pytest.raises(CompileError):
        compile(_h(), rd, CompileOptions(route="direct"))


def _cv(x: float) -> CostVector:
    return CostVector.of(x, x, x, 0.0, 0.0, {}, uses_ancilla=False)


@dataclasses.dataclass(frozen=True)
class _StubProgram:
    cost: CostVector
    diagnostics: tuple[str, ...] = ()


@pytest.mark.parametrize(("direct_cost", "want"), [(0.0, "direct"), (0.9, "mbqc")])
def test_spec_eng_016_route_choice_follows_objective(
    monkeypatch: pytest.MonkeyPatch, direct_cost: float, want: str
) -> None:
    rd = p2_cached()
    opts = CompileOptions(multiplexing=4)
    mbqc = compile_mbqc(_h().to_ir(), rd, opts)
    mb_cost = route_cost(mbqc)
    assert mb_cost is not None
    stub = _StubProgram(_cv(direct_cost))
    assert (
        objective_score(stub.cost, opts.optimization_objective)
        < objective_score(mb_cost, opts.optimization_objective)
    ) == (want == "direct")
    monkeypatch.setattr(entry, "compile_circuit", lambda ir, dev, o: stub)
    monkeypatch.setattr(entry, "route_cost", lambda p: p.cost)
    got = select_single_qubit_route(_h(), rd, opts)
    note = [d for d in got.diagnostics if NOTE in d]
    assert len(note) == 1
    assert note[0].endswith(f"-> {want}")
    assert ("direct: " + opts.optimization_objective) in note[0]
    assert (getattr(got, "cost", None) is stub.cost) == (want == "direct")


def test_spec_eng_016_compiled_program_has_plan() -> None:
    """``CompiledProgram.plan``（spec §10.6 的 ``prog.plan.pareto_front``／``explain``）；路線比較也寫進
    MBQC 程式的 plan / the direct program carries a plan, and the route comparison reaches the MBQC plan."""
    rd = load_device(ROOT / "devices/photonic/p1_small.qhdl.yaml").realize(1)
    prog = compile(_h(), rd)
    assert isinstance(prog, CompiledProgram)
    assert prog.plan is not None
    assert prog.plan.program_cost is prog.cost
    assert prog.plan.pareto_front == (prog.cost,)
    assert prog.plan.explain(0).startswith("op 0: chosen route:direct")
    mb = compile(_h(), p2_cached(), CompileOptions(multiplexing=4))
    assert isinstance(mb, MBQCProgram)
    rej = [r for r in mb.plan.to_json()["rejected"] if r["path"] == "route:direct"]
    assert len(rej) == 1
    assert rej[0]["reason"].startswith("COMP-E020")
