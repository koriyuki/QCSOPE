"""理想參考：電路么正矩陣、理想輸出分布與理想 instrument（spec §9.3 MUST 測試 (1)）。

Ideal references: circuit unitaries, ideal output distributions and ideal instruments. This is the
only legitimate use of ideal gate matrices (spec §9.3, §24.1 Test B).
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray

from qcsope.frontend.ir import LogicalIR
from qcsope.gatedefs import gate_matrix

__all__ = [
    "basis_state",
    "circuit_unitary",
    "ideal_distribution",
    "ideal_measurement_effects",
    "ideal_output_state",
]

ComplexMatrix = NDArray[np.complex128]

_TWO_QUBIT: dict[str, ComplexMatrix] = {
    "cx": np.array([[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 0, 1], [0, 0, 1, 0]], dtype=np.complex128),
    "cz": np.diag([1, 1, 1, -1]).astype(np.complex128),
    "swap": np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, 1, 0, 0], [0, 0, 0, 1]], dtype=np.complex128),
}


def _embed(op: ComplexMatrix, qubits: tuple[int, ...], n: int) -> ComplexMatrix:
    """把作用在 qubits 上的矩陣嵌入 n qubit（qubit 0 為最高位）/ embed (qubit 0 = most significant)."""
    k = len(qubits)
    full = np.zeros((2**n, 2**n), dtype=np.complex128)
    for col in range(2**n):
        bits = [(col >> (n - 1 - q)) & 1 for q in range(n)]
        sub_in = 0
        for q in qubits:
            sub_in = (sub_in << 1) | bits[q]
        for sub_out in range(2**k):
            amp = op[sub_out, sub_in]
            if amp == 0:
                continue
            out_bits = list(bits)
            for j, q in enumerate(qubits):
                out_bits[q] = (sub_out >> (k - 1 - j)) & 1
            row = 0
            for q in range(n):
                row = (row << 1) | out_bits[q]
            full[row, col] += amp
    return full


def circuit_unitary(ir: LogicalIR) -> ComplexMatrix:
    """量測與 barrier 之外所有閘的乘積（qubit 0 為最高位）/ product of all gates (qubit 0 = MSB)."""
    n = ir.n_qubits
    u = np.eye(2**n, dtype=np.complex128)
    for op in ir.ops:
        if op.name in ("measure", "barrier", "reset"):
            continue
        g = _TWO_QUBIT[op.name] if op.name in _TWO_QUBIT else gate_matrix(op.name, op.params)
        u = _embed(g, op.qubits, n) @ u
    return u


def basis_state(bits: str) -> NDArray[np.complex128]:
    """計算基底態 |bits⟩ / computational basis state."""
    v = np.zeros(2 ** len(bits), dtype=np.complex128)
    v[int(bits, 2)] = 1.0
    return v


def ideal_output_state(ir: LogicalIR) -> NDArray[np.complex128]:
    """U|0…0⟩."""
    out: NDArray[np.complex128] = circuit_unitary(ir) @ basis_state("0" * ir.n_qubits)
    return out


def ideal_distribution(ir: LogicalIR) -> dict[str, float]:
    """量測位元串的理想分布（clbit 0 在左）/ ideal bitstring distribution (clbit 0 on the left)."""
    psi = ideal_output_state(ir)
    meas = [(op.qubits[0], op.clbits[0]) for op in ir.ops if op.name == "measure"]
    out: dict[str, float] = {}
    n = ir.n_qubits
    for idx, amp in enumerate(psi):
        p = float(abs(amp) ** 2)
        if p < 1e-15:
            continue
        qbits = [(idx >> (n - 1 - q)) & 1 for q in range(n)]
        cl = ["0"] * ir.n_clbits
        for q, c in meas:
            cl[c] = str(qbits[q])
        key = "".join(cl)
        out[key] = out.get(key, 0.0) + p
    return out


def ideal_measurement_effects(theta: float, phi: float) -> dict[str, ComplexMatrix]:
    """在 Bloch 方向 (θ, φ) 的理想投影量測：E_0 = |ψ⟩⟨ψ|、E_1 = I − E_0、erasure 與 invalid 為 0。
    Ideal projective measurement along Bloch direction (θ, φ); erasure and invalid effects vanish."""
    psi = np.array([math.cos(theta / 2), np.exp(1j * phi) * math.sin(theta / 2)], dtype=np.complex128)
    e0 = np.outer(psi, psi.conj())
    zero = np.zeros((2, 2), dtype=np.complex128)
    return {"0": e0, "1": np.eye(2, dtype=np.complex128) - e0, "erased": zero, "invalid": zero.copy()}
