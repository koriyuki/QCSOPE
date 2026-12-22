"""T3 邏輯引擎：批次軌跡態向量（spec §8.5）/ the T3 logical engine: batched trajectory state vectors.

每個邏輯操作 = 理想邏輯動作（:mod:`qcsope.gatedefs`）∘ 邏輯錯誤通道。Pauli 通道以軌跡抽樣精確表示：
每個 shot 一條態向量，所有 shot 一起向量化（``psi[S, 2, …, 2]``，qubit q 在軸 q + 1，qubit 0 為
最高位）。中途量測、``reset`` 與古典控制的 ``rz_if`` 逐 shot 處理。
Each logical op = ideal logical action ∘ logical error channel. Pauli channels are represented
exactly by trajectory sampling: one state vector per shot, vectorized over shots. Mid-circuit
measurement, ``reset`` and the classically controlled ``rz_if`` are handled per shot.

這是唯一允許「理想閘 + 錯誤通道」的執行層；呼叫者 MUST 在 manifest 記錄
``abstraction_level = "logical"``。This is the only tier allowed to use "ideal gate + error channel";
callers MUST record ``abstraction_level = "logical"``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from qcsope.engines.t3.entry import NoiseFn, register_t3_engine
from qcsope.frontend.conditions import lower_conditions
from qcsope.frontend.ir import LogicalIR, LogicalOp
from qcsope.gatedefs import gate_matrix
from qcsope.kernels import kernel

__all__ = ["NoiseFn", "T3Engine", "T3Run"]

_SINGLE = {"h", "x", "y", "z", "s", "sdg", "t", "tdg", "rx", "ry", "rz", "u"}
_BEFORE = {"measure", "reset"}
#: 2-qubit 閘的 4×4 矩陣，基底 |b_q0 b_q1⟩（q0 為 qubits[0]，高位）/ 4×4 matrices in the basis
#: |b_q0 b_q1⟩ with q0 = qubits[0] the high bit
_TWO_QUBIT: dict[str, NDArray[np.complex128]] = {
    "cx": np.array([[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 0, 1], [0, 0, 1, 0]], dtype=np.complex128),
    "cz": np.diag([1, 1, 1, -1]).astype(np.complex128),
    "swap": np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, 1, 0, 0], [0, 0, 0, 1]], dtype=np.complex128),
}


@dataclass(frozen=True, slots=True)
class T3Run:
    """T3 的原始輸出 / raw T3 output.

    Attributes:
        bits: [shots, n_clbits] 的 0/1 / measured bits.
        error_events: 每個 shot 抽到的非恆等 Pauli 數 / non-identity Paulis drawn per shot.
    """

    bits: NDArray[np.int8]
    error_events: NDArray[np.int64]


class T3Engine:
    """批次軌跡 T3 引擎 / batched-trajectory T3 engine."""

    def __init__(self, rng: np.random.Generator, max_qubits: int = 12) -> None:
        self.rng = rng
        self.max_qubits = int(max_qubits)

    # -- state helpers ----------------------------------------------------------------------------------
    @staticmethod
    def _sl(n: int, fixed: dict[int, int], shots: slice | NDArray[np.bool_] = slice(None)) -> Any:
        idx: list[Any] = [shots]
        idx.extend(fixed.get(q, slice(None)) for q in range(n))
        return tuple(idx)

    @staticmethod
    def _batched(
        psi: NDArray[np.complex128], fn: Callable[[NDArray[np.complex128], int], NDArray[np.complex128]]
    ) -> NDArray[np.complex128]:
        """把 shot 軸當成高位 qubit，分成 2 的冪次大小的區塊交給狀態向量 kernel；``fn(flat, k)`` 的 k 是
        區塊的 shot 位元數（kernel 的 qubit 索引要加 k）/ treat the shot axis as high-order qubits and
        hand power-of-two blocks to the state-vector kernels; ``k`` is the block's number of shot bits
        (kernel qubit indices are offset by ``k``)."""
        psi = np.ascontiguousarray(psi)
        s = psi.shape[0]
        flat = psi.reshape(s, -1)
        start = 0
        for k in range(s.bit_length() - 1, -1, -1):
            size = 1 << k
            if not s & size:
                continue
            blk = flat[start : start + size].reshape(-1)
            flat[start : start + size] = fn(blk, k).reshape(size, -1)
            start += size
        return psi

    @classmethod
    def _apply_1q(
        cls, psi: NDArray[np.complex128], q: int, u: NDArray[np.complex128]
    ) -> NDArray[np.complex128]:
        """經由 ``sv_apply_1q`` kernel 套用 2×2 算符（spec §8.6）/ apply a 2×2 operator via ``sv_apply_1q``."""
        f = kernel("sv_apply_1q")
        uu = np.ascontiguousarray(u, dtype=np.complex128)
        return cls._batched(psi, lambda flat, k: f(flat, q + k, uu))

    @classmethod
    def _apply_2q(
        cls, psi: NDArray[np.complex128], q0: int, q1: int, u: NDArray[np.complex128]
    ) -> NDArray[np.complex128]:
        """經由 ``sv_apply_2q`` kernel 套用 4×4 算符（基底 |b_q0 b_q1⟩）/ apply a 4×4 operator via
        ``sv_apply_2q`` (basis |b_q0 b_q1⟩)."""
        f = kernel("sv_apply_2q")
        uu = np.ascontiguousarray(u, dtype=np.complex128)
        return cls._batched(psi, lambda flat, k: f(flat, q0 + k, q1 + k, uu))

    def _controlled_x(self, psi: NDArray[np.complex128], controls: Sequence[int], target: int) -> None:
        n = psi.ndim - 1
        fixed = {c: 1 for c in controls}
        a = self._sl(n, {**fixed, target: 0})
        b = self._sl(n, {**fixed, target: 1})
        tmp = psi[a].copy()
        psi[a] = psi[b]
        psi[b] = tmp

    def _controlled_z(self, psi: NDArray[np.complex128], qubits: Sequence[int]) -> None:
        n = psi.ndim - 1
        psi[self._sl(n, {q: 1 for q in qubits})] *= -1.0

    def _pauli(self, psi: NDArray[np.complex128], q: int, digit: NDArray[np.int64]) -> None:
        """逐 shot 套用 Pauli（數字 0..3 = I, X, Y, Z；忽略整體相位）/ per-shot Pauli (phase ignored)."""
        n = psi.ndim - 1
        flip = (digit == 1) | (digit == 2)
        phase = (digit == 2) | (digit == 3)
        if flip.any():
            psi[flip] = np.flip(psi[flip], axis=q + 1)
        if phase.any():
            psi[self._sl(n, {q: 1}, phase)] *= -1.0

    def _measure(self, psi: NDArray[np.complex128], q: int) -> NDArray[np.int8]:
        n = psi.ndim - 1
        one = psi[self._sl(n, {q: 1})]
        p1 = np.sum(np.abs(one.reshape(one.shape[0], -1)) ** 2, axis=1)
        tot = np.sum(np.abs(psi.reshape(psi.shape[0], -1)) ** 2, axis=1)
        p1 = np.clip(p1 / np.maximum(tot, 1e-300), 0.0, 1.0)
        b = (self.rng.random(psi.shape[0]) < p1).astype(np.int8)
        psi[self._sl(n, {q: 0}, b == 1)] = 0.0
        psi[self._sl(n, {q: 1}, b == 0)] = 0.0
        norm = np.sqrt(np.where(b == 1, p1, 1.0 - p1) * tot)
        psi /= np.maximum(norm, 1e-300).reshape((-1,) + (1,) * n)
        bits: np.ndarray = b
        return bits

    # -- run -------------------------------------------------------------------------------------------
    def run(self, ir: LogicalIR, shots: int, noise: NoiseFn | None = None) -> T3Run:
        """執行邏輯電路 / run a logical circuit.

        Raises:
            ValueError: qubit 太多、未知操作，或 ``rz_if`` 讀取尚未量測的 clbit / too many qubits, an
                unknown op, or ``rz_if`` on an unmeasured clbit.
        """
        ir = lower_conditions(ir)
        n = ir.n_qubits
        if n > self.max_qubits:
            raise ValueError(f"T3 supports ≤ {self.max_qubits} logical qubits / T3 最多 {self.max_qubits} 個")
        s = int(shots)
        psi = np.zeros((s,) + (2,) * n, dtype=np.complex128)
        psi[(slice(None),) + (0,) * n] = 1.0
        bits = np.zeros((s, ir.n_clbits), dtype=np.int8)
        measured = np.zeros(ir.n_clbits, dtype=bool)
        events = np.zeros(s, dtype=np.int64)

        def inject(i: int, op: LogicalOp) -> None:
            if noise is None:
                return
            for qs, ch in noise(i, op):
                if ch.error_probability <= 0.0:
                    continue
                dg = ch.sample(self.rng, s)
                events[:] += np.any(dg > 0, axis=1)
                for k, q in enumerate(qs):
                    if np.any(dg[:, k]):
                        self._pauli(psi, q, dg[:, k])

        for i, op in enumerate(ir.ops):
            name = op.name
            if name == "barrier":
                continue
            if name in _BEFORE:
                inject(i, op)
            if name in _SINGLE:
                psi = self._apply_1q(psi, op.qubits[0], gate_matrix(name, tuple(op.params)))
            elif name == "rz_if":
                c = op.clbits[0]
                if not measured[c]:
                    raise ValueError(f"rz_if 讀取尚未量測的 clbit {c} / unmeasured clbit")
                on = bits[:, c] == 1
                if on.any():
                    sub = self._apply_1q(psi[on], op.qubits[0], gate_matrix("rz", (float(op.params[0]),)))
                    psi[on] = sub
            elif name in _TWO_QUBIT:
                psi = self._apply_2q(psi, op.qubits[0], op.qubits[1], _TWO_QUBIT[name])
            elif name == "ccx":
                self._controlled_x(psi, op.qubits[:-1], op.qubits[-1])
            elif name == "ccz":
                self._controlled_z(psi, op.qubits)
            elif name == "cswap":
                c, a, b = op.qubits
                self._controlled_x(psi, (c, a), b)
                self._controlled_x(psi, (c, b), a)
                self._controlled_x(psi, (c, a), b)
            elif name == "measure":
                q = op.qubits[0]
                c = op.clbits[0] if op.clbits else q
                bits[:, c] = self._measure(psi, q)
                measured[c] = True
            elif name == "reset":
                q = op.qubits[0]
                outcome = self._measure(psi, q)
                if outcome.any():
                    self._pauli(psi, q, outcome.astype(np.int64))
            else:
                raise ValueError(f"T3 does not know op {name!r} / T3 不認識操作 {name!r}")
            if name not in _BEFORE:
                inject(i, op)
        return T3Run(bits, events)


# 後端經由 entry 取得引擎（spec §19.1：合約不帶 ignore_imports）/ backends reach the engine via entry
register_t3_engine(T3Engine)
