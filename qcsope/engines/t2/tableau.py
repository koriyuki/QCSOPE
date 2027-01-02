"""Stabilizer tableau（spec §8.4）：Stim ``TableauSimulator`` 的薄配接層。

Stabilizer tableau (spec §8.4): a thin adapter over Stim's ``TableauSimulator``; C. Gidney, Quantum 5,
497 (2021), after S. Aaronson & D. Gottesman, PRA 70, 052328 (2004).

隨機量測的結果由呼叫端的 ``Generator`` 抽出後交給 Stim 後選，所以結果只取決於傳入的亂數，與 Stim 的
亂數無關（spec §23.5 規則 5）。只有 Clifford 記帳，沒有態向量或閘矩陣。
Random outcomes are drawn from the caller's ``Generator`` and handed to Stim as a postselection, so the
results depend on the given randomness only, never on Stim's own (spec §23.5 rule 5). Clifford
bookkeeping only; no state vectors or gate matrices.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np
import stim

__all__ = ["PauliString", "Tableau"]

#: 支援的閘 → Stim 名稱 / supported gates → Stim names
GATES: dict[str, str] = {
    "h": "H",
    "s": "S",
    "sdg": "S_DAG",
    "x": "X",
    "y": "Y",
    "z": "Z",
    "cx": "CX",
    "cz": "CZ",
}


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


class Tableau:
    """n qubit 的 stabilizer 態，初始為 |0…0⟩ / an n-qubit stabilizer state, initially |0…0⟩."""

    def __init__(self, n: int) -> None:
        if n < 1:
            raise ValueError("n ≥ 1")
        self.n = int(n)
        # Stim 自己的亂數從不使用（見模組說明）；固定種子只是保險 / Stim's own randomness is never used
        # (see the module docstring); the fixed seed is a safeguard
        self._sim = stim.TableauSimulator(seed=0)
        self._sim.set_num_qubits(self.n)

    # -- gates -----------------------------------------------------------------------------
    def apply(self, name: str, qubits: Sequence[int]) -> None:
        """依名稱套用 Clifford 閘（h、s、sdg、x、y、z、cx、cz）/ apply a Clifford gate by name."""
        gate = GATES.get(name)
        if gate is None:
            raise ValueError(f"非 Clifford 或未支援的閘 / unsupported gate: {name}")
        qs = [int(q) for q in qubits]
        if len(qs) != (2 if name in ("cx", "cz") else 1):
            raise ValueError(f"{name}: qubit 數不符 / wrong number of qubits: {qs}")
        for q in qs:
            if not 0 <= q < self.n:
                raise IndexError(q)
        if len(set(qs)) != len(qs):
            raise ValueError(f"{name} 需要兩個不同的 qubit / {name} needs two distinct qubits")
        self._sim.do(stim.CircuitInstruction(gate, qs))

    def h(self, q: int) -> None:
        self.apply("h", (q,))

    def s(self, q: int) -> None:
        self.apply("s", (q,))

    def sdg(self, q: int) -> None:
        self.apply("sdg", (q,))

    def x_gate(self, q: int) -> None:
        self.apply("x", (q,))

    def y_gate(self, q: int) -> None:
        self.apply("y", (q,))

    def z_gate(self, q: int) -> None:
        self.apply("z", (q,))

    def cx(self, a: int, b: int) -> None:
        self.apply("cx", (a, b))

    def cz(self, a: int, b: int) -> None:
        self.apply("cz", (a, b))

    # -- measurement -------------------------------------------------------------------------
    def _observable(self, pauli: PauliString) -> stim.PauliString:
        if pauli.n != self.n:
            raise ValueError("Pauli 長度不符 / Pauli length mismatch")
        return stim.PauliString.from_numpy(
            xs=np.asarray(pauli.x, dtype=bool),
            zs=np.asarray(pauli.z, dtype=bool),
            sign=-1 if pauli.sign else 1,
        )

    def measure_pauli(self, pauli: PauliString, rng: np.random.Generator | None = None) -> int:
        """量測 Pauli 算子 P（含正負號），回傳結果位元（0 ↔ +1）並更新態 / measure P, return the bit.

        隨機時以 ``rng`` 抽樣；``rng`` 為 None 時隨機結果取 0（測試用）/ random outcomes use ``rng``
        (0 when ``rng`` is None, for tests).
        """
        obs = self._observable(pauli)
        expectation = self._sim.peek_observable_expectation(obs)
        if expectation:  # 確定的結果 / deterministic outcome
            return int(expectation < 0)
        bit = int(rng.integers(2)) if rng is not None else 0
        self._sim.postselect_observable(obs, desired_value=bool(bit))
        return bit

    def measure_z(self, q: int, rng: np.random.Generator | None = None) -> int:
        return self.measure_pauli(PauliString.of(self.n, [(q, "Z")]), rng)

    def is_deterministic(self, pauli: PauliString) -> bool:
        return bool(self._sim.peek_observable_expectation(self._observable(pauli)))

    def stabilizers(self) -> list[PauliString]:
        """目前的 stabilizer 生成元（標準形）/ the current stabilizer generators (canonical form)."""
        out = []
        for g in self._sim.canonical_stabilizers():
            xs, zs = g.to_numpy()
            out.append(PauliString(xs, zs, int(g.sign.real < 0)))
        return out

    def copy(self) -> Tableau:
        t = Tableau.__new__(Tableau)
        t.n = self.n
        t._sim = self._sim.copy(seed=0)
        return t
