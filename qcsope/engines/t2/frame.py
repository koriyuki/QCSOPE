"""向量化的 Pauli-frame 模擬器（spec §8.4）：Stim ``FlipSimulator`` 的薄配接層。

Vectorized Pauli-frame simulator (spec §8.4): a thin adapter over Stim's ``FlipSimulator`` (C. Gidney,
Quantum 5, 497 (2021)).

frame 記錄「相對於無雜訊參考執行」的 Pauli 誤差；Clifford 閘以共軛傳遞 frame，量測回傳結果相對
參考值是否翻轉 / the frame records the Pauli error relative to a noiseless reference run; Cliffords
propagate it by conjugation and measurements report flips relative to the reference.

亂數：Stim 的種子一律由傳入的 ``Generator`` 衍生（spec §8.4 規則 3）；換成另一個 ``Generator`` 時重新
設定種子。Stim 用自己的亂數產生器：同一個種子只在相同的 Stim 版本與平台上給出位元相同的樣本。Windows 與
Linux 的樣本不同（C++ 標準函式庫不同），但分佈相同；執行的 manifest 因此記錄 Stim 的版本與平台。

Randomness: Stim's seed always comes from the given ``Generator`` (spec §8.4 rule 3) and is set again when
another ``Generator`` is passed. Stim has a random number generator of its own: one seed gives bit-identical
samples only with the same Stim version on the same platform. Windows and Linux draw different samples (their
C++ standard libraries differ) of the same distribution; a run's manifest therefore records the Stim version
and the platform.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

import numpy as np
import stim

from qcsope.engines.t2.tableau import GATES

__all__ = ["CliffordLayer", "FrameSimulator", "joint_error_lines", "pack_bits", "stim_seed", "unpack_bits"]


def stim_seed(rng: np.random.Generator) -> int:
    """由 ``Generator`` 衍生的 Stim 種子 / a Stim seed derived from the ``Generator``."""
    return int(rng.integers(0, 2**63))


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


def joint_error_lines(
    joint: np.ndarray, sides: Sequence[tuple[int, int] | tuple[str, str] | None]
) -> list[str]:
    """一個聯合結果表的 Stim 指令（``CORRELATED_ERROR`` / ``ELSE_CORRELATED_ERROR`` 鏈，互斥且精確）。
    Stim lines for one joint outcome table: an exact chain of exclusive correlated errors.

    Args:
        joint: float[3, …, 3]，每一側一個軸；0 = 無、1 = X、2 = erasure / one axis per side; 0 = none,
            1 = X, 2 = erasure.
        sides: 每一側的 (資料 qubit, 旗標 qubit)，None 表示沒有該側。erasure 翻轉旗標，並以 1/2 機率
            翻轉資料 qubit / (data qubit, flag qubit) of each side, None when absent. An erasure flips
            the flag, and the data qubit with probability 1/2.
    """
    table = np.asarray(joint, dtype=float)
    kept = [k for k, s in enumerate(sides) if s is not None]
    table = table.sum(axis=tuple(k for k in range(table.ndim) if k not in kept))
    present = [s for s in sides if s is not None]
    outcomes: list[tuple[float, str]] = []
    for idx in np.ndindex(*table.shape):
        p = float(table[idx])
        if p <= 0.0 or not any(idx):
            continue
        targets = [""]
        for cat, (q, flag) in zip(idx, present, strict=True):
            if cat == 1:
                targets = [f"{t} X{q}" for t in targets]
            elif cat == 2:
                targets = [f"{t} X{flag}{extra}" for t in targets for extra in ("", f" X{q}")]
        outcomes.extend((p / len(targets), t) for t in targets)
    lines: list[str] = []
    left = 1.0
    for p, t in outcomes:
        # 條件機率：前面的結果都沒有發生 / conditional on none of the earlier outcomes
        cond = min(1.0, p / left) if left > 0.0 else 0.0
        lines.append(f"{'ELSE_' if lines else ''}CORRELATED_ERROR({cond!r}){t}")
        left -= p
    return lines


def _check_probabilities(name: str, p: np.ndarray) -> None:
    """機率必須在 [0, 1]（容許 1e-9 的捨入；NaN 不通過）/ probabilities must lie in [0, 1] (1e-9 of rounding
    allowed; NaN fails)."""
    if not np.all((p >= -1e-9) & (p <= 1.0 + 1e-9)):
        raise ValueError(f"{name} 必須在 [0, 1] / {name} must lie in [0, 1]")


def _distinct_passes(qubits: np.ndarray) -> Iterator[np.ndarray]:
    """把索引分成 qubit 不重複的批次，同一 qubit 的先後順序不變 / index batches without repeated qubits,
    keeping the order of each qubit."""
    todo = np.arange(qubits.size)
    while todo.size:
        _, first = np.unique(qubits[todo], return_index=True)
        sel = todo[np.sort(first)]
        yield sel
        todo = np.setdiff1d(todo, sel, assume_unique=True)


class FrameSimulator:
    """``shots`` 個 shot 的 Pauli frame（X、Z、erasure 遮罩皆為 uint64[n_qubits, ⌈shots/64⌉]）。
    Pauli frames for ``shots`` shots (X, Z and the erasure mask are uint64[n_qubits, ⌈shots/64⌉])."""

    def __init__(self, n_qubits: int, shots: int) -> None:
        if n_qubits < 1 or shots < 1:
            raise ValueError("n_qubits ≥ 1 and shots ≥ 1")
        self.n = int(n_qubits)
        self.shots = int(shots)
        self.words = (self.shots + 63) // 64
        self._rng: np.random.Generator | None = None
        self._sim = stim.FlipSimulator(
            batch_size=self.shots, num_qubits=self.n, disable_stabilizer_randomization=True, seed=0
        )
        self.erased = np.zeros((self.n, self.words), dtype=np.uint64)

    # -- state ---------------------------------------------------------------------------------
    def _packed(self, which: str) -> np.ndarray:
        xs, zs, ms, _, _ = self._sim.to_numpy(
            bit_packed=True, output_xs=which == "x", output_zs=which == "z", output_measure_flips=which == "m"
        )
        by = {"x": xs, "z": zs, "m": ms}[which]
        out = np.zeros((by.shape[0], self.words * 8), dtype=np.uint8)
        out[:, : by.shape[1]] = by
        words: np.ndarray = out.view(np.uint64)
        return words

    @property
    def fx(self) -> np.ndarray:
        """X frame 的副本 uint64[n, ⌈shots/64⌉] / a copy of the X frame."""
        return self._packed("x")[: self.n]

    @property
    def fz(self) -> np.ndarray:
        """Z frame 的副本 uint64[n, ⌈shots/64⌉] / a copy of the Z frame."""
        return self._packed("z")[: self.n]

    def _qubits(self, qubits: np.ndarray | Sequence[int]) -> np.ndarray:
        q = np.asarray(qubits, dtype=np.int64).reshape(-1)
        if np.any((q < 0) | (q >= self.n)):
            raise IndexError(f"qubit 超出範圍 / qubit out of range 0..{self.n - 1}")
        return q

    def _noise(self, rng: np.random.Generator, lines: Sequence[str]) -> None:
        """以 ``rng`` 衍生的種子執行 Stim 雜訊指令 / run Stim noise lines seeded from ``rng``."""
        if rng is not self._rng:
            self._sim = self._sim.copy(seed=stim_seed(rng))
            self._rng = rng
        self._sim.do(stim.Circuit("\n".join(lines)))

    # -- Clifford propagation ------------------------------------------------------------------
    def apply_clifford_layer(self, layer: CliffordLayer) -> None:
        for name, qs in layer.ops:
            self.apply(name, qs)

    def apply(self, name: str, qs: Sequence[int]) -> None:
        if name == "i":
            return
        if name not in GATES:
            raise ValueError(f"未支援的閘 / unsupported gate: {name}")
        self._sim.do(stim.CircuitInstruction(GATES[name], self._qubits(qs).tolist()))

    # -- noise ---------------------------------------------------------------------------------
    def inject(self, qubits: np.ndarray, probs: np.ndarray, rng: np.random.Generator) -> None:
        """每個 qubit、每個 shot 以 ``probs[k] = (p_x, p_y, p_z, p_e)`` 注入 Pauli 與 erasure
        （Stim 的 ``PAULI_CHANNEL_1`` 與 ``HERALDED_ERASE``）；qubit 可重複。
        Inject a Pauli and an erasure per qubit and shot with ``probs[k] = (p_x, p_y, p_z, p_e)``
        (Stim's ``PAULI_CHANNEL_1`` and ``HERALDED_ERASE``); qubits may repeat.

        Raises:
            ValueError: 機率不在 [0, 1]，或 p_x + p_y + p_z > 1 / a probability outside [0, 1], or
                p_x + p_y + p_z > 1.
        """
        q = self._qubits(qubits)
        pr = np.broadcast_to(np.asarray(probs, dtype=np.float64), (q.size, 4))
        _check_probabilities("(p_x, p_y, p_z, p_e)", pr)
        _check_probabilities("p_x + p_y + p_z", pr[:, :3].sum(axis=1))
        pr = np.clip(pr, 0.0, 1.0)
        paulis = pr[:, :3] / np.maximum(1.0, pr[:, :3].sum(axis=1))[:, None]
        lines = []
        rows, inv = np.unique(paulis, axis=0, return_inverse=True)
        for k, (px, py, pz) in enumerate(rows.tolist()):
            if px or py or pz:
                targets = " ".join(map(str, q[inv.reshape(-1) == k].tolist()))
                lines.append(f"PAULI_CHANNEL_1({px!r}, {py!r}, {pz!r}) {targets}")
        erased_q: list[int] = []
        values, inv = np.unique(pr[:, 3], return_inverse=True)
        for k, pe in enumerate(values.tolist()):
            if pe:
                sel = q[inv.reshape(-1) == k].tolist()
                erased_q += sel
                lines.append(f"HERALDED_ERASE({pe!r}) {' '.join(map(str, sel))}")
        if lines:
            start = self._sim.num_measurements
            self._noise(rng, lines)
            self._flag_erasures(np.asarray(erased_q, dtype=np.int64), start)

    def _flag_erasures(self, qubits: np.ndarray, start: int) -> None:
        """量測紀錄 ``start:`` 是 ``qubits`` 的 erasure 預告 / records from ``start`` herald ``qubits``."""
        if qubits.size:
            np.bitwise_or.at(self.erased, qubits, self._packed("m")[start:])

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

    def depolarize2(self, a: int, b: int, p: float, rng: np.random.Generator) -> None:
        """以機率 p 在 (a, b) 上套用 15 個非單位雙 qubit Pauli 之一（均分）/ with probability p apply
        one of the 15 non-identity two-qubit Paulis to (a, b), equally likely.

        Raises:
            ValueError: p 不在 [0, 15/16] / p outside [0, 15/16].
        """
        if not 0.0 <= p <= 15.0 / 16.0:
            raise ValueError(f"p 必須在 [0, 15/16] / p must lie in [0, 15/16], got {p!r}")
        qa, qb = self._qubits((a, b)).tolist()
        self._noise(rng, [f"DEPOLARIZE2({float(p)!r}) {qa} {qb}"])

    def inject_pauli_mask(self, qubits: np.ndarray, x: np.ndarray, z: np.ndarray) -> None:
        """依給定的 bool[k, shots] 遮罩套用 X / Z（相關錯誤群組用）/ apply given X / Z masks."""
        q = self._qubits(qubits)
        for pauli, mask in (("CX", x), ("CZ", z)):
            m = np.asarray(mask, dtype=bool).reshape(q.size, self.shots)
            if m.any():
                # 遮罩寫入量測紀錄，再以紀錄控制的 Pauli 套用 / masks enter the measurement record and act
                # through record-controlled Paulis
                self._sim.append_measurement_flips(m)
                pairs = " ".join(f"rec[{k - q.size}] {t}" for k, t in enumerate(q.tolist()))
                self._sim.do(stim.Circuit(f"{pauli} {pairs}"))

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
        np.bitwise_or.at(self.erased, qubits, pack_bits(m))
        x, z = rng.integers(0, 2, (2, *m.shape), dtype=bool)
        self.inject_pauli_mask(qubits, m & x, m & z)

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
        # 旗標 qubit 放在資料 qubit 之後，量測後歸零 / flag qubits sit after the data qubits and are reset
        # once measured
        f = self.n
        lines, flagged = [], []
        for t, a, b in zip(table.clip(0.0, 1.0).reshape(k, 3, 3), qa.tolist(), qb.tolist(), strict=True):
            sides = []
            for q in (a, b):
                sides.append((q, f) if q >= 0 else None)
                if q >= 0:
                    flagged.append(q)
                    f += 1
            lines += joint_error_lines(t, sides)
        if not lines:
            return
        flags = " ".join(map(str, range(self.n, f)))
        start = self._sim.num_measurements
        self._noise(rng, [*lines, f"MR {flags}"])
        fq = np.asarray(flagged, dtype=np.int64)
        self._flag_erasures(fq, start)
        # 指令鏈只帶 X 部分；被抹除的 qubit 再加上隨機的 Z，成為均勻的 Pauli / the chain carries the X
        # part only; a random Z on the erased qubits makes their Pauli uniform
        hit = unpack_bits(self._packed("m")[start:], self.shots)
        self.inject_pauli_mask(fq, np.zeros_like(hit), hit & rng.integers(0, 2, hit.shape, dtype=bool))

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
        q = self._qubits(qubits)
        bases = np.broadcast_to(
            np.asarray(list(basis) if isinstance(basis, str) and len(basis) > 1 else basis), q.shape
        )
        bad = [str(b) for b in bases if b not in ("X", "Z")]
        if bad:
            raise ValueError(f"basis 必須是 Z 或 X / basis must be Z or X: {bad[0]!r}")
        out = np.zeros((q.size, self.shots), dtype=bool)
        for sel in _distinct_passes(q):
            is_z = bases[sel] == "Z"
            fx = unpack_bits(self.fx[q[sel]], self.shots)
            fz = unpack_bits(self.fz[q[sel]], self.shots)
            out[sel] = np.where(is_z[:, None], fx, fz)
            fresh = (
                np.zeros(fx.shape, dtype=bool) if rng is None else rng.integers(0, 2, fx.shape, dtype=bool)
            )
            self.inject_pauli_mask(
                q[sel], np.where(is_z[:, None], False, fx ^ fresh), np.where(is_z[:, None], fz ^ fresh, False)
            )
        return out

    def erased_mask(self, qubits: np.ndarray) -> np.ndarray:
        return unpack_bits(self.erased[np.asarray(qubits, dtype=np.int64)], self.shots)
