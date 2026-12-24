"""理想參考：電路么正矩陣、理想輸出分布與理想 instrument（spec §9.3 MUST 測試 (1)）。

Ideal references: circuit unitaries, ideal output distributions and ideal instruments. This is the
only legitimate use of ideal gate matrices (spec §9.3, §24.1 Test B).
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray

from qcsope.frontend.conditions import has_conditions, lower_conditions
from qcsope.frontend.ir import LogicalIR
from qcsope.frontend.prepare import with_measurements
from qcsope.gatedefs import gate_matrix

__all__ = [
    "basis_state",
    "bell_state",
    "circuit_unitary",
    "ghz_state",
    "ideal_bell_measurement_effects",
    "ideal_cz",
    "ideal_distribution",
    "ideal_measurement_effects",
    "ideal_mzi_unitary",
    "ideal_output_state",
    "ideal_type_ii_fusion_effects",
]

ComplexMatrix = NDArray[np.complex128]

_TWO_QUBIT: dict[str, ComplexMatrix] = {
    "cx": np.array([[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 0, 1], [0, 0, 1, 0]], dtype=np.complex128),
    "cz": np.diag([1, 1, 1, -1]).astype(np.complex128),
    "swap": np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, 1, 0, 0], [0, 0, 0, 1]], dtype=np.complex128),
}


def _three_qubit() -> dict[str, ComplexMatrix]:
    ccx = np.eye(8, dtype=np.complex128)
    ccx[[6, 7]] = ccx[[7, 6]]
    cswap = np.eye(8, dtype=np.complex128)
    cswap[[5, 6]] = cswap[[6, 5]]
    return {"ccx": ccx, "ccz": np.diag([1, 1, 1, 1, 1, 1, 1, -1]).astype(np.complex128), "cswap": cswap}


_TWO_QUBIT.update(_three_qubit())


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
    if has_conditions(ir):
        raise ValueError("conditioned ops have no single unitary / 含古典條件的電路沒有單一么正矩陣")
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


def _branching_distribution(ir: LogicalIR) -> dict[str, float]:
    """含中途量測與古典控制（``rz_if``）的電路：逐一分支的態向量模擬。
    Circuits with mid-circuit measurements and classical control (``rz_if``): branch-by-branch
    state-vector simulation."""
    n = ir.n_qubits
    psi0 = basis_state("0" * n)
    branches: list[tuple[float, NDArray[np.complex128], dict[int, int]]] = [(1.0, psi0, {})]
    for op in ir.ops:
        if op.name in ("barrier",):
            continue
        nxt: list[tuple[float, NDArray[np.complex128], dict[int, int]]] = []
        for p, psi, bits in branches:
            if op.name == "measure":
                (q,) = op.qubits
                c = op.clbits[0] if op.clbits else q
                idx = np.arange(2**n)
                one = ((idx >> (n - 1 - q)) & 1).astype(bool)
                for b, mask in ((0, ~one), (1, one)):
                    pb = float(np.sum(np.abs(psi[mask]) ** 2))
                    if pb < 1e-15:
                        continue
                    v = np.where(mask, psi, 0).astype(np.complex128) / math.sqrt(pb)
                    nxt.append((p * pb, v, {**bits, c: b}))
                continue
            if op.name == "reset":
                # 量測後丟棄結果，|1⟩ 分支再翻回 |0⟩ / measure, discard, flip the |1⟩ branch back
                (q,) = op.qubits
                idx = np.arange(2**n)
                one = ((idx >> (n - 1 - q)) & 1).astype(bool)
                flip = _embed(gate_matrix("x", ()), (q,), n)
                for b, mask in ((0, ~one), (1, one)):
                    pb = float(np.sum(np.abs(psi[mask]) ** 2))
                    if pb < 1e-15:
                        continue
                    v = np.where(mask, psi, 0).astype(np.complex128) / math.sqrt(pb)
                    nxt.append((p * pb, flip @ v if b else v, bits))
                continue
            if op.name == "rz_if":
                if op.clbits[0] not in bits:
                    raise ValueError(f"rz_if 讀取尚未量測的 clbit {op.clbits[0]} / unmeasured clbit")
                theta = op.params[0] * bits[op.clbits[0]]
                g = gate_matrix("rz", (theta,))
            elif op.name in _TWO_QUBIT:
                g = _TWO_QUBIT[op.name]
            else:
                g = gate_matrix(op.name, op.params)
            nxt.append((p, _embed(g, op.qubits, n) @ psi, bits))
        branches = nxt
    out: dict[str, float] = {}
    for p, _psi, bits in branches:
        key = "".join(str(bits.get(c, 0)) for c in range(ir.n_clbits))
        out[key] = out.get(key, 0.0) + p
    return out


def ideal_distribution(ir: LogicalIR) -> dict[str, float]:
    """量測位元串的理想分布（clbit 0 在左）/ ideal bitstring distribution (clbit 0 on the left).

    含 ``rz_if`` 或量測後仍有操作的電路以分支模擬 / circuits with ``rz_if`` or operations after a
    measurement are simulated branch by branch. 沒有量測的電路與編譯器相同，視為末端量測所有 qubit / as in
    the compiler, a circuit without measurements is measured on every qubit at the end."""
    ir = with_measurements(lower_conditions(ir))
    measured: set[int] = set()
    for op in ir.ops:
        if op.name == "rz_if" or any(q in measured for q in op.qubits if op.name != "barrier"):
            return _branching_distribution(ir)
        if op.name == "measure":
            measured.add(op.qubits[0])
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


def ideal_mzi_unitary(phi_int: float, phi_ext: float) -> ComplexMatrix:
    """理想 MZI（兩個 50:50 耦合器 B = [[1, i], [i, 1]]/√2）：diag(e^{iφ_ext}, 1)·B·diag(e^{iφ_int}, 1)·B。
    Ideal MZI with two 50:50 couplers: diag(e^{iφ_ext}, 1)·B·diag(e^{iφ_int}, 1)·B."""
    b = np.array([[1, 1j], [1j, 1]], dtype=np.complex128) / math.sqrt(2.0)
    out: ComplexMatrix = (
        np.diag([np.exp(1j * phi_ext), 1.0]) @ b @ np.diag([np.exp(1j * phi_int), 1.0]) @ b
    ).astype(np.complex128)
    return out


def bell_state(xx: int, zz: int) -> NDArray[np.complex128]:
    """Bell 態：XX = (−1)^xx、ZZ = (−1)^zz（Φ± 為 zz = 0、Ψ± 為 zz = 1）/ Bell state by stabilizer bits."""
    s = 2**-0.5
    sign = -1.0 if xx else 1.0
    if zz == 0:
        return np.array([s, 0, 0, sign * s], dtype=np.complex128)
    return np.array([0, s, sign * s, 0], dtype=np.complex128)


def ghz_state(n: int) -> NDArray[np.complex128]:
    """(|0…0⟩ + |1…1⟩)/√2."""
    v = np.zeros(2**n, dtype=np.complex128)
    v[0] = v[-1] = 2**-0.5
    return v


def ideal_cz() -> ComplexMatrix:
    """diag(1, 1, 1, −1)."""
    return _TWO_QUBIT["cz"].copy()


def ideal_bell_measurement_effects(weights: dict[tuple[int, int], float]) -> dict[str, ComplexMatrix]:
    """部分 Bell 量測：outcome ``success_xx{a}_zz{b}`` 的 effect = w_ab |B_ab⟩⟨B_ab|。
    Partial Bell measurement: each success effect is w_ab times the Bell projector."""
    return {
        f"success_xx{a}_zz{b}": w * np.outer(bell_state(a, b), bell_state(a, b).conj())
        for (a, b), w in weights.items()
    }


def ideal_type_ii_fusion_effects() -> dict[str, ComplexMatrix]:
    """理想 type-II fusion：成功時投影到 Φ±；失敗時測得 Z_A、Z_B（|01⟩ 或 |10⟩）。
    Ideal type-II fusion: success projects onto Φ±, failure measures Z_A and Z_B."""
    out = ideal_bell_measurement_effects({(0, 0): 1.0, (1, 0): 1.0})
    for a, b in ((0, 1), (1, 0)):
        v = basis_state(f"{a}{b}")
        out[f"fail_z{a}{b}"] = np.outer(v, v.conj())
    return out
