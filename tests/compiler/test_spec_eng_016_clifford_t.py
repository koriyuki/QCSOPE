"""SPEC-ENG-016：P2 的 Clifford+T 目標（spec §10.1「… 或 {Clifford + T}」）。

可精確表示的區塊查表（誤差 0），其他以 Solovay–Kitaev 合成到 ε；整個電路與原電路的距離（差整體相位的
算子範數）不超過回報的誤差上界。驗證層以理想矩陣核對。

SPEC-ENG-016: P2's Clifford+T target. Exactly representable blocks come from the table (zero
error), others are synthesized by Solovay–Kitaev to ε; the whole circuit stays within the reported
bound of the original (operator norm up to a global phase), checked with ideal matrices in the
validation layer.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from fbqc_helpers import grover2, random_circuit

from qcsope.compiler.angles import Rotation
from qcsope.compiler.clifford_t import decompose_clifford_t, synthesize_rotation
from qcsope.errors import CompileError
from qcsope.frontend import QuantumCircuit
from qcsope.validation.ideal import circuit_unitary, ideal_distribution

ALLOWED = {"h", "s", "sdg", "t", "tdg", "x", "y", "z", "cx", "measure", "reset", "barrier"}


def _phase_distance(a: np.ndarray, b: np.ndarray) -> float:
    """min_φ ‖A − e^{iφ}B‖₂：A†B 的本徵相位落在最短弧上，取弧中心 / centre of the shortest arc."""
    lam = np.sort(np.angle(np.linalg.eigvals(a.conj().T @ b)))
    gaps = np.diff(np.concatenate([lam, [lam[0] + 2 * math.pi]]))
    k = int(np.argmax(gaps))
    width = 2 * math.pi - gaps[k]
    return float(2 * math.sin(min(math.pi, width) / 4))


def test_spec_eng_016_exact_circuit_needs_no_synthesis() -> None:
    qc = QuantumCircuit(3, 0)
    qc.h(0)
    qc.t(1)
    qc.ccx(0, 1, 2)
    qc.s(2)
    qc.rz(math.pi / 4, 0)
    qc.cz(0, 2)
    prog = decompose_clifford_t(qc)
    assert {op.name for op in prog.ir.ops} <= ALLOWED
    assert prog.n_synthesized == 0
    assert prog.synthesis_error == 0.0
    assert prog.t_count >= 7  # Toffoli 的 7 個 T 之外還有 t、rz(π/4) / the Toffoli plus t and rz(π/4)
    assert _phase_distance(circuit_unitary(prog.ir), circuit_unitary(qc.to_ir())) < 1e-10


@pytest.mark.parametrize("seed", range(10))
def test_spec_eng_016_random_circuits_within_the_bound(seed: int) -> None:
    rng = np.random.default_rng(1800 + seed)
    qc = random_circuit(rng, int(rng.integers(1, 4)), int(rng.integers(2, 8)))
    eps = 1e-3
    prog = decompose_clifford_t(qc, epsilon=eps)
    assert {op.name for op in prog.ir.ops} <= ALLOWED
    assert prog.synthesis_error <= (prog.n_synthesized + prog.n_exact) * eps
    d = _phase_distance(circuit_unitary(prog.ir), circuit_unitary(qc.to_ir()))
    assert d <= prog.synthesis_error + 1e-9


@pytest.mark.parametrize("eps", [1e-2, 1e-3, 1e-4])
def test_spec_eng_016_synthesized_rotation_meets_epsilon(eps: float) -> None:
    rng = np.random.default_rng(int(-math.log10(eps)))
    for _ in range(5):
        ax = rng.normal(size=3)
        ax /= np.linalg.norm(ax)
        r = Rotation.axis_angle(*ax, float(rng.uniform(0, 2 * math.pi)))
        syn = synthesize_rotation(r, eps)
        assert syn.error <= eps
        assert syn.t_count == sum(g in ("t", "tdg") for g in syn.gates)
    exact = synthesize_rotation(Rotation.axis_angle(0.0, 0.0, 1.0, math.pi / 4), eps)
    assert exact.gates == ("t",)
    assert exact.error == 0.0
    with pytest.raises(ValueError, match="epsilon"):
        synthesize_rotation(Rotation(), 1e-7)


def test_spec_eng_016_clifford_t_keeps_the_distribution() -> None:
    qc = grover2()
    prog = decompose_clifford_t(qc)
    assert prog.n_synthesized == 0  # Grover-2 只需 Clifford+CZ / Grover-2 is Clifford
    assert ideal_distribution(prog.ir) == pytest.approx(ideal_distribution(qc.to_ir()), abs=1e-12)


def test_spec_eng_016_conditions_carry_over() -> None:
    qc = QuantumCircuit(2, 2)
    qc.h(0)
    qc.measure(0, 0)
    with qc.if_bit(0, 1):
        qc.rz(0.3, 1)
    prog = decompose_clifford_t(qc)
    cond = [op for op in prog.ir.ops if op.condition is not None]
    assert cond
    assert all(op.qubits == (1,) and op.condition.clbit == 0 for op in cond)  # type: ignore[union-attr]
    bad = QuantumCircuit(2, 1)
    bad.measure(0, 0)
    with bad.if_bit(0, 1):
        bad.cx(0, 1)
    with pytest.raises(CompileError, match="COMP-E020"):
        decompose_clifford_t(bad)
