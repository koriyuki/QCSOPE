"""SPEC-API-001（spec §19.2、§19.3）：``qcsope compile/run`` 讀 ``.qasm`` 用的 OpenQASM 3 子集。

SPEC-API-001 (spec §19.2, §19.3): the OpenQASM 3 subset that ``qcsope compile/run`` read from ``.qasm``.
"""

from __future__ import annotations

import math

import pytest

import qcsope as qs
from qcsope.frontend import QuantumCircuit

BELL = """OPENQASM 3.0;
include "stdgates.inc";
// Bell + feed-forward
qubit[2] q;
bit[2] c;
h q[0];
cx q[0], q[1];
rz(-pi/4 + 2*pi) q[1];
/* 多行
   註解 */
c[0] = measure q[0];
if (c[0]) z q[1];
if (c[0] == 1) rz(pi / 8) q[1];
reset q[0];
measure q -> c;
"""


def _ops(qc: QuantumCircuit) -> list[tuple[str, tuple[int, ...], tuple[float, ...], tuple[int, ...]]]:
    return [(o.name, o.qubits, o.params, o.clbits) for o in qc.ops]


def test_spec_api_001_qasm3_subset_maps_to_the_circuit() -> None:
    qc = qs.from_qasm3(BELL, name="bell")
    assert (qc.n_qubits, qc.n_clbits, qc.name) == (2, 2, "bell")
    ops = _ops(qc)
    assert ops[:4] == [
        ("h", (0,), (), ()),
        ("cx", (0, 1), (), ()),
        ("rz", (1,), (pytest.approx(-math.pi / 4 + 2 * math.pi),), ()),
        ("measure", (0,), (), (0,)),
    ]
    assert ops[4] == ("rz_if", (1,), (pytest.approx(math.pi),), (0,))
    assert ops[5] == ("rz_if", (1,), (pytest.approx(math.pi / 8),), (0,))
    assert ops[6:] == [("reset", (0,), (), ()), ("measure", (0,), (), (0,)), ("measure", (1,), (), (1,))]


def test_spec_api_001_qasm3_registers_flatten_and_broadcast() -> None:
    qc = qs.from_qasm3("qubit a; qubit[2] b; bit[2] c; h b; cx a, b; c = measure b; qreg r[1]; x r[0];")
    assert (qc.n_qubits, qc.n_clbits) == (4, 2)
    assert _ops(qc) == [
        ("h", (1,), (), ()),
        ("h", (2,), (), ()),
        ("cx", (0, 1), (), ()),
        ("cx", (0, 2), (), ()),
        ("measure", (1,), (), (0,)),
        ("measure", (2,), (), (1,)),
        ("x", (3,), (), ()),
    ]


def test_spec_api_001_qasm3_matches_the_python_circuit_physically() -> None:
    """同一電路經 QASM 與 Python API 得到相同的 LogicalIR 雜湊，因而同一份模擬 / the same IR."""
    py = QuantumCircuit(2, name="bell")
    py.h(0).cx(0, 1).measure_all()
    qasm = qs.from_qasm3(
        'OPENQASM 3; include "stdgates.inc"; qubit[2] q; bit[2] c; h q[0]; cx q[0], q[1]; c = measure q;',
        name="bell",
    )
    assert qasm.to_ir().dumps() == py.to_ir().dumps()


@pytest.mark.parametrize(
    "src",
    [
        "qubit q; gate g a { x a; }",
        "qubit q; for int i in [0:2] { x q; }",
        # if 只接單 qubit 閘；原本連 h、x 與 == 0 也拒絕，違反 spec §19.2（稽核 A-04）/ only single-qubit gates
        # under if; h, x and == 0 used to be refused too, against spec §19.2 (audit A-04)
        "qubit[2] q; bit c; c = measure q[0]; if (c) cx q[0], q[1];",
        "qubit q; bit c; c = measure q; if (c) reset q;",
        "qubit q; bit[2] c; c[0] = measure q; if (c == 1) x q;",  # 兩位元暫存器 / a two-bit register
        "qubit q; bit c; c = measure q; if (c == 2) x q;",
        "qubit q; bit c; c = measure q; if (c) { x q; } else { h q; }",
        "qubit q; cy q, q;",
        "qubit q; rz(sin(1)) q;",
        "qubit q; x q",  # 缺分號 / missing semicolon
        "qubit[2] q; h q[2];",
        "qubit[2] q; bit[3] c; c = measure q;",  # 寬度不符 / width mismatch
        "bit c;",  # 沒有 qubit / no qubit
        'include "custom.inc"; qubit q;',
        "qubit q; float[64] a = 1.0;",
    ],
)
def test_spec_api_001_qasm3_rejects_everything_else(src: str) -> None:
    with pytest.raises(qs.QASMUnsupported) as err:
        qs.from_qasm3(src)
    assert err.value.code == "CIRC-E002"
    assert isinstance(err.value, qs.QCSOPEError)


def test_spec_api_001_circuit_from_ir_round_trips() -> None:
    qc = qs.from_qasm3(BELL)
    qc.barrier(0, 1)
    again = QuantumCircuit.from_ir(qc.to_ir())
    assert again.to_ir().dumps() == qc.to_ir().dumps()
