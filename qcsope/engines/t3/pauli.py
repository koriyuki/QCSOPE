"""Pauli 通道（T3 的邏輯錯誤通道，spec §8.5、§15）/ Pauli channels (T3 logical error channels).

n 個 qubit 的 Pauli 通道 ρ ↦ Σ_P p_P P ρ P。Pauli 字串的第 k 個字元作用在通道的第 k 個 qubit
（``"XI"`` = 第 0 個 qubit 上的 X）。組合、張量積與「時間縮放」（以 Pauli 特徵值 λ_Q^t）都是精確的。
An n-qubit Pauli channel ρ ↦ Σ_P p_P P ρ P. Character k of a Pauli string acts on the channel's
qubit k. Composition, tensor products and time scaling (Pauli eigenvalues λ_Q^t) are exact.
"""

from __future__ import annotations

import functools
import itertools
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import ArrayLike, NDArray

__all__ = ["PAULI_LABELS", "PauliChannel"]

PAULI_LABELS = "IXYZ"
# 索引 0..3 = I, X, Y, Z → (x, z) 位元 / index → symplectic bits
_X = np.array([0, 1, 1, 0], dtype=np.int64)
_Z = np.array([0, 0, 1, 1], dtype=np.int64)
_FROM_XZ = {(0, 0): 0, (1, 0): 1, (1, 1): 2, (0, 1): 3}


def _labels(n: int) -> list[str]:
    return ["".join(p) for p in itertools.product(PAULI_LABELS, repeat=n)]


@functools.cache
def _digits(n: int) -> NDArray[np.int64]:
    """[4^n, n] 每個索引的單 qubit Pauli 數字（qubit 0 為最高位；唯讀、快取）/ per-qubit digits of
    each index (qubit 0 most significant; read-only, cached)."""
    idx = np.arange(4**n)
    out = np.stack([(idx // 4 ** (n - 1 - k)) % 4 for k in range(n)], axis=1)
    out.setflags(write=False)
    return out


def _product_table(n: int) -> NDArray[np.int64]:
    """P_a · P_b 的索引（忽略相位）/ index of P_a · P_b up to phase."""
    dg = _digits(n)
    x, z = _X[dg], _Z[dg]
    xa, xb = x[:, None, :], x[None, :, :]
    za, zb = z[:, None, :], z[None, :, :]
    xs, zs = xa ^ xb, za ^ zb
    single = np.vectorize(lambda a, b: _FROM_XZ[(int(a), int(b))])(xs, zs)
    w = 4 ** np.arange(n - 1, -1, -1)
    out: NDArray[np.int64] = np.tensordot(single, w, axes=([2], [0])).astype(np.int64)
    return out


def _sign_table(n: int) -> NDArray[np.float64]:
    """(−1)^{⟨P, Q⟩}（辛內積：反交換為 −1）/ commutation signs."""
    dg = _digits(n)
    x, z = _X[dg], _Z[dg]
    sym = (x[:, None, :] * z[None, :, :] + z[:, None, :] * x[None, :, :]).sum(axis=2) % 2
    out: NDArray[np.float64] = (1.0 - 2.0 * sym).astype(np.float64)
    return out


@dataclass(frozen=True, slots=True)
class PauliChannel:
    """n qubit Pauli 通道 / an n-qubit Pauli channel.

    Attributes:
        n_qubits: qubit 數 / number of qubits.
        probs: 長度 4^n 的機率向量，索引為 Pauli 字串的 4 進位值（I=0, X=1, Y=2, Z=3，qubit 0 為
            最高位）/ probability vector over Pauli strings (base-4 index, qubit 0 most significant).
    """

    n_qubits: int
    probs: NDArray[np.float64]

    def __post_init__(self) -> None:
        # 只驗證；不就地改寫欄位（spec §23.5 規則 3），正規化交給 :meth:`of` / validate only, without
        # rewriting fields in place (spec §23.5 rule 3); :meth:`of` normalizes
        p = self.probs
        if (
            not isinstance(p, np.ndarray)
            or p.dtype != np.float64
            or p.ndim != 1
            or p.size != 4**self.n_qubits
        ):
            raise ValueError(f"need float64[4^{self.n_qubits}] probabilities / 需要 4^n 個 float64 機率")
        if np.any(p < 0.0) or abs(p.sum() - 1.0) > 1e-9:
            raise ValueError("probabilities must be ≥ 0 and sum to 1 / 機率須非負且總和為 1")

    @classmethod
    def of(cls, n_qubits: int, probs: ArrayLike) -> PauliChannel:
        """由近似的機率建立：截掉 ≥ −1e-12 的負值並正規化 / build from approximate probabilities
        (clips negatives ≥ −1e-12 and normalizes)."""
        p = np.asarray(probs, dtype=np.float64).reshape(-1)
        if p.size != 4**n_qubits:
            raise ValueError(f"need 4^{n_qubits} probabilities / 需要 4^n 個機率")
        if np.any(p < -1e-12) or abs(p.sum() - 1.0) > 1e-9:
            raise ValueError("probabilities must be ≥ 0 and sum to 1 / 機率須非負且總和為 1")
        p = np.clip(p, 0.0, None)
        return cls(int(n_qubits), p / p.sum())

    # -- constructors ------------------------------------------------------------------------------
    @staticmethod
    def identity(n_qubits: int = 1) -> PauliChannel:
        p = np.zeros(4**n_qubits)
        p[0] = 1.0
        return PauliChannel.of(n_qubits, p)

    @staticmethod
    def from_errors(n_qubits: int, errors: Mapping[str, float]) -> PauliChannel:
        """由 {Pauli 字串: 機率}（不含恆等）建立 / from {Pauli string: probability} (identity implied)."""
        labels = _labels(n_qubits)
        p = np.zeros(4**n_qubits)
        for k, v in errors.items():
            if len(k) != n_qubits or any(c not in PAULI_LABELS for c in k):
                raise ValueError(f"bad Pauli string {k!r} / 不合法的 Pauli 字串")
            p[labels.index(k)] += float(v)
        p[0] = 1.0 - p[1:].sum()
        return PauliChannel.of(n_qubits, p)

    @staticmethod
    def from_xyz(p_x: float, p_y: float, p_z: float) -> PauliChannel:
        return PauliChannel.of(1, np.array([1.0 - p_x - p_y - p_z, p_x, p_y, p_z]))

    # -- properties --------------------------------------------------------------------------------
    @property
    def error_probability(self) -> float:
        """非恆等 Pauli 的總機率 / total probability of a non-identity Pauli."""
        return float(1.0 - self.probs[0])

    def probability(self, label: str) -> float:
        return float(self.probs[_labels(self.n_qubits).index(label)])

    def marginal(self, qubit: int) -> PauliChannel:
        """單一 qubit 的邊際通道 / single-qubit marginal."""
        dg = _digits(self.n_qubits)[:, qubit]
        return PauliChannel.of(1, np.bincount(dg, weights=self.probs, minlength=4))

    def eigenvalues(self) -> NDArray[np.float64]:
        """Pauli 特徵值 λ_Q = Σ_P p_P (−1)^{⟨P,Q⟩} / Pauli eigenvalues (fidelities)."""
        out: NDArray[np.float64] = _sign_table(self.n_qubits) @ self.probs
        return out

    @staticmethod
    def from_eigenvalues(n_qubits: int, lam: NDArray[np.float64]) -> PauliChannel:
        p = (_sign_table(n_qubits) @ np.asarray(lam, dtype=np.float64)) / 4**n_qubits
        return PauliChannel.of(n_qubits, np.clip(p, 0.0, None) / max(1e-300, np.clip(p, 0.0, None).sum()))

    # -- algebra -----------------------------------------------------------------------------------
    def then(self, other: PauliChannel) -> PauliChannel:
        """先 self 再 other（同 qubit 數）/ self followed by other."""
        if other.n_qubits != self.n_qubits:
            raise ValueError("qubit counts differ / qubit 數不同")
        tab = _product_table(self.n_qubits)
        out = np.zeros(4**self.n_qubits)
        np.add.at(out, tab.reshape(-1), np.outer(self.probs, other.probs).reshape(-1))
        return PauliChannel.of(self.n_qubits, out)

    def tensor(self, other: PauliChannel) -> PauliChannel:
        """self ⊗ other（self 的 qubit 在前）/ tensor product (self's qubits first)."""
        return PauliChannel.of(self.n_qubits + other.n_qubits, np.outer(self.probs, other.probs).reshape(-1))

    def power(self, t: float) -> PauliChannel:
        """作用 t 次（t 可為非整數：λ_Q^t）/ applied t times (non-integer via λ_Q^t)."""
        if t == 0:
            return PauliChannel.identity(self.n_qubits)
        if float(t).is_integer() and t > 0:
            out = self
            for _ in range(int(t) - 1):
                out = out.then(self)
            return out
        lam = np.clip(self.eigenvalues(), 0.0, 1.0) ** float(t)
        return PauliChannel.from_eigenvalues(self.n_qubits, lam)

    def conjugate_h(self) -> PauliChannel:
        """單 qubit：以 H 共軛（X ↔ Z）/ single qubit: conjugated by H (X ↔ Z)."""
        if self.n_qubits != 1:
            raise ValueError("single-qubit only")
        i, x, y, z = self.probs
        return PauliChannel.of(1, np.array([i, z, y, x]))

    # -- sampling ----------------------------------------------------------------------------------
    def sample(self, rng: np.random.Generator, shots: int) -> NDArray[np.int64]:
        """抽樣 [shots, n] 的單 qubit Pauli 數字（0 = I）/ sample per-qubit Pauli digits."""
        u = rng.random(shots)
        out: NDArray[np.int64] = np.zeros((shots, self.n_qubits), dtype=np.int64)
        # u < p_I 即單位元（searchsorted 的 k = 0）：只對其餘 shot 查表，抽樣結果與整批查表逐位元相同
        # / u < p_I is the identity (k = 0): look up only the other shots, bit-identical to a full lookup
        hit = u >= self.probs[0]
        if hit.any():
            k = np.searchsorted(np.cumsum(self.probs), u[hit], side="right")
            out[hit] = _digits(self.n_qubits)[np.minimum(k, 4**self.n_qubits - 1)]
        return out

    def to_json(self) -> dict[str, Any]:
        labels = _labels(self.n_qubits)
        return {
            "n_qubits": self.n_qubits,
            "errors": {labels[i]: float(v) for i, v in enumerate(self.probs) if i and v > 0},
        }
