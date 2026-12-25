"""T3 邏輯引擎：批次軌跡態向量（spec §8.5）/ the T3 logical engine: batched trajectory state vectors.

每個邏輯操作 = 理想邏輯動作（:mod:`qcsope.gatedefs`）∘ 邏輯錯誤通道。Pauli 通道以軌跡抽樣精確表示：
每個 shot 一條態向量，一批 shot 一起向量化（``psi[S, 2, …, 2]``，qubit q 在軸 q + 1，qubit 0 為
最高位；S × 2^n ≤ ``MAX_AMPLITUDES``，其餘 shot 分批）。中途量測、``reset`` 與古典控制的 ``rz_if`` 逐 shot
處理。
Each logical op = ideal logical action ∘ logical error channel. Pauli channels are represented
exactly by trajectory sampling: one state vector per shot, vectorized over a batch of shots with
S × 2^n ≤ ``MAX_AMPLITUDES``. Mid-circuit measurement, ``reset`` and the classically controlled
``rz_if`` are handled per shot.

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
from qcsope.errors import SimulationError
from qcsope.frontend.conditions import lower_conditions
from qcsope.frontend.ir import LogicalIR, LogicalOp
from qcsope.gatedefs import gate_matrix
from qcsope.kernels import kernel

__all__ = ["MAX_AMPLITUDES", "NoiseFn", "T3Engine", "T3Run"]

_SINGLE = {"h", "x", "y", "z", "s", "sdg", "t", "tdg", "rx", "ry", "rz", "u"}
_BEFORE = {"measure", "reset"}
#: Pauli 數字 0..3 的 2×2 矩陣，與 :meth:`T3Engine._pauli` 相同（Y 取 Z·X，忽略整體相位）/ the 2×2
#: matrices of Pauli digits 0..3, as :meth:`T3Engine._pauli` applies them (Y as Z·X, phase ignored)
_PAULI_M = np.array(
    [[[1, 0], [0, 1]], [[0, 1], [1, 0]], [[0, 1], [-1, 0]], [[1, 0], [0, -1]]], dtype=np.complex128
)
#: 一批 shot 的振幅上限（2^23 個 complex128 = 128 MiB；含暫存約為三倍）：16 個邏輯 qubit 時每批 128 個
#: shot / cap on a batch's amplitudes (2^23 complex128 = 128 MiB, about three times that with temporaries):
#: 128 shots per batch at 16 logical qubits
MAX_AMPLITUDES = 1 << 23
#: 合併單 qubit 區段時每塊的 [元素 × shot] 上限（記憶體界限）/ cap on [items × shots] per folded block
_FOLD_BLOCK = 1 << 18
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
    """批次軌跡 T3 引擎 / batched-trajectory T3 engine.

    Args:
        rng: 亂數 / random numbers.
        max_qubits: 邏輯 qubit 上限（spec §4.3：16）；超過時 SIM-E003 / logical-qubit limit (spec §4.3: 16);
            more raise SIM-E003.
    """

    def __init__(self, rng: np.random.Generator, max_qubits: int = 16) -> None:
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

    @staticmethod
    def _product(a: NDArray[np.complex128]) -> NDArray[np.complex128]:
        """[L, S, 2, 2] 依序相乘（後者在左）成 [S, 2, 2]；對分歸約 / ordered product, later on the left."""
        while a.shape[0] > 1:
            if a.shape[0] % 2:
                a = np.concatenate([a, np.broadcast_to(np.eye(2, dtype=np.complex128), (1, *a.shape[1:]))])
            a = np.matmul(a[1::2], a[0::2])
        out: NDArray[np.complex128] = a[0]
        return out

    def _apply_per_shot(
        self, psi: NDArray[np.complex128], q: int, m: NDArray[np.complex128], hit: NDArray[np.bool_],
        ideal: NDArray[np.complex128],
    ) -> NDArray[np.complex128]:  # fmt: skip
        """沒抽到錯誤的 shot 共用同一個矩陣，經 ``sv_apply_1q`` kernel；其餘逐 shot 套用 / shots without
        errors share one matrix (via the ``sv_apply_1q`` kernel); the rest get their own."""
        clean = ~hit
        if clean.all():
            return self._apply_1q(psi, q, ideal)
        if clean.any():
            psi[clean] = self._apply_1q(psi[clean], q, ideal)
        sub = np.moveaxis(psi[hit], q + 1, 1)
        shape = sub.shape
        sub = np.einsum("sab,sbr->sar", m[hit], sub.reshape(shape[0], 2, -1)).reshape(shape)
        psi[hit] = np.moveaxis(sub, 1, q + 1)
        return psi

    def _fold_single(
        self, psi: NDArray[np.complex128], ops: Sequence[tuple[int, LogicalOp]], noise: NoiseFn | None,
        events: NDArray[np.int64],
    ) -> NDArray[np.complex128]:  # fmt: skip
        """一段連續單 qubit 閘（錯誤通道皆為單 qubit）：每個 qubit 的閘與抽到的 Pauli 依序乘成每 shot 一個
        2×2 矩陣再套用。Pauli 錯誤與其他 qubit 上的操作可交換，所以每個 qubit 內保序即與逐門模擬相同；亂數
        依原本逐通道的順序一次抽出（``random((C, S))`` 與 C 次 ``random(S)`` 逐值相同）/ a run of
        single-qubit gates whose channels are all single-qubit: per qubit, gates and sampled Paulis are
        multiplied into one 2×2 matrix per shot. Paulis commute with ops on other qubits, so keeping each
        qubit's order equals gate-by-gate simulation; the uniforms are drawn in the per-channel order
        (``random((C, S))`` equals C calls of ``random(S)``)."""
        s = psi.shape[0]
        # 每個 qubit 的序列：(是否為通道, 閘表或通道索引) / per qubit: (is channel, gate-table or channel index)
        items: dict[int, tuple[list[bool], list[int]]] = {}
        table: dict[tuple[str, tuple[float, ...]], int] = {}
        mats: list[NDArray[np.complex128]] = []
        probs: list[NDArray[np.float64]] = []
        for i, op in ops:
            key = (op.name, tuple(op.params))
            g = table.get(key)
            if g is None:
                g = table[key] = len(mats)
                mats.append(gate_matrix(*key))
            kinds, idx = items.setdefault(op.qubits[0], ([], []))
            kinds.append(False)
            idx.append(g)
            for qs, ch in noise(i, op) if noise is not None else ():
                if ch.error_probability <= 0.0:
                    continue
                kinds, idx = items.setdefault(qs[0], ([], []))
                kinds.append(True)
                idx.append(len(probs))
                probs.append(ch.probs)
        digit = np.zeros((0, s), dtype=np.int64)
        if probs:
            u = self.rng.random((len(probs), s))
            cum = np.cumsum(np.asarray(probs), axis=1)
            # searchsorted(side="right") = 累積值 ≤ u 的個數 / the count of cumulative values ≤ u
            digit = np.minimum((cum[:, None, :] <= u[:, :, None]).sum(axis=2), 3)
            events[:] += (digit > 0).sum(axis=0)
        gates = np.asarray(mats)
        for q, (kinds, idx) in items.items():
            chan = np.asarray(kinds, dtype=bool)
            pos = np.asarray(idx, dtype=np.int64)
            ideal = self._product(gates[pos[~chan]][:, None]) if (~chan).any() else np.eye(2)[None] + 0j
            d = digit[pos[chan]]
            hit = (d > 0).any(axis=0)
            if hit.any():
                a = np.empty((len(kinds), s, 2, 2), dtype=np.complex128)
                a[~chan] = gates[pos[~chan]][:, None]
                a[chan] = _PAULI_M[d]
                m = self._product(a)
            else:
                m = np.broadcast_to(ideal, (s, 2, 2))
            psi = self._apply_per_shot(psi, q, m, hit, ideal[0])
        return psi

    # -- run -------------------------------------------------------------------------------------------
    def run(self, ir: LogicalIR, shots: int, noise: NoiseFn | None = None) -> T3Run:
        """執行邏輯電路；shot 分批，使記憶體不隨 shot 數增加 / run a logical circuit; the shots are batched so
        that the memory does not grow with their number.

        Raises:
            SimulationError: SIM-E003，邏輯 qubit 超過 ``max_qubits`` / more logical qubits than the limit.
            ValueError: 未知操作，或 ``rz_if`` 讀取尚未量測的 clbit / an unknown op, or ``rz_if`` on an
                unmeasured clbit.
        """
        ir = lower_conditions(ir)
        n = ir.n_qubits
        if n > self.max_qubits:
            raise SimulationError(
                "SIM-E003",
                f"T3 最多 {self.max_qubits} 個邏輯 qubit，電路需要 {n} 個",
                f"T3 supports at most {self.max_qubits} logical qubits, the circuit needs {n}",
                "減少電路的 qubit 數，或提高 T3Engine.max_qubits",
                "use fewer qubits or raise T3Engine.max_qubits",
            )
        size = max(1, MAX_AMPLITUDES >> n)
        runs = [self._run_batch(ir, min(size, int(shots) - k), noise) for k in range(0, int(shots), size)]
        if len(runs) == 1:
            return runs[0]
        empty = T3Run(np.zeros((0, ir.n_clbits), dtype=np.int8), np.zeros(0, dtype=np.int64))
        return T3Run(
            np.concatenate([empty.bits, *(r.bits for r in runs)]),
            np.concatenate([empty.error_events, *(r.error_events for r in runs)]),
        )

    def _run_batch(self, ir: LogicalIR, s: int, noise: NoiseFn | None) -> T3Run:
        """一批 shot / one batch of shots."""
        n = ir.n_qubits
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
                if not dg.any():
                    continue
                events[:] += np.any(dg > 0, axis=1)
                for k, q in enumerate(qs):
                    if np.any(dg[:, k]):
                        self._pauli(psi, q, dg[:, k])

        ops = ir.ops
        n_ops = len(ops)
        block = max(1, _FOLD_BLOCK // (s * (n + 1)))
        i = 0
        while i < n_ops:
            # 連續單 qubit 閘（錯誤通道皆單 qubit）整段合併 / fold runs of single-qubit gates
            j = i
            seg: list[tuple[int, LogicalOp]] = []
            while (
                j < n_ops
                and len(seg) < block
                and ops[j].name in _SINGLE
                and all(len(qs) == 1 for qs, _ in (noise(j, ops[j]) if noise is not None else ()))
            ):
                seg.append((j, ops[j]))
                j += 1
            if len(seg) > 1:
                psi = self._fold_single(psi, seg, noise, events)
                i = j
                continue
            op = ops[i]
            i += 1
            name = op.name
            if name == "barrier":
                continue
            if name in _BEFORE:
                inject(i - 1, op)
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
                inject(i - 1, op)
        return T3Run(bits, events)


# 後端經由 entry 取得引擎（spec §19.1：合約不帶 ignore_imports）/ backends reach the engine via entry
register_t3_engine(T3Engine)
