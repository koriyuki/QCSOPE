"""Aaronson–Gottesman stabilizer tableau（spec §8.4）。

Aaronson–Gottesman stabilizer tableau (spec §8.4); S. Aaronson & D. Gottesman, PRA 70, 052328 (2004).

表示 / representation: 2n 列（前 n 列 destabilizer、後 n 列 stabilizer），每列為 x、z 位元與正負號 r。
位元以 ``uint64`` 封裝（每列 ⌈n/64⌉ 個字），列運算以 numpy 向量化。
2n rows (n destabilizers then n stabilizers), each with x, z bits and a sign r; bits are packed into
``uint64`` words (⌈n/64⌉ per row) and row operations are vectorized with numpy.

只有 Clifford 記帳，沒有態向量或閘矩陣 / Clifford bookkeeping only; no state vectors or gate matrices.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np

__all__ = ["PauliString", "Tableau"]

_ONE = np.uint64(1)


def _words(n: int) -> int:
    return max(1, (n + 63) // 64)


def _popcount(a: np.ndarray) -> np.ndarray:
    """每個 uint64 的 1 位元數（numpy ≥ 2.0）/ per-word popcount (numpy ≥ 2.0)."""
    return np.bitwise_count(a)


@dataclass(frozen=True, slots=True)
class PauliString:
    """±P_1 ⊗ … ⊗ P_n（x、z 為 bool[n]，sign ∈ {0, 1} 代表 (−1)^sign）/ a signed Pauli string."""

    x: np.ndarray
    z: np.ndarray
    sign: int = 0

    @staticmethod
    def from_str(s: str) -> PauliString:
        """``"+XZI_Y"`` 或 ``"-ZZ"``（``_`` 與 ``I`` 同義）/ parse a string such as ``"-XZIY"``."""
        sign = 0
        if s and s[0] in "+-":
            sign = int(s[0] == "-")
            s = s[1:]
        x = np.array([c in "XY" for c in s], dtype=bool)
        z = np.array([c in "ZY" for c in s], dtype=bool)
        if any(c not in "IXYZ_" for c in s):
            raise ValueError(f"非 Pauli 字元 / not a Pauli string: {s!r}")
        return PauliString(x, z, sign)

    @staticmethod
    def of(n: int, ops: Iterable[tuple[int, str]], sign: int = 0) -> PauliString:
        """由 [(qubit, 'X'|'Y'|'Z'), …] 建立 / build from (qubit, letter) pairs."""
        x = np.zeros(n, dtype=bool)
        z = np.zeros(n, dtype=bool)
        for q, p in ops:
            if p in "XY":
                x[q] ^= True
            if p in "ZY":
                z[q] ^= True
        return PauliString(x, z, sign)

    @property
    def n(self) -> int:
        return len(self.x)

    def __str__(self) -> str:
        letters = "".join("IXZY"[int(a) + 2 * int(b)] for a, b in zip(self.x, self.z, strict=True))
        return ("-" if self.sign else "+") + letters


def _pack(bits: np.ndarray, words: int) -> np.ndarray:
    out = np.zeros(words, dtype=np.uint64)
    for q in np.flatnonzero(bits).tolist():
        out[q >> 6] |= _ONE << np.uint64(q & 63)
    return out


class Tableau:
    """n qubit 的 stabilizer 態，初始為 |0…0⟩ / an n-qubit stabilizer state, initially |0…0⟩."""

    def __init__(self, n: int) -> None:
        if n < 1:
            raise ValueError("n ≥ 1")
        self.n = int(n)
        self.w = _words(self.n)
        # 列 2n 是 rowsum 的暫存列 / row 2n is the rowsum scratch row
        self.x = np.zeros((2 * self.n + 1, self.w), dtype=np.uint64)
        self.z = np.zeros((2 * self.n + 1, self.w), dtype=np.uint64)
        self.r = np.zeros(2 * self.n + 1, dtype=np.uint8)
        for i in range(self.n):
            self.x[i, i >> 6] |= _ONE << np.uint64(i & 63)  # destabilizer X_i
            self.z[self.n + i, i >> 6] |= _ONE << np.uint64(i & 63)  # stabilizer Z_i

    # -- bit access ------------------------------------------------------------------------
    def _col(self, q: int) -> tuple[int, np.uint64]:
        if not 0 <= q < self.n:
            raise IndexError(q)
        return q >> 6, _ONE << np.uint64(q & 63)

    def _xcol(self, q: int) -> np.ndarray:
        w, m = self._col(q)
        return np.asarray((self.x[:, w] & m) != 0, dtype=bool)

    def _zcol(self, q: int) -> np.ndarray:
        w, m = self._col(q)
        return np.asarray((self.z[:, w] & m) != 0, dtype=bool)

    # -- gates -----------------------------------------------------------------------------
    def h(self, q: int) -> None:
        w, m = self._col(q)
        xa, za = (self.x[:, w] & m) != 0, (self.z[:, w] & m) != 0
        self.r ^= (xa & za).astype(np.uint8)
        swap = xa ^ za
        self.x[swap, w] ^= m
        self.z[swap, w] ^= m

    def s(self, q: int) -> None:
        w, m = self._col(q)
        xa, za = (self.x[:, w] & m) != 0, (self.z[:, w] & m) != 0
        self.r ^= (xa & za).astype(np.uint8)
        self.z[xa, w] ^= m

    def sdg(self, q: int) -> None:
        for _ in range(3):
            self.s(q)

    def x_gate(self, q: int) -> None:
        self.r ^= self._zcol(q).astype(np.uint8)

    def z_gate(self, q: int) -> None:
        self.r ^= self._xcol(q).astype(np.uint8)

    def y_gate(self, q: int) -> None:
        self.r ^= (self._xcol(q) ^ self._zcol(q)).astype(np.uint8)

    def cx(self, a: int, b: int) -> None:
        if a == b:
            raise ValueError("cx needs two distinct qubits")
        wa, ma = self._col(a)
        wb, mb = self._col(b)
        xa, za = (self.x[:, wa] & ma) != 0, (self.z[:, wa] & ma) != 0
        xb, zb = (self.x[:, wb] & mb) != 0, (self.z[:, wb] & mb) != 0
        self.r ^= (xa & zb & ~(xb ^ za)).astype(np.uint8)
        self.x[xa, wb] ^= mb
        self.z[zb, wa] ^= ma

    def cz(self, a: int, b: int) -> None:
        self.h(b)
        self.cx(a, b)
        self.h(b)

    def apply(self, name: str, qubits: Sequence[int]) -> None:
        """依名稱套用 Clifford 閘（h、s、sdg、x、y、z、cx、cz）/ apply a Clifford gate by name."""
        fn = {"h": self.h, "s": self.s, "sdg": self.sdg, "x": self.x_gate, "y": self.y_gate, "z": self.z_gate}
        if name in fn:
            fn[name](*qubits)
        elif name == "cx":
            self.cx(*qubits)
        elif name == "cz":
            self.cz(*qubits)
        else:
            raise ValueError(f"非 Clifford 或未支援的閘 / unsupported gate: {name}")

    # -- row algebra -------------------------------------------------------------------------
    def _rowsum(self, h: int, i: int) -> None:
        """列 h ← 列 i · 列 h / row h ← row i · row h."""
        tot = 2 * int(self.r[h]) + 2 * int(self.r[i]) + self._g_sum_rows(i, h)
        self.r[h] = 0 if tot % 4 == 0 else 1
        self.x[h] ^= self.x[i]
        self.z[h] ^= self.z[i]

    def _g_sum_rows(self, i: int, h: int) -> int:
        x1, z1, x2, z2 = self.x[i], self.z[i], self.x[h], self.z[h]
        y1 = x1 & z1
        xo = x1 & ~z1
        zo = ~x1 & z1
        plus = (y1 & z2 & ~x2) | (xo & z2 & x2) | (zo & x2 & ~z2)
        minus = (y1 & x2 & ~z2) | (xo & z2 & ~x2) | (zo & x2 & z2)
        return int(_popcount(plus).sum()) - int(_popcount(minus).sum())

    # -- measurement -------------------------------------------------------------------------
    def measure_pauli(self, pauli: PauliString, rng: np.random.Generator | None = None) -> int:
        """量測 Pauli 算子 P（含正負號），回傳結果位元（0 ↔ +1）並更新態 / measure P, return the bit.

        隨機時以 ``rng`` 抽樣；``rng`` 為 None 時隨機結果取 0（測試用）/ random outcomes use ``rng``
        (0 when ``rng`` is None, for tests).
        """
        if pauli.n != self.n:
            raise ValueError("Pauli 長度不符 / Pauli length mismatch")
        px, pz = _pack(pauli.x, self.w), _pack(pauli.z, self.w)
        n = self.n
        stab = slice(n, 2 * n)
        anti = ((_popcount(self.x[stab] & pz) + _popcount(self.z[stab] & px)).sum(axis=1) % 2).astype(bool)
        if anti.any():
            p = n + int(np.flatnonzero(anti)[0])
            # 其他反對易的列（含 destabilizer）乘上列 p / multiply every other anticommuting row by row p
            all_anti = (
                (_popcount(self.x[: 2 * n] & pz) + _popcount(self.z[: 2 * n] & px)).sum(axis=1) % 2
            ).astype(bool)
            for i in np.flatnonzero(all_anti):
                if i != p:
                    self._rowsum(int(i), p)
            self.x[p - n], self.z[p - n], self.r[p - n] = self.x[p], self.z[p], self.r[p]
            bit = int(rng.integers(2)) if rng is not None else 0
            self.x[p], self.z[p] = px, pz
            self.r[p] = (bit ^ pauli.sign) & 1
            return bit
        # 確定的結果：由 destabilizer 找出 P 在 stabilizer 群中的分解 / deterministic outcome
        s = 2 * n
        self.x[s] = 0
        self.z[s] = 0
        self.r[s] = 0
        dest = slice(0, n)
        anti_d = ((_popcount(self.x[dest] & pz) + _popcount(self.z[dest] & px)).sum(axis=1) % 2).astype(bool)
        for i in np.flatnonzero(anti_d):
            self._rowsum(s, int(i) + n)
        return int(self.r[s] ^ pauli.sign) & 1

    def measure_z(self, q: int, rng: np.random.Generator | None = None) -> int:
        return self.measure_pauli(PauliString.of(self.n, [(q, "Z")]), rng)

    def is_deterministic(self, pauli: PauliString) -> bool:
        px, pz = _pack(pauli.x, self.w), _pack(pauli.z, self.w)
        stab = slice(self.n, 2 * self.n)
        anti = (_popcount(self.x[stab] & pz) + _popcount(self.z[stab] & px)).sum(axis=1) % 2
        return not bool(anti.any())

    def stabilizers(self) -> list[PauliString]:
        """目前的 stabilizer 生成元 / current stabilizer generators."""
        out = []
        for i in range(self.n, 2 * self.n):
            xs = np.array(
                [(self.x[i, q >> 6] >> np.uint64(q & 63)) & _ONE for q in range(self.n)], dtype=bool
            )
            zs = np.array(
                [(self.z[i, q >> 6] >> np.uint64(q & 63)) & _ONE for q in range(self.n)], dtype=bool
            )
            out.append(PauliString(xs, zs, int(self.r[i])))
        return out

    def copy(self) -> Tableau:
        t = Tableau.__new__(Tableau)
        t.n, t.w = self.n, self.w
        t.x, t.z, t.r = self.x.copy(), self.z.copy(), self.r.copy()
        return t
