"""A-04：``from_qasm3`` 讀得懂 stdgates.inc 的全部閘與 ``if``（spec §19.2）。

A-04: ``from_qasm3`` reads every stdgates.inc gate and ``if`` (spec §19.2).

參考矩陣直接由 OpenQASM 3 規格的 U(θ, φ, λ) 與受控閘定義寫出，不經過 qcsope 的分解。
The reference matrices are written from the OpenQASM 3 definitions of U(θ, φ, λ) and controlled gates,
independent of qcsope's decompositions.
"""

from __future__ import annotations

import cmath
import math

import numpy as np
import pytest

import qcsope as qs
from qcsope.frontend import QuantumCircuit
from qcsope.frontend.conditions import lower_conditions
from qcsope.frontend.ir import ClassicalCondition, LogicalOp

_X = np.array([[0, 1], [1, 0]], dtype=complex)
_Y = np.array([[0, -1j], [1j, 0]])
_Z = np.diag([1.0 + 0j, -1.0])
_H = (_X + _Z) / math.sqrt(2)


def _u(theta: float, phi: float, lam: float) -> np.ndarray:
    c, s = math.cos(theta / 2), math.sin(theta / 2)
    e = cmath.exp
    return np.array([[c, -e(1j * lam) * s], [e(1j * phi) * s, e(1j * (phi + lam)) * c]])


def _rot(axis: np.ndarray, theta: float) -> np.ndarray:
    return math.cos(theta / 2) * np.eye(2) - 1j * math.sin(theta / 2) * axis


def _ctrl(u: np.ndarray) -> np.ndarray:
    return np.block([[np.eye(2), np.zeros((2, 2))], [np.zeros((2, 2)), u]])


def _matrix(op: LogicalOp, n: int) -> np.ndarray:
    """操作的矩陣，qubit 0 為最高位 / the matrix of one circuit op, qubit 0 most significant."""
    one = {"h": _H, "x": _X, "y": _Y, "z": _Z, "s": np.diag([1, 1j]), "sdg": np.diag([1, -1j])}
    if len(op.qubits) == 1:
        (q,) = op.qubits
        rotations = {"rx": _X, "ry": _Y, "rz": _Z}
        g = (
            one[op.name]
            if op.name in one
            else _u(*op.params)
            if op.name == "u"
            else _rot(rotations[op.name], *op.params)
        )
        return np.kron(np.kron(np.eye(2**q), g), np.eye(2 ** (n - 1 - q)))
    assert op.qubits == (0, 1)
    return {"cx": _ctrl(_X), "cz": _ctrl(_Z)}[op.name]


def _unitary(ops: tuple[LogicalOp, ...], n: int) -> np.ndarray:
    out = np.eye(2**n, dtype=complex)
    for op in ops:
        out = _matrix(op, n) @ out
    return out


def _same_up_to_phase(a: np.ndarray, b: np.ndarray) -> bool:
    return bool(abs(np.vdot(a, b)) == pytest.approx(len(a), abs=1e-12))


_SX = np.array([[1 + 1j, 1 - 1j], [1 - 1j, 1 + 1j]]) / 2
_T, _P, _L, _G = 0.7, -1.3, 2.1, 0.4  # θ, φ, λ, γ


@pytest.mark.parametrize(
    ("call", "expected"),
    [
        ("id", np.eye(2)),
        ("sx", _SX),
        (f"u2({_P}, {_L})", _u(math.pi / 2, _P, _L)),
        ("cy", _ctrl(_Y)),
        ("ch", _ctrl(_H)),
        (f"cp({_L})", np.diag([1, 1, 1, cmath.exp(1j * _L)])),
        (f"cphase({_L})", np.diag([1, 1, 1, cmath.exp(1j * _L)])),
        (f"crx({_T})", _ctrl(_rot(_X, _T))),
        (f"cry({_T})", _ctrl(_rot(_Y, _T))),
        (f"crz({_T})", _ctrl(_rot(_Z, _T))),
        (f"cu({_T}, {_P}, {_L}, {_G})", _ctrl(cmath.exp(1j * _G) * _u(_T, _P, _L))),
    ],
)
def test_r2_a_04_missing_stdgates(call: str, expected: np.ndarray) -> None:
    n = 1 if len(expected) == 2 else 2
    args = ", ".join(f"q[{k}]" for k in range(n))
    qc = qs.from_qasm3(f'OPENQASM 3.0; include "stdgates.inc"; qubit[{n}] q; {call} {args};')
    assert _same_up_to_phase(_unitary(qc.ops, n), expected)


@pytest.mark.parametrize("src", ["cy q[0];", "crx q[0], q[1];", "sx(0.1) q[0];", "cp(1, 2) q[0], q[1];"])
def test_r2_a_04_wrong_arity_is_reported(src: str) -> None:
    with pytest.raises(qs.QASMUnsupported, match="line 2"):
        qs.from_qasm3(f"qubit[2] q;\n{src}")


def test_r2_a_04_two_qubit_gates_broadcast() -> None:
    qc = qs.from_qasm3("qubit a; qubit[2] b; cy a, b;")
    assert [(o.name, o.qubits) for o in qc.ops] == [
        (n, q) for t in (1, 2) for n, q in (("sdg", (t,)), ("cx", (0, t)), ("s", (t,)))
    ]


_IF = "qubit[2] q; bit[2] c; c[0] = measure q[0]; "


@pytest.mark.parametrize(
    ("condition", "value"),
    [("c[0]", 1), ("c[0] == 1", 1), ("c[0]==0", 0), ("c[0] == false", 0), ("!c[0]", 0)],
)
@pytest.mark.parametrize("braces", [True, False])
def test_r2_a_04_if_equals_the_python_block(condition: str, value: int, braces: bool) -> None:
    """``if`` 與 :meth:`QuantumCircuit.if_bit` 給出相同的 IR / the same IR as ``if_bit``."""
    body = "x q[1]; ry(0.3) q[1]; sx q[1];"
    qasm = (
        f"if ({condition}) {{ {body} }}"
        if braces
        else " ".join(f"if ({condition}) {part};" for part in body.split(";") if part.strip())
    )
    qc = qs.from_qasm3(_IF + qasm + " h q[1];", name="t")
    py = QuantumCircuit(2, 2, name="t").measure(0, 0)
    with py.if_bit(0, value):
        py.x(1).ry(0.3, 1).rx(math.pi / 2, 1)
    py.h(1)
    assert qc.to_ir().dumps() == py.to_ir().dumps()
    lower_conditions(qc.to_ir())  # 有物理實作 / has a physical realization


def test_r2_a_04_z_rotation_on_zero_keeps_its_condition() -> None:
    """``== 0`` 的 z 軸旋轉不得變成 bit = 1 的 ``rz_if`` / z on 0 must not become an ``rz_if`` on 1."""
    qc = qs.from_qasm3(_IF + "if (c[0] == 0) z q[1];")
    assert (qc.ops[-1].name, qc.ops[-1].condition) == ("z", ClassicalCondition(0, 0))
    qc = qs.from_qasm3(_IF + "if (c[0]) z q[1];")
    assert (qc.ops[-1].name, qc.ops[-1].clbits) == ("rz_if", (0,))


def test_r2_a_04_bit_declared_with_a_measurement() -> None:
    qc = qs.from_qasm3("qubit[2] q; h q; bit d = measure q[0]; bit[2] e = measure q; if (d) x q[1];")
    assert qc.n_clbits == 3
    assert [(o.qubits, o.clbits) for o in qc.ops if o.name == "measure"] == [
        ((0,), (0,)),
        ((0,), (1,)),
        ((1,), (2,)),
    ]
    with pytest.raises(qs.QASMUnsupported):
        qs.from_qasm3("qubit[2] q; bit d = measure q;")


@pytest.mark.parametrize(
    "src",
    [
        "if (c[0]) { x q[1]; if (c[1]) x q[1]; }",
        "if (c[0]) { x q[1] }",
        "if (c[0]) { x q[1];",
        "if (!c[0] == 1) x q[1];",
        "if (c[0]) { c[1] = measure q[1]; }",
        "while (c[0]) { x q[1]; }",
    ],
)
def test_r2_a_04_blocks_outside_the_subset_are_refused(src: str) -> None:
    with pytest.raises(qs.QASMUnsupported):
        qs.from_qasm3(_IF + src)
