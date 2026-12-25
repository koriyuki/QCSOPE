"""SPEC-ENG-016：``CompileOptions.qec`` 路線（spec §10.1、§15）。

SPEC-ENG-016: the ``CompileOptions.qec`` route (spec §10.1, §15).
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from logical_helpers import SHOTS, device, run_dir, t3_backend

import qcsope.backends.t3 as t3_mod
from qcsope.backends import VirtualBackend
from qcsope.compiler import CompileOptions, LogicalProgram, QECOptions, compile
from qcsope.errors import BackendError, CompileError
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device

ROOT = Path(__file__).resolve().parents[2]


def _circuit() -> QuantumCircuit:
    qc = QuantumCircuit(2, 2)
    qc.h(0)
    qc.rz(0.3, 0)  # 需要 Solovay–Kitaev / needs Solovay–Kitaev
    qc.cx(0, 1)
    qc.measure(0, 0)
    qc.measure(1, 1)
    return qc


def _qec() -> QECOptions:
    return QECOptions(d=3, shots=SHOTS, run_dir=run_dir())


def test_spec_eng_016_compile_with_qec_returns_logical_program() -> None:
    qec = _qec()
    prog = compile(_circuit(), device().realize(1), CompileOptions(qec=qec))
    assert isinstance(prog, LogicalProgram)
    assert prog.qec is qec
    assert prog.ir.n_qubits == 2
    ct = prog.clifford_t
    assert ct.epsilon == qec.synthesis_epsilon
    assert ct.n_synthesized == 1
    assert 0.0 < ct.synthesis_error <= qec.synthesis_epsilon
    assert {op.name for op in ct.ir.ops} <= {"h", "s", "sdg", "t", "tdg", "x", "y", "z", "cx", "measure"}
    s = prog.summary()
    assert s["route"] == "qec"
    assert s["d"] == 3
    assert s["t_count"] == ct.t_count > 0
    assert any("qec route: d=3" in d for d in prog.diagnostics)


def test_spec_eng_016_qec_route_needs_fbqc_device() -> None:
    rd = load_device(ROOT / "devices/photonic/p1_small.qhdl.yaml").realize(1)
    with pytest.raises(CompileError) as ei:
        compile(_circuit(), rd, CompileOptions(qec=_qec()))
    assert ei.value.code == "COMP-E020"


def test_spec_eng_016_backend_runs_logical_program_at_t3() -> None:
    be = t3_backend()
    assert be.qec is not None
    prog = be.compile(_circuit(), CompileOptions(qec=be.qec))
    assert isinstance(prog, LogicalProgram)
    res = be.run(prog, 200, seed=3).result()
    assert res.manifest["tier"] == "T3"
    assert res.manifest["compile_options"]["qec"]["d"] == 3
    assert sum(res.counts.values()) == 200
    assert res.origin is not None
    assert res.origin.circuit is prog.ir


def test_spec_eng_016_program_qec_gets_its_own_model(monkeypatch: pytest.MonkeyPatch) -> None:
    be = t3_backend()
    assert be.qec is not None
    calls: list[QECOptions] = []

    def fake(rd: object, qec: QECOptions, overrides: object = None, *, known: object) -> object:
        calls.append(qec)
        return be.logical_error_model()

    monkeypatch.setattr(t3_mod, "logical_model_for", fake)
    assert be.logical_error_model(be.qec) is be.logical_error_model()
    assert calls == []
    other = dataclasses.replace(be.qec, decoder="mwpm")
    be.logical_error_model(other)
    be.logical_error_model(other)
    assert calls == [other]  # 快取 / cached


def test_spec_eng_016_logical_program_refused_by_physical_tiers() -> None:
    prog = t3_backend().compile(_circuit(), CompileOptions(qec=_qec()))
    t1 = VirtualBackend(device(), tier="T1", seed=1)
    with pytest.raises(BackendError) as ei:
        t1.run(prog, 10)
    assert ei.value.code == "BACK-E003"
