"""可逆合成：transformation-based synthesis（Miller, Maslov & Dueck, DAC 2003）。

Reversible synthesis: transformation-based synthesis (Miller, Maslov & Dueck, DAC 2003).

輸入是 n 位元的排列（真值表），輸出是多控制 Toffoli（MCT）閘的序列。只需要排列本身，不需要知道
Shor 演算法的週期。多控制閘以相位多項式分解為 {h, cx, rz}，不需要輔助 qubit。
The input is an n-bit permutation (truth table); the output is a list of multiple-control Toffoli
(MCT) gates. Only the permutation is needed, never the period. Multi-controlled gates are lowered to
{h, cx, rz} through phase polynomials, without ancillas.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import combinations

from qcsope.frontend import QuantumCircuit

__all__ = ["MCT", "append_mct", "append_mcz", "apply_mcts", "modmul_permutation", "tbs"]


@dataclass(frozen=True, slots=True)
class MCT:
    """多控制 Toffoli：所有 ``controls`` 為 1 時翻轉 ``target``（位元索引）/ flips ``target`` when
    every control bit is 1 (bit indices)."""

    controls: tuple[int, ...]
    target: int

    def apply(self, x: int) -> int:
        mask = sum(1 << c for c in self.controls)
        return x ^ (1 << self.target) if x & mask == mask else x


def apply_mcts(gates: Sequence[MCT], x: int) -> int:
    """依序套用 / apply in order."""
    for g in gates:
        x = g.apply(x)
    return x


def modmul_permutation(a: int, n_mod: int, n_bits: int) -> list[int]:
    """y ↦ a·y mod N（y < N），其餘 y 不變 / y ↦ a·y mod N for y < N; other y are fixed.

    Raises:
        ValueError: gcd(a, N) ≠ 1（不是排列）或 N > 2^n_bits / not a permutation.
    """
    if math.gcd(a, n_mod) != 1:
        raise ValueError(f"gcd({a}, {n_mod}) ≠ 1：不是排列 / not a permutation")
    if n_mod > 2**n_bits:
        raise ValueError("N 超出位元數 / N does not fit in n_bits")
    return [(a * y) % n_mod if y < n_mod else y for y in range(2**n_bits)]


def tbs(perm: Sequence[int]) -> list[MCT]:
    """Transformation-based synthesis（基本單向版）/ basic unidirectional TBS.

    回傳的閘依電路順序排列：``apply_mcts(gates, y) == perm[y]`` / gates in circuit order.

    Raises:
        ValueError: 不是 2^n 個元素的排列 / not a permutation of 2^n elements.
    """
    size = len(perm)
    n = size.bit_length() - 1
    if size != 2**n or sorted(perm) != list(range(size)):
        raise ValueError("輸入必須是 2^n 個元素的排列 / input must be a permutation of 2^n elements")
    f = list(perm)
    out: list[MCT] = []  # 依「加在輸出端」的順序 / in order of application at the output side

    def add(g: MCT) -> None:
        out.append(g)
        for k in range(size):
            f[k] = g.apply(f[k])

    for b in range(n):
        if f[0] >> b & 1:
            add(MCT((), b))
    for i in range(1, size):
        if f[i] == i:
            continue
        o = f[i]
        for b in range(n):  # i 有而 o 沒有的位元 / bits set in i but not in o
            if i >> b & 1 and not o >> b & 1:
                add(MCT(tuple(c for c in range(n) if o >> c & 1), b))
        o = f[i]
        for b in range(n):  # o 有而 i 沒有的位元 / bits set in o but not in i
            if o >> b & 1 and not i >> b & 1:
                add(MCT(tuple(c for c in range(n) if i >> c & 1), b))
        assert f[i] == i
    return list(reversed(out))


def append_mcz(qc: QuantumCircuit, qubits: Sequence[int]) -> None:
    """多控制 Z（全部為 1 時相位 −1），以相位多項式實作（至多差一個全域相位）。
    Multi-controlled Z via its phase polynomial (up to a global phase).

    x₁⋯x_k = 2^{1−k} Σ_{S≠∅} (−1)^{|S|+1} ⊕_{i∈S} x_i，每一項以 CX 鏈計算奇偶性後 rz。
    Each parity term is computed with a CX chain and rotated with rz.
    """
    q = list(qubits)
    k = len(q)
    if k == 1:
        qc.z(q[0])
        return
    if k == 2:
        qc.cz(q[0], q[1])
        return
    if k == 3:
        qc.ccz(q[0], q[1], q[2])
        return
    scale = math.pi / 2 ** (k - 1)
    for r in range(1, k + 1):
        for subset in combinations(q, r):
            theta = scale * (1 if r % 2 else -1)
            *rest, t = subset
            for c in rest:
                qc.cx(c, t)
            qc.rz(theta, t)  # diag(1, e^{iθ}) 差全域相位 e^{iθ/2} / up to the global phase e^{iθ/2}
            for c in reversed(rest):
                qc.cx(c, t)


def append_mct(qc: QuantumCircuit, controls: Sequence[int], target: int) -> None:
    """多控制 X / multi-controlled X."""
    c = list(controls)
    if not c:
        qc.x(target)
    elif len(c) == 1:
        qc.cx(c[0], target)
    elif len(c) == 2:
        qc.ccx(c[0], c[1], target)
    else:
        qc.h(target)
        append_mcz(qc, [*c, target])
        qc.h(target)
