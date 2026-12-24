"""Grover 搜尋電路（spec §16，CP9）。

Grover search circuits (spec §16, CP9).

電路只用邏輯閘（h、x、cz / ccz）；編譯器把它們分解成裝置的原生操作。成功機率的理論值
sin²((2k + 1)θ)，sin θ = 1/√N，只在 ``theoretical_success`` 中以純數學計算，不使用閘矩陣。
The circuit uses logical gates only (h, x, cz / ccz); the compiler lowers them to native operations.
The theoretical success sin²((2k + 1)θ), sin θ = 1/√N, is pure arithmetic in ``theoretical_success``
and uses no gate matrices.
"""

from __future__ import annotations

import math

from qcsope.frontend import QuantumCircuit

__all__ = ["grover", "grover_circuit", "optimal_iterations", "theoretical_success"]


def optimal_iterations(n_qubits: int) -> int:
    """最佳迭代次數 ⌊π/(4θ)⌋（θ = asin(2^(−n/2))）/ optimal number of iterations."""
    theta = math.asin(2.0 ** (-n_qubits / 2))
    return max(1, math.floor(math.pi / (4 * theta)))


def _iterations(n_qubits: int, iterations: int | None) -> int:
    """迭代次數（預設為最佳值），必須是非負整數 / the number of iterations, a non-negative integer."""
    if iterations is None:
        return optimal_iterations(n_qubits)
    k = int(iterations)
    if k != iterations or k < 0:
        raise ValueError(
            f"iterations 必須是非負整數 / iterations must be a non-negative integer, got {iterations!r}"
        )
    return k


def theoretical_success(n_qubits: int, iterations: int | None = None) -> float:
    """單一標記值的理想成功機率 sin²((2k + 1)θ) / ideal success probability for one marked value."""
    k = _iterations(n_qubits, iterations)
    theta = math.asin(2.0 ** (-n_qubits / 2))
    return math.sin((2 * k + 1) * theta) ** 2


def _mcz(qc: QuantumCircuit, n: int) -> None:
    if n == 2:
        qc.cz(0, 1)
    elif n == 3:
        qc.ccz(0, 1, 2)
    else:  # pragma: no cover - 由 grover() 的檢查擋下 / rejected by grover()
        raise ValueError(n)


def grover(n_qubits: int, marked: str, iterations: int | None = None) -> QuantumCircuit:
    """n = 2 或 3 的 Grover 電路 / Grover circuit for n = 2 or 3.

    Args:
        marked: 標記的位元串，第 i 個字元是 qubit i（也是 clbit i，與 ``Result.counts`` 的鍵相同）/
            the marked bitstring; character i is qubit i (and clbit i, as in ``Result.counts`` keys).
        iterations: 迭代次數；預設為最佳值（n = 2 → 1，n = 3 → 2）/ defaults to the optimum.
    Raises:
        ValueError: n 不是 2 或 3，marked 不合法，或 iterations 不是非負整數 / unsupported n, invalid marked
            string, or iterations not a non-negative integer.
    """
    if n_qubits not in (2, 3):
        raise ValueError("目前只支援 2 或 3 qubit（需要 cz / ccz）/ only 2 or 3 qubits are supported")
    if len(marked) != n_qubits or set(marked) - {"0", "1"}:
        raise ValueError(f"marked 必須是長度 {n_qubits} 的位元串 / marked must be a {n_qubits}-bit string")
    k = _iterations(n_qubits, iterations)
    qc = QuantumCircuit(n_qubits, n_qubits, name=f"grover{n_qubits}_{marked}")
    zeros = [q for q in range(n_qubits) if marked[q] == "0"]
    for q in range(n_qubits):
        qc.h(q)
    for _ in range(k):
        # oracle：把標記態的相位翻轉 / phase-flip the marked state
        for q in zeros:
            qc.x(q)
        _mcz(qc, n_qubits)
        for q in zeros:
            qc.x(q)
        # diffusion：2|s⟩⟨s| − I（差一個全域相位）/ up to a global phase
        for q in range(n_qubits):
            qc.h(q)
            qc.x(q)
        _mcz(qc, n_qubits)
        for q in range(n_qubits):
            qc.x(q)
            qc.h(q)
    for q in range(n_qubits):
        qc.measure(q, q)
    return qc


def grover_circuit(n_qubits: int, marked: int, iterations: int | None = None) -> QuantumCircuit:
    """spec §16.1 的介面：``marked`` 為整數，位元 i 是 qubit i / spec §16.1 signature with an integer
    ``marked`` whose bit i is qubit i (``marked = Σ b_i 2^i``).

    Raises:
        ValueError: ``marked`` 超出範圍 / ``marked`` out of range.
    """
    if not 0 <= int(marked) < 2**n_qubits:
        raise ValueError(f"marked 必須在 [0, {2**n_qubits}) / marked must be in [0, {2**n_qubits})")
    return grover(n_qubits, "".join(str((int(marked) >> i) & 1) for i in range(n_qubits)), iterations)
