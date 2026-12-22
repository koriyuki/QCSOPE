"""T3 引擎、Pauli 通道與 Clifford + T 降階的單元測試 / unit tests of the T3 engine, Pauli channels and
the Clifford + T lowering."""

from __future__ import annotations

import math

import numpy as np
import pytest
from fbqc_helpers import bell, ghz3, random_circuit

from qcsope.engines.t3 import PauliChannel
from qcsope.engines.t3.engine import T3Engine
from qcsope.frontend import QuantumCircuit
from qcsope.frontend.ir import LogicalOp
from qcsope.logical import lower_ir, op_cost, synthesis_t_count
from qcsope.validation.ideal import ideal_distribution


def _empirical(bits: np.ndarray) -> dict[str, float]:
    keys, counts = np.unique(["".join(map(str, b)) for b in bits], return_counts=True)
    return {str(k): float(c) / bits.shape[0] for k, c in zip(keys, counts, strict=True)}


def _within_5sigma(emp: dict[str, float], ideal: dict[str, float], n: int) -> None:
    for k in set(emp) | set(ideal):
        p = ideal.get(k, 0.0)
        sigma = math.sqrt(max(p * (1 - p), 1.0 / n) / n)
        assert abs(emp.get(k, 0.0) - p) <= 5 * sigma, (k, emp.get(k, 0.0), p)


# ------------------------------------------------------------------------------- Pauli channels
def test_pauli_channel_algebra() -> None:
    c = PauliChannel.from_xyz(0.01, 0.02, 0.03)
    assert np.allclose(c.power(3).probs, c.then(c).then(c).probs)
    assert np.allclose(c.power(0.5).power(2).probs, c.probs, atol=1e-12)
    assert np.allclose(PauliChannel.from_eigenvalues(1, c.eigenvalues()).probs, c.probs)
    # X 後接 X = I；X 後接 Z = Y（忽略相位）/ X·X = I, X·Z = Y up to phase
    x = PauliChannel.from_xyz(1.0, 0.0, 0.0)
    z = PauliChannel.from_xyz(0.0, 0.0, 1.0)
    assert x.then(x).probability("I") == pytest.approx(1.0)
    assert x.then(z).probability("Y") == pytest.approx(1.0)
    two = c.tensor(PauliChannel.from_xyz(0.1, 0.0, 0.0))
    assert np.allclose(two.marginal(0).probs, c.probs)
    assert two.marginal(1).probability("X") == pytest.approx(0.1)
    e = PauliChannel.from_errors(2, {"IX": 0.1, "ZI": 0.2})
    assert e.probability("II") == pytest.approx(0.7)
    assert c.conjugate_h().probability("X") == pytest.approx(0.03)
    with pytest.raises(ValueError, match="sum to 1"):
        PauliChannel(1, np.array([0.5, 0.1, 0.0, 0.0]))


def test_pauli_channel_sampling_matches_probabilities() -> None:
    c = PauliChannel.from_errors(2, {"XI": 0.1, "IZ": 0.2, "YY": 0.05})
    dg = c.sample(np.random.default_rng(3), 40000)
    label = ["".join("IXYZ"[d] for d in row) for row in dg]
    for k, p in (("XI", 0.1), ("IZ", 0.2), ("YY", 0.05), ("II", 0.65)):
        f = label.count(k) / len(label)
        assert abs(f - p) < 5 * math.sqrt(p * (1 - p) / len(label))


# ------------------------------------------------------------------------------- engine
@pytest.mark.parametrize("make", [bell, ghz3])
def test_t3_noiseless_matches_ideal(make: object) -> None:
    ir = make().to_ir()  # type: ignore[operator]
    run = T3Engine(np.random.default_rng(1)).run(ir, 4000)
    _within_5sigma(_empirical(run.bits), ideal_distribution(ir), 4000)


def test_t3_feedforward_and_reset() -> None:
    """中途量測、rz_if 與 reset 與 validation 的分支模擬一致 / mid-circuit measurement, rz_if, reset."""
    qc = QuantumCircuit(2, 3, name="ff")
    qc.h(0)
    qc.cx(0, 1)
    qc.measure(0, 0)
    qc.h(1)
    qc.append("rz_if", (1,), (math.pi,), (0,))
    qc.h(1)
    qc.measure(1, 1)
    qc.append("reset", (0,))
    qc.h(0)
    qc.measure(0, 2)
    ir = qc.to_ir()
    run = T3Engine(np.random.default_rng(2)).run(ir, 4000)
    emp = _empirical(run.bits)
    assert all(
        k[1] == "0" for k in emp
    )  # 古典修正把 q1 帶回 |0⟩ / the classical correction returns q1 to |0⟩
    assert abs(sum(v for k, v in emp.items() if k[2] == "1") - 0.5) < 5 * math.sqrt(0.25 / 4000)


def test_t3_x_error_channel_flips_measurement() -> None:
    qc = QuantumCircuit(1, 1)
    qc.measure(0, 0)
    ch = PauliChannel.from_xyz(0.2, 0.0, 0.0)
    run = T3Engine(np.random.default_rng(4)).run(qc.to_ir(), 20000, lambda i, op: [((0,), ch)])
    assert abs(run.bits.mean() - 0.2) < 5 * math.sqrt(0.16 / 20000)


# ------------------------------------------------------------------------------- lowering
@pytest.mark.parametrize("seed", range(6))
def test_lowering_preserves_the_ideal_distribution(seed: int) -> None:
    rng = np.random.default_rng(seed)
    qc = random_circuit(rng, 3, 14, measure=True)
    ir = qc.to_ir()
    low, origin = lower_ir(ir)
    assert len(origin) == len(low.ops)
    allowed = {"h", "s", "sdg", "t", "tdg", "x", "y", "z", "rz", "cx", "measure", "reset", "barrier", "rz_if"}
    assert {op.name for op in low.ops} <= allowed
    a, b = ideal_distribution(ir), ideal_distribution(low)
    for k in set(a) | set(b):
        assert a.get(k, 0.0) == pytest.approx(b.get(k, 0.0), abs=1e-9)


def test_op_cost_classifies_rotations() -> None:
    def rz(theta: float) -> LogicalOp:
        return LogicalOp("rz", (0,), (theta,))

    assert op_cost(rz(math.pi / 4)).key == "t"
    assert op_cost(rz(3 * math.pi / 4)).s_count == 1
    assert op_cost(rz(math.pi / 2)).key == "s"
    assert op_cost(rz(math.pi)).key == "pauli"
    c = op_cost(rz(0.3), 1e-4)
    assert c.key == "rz_synth"
    assert c.t_count == synthesis_t_count(1e-4) == 40


def test_t3_single_qubit_fold_matches_gate_by_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """合併單 qubit 區段與逐門模擬抽到相同的錯誤並給出相同的位元 / folding single-qubit runs draws the
    same errors and yields the same bits as gate-by-gate simulation."""
    import qcsope.engines.t3.engine as eng

    rng = np.random.default_rng(11)
    qc = QuantumCircuit(3, 3)
    for _ in range(40):
        q = int(rng.integers(3))
        g = ("h", "t", "s", "x", "tdg", "sdg")[int(rng.integers(6))]
        qc.append(g, (q,))
        if rng.random() < 0.15:
            qc.cx(q, (q + 1) % 3)
    qc.measure_all()
    ir = qc.to_ir()
    one = PauliChannel.from_xyz(0.02, 0.01, 0.03)
    two = PauliChannel.of(2, np.r_[0.9, np.full(15, 0.1 / 15)])

    def noise(i: int, op: LogicalOp) -> list[tuple[tuple[int, ...], PauliChannel]]:
        del i
        if len(op.qubits) == 2:
            return [(tuple(op.qubits), two)]
        return [((k,), one) for k in range(3)]

    folded = T3Engine(np.random.default_rng(5)).run(ir, 300, noise)
    monkeypatch.setattr(eng, "_FOLD_BLOCK", 0)  # block = 1：每段只有一個操作 / one op per run
    plain = T3Engine(np.random.default_rng(5)).run(ir, 300, noise)
    assert np.array_equal(folded.error_events, plain.error_events)
    assert np.array_equal(folded.bits, plain.bits)
