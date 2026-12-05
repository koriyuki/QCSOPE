"""SPEC-PROV-003/004/005：每個路線的結果與程式都帶 provenance trace；量測 instrument 帶 provenance
欄位；獨立性假設寫入 manifest 與 trace。

SPEC-PROV-003/004/005 (spec P9, P10, §9.5, §7.16 rule 5): results and programs of every route carry
per-op provenance traces that survive save/load; the measurement instrument carries its provenance
fields; declared independence assumptions reach the manifest and the traces.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

import pytest
from cp3_helpers import backend, h_circuit
from fbqc_helpers import p2_backend

from qcsope.backends import MockLab, RealBackend, VirtualBackend
from qcsope.compiler import CompileOptions
from qcsope.compiler.provenance import IID_PRIMITIVE_ENV, PHYSICS_TO_T0, STATIC_PLUGIN_ENV
from qcsope.experiment.presets import device_path
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device
from qcsope.provenance.trace import ProvenanceTrace
from qcsope.results import Result

ROOT = Path(__file__).resolve().parents[2]


def _bell() -> QuantumCircuit:
    qc = QuantumCircuit(2, 2, name="bell")
    qc.h(0)
    qc.cx(0, 1)
    qc.measure(0, 0)
    qc.measure(1, 1)
    return qc


def _check_chain(t: ProvenanceTrace, top: str) -> None:
    assert t.approximations[0] == PHYSICS_TO_T0
    assert t.tiers()[-1] == top
    for step in t.approximations:
        assert step.discarded


# -- PROV-003: T0 single-qubit route --------------------------------------------------------------
def test_spec_prov_003_t0_single_qubit_traces_and_round_trip(tmp_path: Path) -> None:
    b = backend("p1", seed=1)
    prog = b.compile(h_circuit())
    res = b.run(prog, 200, seed=2).result()
    n_ops = len(prog.logical_ir.ops)
    assert [t.logical_op_index for t in res.op_traces] == list(range(n_ops))
    t0 = res.trace(0)
    lay = prog.layout
    assert {lay.source, *lay.rotator, *lay.detectors} <= set(t0.components)
    assert t0.compiled_path_id == "fused_rotation"
    assert t0.effects_included
    assert t0.params
    assert {p.source_layer for p in t0.params} >= {"design"}
    _check_chain(t0, "T0")
    assert res.trace_summary()["components"]
    # program.trace 使用編譯模型 / program.trace uses the compile model
    pt = prog.trace(0)
    assert pt.components == t0.components
    with pytest.raises(LookupError):
        prog.trace(n_ops)
    # Result.load 讀回 provenance.jsonl / Result.load restores provenance.jsonl
    loaded = Result.load(res.save(tmp_path / "run"))
    assert [t.to_json() for t in loaded.op_traces] == [t.to_json() for t in res.op_traces]
    assert loaded.trace(0).render("en") == t0.render("en")


# -- PROV-003: T0 post-selected CZ route (Bell, Grover-2) -----------------------------------------
@cache
def _ps_backend() -> VirtualBackend:
    return VirtualBackend(load_device(device_path("p1_postselected_cz"), preset="literature_2026"), seed=0)


def test_spec_prov_003_postselected_cz_attributes_components_per_op() -> None:
    b = _ps_backend()
    prog = b.compile(_bell())
    res = b.run(prog, 200, seed=1).result()
    h, cx, m0, m1 = (res.trace(i) for i in range(4))
    assert "r0_q0_mzi" in h.components
    assert "cz0_mc" not in h.components
    assert {"cz0_mc", "cz0_ac", "cz0_at"} <= set(cx.components)
    assert {"d_q0_0", "d_q0_1"} <= set(m0.components)
    assert {"d_q1_0", "d_q1_1"} <= set(m1.components)
    assert "d_q0_0" not in m1.components
    for t in (h, cx, m0, m1):
        _check_chain(t, "T0")
    assert prog.trace(1).components == cx.components


# -- PROV-003 / PROV-005: T1 MBQC route ----------------------------------------------------------
@cache
def _t1() -> tuple[VirtualBackend, object]:
    b = p2_backend("ideal", seed=3)
    return b, b.compile(_bell(), CompileOptions(multiplexing=64))


def test_spec_prov_003_t1_traces_reach_the_instruments() -> None:
    b, prog = _t1()
    res = b.run(prog, 4, seed=1).result()
    cx = res.trace(1)
    assert cx.instrument_hashes
    assert cx.compiled_path_id == prog.plan.path_for(1).id  # type: ignore[attr-defined]
    _check_chain(cx, "T1")
    assert res.manifest["independence_assumptions"] == []
    assert res.manifest["independence_assumption"] is False
    assert all(t.independence_assumptions == () for t in res.op_traces)


def test_spec_prov_005_t1_independence_assumption_is_declared() -> None:
    b, prog = _t1()
    t1 = b.run_t1(prog, 4, 1, independence_assumption=True)
    assert t1.independence_assumption
    res = b.mbqc_result(prog, t1, 1, 4, "direct", 0.0)  # type: ignore[arg-type]
    assert res.manifest["independence_assumption"] is True
    assert res.manifest["independence_assumptions"] == [IID_PRIMITIVE_ENV]
    assert all(t.independence_assumptions == (IID_PRIMITIVE_ENV,) for t in res.op_traces)


# -- PROV-003: real backend (MockLab) -------------------------------------------------------------
def test_spec_prov_003_real_backend_traces() -> None:
    dev = load_device(ROOT / "devices/photonic/p1_single_qubit.qhdl.yaml", preset="literature_2026")
    lab = MockLab(dev, seed=5)
    rb = RealBackend(dev, lab.drivers)
    res = rb.run(h_circuit(), 100).result()
    assert res.trace(0).components
    # 只用控制系統的模型（不接觸隱藏真值）/ only the control model, never the hidden truth
    assert res.trace(0).params[0].source_layer != "instance"


# -- PROV-003 / PROV-005: plug-in architectures ---------------------------------------------------
def test_spec_prov_005_plugin_declares_its_static_environment() -> None:
    pytest.importorskip("qcsope_superconducting")
    b = VirtualBackend(ROOT / "devices/superconducting/sc_minimal.qhdl.yaml", fabrication="known")
    qc = QuantumCircuit(1, 1)
    qc.x(0)
    qc.measure(0, 0)
    res = b.run(qc, 50, seed=1).result()
    assert res.manifest["independence_assumptions"] == [STATIC_PLUGIN_ENV]
    t = res.trace(0)
    assert t.independence_assumptions == (STATIC_PLUGIN_ENV,)
    assert t.components
    assert t.compiled_path_id.startswith("plugin:superconducting")
    assert b.compile(qc).trace(0).components == t.components


# -- PROV-004: measurement instrument provenance ---------------------------------------------------
def test_spec_prov_004_measurement_instrument_has_provenance(tmp_path: Path) -> None:
    b = backend("p1", seed=5)
    prog = b.compile(h_circuit())
    instr = b.extract_measurement(prog, cache_dir=tmp_path)
    assert instr.effects_included
    assert instr.params
    assert instr.approximations[0].from_tier == "T0"
    t = instr.trace()
    assert t.instrument_hashes == (instr.instrument_hash(),)
    assert t.tiers() == ("T0", "T1")
    # 快取命中時相同 / identical on a cache hit
    again = b.extract_measurement(prog, cache_dir=tmp_path)
    assert again.trace().to_json() == t.to_json()
