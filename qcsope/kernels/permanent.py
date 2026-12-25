"""永久式 kernel：Glynn（Gray code，O(n 2^n)）與 Ryser 交叉驗證（spec §8.1）。

Permanent kernels: Glynn with Gray-code ordering, O(n 2^n), cross-checked against Ryser.

純函式、只吃 complex128 陣列、不配置隨機數（spec §23.5）。n = 0 時回傳 1。
Pure functions over complex128 arrays (spec §23.5); n = 0 returns 1.
"""

from __future__ import annotations

import itertools
from functools import cache

import numpy as np
from numpy.typing import NDArray

__all__ = ["permanent_glynn", "permanent_glynn_batch", "permanent_ryser"]

_VECTOR_MAX_N = 12  # 以下以 δ 矩陣向量化 / up to this size the δ matrix is vectorized
MAX_PERMANENT_N = (
    62  # 2^n 項的和以 64 位元計數（C++ 後端相同）/ the 2^n terms are counted in 64 bits, as in C++
)


def _check_square(shape: tuple[int, ...]) -> int:
    """永久式的方陣形狀與大小；回傳 n / the square shape and size of a permanent; returns n."""
    if len(shape) != 2 or shape[0] != shape[1]:
        raise ValueError("permanent needs a square matrix / 永久式需要方陣")
    if shape[0] > MAX_PERMANENT_N:
        raise ValueError(f"permanent supports n <= {MAX_PERMANENT_N} / 永久式只支援 n <= {MAX_PERMANENT_N}")
    return shape[0]


@cache
def _glynn_deltas(n: int) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """所有 δ（δ_1 = +1）與其符號 Π δ_k / all δ vectors (δ_1 = +1) and their signs."""
    k = np.arange(2 ** (n - 1), dtype=np.int64)
    bits = (k[:, None] >> np.arange(n - 1)[None, :]) & 1
    delta = np.ones((k.size, n))
    delta[:, 1:] = 1.0 - 2.0 * bits
    sign = np.prod(delta, axis=1)
    delta.setflags(write=False)
    sign.setflags(write=False)
    return delta, sign


def permanent_glynn(a: NDArray[np.complex128]) -> complex:
    """Glynn 公式：perm(A) = 2^{1−n} Σ_δ (Π_k δ_k) Π_j Σ_i δ_i a_ij，δ_1 = +1，Gray code 走訪。
    Glynn formula with δ_1 = +1 and Gray-code ordering."""
    a = np.asarray(a, dtype=np.complex128)
    n = _check_square(a.shape)
    if n == 0:
        return 1.0 + 0j
    if n == 1:
        return complex(a[0, 0])
    if n == 2:
        return complex(a[0, 0] * a[1, 1] + a[0, 1] * a[1, 0])
    if n <= _VECTOR_MAX_N:
        # 與 Gray code 走訪相同的和，一次以矩陣乘法求出 / same sum as the Gray-code walk, as one product
        delta, sign = _glynn_deltas(n)
        return complex(np.dot(sign, np.prod(delta @ a, axis=1)) / 2 ** (n - 1))
    row_sum = a.sum(axis=0)  # δ = (+1, …, +1)
    sgn = 1.0
    dvec = np.ones(n)
    total = complex(np.prod(row_sum))
    gray_prev = 0
    for k in range(1, 2 ** (n - 1)):
        gray = k ^ (k >> 1)
        j = (gray ^ gray_prev).bit_length()  # 翻轉的位元（1..n−1）/ flipped bit
        gray_prev = gray
        dvec[j] = -dvec[j]
        row_sum = row_sum + 2.0 * dvec[j] * a[j, :]
        sgn = -sgn
        total += sgn * complex(np.prod(row_sum))
    return complex(total / 2 ** (n - 1))


def permanent_glynn_batch(a: NDArray[np.complex128], chunk: int = 16384) -> NDArray[np.complex128]:
    """一批 n×n 矩陣的永久式（Glynn，δ 矩陣向量化）/ permanents of a batch of n×n matrices.

    Args:
        a: 形狀 (N, n, n) / shape (N, n, n).
        chunk: 每次處理的矩陣數（限制記憶體）/ matrices per chunk (bounds memory).
    """
    a = np.asarray(a, dtype=np.complex128)
    if a.ndim != 3 or a.shape[1] != a.shape[2]:
        raise ValueError("batch permanent needs shape (N, n, n) / 需要 (N, n, n)")
    n_mat, n = a.shape[0], _check_square(a.shape[1:])
    if n == 0:
        return np.ones(n_mat, dtype=np.complex128)
    if n == 1:
        return np.asarray(a[:, 0, 0].copy(), dtype=np.complex128)
    if n == 2:
        return np.asarray(a[:, 0, 0] * a[:, 1, 1] + a[:, 0, 1] * a[:, 1, 0], dtype=np.complex128)
    if n > _VECTOR_MAX_N:
        return np.array([permanent_glynn(x) for x in a], dtype=np.complex128)
    delta, sign = _glynn_deltas(n)
    out = np.empty(n_mat, dtype=np.complex128)
    for s0 in range(0, n_mat, chunk):
        blk = a[s0 : s0 + chunk]
        prods = np.prod(np.einsum("dk,bkj->bdj", delta, blk), axis=2)  # (b, D)
        out[s0 : s0 + chunk] = prods @ sign / 2 ** (n - 1)
    return out


def permanent_ryser(a: NDArray[np.complex128]) -> complex:
    """Ryser 公式（參考實作，O(2^n n²)）/ Ryser formula (reference)."""
    a = np.asarray(a, dtype=np.complex128)
    n = _check_square(a.shape)
    if n == 0:
        return 1.0 + 0j
    total = 0j
    for r in range(1, n + 1):
        for cols in itertools.combinations(range(n), r):
            total += (-1) ** r * complex(np.prod(a[:, list(cols)].sum(axis=1)))
    return complex((-1) ** n * total)
