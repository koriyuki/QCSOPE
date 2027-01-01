"""光學 kernel：Sellmeier 色散、有損轉換的么正擴張、Fock 振幅（spec §8.6）。

Optics kernels: Sellmeier dispersion, unitary dilation of a lossy transfer, Fock amplitudes (spec §8.6).
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray

from qcsope.kernels.permanent import MAX_PERMANENT_N, permanent_glynn_batch

__all__ = ["dilate_lossy", "fock_amplitudes", "sellmeier_n"]


def sellmeier_n(
    lam_um: NDArray[np.float64], b: NDArray[np.float64], c: NDArray[np.float64]
) -> NDArray[np.float64]:
    """n(λ) = √(1 + Σ_i B_i λ² / (λ² − C_i))，λ 以 µm、C_i 以 µm² 表示 / λ in µm, C_i in µm².

    n² ≤ 0 時回傳 NaN（呼叫端判斷是否超出擬合範圍）/ NaN where n² ≤ 0 (the caller decides).
    """
    lam = np.asarray(lam_um, dtype=np.float64).reshape(-1)
    if not np.all(lam > 0.0):
        raise ValueError("wavelengths must be > 0 / 波長須 > 0")
    bb = np.asarray(b, dtype=np.float64).reshape(-1)
    cc = np.asarray(c, dtype=np.float64).reshape(-1)
    if bb.shape != cc.shape:
        raise ValueError("B and C must have the same length / B 與 C 長度須相同")
    l2 = lam * lam
    n2 = 1.0 + np.sum(bb[None, :] * l2[:, None] / (l2[:, None] - cc[None, :]), axis=1)
    out: NDArray[np.float64] = np.sqrt(np.where(n2 > 0.0, n2, np.nan))
    return out


#: 視為無損（σ = 1）的 1 − σ² 上限 / largest 1 − σ² treated as lossless (σ = 1).
_UNIT_GAP = 64.0 * float(np.finfo(np.float64).eps)
#: 捨入誤差可使 σ_max 超過 1 的量 / how far rounding may lift σ_max above 1
_GAIN_TOL = 1e-12
#: fock_amplitudes 一次處理的輸出數 / outputs handled at a time by fock_amplitudes
_CHUNK = 8192


def dilate_lossy(s: NDArray[np.complex128]) -> NDArray[np.complex128]:
    """收縮 S（m × m，σ_max ≤ 1）的 Sz.-Nagy 么正擴張 U（2m × 2m）：
    U = [[S, W D W†], [V D V†, −S†]]，S = W Σ V†，D = √(1 − Σ²)。
    Sz.-Nagy unitary dilation of a contraction; built from the SVD so a nearly unitary S still
    gives a unitary U to machine precision. 有增益的 S（σ_max > 1 + 1e-12）不是收縮，拒絕 / an S with gain
    (σ_max > 1 + 1e-12) is no contraction and is refused.
    """
    sq = np.asarray(s, dtype=np.complex128)
    if sq.ndim != 2 or sq.shape[0] != sq.shape[1]:
        raise ValueError("S must be square / S 須為方陣")
    if not np.isfinite(sq).all():
        raise ValueError("S must be finite / S 必須是有限數")
    w, sig, vh = np.linalg.svd(sq)
    if np.any(sig > 1.0 + _GAIN_TOL):
        raise ValueError("S must not amplify (largest singular value > 1) / S 不可有增益（最大奇異值 > 1）")
    sig = np.clip(sig, 0.0, 1.0)
    # √(1 − σ²) 在 σ → 1 時斜率發散：σ 的捨入誤差（不同 LAPACK 實作不同）會放大成 ~√ε 的差異。
    # 1 − σ² ≤ _UNIT_GAP 時取 D = 0：U 的么正誤差只有 D² ≤ _UNIT_GAP，結果在各平台一致。
    # √(1 − σ²) has an infinite slope as σ → 1, so rounding in σ (which differs between LAPACK
    # builds) grows into ~√ε differences. For 1 − σ² ≤ _UNIT_GAP we take D = 0: U's unitarity error
    # is then only D² ≤ _UNIT_GAP, and the result agrees across platforms.
    gap = 1.0 - sig * sig
    d = np.where(gap > _UNIT_GAP, np.sqrt(np.clip(gap, 0.0, None)), 0.0)
    v = vh.conj().T
    top = np.hstack([sq, (w * d) @ w.conj().T])
    bottom = np.hstack([(v * d) @ v.conj().T, -sq.conj().T])
    out: NDArray[np.complex128] = np.vstack([top, bottom]).astype(np.complex128)
    return out


def fock_amplitudes(
    u: NDArray[np.complex128], s: NDArray[np.int64], outs: NDArray[np.int64]
) -> NDArray[np.complex128]:
    """⟨t|U|s⟩ = Perm(U[t, s]) / √(Π s_i! Π t_j!)，對 ``outs`` 的每一列 t（spec §8.1）。
    Amplitude from input occupation s to each output occupation t (column = input mode).

    U[t, s] 取第 j 列 t_j 次、第 i 欄 s_i 次；光子數不同的 t 振幅為 0。
    U[t, s] repeats row j t_j times and column i s_i times; a t with another photon number gives 0.
    """
    uu = np.asarray(u, dtype=np.complex128)
    if uu.ndim != 2 or uu.shape[0] != uu.shape[1]:
        raise ValueError("U must be square / U 須為方陣")
    m = uu.shape[0]
    occ_in = np.asarray(s, dtype=np.int64)
    if occ_in.size != m:
        raise ValueError("s must have M entries / s 須有 M 個元素")
    occ_in = occ_in.reshape(m)
    rows_out = np.asarray(outs, dtype=np.int64)
    if rows_out.ndim != 2 or rows_out.shape[1] != m:
        raise ValueError("outs must be i64[r, M] / outs 須為 i64[r, M]")
    if np.any(occ_in < 0) or np.any(rows_out < 0):
        raise ValueError("occupations must be ≥ 0 / 佔據數須 ≥ 0")
    if int(occ_in.sum()) > MAX_PERMANENT_N:
        raise ValueError(f"at most {MAX_PERMANENT_N} photons / 最多 {MAX_PERMANENT_N} 個光子")
    cols = np.repeat(np.arange(m), occ_in)
    n = cols.size
    fact = np.array([math.factorial(k) for k in range(n + 1)], dtype=np.float64)
    norm_in = float(np.prod(fact[occ_in]))
    out = np.zeros(rows_out.shape[0], dtype=np.complex128)
    same = np.flatnonzero(rows_out.sum(axis=1) == n)
    for at in np.array_split(same, same.size // _CHUNK + 1):
        t = rows_out[at]
        rows = np.repeat(np.tile(np.arange(m), at.size), t.reshape(-1)).reshape(at.size, n)
        norm = norm_in * np.prod(fact[t], axis=1)
        out[at] = permanent_glynn_batch(uu[rows[:, :, None], cols]) / np.sqrt(norm)
    return out
