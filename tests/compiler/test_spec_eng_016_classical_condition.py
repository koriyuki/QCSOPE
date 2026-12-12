"""SPEC-ENG-016：``ClassicalCondition`` / ``if_bit``（spec §10.2）降為 feed-forward 相位並在 FBQC
路線上執行。理想矩陣只在 validation 層。

SPEC-ENG-016: ``ClassicalCondition`` / ``if_bit`` lowered to feed-forward phases and executed on the
FBQC route. Ideal matrices come from the validation tier only.
"""

from __future__ import annotations

import json
import math

import numpy as np
import pytest
from fbqc_helpers import p2_backend

from qcsope.compiler.compile import CompileOptions
from qcsope.engines.t3.engine import T3Engine
from qcsope.errors import CircuitError, CompileError
from qcsope.frontend import ClassicalCondition, LogicalIR, LogicalOp, QuantumCircuit, lower_conditions
from qcsope.gatedefs import gate_matrix
from qcsope.validation.ideal import circuit_unitary, ideal_distribution

GATES = [
    ("x", ()), ("y", ()), ("z", ()), ("h", ()), ("s", ()), ("sdg", ()), ("t", ()), ("tdg", ()),
    ("rx", (0.7,)), ("ry", (-1.1,)), ("rz", (0.4,)), ("u", (0.3, 1.2, -0.8)),
]  # fmt: skip


def _branch_unitary(ops: tuple[LogicalOp, ...], b: int) -> np.ndarray:
    u = np.eye(2, dtype=np.complex128)
    for op in ops:
        rz = op.name == "rz_if"
        g = gate_matrix("rz", (op.params[0] * b,)) if rz else gate_matrix(op.name, op.params)
        u = g @ u
    return u


def _same_up_to_phase(a: np.ndarray, b: np.ndarray) -> bool:
    k = np.vdot(b.reshape(-1), a.reshape(-1))
    return bool(abs(abs(k) - 2.0) < 1e-9)


@pytest.mark.parametrize(("name", "params"), GATES)
@pytest.mark.parametrize("value", [0, 1])
def test_spec_eng_016_lowering_matches_gate(name: str, params: tuple[float, ...], value: int) -> None:
    op = LogicalOp(name, (0,), params, (), ClassicalCondition(0, value))
    low = lower_conditions(LogicalIR(1, 1, (op,))).ops
    assert all(o.condition is None for o in low)
    assert {o.name for o in low} <= {"h", "s", "sdg", "rz_if", name}
    g = gate_matrix(name, params)
    for b in (0, 1):
        want = g if b == value else np.eye(2)
        assert _same_up_to_phase(_branch_unitary(low, b), want), (name, value, b)


def _teleport_like(value: int) -> QuantumCircuit:
    qc = QuantumCircuit(2, 2, name=f"if_bit_{value}")
    qc.ry(1.0, 0)
    qc.measure(0, 0)
    with qc.if_bit(0, value):
        qc.x(1)
        qc.ry(0.6, 1)
    qc.measure(1, 1)
    return qc


def test_spec_eng_016_if_bit_circuit_api() -> None:
    qc = _teleport_like(1)
    ir = qc.to_ir()
    conds = [op.condition for op in ir.ops if op.condition is not None]
    assert conds == [ClassicalCondition(0, 1)] * 2
    back = LogicalIR.from_json(json.loads(ir.dumps()))
    assert back == ir
    assert QuantumCircuit.from_ir(back).to_ir() == ir
    with pytest.raises(ValueError, match="unitary"):
        circuit_unitary(ir)
    with pytest.raises(CircuitError), qc.if_bit(0), qc.if_bit(1):
        pass
    bad = QuantumCircuit(2, 2)
    bad.measure(0, 0)
    with bad.if_bit(0):
        bad.cx(0, 1)
    with pytest.raises(CompileError) as e:
        lower_conditions(bad.to_ir())
    assert e.value.code == "COMP-E020"


@pytest.mark.parametrize("value", [0, 1])
def test_spec_eng_016_if_bit_runs_on_fbqc_and_t3(value: int) -> None:
    qc = _teleport_like(value)
    ideal = ideal_distribution(qc.to_ir())
    p0 = math.sin(0.5) ** 2  # P(c0 = 1)
    assert sum(v for k, v in ideal.items() if k[0] == "1") == pytest.approx(p0)
    vb = p2_backend("ideal", seed=4)
    res = vb.run(vb.compile(qc, CompileOptions(multiplexing=4)), 600, seed=2).result()
    probs = res.probabilities()
    tvd = 0.5 * sum(abs(probs.get(k, 0.0) - ideal.get(k, 0.0)) for k in set(probs) | set(ideal))
    assert tvd < 0.08, (probs, ideal)
    t3 = T3Engine(np.random.default_rng(3)).run(qc.to_ir(), 4000)
    keys = ["".join(str(int(b)) for b in row) for row in t3.bits]
    counts = {k: keys.count(k) for k in set(keys)}
    tot = len(keys)
    tvd3 = 0.5 * sum(abs(counts.get(k, 0) / tot - ideal.get(k, 0.0)) for k in set(counts) | set(ideal))
    assert tvd3 < 0.04
