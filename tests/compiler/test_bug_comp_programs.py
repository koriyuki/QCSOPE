"""COMP-01/03/04/05/07/08/14/15/17/18：編譯出的程式語意 / the meaning of compiled programs (bug.md)."""

from __future__ import annotations

import math
from typing import Any

import pytest
from fbqc_helpers import p2_cached

from qcsope.backends import VirtualBackend
from qcsope.compiler import CompileOptions, PostselectedProgram, compile
from qcsope.errors import CircuitError, QCSOPEError
from qcsope.frontend import LogicalIR, QuantumCircuit
from qcsope.frontend.ir import LogicalOp
from qcsope.hardware import RealizedDevice, load_device

DEV = "devices/photonic/{}.qhdl.yaml"
SQ, CZ, FB = "p1_single_qubit", "p1_postselected_cz", "p2_fbqc_small"


def _dev(name: str, preset: str = "ideal") -> RealizedDevice:
    return load_device(DEV.format(name), preset=preset).realize(1)


def _run(
    name: str, qc: Any, opts: CompileOptions | None = None, shots: int = 2000, **kw: Any
) -> dict[str, int]:
    b = VirtualBackend(DEV.format(name), preset="ideal", **kw)
    return dict(b.run(b.compile(qc, opts), shots=shots, seed=1).result().counts)


def _bell(measured: bool = True) -> QuantumCircuit:
    qc = QuantumCircuit(2).h(0).cx(0, 1)
    return qc.measure_all() if measured else qc


def test_bug_comp_01_unmeasured_qubits_still_coincide() -> None:
    qc = QuantumCircuit(2, 1).x(0).x(1).h(1).cz(0, 1).h(1).measure(1, 0)  # CX |11> → q1 = 0
    prog = compile(qc, _dev(CZ))
    assert isinstance(prog, PostselectedProgram)
    assert prog.physical_ir.coincidences() == (("d_q0_0", "d_q0_1"),)
    shots = 20000
    counts = _run(CZ, qc, shots=shots)
    assert set(counts) == {"0"}
    sigma = math.sqrt(1 / 9 * 8 / 9 / shots)
    assert abs(sum(counts.values()) / shots - 1 / 9) < 5 * sigma


def test_bug_comp_18_predicted_success_is_the_accepted_fraction() -> None:
    """預估成功率 = 1/9（理想晶片），不重複計算 CZ 衰減 / 1/9 on the ideal chip, attenuation counted once."""
    prog = compile(_bell(), _dev(CZ))
    assert isinstance(prog, PostselectedProgram)
    assert prog.cost is not None
    assert prog.cost.success_probability == pytest.approx(1 / 9, rel=1e-5)
    lossy = compile(_bell(), _dev(CZ, "literature_2026")).cost
    assert lossy is not None
    assert 0 < lossy.success_probability < 1 / 9
    assert lossy.photon_loss > 0


def test_bug_comp_18_gate_model_chip_is_reachable_by_default() -> None:
    h = QuantumCircuit(1).h(0).measure(0)
    assert isinstance(compile(h, _dev(CZ)), PostselectedProgram)


@pytest.mark.parametrize("two_writes", [True, False])
def test_bug_comp_03_last_writer_of_a_clbit_wins(two_writes: bool) -> None:
    opts = CompileOptions(route="mbqc", multiplexing=64)
    if two_writes:
        qc, want = QuantumCircuit(2, 1).x(0).measure(0, 0).measure(1, 0), "0"
    else:  # 條件讀舊值，之後同一 clbit 被改寫 / the condition reads the old value before the rewrite
        qc, want = QuantumCircuit(1, 1).x(0).measure(0, 0).reset(0).h(0), "1"
        with qc.if_bit(0):
            qc.z(0)
        qc.h(0)
        qc.measure(0, 0)
    assert _run(FB, qc, opts, shots=100, sampling="fusions") == {want: 100}


def test_bug_comp_03_postselected_last_writer_wins() -> None:
    qc = QuantumCircuit(2, 1).x(0).measure(0, 0).measure(1, 0)
    assert set(_run(CZ, qc)) == {"0"}


def test_bug_comp_04_no_measurement_means_measure_all() -> None:
    assert _run(SQ, QuantumCircuit(1).x(0)) == {"1": 2000}
    assert set(_run(CZ, _bell(False), shots=5000)) == {"00", "11"}
    got = _run(FB, _bell(False), CompileOptions(multiplexing=32), shots=100, sampling="fusions")
    assert set(got) == {"00", "11"}


def test_bug_comp_05_unwritten_clbits_are_zero() -> None:
    # clbit 0 在最右 / clbit 0 is the rightmost character
    base = _run(SQ, QuantumCircuit(1, 2).x(0).measure(0, 0))
    assert len(base) == 1
    assert {len(k) for k in base} == {2}
    assert next(iter(base)).count("1") == 1
    qc = QuantumCircuit(2, 3).x(0).cz(0, 1).measure(0, 0).measure(1, 1)
    got = _run(FB, qc, CompileOptions(multiplexing=32), shots=100, sampling="fusions")
    assert [len(k) for k in got] == [3]
    assert sum(got.values()) == 100


def test_bug_comp_07_native_ops_index_the_users_circuit() -> None:
    qc = QuantumCircuit(2, 2).h(0).measure(0, 0)
    with qc.if_bit(0):
        qc.y(1)
    qc.t(1).h(1).measure(1, 1)
    prog = compile(qc, p2_cached(), CompileOptions(multiplexing=8))
    names = [op.name for op in prog.logical_ir.ops]
    assert names == [op.name for op in prog.native.logical_ir.ops]  # type: ignore[union-attr]
    assert names[5] == "measure"
    assert prog.trace(5).logical_op == "measure"
    assert prog.trace(5).compiled_path_id == "passive"


def test_bug_comp_08_last_segment_is_the_last_rotation_layer() -> None:
    prog = compile(QuantumCircuit(2).h(0).x(1).measure_all(), _dev(CZ))
    assert "r2_q0_mzi" in prog.trace(0).components
    assert "r0_q0_mzi" not in prog.trace(0).components


def test_bug_comp_14_trace_names_the_measurement_module() -> None:
    prog = compile(_bell(), p2_cached(), CompileOptions(multiplexing=8))
    t = prog.trace(2)
    assert "mz0_d0" in t.components
    assert t.feedforward == ()


def test_bug_comp_15_births_are_on_the_slot_grid_and_triggered() -> None:
    qc = QuantumCircuit(1).h(0).t(0).h(0).t(0).h(0).t(0).h(0).measure(0)
    prog = compile(qc, _dev(FB, "literature_2026"), CompileOptions(route="mbqc", multiplexing=8))
    sched = prog.schedule  # type: ignore[union-attr]
    slots = [t / sched.slot_s for t in sched.birth_s.values()]
    assert all(abs(x - round(x)) < 1e-6 for x in slots)
    fired = {i.slot for i in prog.physical_ir.instructions if i.op == "trigger_source"}
    assert {round(x) for x in slots} <= fired


@pytest.mark.parametrize("name", [SQ, FB])
@pytest.mark.parametrize(
    "bad",
    [
        LogicalOp("h", (3,)),
        LogicalOp("rx", (0,), (math.nan,)),
        LogicalOp("measure", (0,)),
        LogicalOp("foo", (0,)),
    ],
)
def test_bug_comp_17_raw_logical_ir_is_validated(name: str, bad: LogicalOp) -> None:
    ir = LogicalIR(1, 1, (bad, LogicalOp("measure", (0,), (), (0,))))
    with pytest.raises(QCSOPEError) as ei:
        compile(ir, _dev(name), CompileOptions(multiplexing=4))
    if bad.name == "foo":
        assert ei.value.code == "COMP-E001"
    else:
        assert isinstance(ei.value, CircuitError)
