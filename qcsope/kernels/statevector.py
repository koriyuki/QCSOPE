"""狀態向量 kernel（spec §8.6）：單／雙 qubit 算符與單 qubit 投影量測。

State-vector kernels (spec §8.6): one- and two-qubit operators and a single-qubit projective step.

位元順序：qubit q 是 ``psi.reshape((2,) * n)`` 的第 q 軸，也就是索引的第 n−1−q 個位元（qubit 0 最高位）。
Bit order: qubit q is axis q of ``psi.reshape((2,) * n)``, i.e. bit n−1−q of the index (qubit 0 most
significant). 純函式：回傳新陣列，不修改輸入 / pure: inputs are never modified.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

__all__ = ["sv_apply_1q", "sv_apply_2q", "sv_measure_project"]

C128 = NDArray[np.complex128]


def _n_qubits(psi: C128) -> int:
    size = int(psi.shape[0])
    n = size.bit_length() - 1
    if psi.ndim != 1 or size < 2 or (1 << n) != size:
        raise ValueError("psi must be c128[2^n] with n ≥ 1 / psi 必須是長度 2^n 的向量")
    return n


def _operator(k: C128, d: int) -> C128:
    """d×d 的算符 / a d×d operator."""
    a = np.asarray(k, dtype=np.complex128)
    if a.size != d * d:
        raise ValueError(f"operator must be c128[{d}, {d}], got {a.shape} / 算符須為 {d}×{d}")
    return a.reshape(d, d)


def sv_apply_1q(psi: C128, q: int, k: C128) -> C128:
    """ψ' = (K)_q ψ，K 為任意 2×2（不必是么正）/ apply an arbitrary 2×2 operator on qubit q."""
    psi = np.asarray(psi, dtype=np.complex128)
    n = _n_qubits(psi)
    q = int(q)
    if not 0 <= q < n:
        raise ValueError("qubit index out of range / qubit 索引超出範圍")
    k = _operator(k, 2)
    t = psi.reshape(1 << q, 2, 1 << (n - 1 - q))
    out = np.einsum("ab,ibj->iaj", k, t)
    return np.ascontiguousarray(out.reshape(-1), dtype=np.complex128)


def sv_apply_2q(psi: C128, q0: int, q1: int, k: C128) -> C128:
    """ψ' = (K)_{q0 q1} ψ；K 的基底為 |b_{q0} b_{q1}⟩（q0 為高位）/ K acts on |b_q0 b_q1⟩ with q0 the high bit."""
    psi = np.asarray(psi, dtype=np.complex128)
    n = _n_qubits(psi)
    q0, q1 = int(q0), int(q1)
    if not (0 <= q0 < n and 0 <= q1 < n) or q0 == q1:
        raise ValueError("need two distinct qubits in range / 需要兩個不同且有效的 qubit")
    k4 = _operator(k, 4).reshape(2, 2, 2, 2)
    t = psi.reshape((2,) * n)
    out = np.tensordot(k4, t, axes=([2, 3], [q0, q1]))  # 新軸 (a, b) 在前 / new axes first
    out = np.moveaxis(out, (0, 1), (q0, q1))
    return np.ascontiguousarray(out.reshape(-1), dtype=np.complex128)


#: 秩 1 判定的相對容差 / relative tolerance of the rank-1 check
_RANK_TOL = 1e-12


def sv_measure_project(psi: C128, q: int, p: C128) -> tuple[C128, float]:
    """以秩 1 的量測算符 K（2×2）作用在 qubit q 並移除該 qubit；回傳 (正規化後的 ψ', 機率)。

    Apply a rank-1 measurement operator K (2×2) on qubit q and remove that qubit; returns the
    normalized remaining state and the probability ‖(K ⊗ I) ψ‖². K = s·|u⟩⟨v| 作用後 qubit q 處於 |u⟩，
    剩餘態為 w·ψ，其中 w = u†K（取 K 範數最大的行定義 u）；因此投影算符 |0⟩⟨0|、|1⟩⟨1|、|±⟩⟨±| 與
    Kraus 算符 [[0, 1], [0, 0]] 都正確 / after K = s|u⟩⟨v| qubit q is in |u⟩ and the rest is w·ψ with
    w = u†K (u from K's largest column), so projectors |0⟩⟨0|, |1⟩⟨1|, |±⟩⟨±| and Kraus operators
    such as [[0, 1], [0, 0]] are all handled (EDR DEF-PHYS-010.5). 機率為 0 時回傳零向量 / a
    zero-probability branch returns zeros. n = 1 時回傳長度 1 的向量 / for n = 1 the result has length 1.

    Raises:
        ValueError: qubit 越界，或 K 的秩為 2（移除 qubit 不唯一）/ qubit out of range, or K has rank 2
            (removing the qubit is not well defined).
    """
    psi = np.asarray(psi, dtype=np.complex128)
    n = _n_qubits(psi)
    q = int(q)
    if not 0 <= q < n:
        raise ValueError("qubit index out of range / qubit 索引超出範圍")
    k = _operator(p, 2)
    w = _rank1_row(k)
    t = psi.reshape(1 << q, 2, 1 << (n - 1 - q))
    out = (w[0] * t[:, 0, :] + w[1] * t[:, 1, :]).reshape(-1)
    prob = float(np.vdot(out, out).real)
    out = out / np.sqrt(prob) if prob > 0.0 else np.zeros_like(out)
    return np.ascontiguousarray(out, dtype=np.complex128), prob


def _rank1_row(k: C128) -> C128:
    """秩 1 的 K = |c⟩⟨r| 的列向量 w = u†K（u = K 範數最大的行的單位向量）/ the row w = u†K."""
    c0 = abs(k[0, 0]) ** 2 + abs(k[1, 0]) ** 2
    c1 = abs(k[0, 1]) ** 2 + abs(k[1, 1]) ** 2
    nrm2 = c0 + c1
    if nrm2 == 0.0:
        return np.zeros(2, dtype=np.complex128)
    if abs(k[0, 0] * k[1, 1] - k[0, 1] * k[1, 0]) > _RANK_TOL * nrm2:
        raise ValueError(
            "measurement operator must have rank 1 / 量測算符的秩必須為 1（秩 2 時移除 qubit 不唯一）"
        )
    col = k[:, 0] if c0 >= c1 else k[:, 1]
    u = col / np.sqrt(max(c0, c1))
    return np.asarray(u.conj() @ k, dtype=np.complex128)
