"""向量化的 Pauli-frame 模擬器（spec §8.4）：每個 qubit 的 X、Z frame 以 uint64 封裝、跨 shot 並行。

Vectorized Pauli-frame simulator (spec §8.4): per-qubit X and Z frames packed into uint64 words, in
parallel across shots.

frame 記錄「相對於無雜訊參考執行」的 Pauli 誤差；Clifford 閘以共軛傳遞 frame，量測回傳結果相對
參考值是否翻轉。這是 Stim（Gidney 2021）的同一個想法 / the frame records the Pauli error relative to
a noiseless reference run; Cliffords propagate it by conjugation and measurements report flips relative
to the reference (the idea behind Stim, Gidney 2021).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from qcsope.kernels import kernel

__all__ = ["CliffordLayer", "FrameSimulator", "pack_bits", "unpack_bits"]


def pack_bits(b: np.ndarray) -> np.ndarray:
    """bool[..., shots] → uint64[..., ⌈shots/64⌉]（shot k 在字 k//64 的位元 k%64）/ pack shot bits."""
    b = np.asarray(b, dtype=bool)
    shots = b.shape[-1]
    words = max(1, (shots + 63) // 64)
    pad = np.zeros((*b.shape[:-1], words * 64), dtype=bool)
    pad[..., :shots] = b
    by = np.packbits(pad.reshape(*b.shape[:-1], words, 64), axis=-1, bitorder="little")
    return by.view(np.uint64).reshape(*b.shape[:-1], words)


def unpack_bits(w: np.ndarray, shots: int) -> np.ndarray:
    """:func:`pack_bits` 的反函數 / inverse of :func:`pack_bits`."""
    w = np.ascontiguousarray(w, dtype=np.uint64)
    by = w.view(np.uint8).reshape(*w.shape[:-1], w.shape[-1] * 8)
    bits = np.unpackbits(by, axis=-1, bitorder="little").astype(bool)
    return bits[..., :shots]


@dataclass(frozen=True, slots=True)
class CliffordLayer:
    """一層 Clifford 操作 ``(name, qubits)``；name ∈ {h, s, sdg, x, y, z, cx, cz, i} / one layer of ops."""

    ops: tuple[tuple[str, tuple[int, ...]], ...]

    @staticmethod
    def of(*ops: tuple[str, Sequence[int]]) -> CliffordLayer:
        return CliffordLayer(tuple((name, tuple(int(q) for q in qs)) for name, qs in ops))


def _check_probabilities(name: str, p: np.ndarray) -> None:
    """機率必須在 [0, 1]（容許 1e-9 的捨入；NaN 不通過）/ probabilities must lie in [0, 1] (1e-9 of rounding
    allowed; NaN fails)."""
    if not np.all((p >= -1e-9) & (p <= 1.0 + 1e-9)):
        raise ValueError(f"{name} 必須在 [0, 1] / {name} must lie in [0, 1]")


class FrameSimulator:
    """``shots`` 個 shot 的 Pauli frame（X、Z、erasure 遮罩皆為 uint64[n_qubits, ⌈shots/64⌉]）。
    Pauli frames for ``shots`` shots (X, Z and the erasure mask are uint64[n_qubits, ⌈shots/64⌉])."""

    def __init__(self, n_qubits: int, shots: int) -> None:
        if n_qubits < 1 or shots < 1:
            raise ValueError("n_qubits ≥ 1 and shots ≥ 1")
        self.n = int(n_qubits)
        self.shots = int(shots)
        self.words = (self.shots + 63) // 64
        self.fx = np.zeros((self.n, self.words), dtype=np.uint64)
        self.fz = np.zeros((self.n, self.words), dtype=np.uint64)
        self.erased = np.zeros((self.n, self.words), dtype=np.uint64)
        # 最後一個字中不存在的 shot 位元保持 0 / bits beyond ``shots`` stay 0
        self._valid = pack_bits(np.ones(self.shots, dtype=bool))[0]

    # -- Clifford propagation ------------------------------------------------------------------
    def apply_clifford_layer(self, layer: CliffordLayer) -> None:
        for name, qs in layer.ops:
            self.apply(name, qs)

    def apply(self, name: str, qs: Sequence[int]) -> None:
        fx, fz = self.fx, self.fz
        if name in ("x", "y", "z", "i"):
            return  # Pauli 閘不改變 frame（只改變參考）/ Paulis leave the frame unchanged
        if name == "h":
            (q,) = qs
            fx[q], fz[q] = fz[q].copy(), fx[q].copy()
        elif name in ("s", "sdg"):
            (q,) = qs
            fz[q] ^= fx[q]
        elif name == "cx":
            a, b = qs
            fx[b] ^= fx[a]
            fz[a] ^= fz[b]
        elif name == "cz":
            kernel("frame_cz_layer")(fx, fz, np.asarray(qs, dtype=np.int64).reshape(1, 2))
        else:
            raise ValueError(f"未支援的閘 / unsupported gate: {name}")

    # -- noise ---------------------------------------------------------------------------------
    def inject(self, qubits: np.ndarray, probs: np.ndarray, rng: np.random.Generator) -> None:
        """每個 qubit、每個 shot 以 ``probs[k] = (p_x, p_y, p_z, p_e)`` 注入 Pauli 與 erasure（經由
        ``frame_inject`` kernel；亂數鍵由 ``rng`` 給定，spec §8.6、§23.5 規則 5）。
        Inject a Pauli and an erasure per qubit and shot with ``probs[k] = (p_x, p_y, p_z, p_e)``
        through the ``frame_inject`` kernel (random keys from ``rng``).

        重複的 qubit 依序分批注入（等同逐一 XOR）/ repeated qubits are injected in successive passes.

        Raises:
            ValueError: 機率不在 [0, 1]，或 p_x + p_y + p_z > 1 / a probability outside [0, 1], or
                p_x + p_y + p_z > 1.
        """
        qubits = np.asarray(qubits, dtype=np.int64).reshape(-1)
        pr = np.ascontiguousarray(np.broadcast_to(np.asarray(probs, dtype=np.float64), (qubits.size, 4)))
        _check_probabilities("(p_x, p_y, p_z, p_e)", pr)
        _check_probabilities("p_x + p_y + p_z", pr[:, :3].sum(axis=1))
        inject = kernel("frame_inject")
        todo = np.arange(qubits.size)
        while todo.size:
            _, first = np.unique(qubits[todo], return_index=True)
            sel = todo[np.sort(first)]
            qs = qubits[sel]
            x = np.ascontiguousarray(self.fx[qs])
            z = np.ascontiguousarray(self.fz[qs])
            e = np.ascontiguousarray(self.erased[qs])
            keys = rng.integers(
                0, np.iinfo(np.uint64).max, size=(qs.size, self.words, 4), dtype=np.uint64, endpoint=True
            )
            inject(x, z, e, np.ascontiguousarray(pr[sel]), keys)
            # 最後一個字中不存在的 shot 位元保持 0 / bits beyond ``shots`` stay 0
            self.fx[qs] = x & self._valid
            self.fz[qs] = z & self._valid
            self.erased[qs] = e & self._valid
            todo = np.setdiff1d(todo, sel, assume_unique=True)

    def inject_pauli(
        self,
        qubits: np.ndarray,
        p_x: np.ndarray,
        p_y: np.ndarray,
        p_z: np.ndarray,
        rng: np.random.Generator,
    ) -> None:
        """每個 qubit 各自以 (p_x, p_y, p_z) 抽 Pauli 誤差（每個 shot 獨立）/ draw one Pauli per qubit
        and shot."""
        qubits = np.asarray(qubits, dtype=np.int64)
        px, py, pz = (np.broadcast_to(np.asarray(v, dtype=float), qubits.shape) for v in (p_x, p_y, p_z))
        self.inject(qubits, np.stack([px, py, pz, np.zeros(qubits.shape)], axis=-1), rng)

    def inject_erasure(self, qubits: np.ndarray, p_e: np.ndarray, rng: np.random.Generator) -> None:
        """以 p_e 抹除：設定 erasure 遮罩並套用均勻隨機的 Pauli（I、X、Y、Z 各 1/4）/ erase with
        probability p_e: set the mask and apply a uniformly random Pauli."""
        qubits = np.asarray(qubits, dtype=np.int64)
        pe = np.broadcast_to(np.asarray(p_e, dtype=float), qubits.shape)
        z = np.zeros(qubits.shape)
        self.inject(qubits, np.stack([z, z, z, pe], axis=-1), rng)

    def inject_pauli_mask(self, qubits: np.ndarray, x: np.ndarray, z: np.ndarray) -> None:
        """依給定的 bool[k, shots] 遮罩套用 X / Z（相關錯誤群組用）/ apply given X / Z masks."""
        qubits = np.asarray(qubits, dtype=np.int64)
        np.bitwise_xor.at(self.fx, qubits, pack_bits(np.asarray(x, dtype=bool)))
        np.bitwise_xor.at(self.fz, qubits, pack_bits(np.asarray(z, dtype=bool)))

    def erase_mask(self, qubits: np.ndarray, mask: np.ndarray, rng: np.random.Generator) -> None:
        """抹除給定的 (qubit, shot)：設定 erasure 遮罩並套用均勻隨機的 Pauli（與 :meth:`inject_erasure`
        相同的語意，但事件由呼叫端決定）。
        Erase the given (qubit, shot) entries: set the mask and apply a uniformly random Pauli (the
        semantics of :meth:`inject_erasure`, with the events chosen by the caller).

        Args:
            qubits: int64[k]（可重複）/ int64[k] (may repeat).
            mask: bool[k, shots].
        """
        qubits = np.asarray(qubits, dtype=np.int64).reshape(-1)
        m = np.asarray(mask, dtype=bool).reshape(qubits.size, self.shots)
        if not m.any():
            return
        words = pack_bits(m)
        np.bitwise_or.at(self.erased, qubits, words)
        np.bitwise_xor.at(self.fx, qubits, pack_bits(m & (rng.random(m.shape) < 0.5)))
        np.bitwise_xor.at(self.fz, qubits, pack_bits(m & (rng.random(m.shape) < 0.5)))

    def inject_joint(
        self, qa: np.ndarray, qb: np.ndarray, joint: np.ndarray, rng: np.random.Generator
    ) -> None:
        """成對的相關錯誤（例如一個 fusion 的 primal 與 dual 邊）：第 k 對每個 shot 由 ``joint[k]``
        （3×3，結果 0 = 無、1 = X、2 = erasure）抽一個聯合結果，套到 qubit ``qa[k]``、``qb[k]``；
        −1 表示該側沒有 qubit。
        Correlated pair errors (e.g. the primal and dual edge of one fusion): pair k draws one joint
        outcome per shot from ``joint[k]`` (3×3; 0 = none, 1 = X, 2 = erasure) and applies it to qubits
        ``qa[k]`` and ``qb[k]``; −1 means no qubit on that side.
        """
        qa = np.asarray(qa, dtype=np.int64).reshape(-1)
        qb = np.asarray(qb, dtype=np.int64).reshape(-1)
        k = qa.size
        table = np.asarray(joint, dtype=float).reshape(k, 9)
        _check_probabilities("joint", table)
        if np.abs(table.sum(axis=1) - 1.0).max(initial=0.0) > 1e-6:
            raise ValueError(
                "每一對的 joint 機率總和必須是 1 / each pair's joint probabilities must sum to 1"
            )
        cdf = np.cumsum(table, axis=1)
        cdf[:, -1] = 1.0
        u = rng.random((self.shots, k, 1))
        cat = (u > cdf[None, :, :]).sum(axis=2)  # [shots, k]
        for q, side in ((qa, cat // 3), (qb, cat % 3)):
            sel = q >= 0
            if not sel.any():
                continue
            st = side[:, sel].T  # [m, shots]
            self.inject_pauli_mask(q[sel], st == 1, np.zeros(st.shape, dtype=bool))
            self.erase_mask(q[sel], st == 2, rng)

    def inject_group(
        self,
        qubits: np.ndarray,
        p_event: float,
        unit_of: np.ndarray,
        p_unit: np.ndarray,
        effect: str,
        rng: np.random.Generator,
    ) -> None:
        """共同原因的相關錯誤群組（spec §14.2 ``CorrelatedErrorGroup``）：每個 shot 以 ``p_event`` 觸發，
        觸發時單元 u 以 ``p_unit[u]`` 被擊中，擊中單元的所有 qubit 一起受 ``effect``（``erase``、
        ``flip`` = X，或 ``erase_or_flip`` 各 ½）。
        A shared-cause correlated group (spec §14.2): fires per shot with ``p_event``; when it fires,
        unit u is hit with ``p_unit[u]`` and every qubit of a hit unit takes ``effect``.

        Args:
            qubits: int64[k]；unit_of: 每個 qubit 的單元 int64[k] / each qubit's unit.
        """
        qubits = np.asarray(qubits, dtype=np.int64).reshape(-1)
        unit_of = np.asarray(unit_of, dtype=np.int64).reshape(-1)
        pu = np.asarray(p_unit, dtype=float).reshape(-1)
        _check_probabilities("p_event", np.asarray(p_event, dtype=float))
        _check_probabilities("p_unit", pu)
        fire = rng.random(self.shots) < p_event
        if not fire.any():
            return
        rows = np.flatnonzero(fire)
        hit_u = rng.random((rows.size, pu.size)) < pu[None, :]
        full = np.zeros((qubits.size, self.shots), dtype=bool)
        full[:, rows] = hit_u[:, unit_of].T
        none = np.zeros(full.shape, dtype=bool)
        if effect == "erase":
            self.erase_mask(qubits, full, rng)
        elif effect == "flip":
            self.inject_pauli_mask(qubits, full, none)
        elif effect == "erase_or_flip":
            which = np.zeros(full.shape, dtype=bool)
            which[:, rows] = (rng.random(hit_u.shape) < 0.5)[:, unit_of].T
            self.erase_mask(qubits, full & which, rng)
            self.inject_pauli_mask(qubits, full & ~which, none)
        else:
            raise ValueError(f"unknown group effect {effect!r} / 未知的群組效應")

    # -- measurement ---------------------------------------------------------------------------
    def measure(
        self, qubits: np.ndarray, basis: np.ndarray | str = "Z", rng: np.random.Generator | None = None
    ) -> np.ndarray:
        """量測結果相對參考值的翻轉 bool[k, shots]；basis 每個 qubit 為 'Z' 或 'X'。
        Flips relative to the reference, bool[k, shots]; basis per qubit is 'Z' or 'X'.

        量測後，與量測基底共軛的 frame 分量被隨機化（塌縮後該分量無意義）；``rng`` 為 None 時清零。
        After measuring, the frame component conjugate to the basis is randomized (it is meaningless
        after the collapse); cleared when ``rng`` is None.
        """
        qubits = np.asarray(qubits, dtype=np.int64)
        bases = np.broadcast_to(
            np.asarray(list(basis) if isinstance(basis, str) and len(basis) > 1 else basis), qubits.shape
        )
        out = np.zeros((len(qubits), self.shots), dtype=bool)
        for k, (q, b) in enumerate(zip(qubits, bases, strict=True)):
            if b == "Z":
                out[k] = unpack_bits(self.fx[q], self.shots)
                self.fz[q] = self._random(rng)
            elif b == "X":
                out[k] = unpack_bits(self.fz[q], self.shots)
                self.fx[q] = self._random(rng)
            else:
                raise ValueError(f"basis 必須是 Z 或 X / basis must be Z or X: {b!r}")
        return out

    def erased_mask(self, qubits: np.ndarray) -> np.ndarray:
        return unpack_bits(self.erased[np.asarray(qubits, dtype=np.int64)], self.shots)

    def _random(self, rng: np.random.Generator | None) -> np.ndarray:
        if rng is None:
            return np.zeros(self.words, dtype=np.uint64)
        return np.asarray(pack_bits(rng.random(self.shots) < 0.5)[0], dtype=np.uint64)
