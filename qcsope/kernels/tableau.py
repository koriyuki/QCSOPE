"""Stabilizer tableau kernel（Aaronson–Gottesman，spec §8.6）：H、S、CZ 就地更新。

Stabilizer-tableau kernels (Aaronson–Gottesman, spec §8.6): in-place H, S and CZ.

xs、zs：u64[rows, w]，第 q 個 qubit 在字 q // 64 的第 q % 64 位元；r：u64[rows] 相位位元（0/1）。
xs, zs: u64[rows, w], qubit q is bit q % 64 of word q // 64; r: u64[rows] phase bits (0/1).
rows 通常為 2n（destabilizer + stabilizer），可多一列暫存列 / usually 2n rows, optionally a scratch row.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

__all__ = ["tableau_cz", "tableau_h", "tableau_s"]

U64 = NDArray[np.uint64]
_ONE = np.uint64(1)


def _bit(xs: U64, q: int) -> tuple[int, np.uint64]:
    if not 0 <= q < 64 * xs.shape[1]:
        raise IndexError(q)
    return q >> 6, _ONE << np.uint64(q & 63)


def _check(xs: U64, zs: U64, r: U64) -> None:
    """xs、zs 同形狀 u64[rows, w]，r 為 u64[rows] / xs and zs share the shape u64[rows, w], r is u64[rows]."""
    if xs.ndim != 2 or zs.shape != xs.shape or r.shape != xs.shape[:1]:
        raise ValueError("tableau needs xs, zs: u64[rows, w] and r: u64[rows] / tableau 形狀不符")


def tableau_h(xs: U64, zs: U64, r: U64, q: int) -> None:
    """H_q：r ^= x_q z_q，交換 x_q 與 z_q / r ^= x_q z_q, swap x_q and z_q."""
    _check(xs, zs, r)
    w, m = _bit(xs, q)
    xa, za = (xs[:, w] & m) != 0, (zs[:, w] & m) != 0
    r ^= (xa & za).astype(np.uint64)
    swap = xa ^ za
    xs[swap, w] ^= m
    zs[swap, w] ^= m


def tableau_s(xs: U64, zs: U64, r: U64, q: int) -> None:
    """S_q：r ^= x_q z_q，z_q ^= x_q。"""
    _check(xs, zs, r)
    w, m = _bit(xs, q)
    xa, za = (xs[:, w] & m) != 0, (zs[:, w] & m) != 0
    r ^= (xa & za).astype(np.uint64)
    zs[xa, w] ^= m


def tableau_cz(xs: U64, zs: U64, r: U64, a: int, b: int) -> None:
    """CZ_ab = H_b CX_ab H_b：r ^= x_a x_b (z_a ⊕ z_b)，z_a ^= x_b，z_b ^= x_a。"""
    if a == b:
        raise ValueError("cz needs two distinct qubits / cz 需要兩個不同的 qubit")
    _check(xs, zs, r)
    wa, ma = _bit(xs, a)
    wb, mb = _bit(xs, b)
    xa, za = (xs[:, wa] & ma) != 0, (zs[:, wa] & ma) != 0
    xb, zb = (xs[:, wb] & mb) != 0, (zs[:, wb] & mb) != 0
    r ^= (xa & xb & (za ^ zb)).astype(np.uint64)
    zs[xb, wa] ^= ma
    zs[xa, wb] ^= mb
