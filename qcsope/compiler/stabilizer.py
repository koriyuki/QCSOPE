"""符號 stabilizer 表（GF(2)），供 P4 推導 fusion 網路的 Pauli 副產物。

Symbolic stabilizer tableau over GF(2), used by P4 to derive the Pauli byproducts of a fusion
network. 每個生成元的正負號是量測結果變數的仿射形式 (const, mask)：sign = (−1)^{const ⊕ ⊕_{k∈mask} m_k}。
The sign of each generator is an affine form over measurement-outcome variables.

這是 Gottesman–Knill 的經典記帳（Aaronson & Gottesman 2004 的 rowsum 相位規則），不涉及任何
態向量或閘矩陣。/ Classical Gottesman–Knill bookkeeping (Aaronson–Gottesman rowsum phases); no state
vectors or gate matrices are involved.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

__all__ = ["Pauli", "SymbolicTableau"]


@dataclass(frozen=True, slots=True)
class Pauli:
    """(−1)^{sign} ⊗_j P_j，P_j 由 (x_j, z_j) 決定（(1,1) = Y）/ Pauli string with a symbolic sign."""

    x: int
    z: int
    const: int = 0
    mask: int = 0

    @staticmethod
    def of(ops: Iterable[tuple[int, str]]) -> Pauli:
        """由 [(qubit, 'X'|'Y'|'Z'), …] 建立 / build from (qubit, letter) pairs."""
        x = z = 0
        for q, p in ops:
            if p in ("X", "Y"):
                x ^= 1 << q
            if p in ("Z", "Y"):
                z ^= 1 << q
        return Pauli(x, z)

    def commutes(self, other: Pauli) -> bool:
        # 符號積的奇偶 = XOR 的 popcount 奇偶 / parity of the symplectic product via one popcount
        return ((self.x & other.z) ^ (self.z & other.x)).bit_count() & 1 == 0

    def times(self, other: Pauli) -> Pauli:
        """self · other（兩者須對易）/ product of two commuting Paulis."""
        x1, z1, x2, z2 = self.x, self.z, other.x, other.z
        y1, xo1, zo1 = x1 & z1, x1 & ~z1, ~x1 & z1
        plus = (y1 & z2 & ~x2) | (xo1 & z2 & x2) | (zo1 & x2 & ~z2)
        minus = (y1 & x2 & ~z2) | (xo1 & z2 & ~x2) | (zo1 & x2 & z2)
        g = (plus.bit_count() - minus.bit_count()) % 4
        if g % 2:
            raise ValueError("anticommuting product / 反對易的乘積")
        return Pauli(x1 ^ x2, z1 ^ z2, self.const ^ other.const ^ (g // 2), self.mask ^ other.mask)


class SymbolicTableau:
    """Stabilizer 生成元清單（不保留 destabilizer）/ list of stabilizer generators."""

    def __init__(self) -> None:
        self.gens: list[Pauli] = []
        self.n_vars = 0
        self.var_names: list[str] = []
        self._basis: dict[tuple[str, int], tuple[int, int, int]] | None = None

    def new_var(self, name: str) -> int:
        self.var_names.append(name)
        self.n_vars += 1
        return self.n_vars - 1

    def add(self, p: Pauli) -> None:
        self.gens.append(p)
        self._basis = None

    def _reduced_basis(self) -> dict[tuple[str, int], tuple[int, int, int]]:
        """快取的 GF(2) 基底：以最高位元為 pivot（先 X 再 Z），值為 (x, z, 組合)。
        Cached GF(2) basis keyed by highest pivot bit (X part first, then Z), value (x, z, combo).

        生成元清單改變時失效；每次查詢只需沿 pivot 消去，不必重做整個消去。
        Invalidated whenever the generators change, so each query only walks the pivots.
        """
        if self._basis is not None:
            return self._basis
        basis: dict[tuple[str, int], tuple[int, int, int]] = {}
        for i, g in enumerate(self.gens):
            x, z, c = g.x, g.z, 1 << i
            while x:
                key = ("x", x.bit_length() - 1)
                hit = basis.get(key)
                if hit is None:
                    break
                x, z, c = x ^ hit[0], z ^ hit[1], c ^ hit[2]
            if x:
                basis[("x", x.bit_length() - 1)] = (x, z, c)
                continue
            while z:
                key = ("z", z.bit_length() - 1)
                hit = basis.get(key)
                if hit is None:
                    break
                z, c = z ^ hit[1], c ^ hit[2]
            if z:
                basis[("z", z.bit_length() - 1)] = (0, z, c)
        self._basis = basis
        return basis

    def measure(self, p: Pauli, outcome: int | str) -> None:
        """量測 Pauli p；outcome 為固定位元（後選）或新變數名稱 / measure p with a fixed (post-selected)
        bit or a fresh outcome variable.

        Raises:
            ValueError: 結果已被決定時（不支援以結果為條件的後選）/ the outcome is already determined.
        """
        px, pz = p.x, p.z  # 內聯 commutes（熱點）/ commutes inlined (hot loop)
        anti = [i for i, g in enumerate(self.gens) if ((g.x & pz) ^ (g.z & px)).bit_count() & 1]
        if not anti:
            raise ValueError("deterministic measurement / 結果已被決定")
        self._basis = None
        k = anti[0]
        for i in anti[1:]:
            self.gens[i] = self.gens[i].times(self.gens[k])
        if isinstance(outcome, str):
            v = self.new_var(outcome)
            self.gens[k] = Pauli(p.x, p.z, 0, 1 << v)
        else:
            self.gens[k] = Pauli(p.x, p.z, int(outcome) & 1, 0)

    def sign_of(self, p: Pauli) -> tuple[int, int]:
        """若 p（不計正負號）屬於 stabilizer 群，回傳其正負號 (const, mask) / sign of p in the group.

        Raises:
            ValueError: p 不在群中 / p is not in the group.
        """
        basis = self._reduced_basis()
        x, z, c = p.x, p.z, 0
        while x:
            hit = basis.get(("x", x.bit_length() - 1))
            if hit is None:
                raise ValueError("Pauli not in the stabilizer group / 不在 stabilizer 群中")
            x, z, c = x ^ hit[0], z ^ hit[1], c ^ hit[2]
        while z:
            hit = basis.get(("z", z.bit_length() - 1))
            if hit is None:
                raise ValueError("Pauli not in the stabilizer group / 不在 stabilizer 群中")
            z, c = z ^ hit[1], c ^ hit[2]
        acc = Pauli(0, 0)
        while c:
            low = c & -c
            acc = acc.times(self.gens[low.bit_length() - 1])
            c ^= low
        if acc.x != p.x or acc.z != p.z:
            raise AssertionError("elimination mismatch")
        return acc.const ^ p.const, acc.mask ^ p.mask
