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
        return (bin(self.x & other.z).count("1") + bin(self.z & other.x).count("1")) % 2 == 0

    def times(self, other: Pauli) -> Pauli:
        """self · other（兩者須對易）/ product of two commuting Paulis."""
        x1, z1, x2, z2 = self.x, self.z, other.x, other.z
        y1, xo1, zo1 = x1 & z1, x1 & ~z1, ~x1 & z1
        plus = (y1 & z2 & ~x2) | (xo1 & z2 & x2) | (zo1 & x2 & ~z2)
        minus = (y1 & x2 & ~z2) | (xo1 & z2 & ~x2) | (zo1 & x2 & z2)
        g = (bin(plus).count("1") - bin(minus).count("1")) % 4
        if g % 2:
            raise ValueError("anticommuting product / 反對易的乘積")
        return Pauli(x1 ^ x2, z1 ^ z2, self.const ^ other.const ^ (g // 2), self.mask ^ other.mask)


class SymbolicTableau:
    """Stabilizer 生成元清單（不保留 destabilizer）/ list of stabilizer generators."""

    def __init__(self) -> None:
        self.gens: list[Pauli] = []
        self.n_vars = 0
        self.var_names: list[str] = []

    def new_var(self, name: str) -> int:
        self.var_names.append(name)
        self.n_vars += 1
        return self.n_vars - 1

    def add(self, p: Pauli) -> None:
        self.gens.append(p)

    def measure(self, p: Pauli, outcome: int | str) -> None:
        """量測 Pauli p；outcome 為固定位元（後選）或新變數名稱 / measure p with a fixed (post-selected)
        bit or a fresh outcome variable.

        Raises:
            ValueError: 結果已被決定時（不支援以結果為條件的後選）/ the outcome is already determined.
        """
        anti = [i for i, g in enumerate(self.gens) if not g.commutes(p)]
        if not anti:
            raise ValueError("deterministic measurement / 結果已被決定")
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
        # GF(2) 消去，追蹤組合 / elimination tracking combinations
        rows = [((g.x << 1) ^ 0, g.z, 1 << i) for i, g in enumerate(self.gens)]
        basis: list[tuple[int, int, int]] = []  # (x, z, combo) with distinct pivots
        pivots: list[tuple[str, int]] = []
        for x, z, c in rows:
            x >>= 1
            for (bx, bz, bc), (kind, bit) in zip(basis, pivots, strict=True):
                if (x if kind == "x" else z) >> bit & 1:
                    x, z, c = x ^ bx, z ^ bz, c ^ bc
            if x:
                basis.append((x, z, c))
                pivots.append(("x", x.bit_length() - 1))
            elif z:
                basis.append((x, z, c))
                pivots.append(("z", z.bit_length() - 1))
        x, z, c = p.x, p.z, 0
        for (bx, bz, bc), (kind, bit) in zip(basis, pivots, strict=True):
            if (x if kind == "x" else z) >> bit & 1:
                x, z, c = x ^ bx, z ^ bz, c ^ bc
        if x or z:
            raise ValueError("Pauli not in the stabilizer group / 不在 stabilizer 群中")
        acc = Pauli(0, 0)
        for i, g in enumerate(self.gens):
            if c >> i & 1:
                acc = acc.times(g)
        if acc.x != p.x or acc.z != p.z:
            raise AssertionError("elimination mismatch")
        return acc.const ^ p.const, acc.mask ^ p.mask
