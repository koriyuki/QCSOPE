"""永久式 kernel：Glynn（向量化，O(n 2^n)）與 Ryser 交叉驗證（spec §8.1）。

Permanent kernels: vectorized Glynn, O(n 2^n), cross-checked against Ryser.

純函式、只吃 complex128 陣列、不配置隨機數（spec §23.5）。n = 0 時回傳 1。
Pure functions over complex128 arrays (spec §23.5); n = 0 returns 1.
"""

from __future__ import annotations

import itertools

import numpy as np
from numpy.typing import NDArray

__all__ = ["permanent_glynn", "permanent_glynn_batch", "permanent_ryser"]

MAX_PERMANENT_N = 62  # 2^n 項的和以 64 位元計數 / the 2^n terms are counted in 64 bits
_MAX_SIGNS = 11  # 一次展開 2^11 組符號，更大的 n 分成幾塊 / 2^11 sign choices at a time; larger n in parts
_BLOCK = 1 << 16  # 一塊的複數個數（1 MB，留在快取內）/ complex numbers per block: 1 MB, inside the cache


def check_square(shape: tuple[int, ...]) -> int:
    """永久式的方陣形狀與大小；回傳 n / the square shape and size of a permanent; returns n."""
    if len(shape) != 2 or shape[0] != shape[1]:
        raise ValueError("permanent needs a square matrix / 永久式需要方陣")
    if shape[0] > MAX_PERMANENT_N:
        raise ValueError(f"permanent supports n <= {MAX_PERMANENT_N} / 永久式只支援 n <= {MAX_PERMANENT_N}")
    return shape[0]


def _signed_sum(base: NDArray[np.complex128], rows: NDArray[np.complex128]) -> NDArray[np.complex128]:
    """Σ_δ (Π_i δ_i) Π_j (base + Σ_i δ_i rows_i)_j，δ_i = ±1；``base`` 為 (n, N)、``rows`` 為 (k, n, N)，N 個矩陣一起算。

    The Glynn sum over the signs δ of ``rows`` (k, n, N) on top of ``base`` (n, N), for N matrices at once.
    每加入一列，已有的列和就複製成 + 與 − 兩半；最後依相反順序把兩半相減 / every row doubles the sums into a plus
    and a minus half; at the end the halves are subtracted in the opposite order.
    """
    if len(rows) > _MAX_SIGNS:
        return _signed_sum(base + rows[0], rows[1:]) - _signed_sum(base - rows[0], rows[1:])
    sums = np.empty((1 << len(rows), *base.shape), dtype=np.complex128)
    sums[0] = base
    for i, row in enumerate(rows):
        half = 1 << i
        np.subtract(sums[:half], row, out=sums[half : 2 * half])
        sums[:half] += row
    prod = np.prod(sums, axis=1)
    while len(prod) > 1:
        half = len(prod) // 2
        prod = prod[:half] - prod[half:]
    out: NDArray[np.complex128] = prod[0]
    return out


def permanent_glynn_batch(a: NDArray[np.complex128]) -> NDArray[np.complex128]:
    """一批矩陣 (N, n, n) 的永久式，Glynn 公式：perm(A) = 2^{1−n} Σ_δ (Π_k δ_k) Π_j Σ_i δ_i a_ij，δ_1 = +1。
    Permanents of a batch of matrices (N, n, n) by Glynn's formula with δ_1 = +1."""
    a = np.asarray(a, dtype=np.complex128)
    if a.ndim != 3 or a.shape[1] != a.shape[2]:
        raise ValueError("batch permanent needs shape (N, n, n) / 需要 (N, n, n)")
    n = check_square(a.shape[1:])
    if n == 0:
        return np.ones(len(a), dtype=np.complex128)
    if n == 2:  # 直接展開，HOM 的零精確為 0 / written out, so that the HOM zero is exactly 0
        return np.asarray(a[:, 0, 0] * a[:, 1, 1] + a[:, 0, 1] * a[:, 1, 0], dtype=np.complex128)
    out = np.empty(len(a), dtype=np.complex128)
    step = (_BLOCK >> min(n - 1, _MAX_SIGNS)) // n + 1
    for i in range(0, len(a), step):
        rows = np.ascontiguousarray(a[i : i + step].transpose(1, 2, 0))
        out[i : i + step] = _signed_sum(rows[0], rows[1:]) / 2 ** (n - 1)
    return out


def permanent_glynn(a: NDArray[np.complex128]) -> complex:
    """Glynn 公式的永久式 / the permanent by Glynn's formula."""
    a = np.asarray(a, dtype=np.complex128)
    check_square(a.shape)
    return complex(permanent_glynn_batch(a[None])[0])


def permanent_ryser(a: NDArray[np.complex128]) -> complex:
    """Ryser 公式（參考實作，O(2^n n²)）/ Ryser formula (reference)."""
    a = np.asarray(a, dtype=np.complex128)
    n = check_square(a.shape)
    if n == 0:
        return 1.0 + 0j
    total = 0j
    for r in range(1, n + 1):
        for cols in itertools.combinations(range(n), r):
            total += (-1) ** r * complex(np.prod(a[:, list(cols)].sum(axis=1)))
    return complex((-1) ** n * total)
