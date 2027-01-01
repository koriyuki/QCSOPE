"""符號 stabilizer 表：P4 用來推導 fusion 網路的 Pauli 副產物；計算由 Stim 進行（spec §23.6 PR-2）。

Symbolic stabilizer tableau, used by P4 to derive the Pauli byproducts of a fusion network; Stim does the
computing (spec §23.6 PR-2).

每個生成元的正負號是量測結果變數的仿射形式 (const, mask)：sign = (−1)^{const ⊕ ⊕_{k∈mask} m_k}。Pauli
與 const 由 Stim 相乘與查詢，mask 在乘法下只是 XOR。
The sign of each generator is an affine form over measurement-outcome variables. Stim multiplies and looks
up the Paulis with their const; the mask is a plain XOR under multiplication.

這是 Gottesman–Knill 的經典記帳，不涉及任何態向量或閘矩陣 / classical Gottesman–Knill bookkeeping; no
state vectors or gate matrices are involved.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import stim

__all__ = ["Pauli", "SymbolicTableau"]


def _bits(v: int) -> list[int]:
    """設為 1 的位元位置 / positions of the set bits."""
    out = []
    while v:
        out.append((v & -v).bit_length() - 1)
        v &= v - 1
    return out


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

    def to_stim(self) -> stim.PauliString:
        """Stim 的 Pauli 字串，正負號只含 const / the Stim string; its sign holds const only."""
        letters = {q: "IXZY"[(self.x >> q & 1) + 2 * (self.z >> q & 1)] for q in _bits(self.x | self.z)}
        return stim.PauliString(letters) * (-1 if self.const else 1)


class SymbolicTableau:
    """Stabilizer 生成元清單（不保留 destabilizer）/ list of stabilizer generators."""

    def __init__(self) -> None:
        self.n_vars = 0
        self.var_names: list[str] = []
        self._gens: list[stim.PauliString] = []
        self._masks: list[int] = []
        #: 位置 → 可能作用在該位置的生成元（只增不減的超集）/ position → generators that may act there (a
        #: superset, only ever extended)
        self._touching: dict[int, set[int]] = {}
        self._inverse: stim.Tableau | None = None

    def _set(self, i: int, g: stim.PauliString, mask: int) -> None:
        self._gens[i], self._masks[i] = g, mask
        for q in g.pauli_indices():
            self._touching.setdefault(q, set()).add(i)

    def new_var(self, name: str) -> int:
        self.var_names.append(name)
        self.n_vars += 1
        return self.n_vars - 1

    def add(self, p: Pauli) -> None:
        self._gens.append(stim.PauliString(0))
        self._masks.append(0)
        self._set(len(self._gens) - 1, p.to_stim(), p.mask)
        self._inverse = None

    def measure(self, p: Pauli, outcome: int | str) -> None:
        """量測 Pauli p；outcome 為固定位元（後選）或新變數名稱 / measure p with a fixed (post-selected)
        bit or a fresh outcome variable.

        Raises:
            ValueError: 結果已被決定時（不支援以結果為條件的後選）/ the outcome is already determined.
        """
        target = Pauli(p.x, p.z).to_stim()
        # 只有作用在 p 的 qubit 上的生成元可能反對易 / only generators on p's qubits can anticommute
        near = set().union(*(self._touching.get(q, ()) for q in target.pauli_indices()))
        anti = [i for i in sorted(near) if not self._gens[i].commutes(target)]
        if not anti:
            raise ValueError("deterministic measurement / 結果已被決定")
        self._inverse = None
        k = anti[0]
        for i in anti[1:]:
            self._set(i, self._gens[i] * self._gens[k], self._masks[i] ^ self._masks[k])
        if isinstance(outcome, str):
            self._set(k, target, 1 << self.new_var(outcome))
        else:
            self._set(k, Pauli(p.x, p.z, int(outcome) & 1).to_stim(), 0)

    def _lookup(self) -> stim.Tableau:
        """快取的反 tableau：把群中的 Pauli 映到 Z 的乘積，第 i 個 Z 對應第 i 個生成元；生成元改變時失效。
        The cached inverse tableau: it maps a Pauli of the group to a product of Z's, the i-th Z being the
        i-th generator; dropped whenever the generators change.

        Raises:
            ValueError: 生成元不獨立或不對易 / the generators are dependent or do not commute.
        """
        if self._inverse is None:
            self._inverse = stim.Tableau.from_stabilizers(self._gens, allow_underconstrained=True).inverse()
        return self._inverse

    def sign_of(self, p: Pauli) -> tuple[int, int]:
        """若 p（不計正負號）屬於 stabilizer 群，回傳其正負號 (const, mask) / sign of p in the group.

        Raises:
            ValueError: p 不在群中 / p is not in the group.
        """
        inverse = self._lookup()
        target = p.to_stim()
        if len(target) <= len(inverse):
            image = inverse(target + stim.PauliString(len(inverse) - len(target)))
            used = image.pauli_indices("Z")
            if not image.pauli_indices("XY") and all(i < len(self._gens) for i in used):
                mask = p.mask
                for i in used:
                    mask ^= self._masks[i]
                return int(image.sign.real < 0), mask
        raise ValueError("Pauli not in the stabilizer group / 不在 stabilizer 群中")
