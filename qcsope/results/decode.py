"""結果解碼（spec §13.2）：只使用探測器 id 與點擊時間，不讀取模擬的真實成因。

Result decoding (spec §13.2): uses only detector ids and click times — never the simulated ground
truth.

dual-rail／偏振：只有 rail0 點擊 → 0；只有 rail1 → 1；皆無 → erased；皆有 → invalid。herald 探測器未點擊
→ aborted_herald。點擊必須落在 PIR 的偵測視窗內才算數。
Dual-rail / polarization: rail0 only → 0; rail1 only → 1; neither → erased; both → invalid. A missing
herald click → aborted_herald. Clicks count only inside the PIR detection windows.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from qcsope.results.events import EventBatch

__all__ = [
    "FUSION_CHANNEL",
    "SHOT_CLASSES",
    "DecodedShots",
    "classify_clicks",
    "decode_events",
    "decode_frame",
]

SHOT_CLASSES = ("accepted", "aborted_herald", "erased", "invalid")
#: fusion 位元通道名稱的前綴 / prefix of fusion-bit channel names.
FUSION_CHANNEL = "fusion:"


@dataclass(frozen=True, slots=True)
class DecodedShots:
    """每個 shot 的分類與位元串 / per-shot class and bitstring."""

    shot_class: NDArray[np.int8]  # SHOT_CLASSES 的索引 / index into SHOT_CLASSES
    bits: NDArray[np.int8]  # [n_shots, n_clbits]，未接受者為 −1 / −1 where not accepted

    def counts(self) -> dict[str, int]:
        """接受的 shot：位元串 → 次數 / accepted shots: bitstring → count."""
        acc = self.bits[self.shot_class == 0]
        if acc.shape[1] == 0:
            return {"": len(acc)} if len(acc) else {}
        rows, n = np.unique(acc, axis=0, return_counts=True)
        out = {"".join(str(int(b)) for b in row): int(k) for row, k in zip(rows, n, strict=True)}
        return dict(sorted(out.items()))

    def class_counts(self) -> dict[str, int]:
        """各分類的 shot 數 / shots per class."""
        return {name: int(np.sum(self.shot_class == i)) for i, name in enumerate(SHOT_CLASSES)}


def _clicked(events: EventBatch, windows: Mapping[str, tuple[float, float]]) -> NDArray[np.bool_]:
    """[n_shots, n_detectors]：視窗內是否點擊 / clicked inside the window."""
    n_det = len(events.detector_table)
    out = np.zeros((events.n_shots, n_det), dtype=bool)
    if len(events) == 0:
        return out
    t_rel = events.t_click_s - events.shot * events.slot_s
    keep = np.ones(len(events), dtype=bool)
    for j, det in enumerate(events.detector_table):
        if det in windows:
            start, width = windows[det]
            sel = events.detector == j
            keep[sel] &= (t_rel[sel] >= start) & (t_rel[sel] <= start + width)
    out[events.shot[keep], events.detector[keep]] = True
    return out


def classify_clicks(
    clicked: NDArray[np.bool_],
    detector_table: Sequence[str],
    logical_bits: Sequence[tuple[int, tuple[str, str]]],
    heralds: Sequence[str],
    n_clbits: int,
) -> DecodedShots:
    """由點擊樣式分類 / classify from click patterns.

    Args:
        clicked: bool[n_shots, n_detectors]（視窗內）/ clicks inside the windows.
        logical_bits: (clbit, 兩軌探測器)；clbit < 0 只要求剛好一軌點擊，不寫入位元 / (clbit, rails); a
            negative clbit only requires exactly one click and writes no bit.
        detector_table: 欄位對應的探測器 / detector of each column.
    """
    idx = {d: j for j, d in enumerate(detector_table)}
    n = clicked.shape[0]
    cls = np.zeros(n, dtype=np.int8)
    bits = np.zeros((n, n_clbits), dtype=np.int8)  # 沒寫入的 clbit 為 0 / unwritten clbits are 0
    herald_ok = np.ones(n, dtype=bool)
    for h in heralds:
        herald_ok &= clicked[:, idx[h]]
    erased = np.zeros(n, dtype=bool)
    invalid = np.zeros(n, dtype=bool)
    for clbit, (r0, r1) in logical_bits:
        c0, c1 = clicked[:, idx[r0]], clicked[:, idx[r1]]
        if clbit >= 0:
            bits[:, clbit] = c1 & ~c0
        erased |= ~c0 & ~c1
        invalid |= c0 & c1
    cls[invalid] = 3
    cls[erased] = 2
    cls[~herald_ok] = 1
    bits[cls != 0] = -1
    return DecodedShots(cls, bits)


def decode_events(
    events: EventBatch,
    logical_bits: Sequence[tuple[int, tuple[str, str]]],
    heralds: Sequence[str],
    windows: Mapping[str, tuple[float, float]],
    n_clbits: int,
    measurements: Sequence[Mapping[str, Any]] | None = None,
) -> DecodedShots:
    """解碼事件 / decode events.

    Args:
        logical_bits: (clbit, (rail0 探測器, rail1 探測器))。
        heralds: 必須點擊的 herald 探測器 / herald detectors that must click.
        windows: 探測器 → (視窗起點, 寬度)（相對於 shot 起點）/ detector → (start, width) from shot start.
        measurements: FBQC 程式的量測紀錄（PIR ``metadata["measurements"]``）；給定時以
            :func:`decode_frame` 做 Pauli frame XOR / an FBQC program's measurement records; when given,
            bits are decoded with the Pauli-frame XOR of :func:`decode_frame`.
    """
    if measurements is not None:
        return decode_frame(events, measurements, heralds, n_clbits)
    return classify_clicks(_clicked(events, windows), events.detector_table, logical_bits, heralds, n_clbits)


def _window_clicks(
    events: EventBatch, t_rel: NDArray[np.float64], det: str, start: float, width: float
) -> NDArray[np.bool_]:
    out = np.zeros(events.n_shots, dtype=bool)
    if det not in events.detector_table:
        return out
    j = events.detector_table.index(det)
    sel = (events.detector == j) & (t_rel >= start) & (t_rel <= start + width)
    out[events.shot[sel]] = True
    return out


def decode_frame(
    events: EventBatch,
    measurements: Sequence[Mapping[str, Any]],
    heralds: Sequence[str],
    n_clbits: int,
) -> DecodedShots:
    """FBQC 程式的點擊解碼與 Pauli frame XOR（spec §11、§13.2）/ click decoding of an FBQC program with
    the Pauli-frame XOR.

    每筆量測紀錄需有 ``signal``、``basis``、``detectors``（rail0, rail1）、``t_s``、``window_s``、
    ``x_signals``、``z_signals``、``z_const`` 與 ``clbit``（輸出才有）。任何量測兩軌都沒點擊 → erased；
    兩軌都點擊 → invalid（frame 需要每個量測的位元，所以非輸出量測也算）。
    Each record needs ``signal``, ``basis``, ``detectors`` (rail0, rail1), ``t_s``, ``window_s``,
    ``x_signals``, ``z_signals``, ``z_const`` and ``clbit`` (outputs only). A measurement with no click
    on either rail → erased; clicks on both → invalid (the frame needs every measurement's bit, so
    non-output measurements count too).

    ``events.slot_s`` 是 shot 週期 / ``events.slot_s`` is the shot period.
    """
    n = events.n_shots
    t_rel = events.t_click_s - events.shot * events.slot_s if len(events) else np.zeros(0)
    raw: dict[str, NDArray[np.int8]] = {}
    erased = np.zeros(n, dtype=bool)
    invalid = np.zeros(n, dtype=bool)
    by_signal = {str(m["signal"]): m for m in measurements}
    for m in measurements:
        start, width = float(m["t_s"]), float(m.get("window_s") or 1e-9)
        r0, r1 = (str(d) for d in m["detectors"])
        c0 = _window_clicks(events, t_rel, r0, start, width)
        c1 = _window_clicks(events, t_rel, r1, start, width)
        raw[str(m["signal"])] = (c1 & ~c0).astype(np.int8)
        erased |= ~c0 & ~c1
        invalid |= c0 & c1

    def fusion_bit(name: str) -> NDArray[np.int8]:
        chan = FUSION_CHANNEL + name
        out = np.zeros(n, dtype=np.int8)
        if chan in events.detector_table:
            out[events.shot[events.detector == events.detector_table.index(chan)]] = 1
        return out

    resolved: dict[str, NDArray[np.int8]] = {}

    def value(name: str) -> NDArray[np.int8]:
        # T1 的 signal 值：X/XY 基底的量測 = 原始 ⊕ z_const ⊕ (⊕ z signals) / T1's signal value
        hit = resolved.get(name)
        if hit is not None:
            return hit
        m = by_signal.get(name)
        if m is None:
            v = fusion_bit(name)
        else:
            v = raw[name].copy()
            if m.get("basis") != "Z":
                v ^= np.int8(int(m.get("z_const") or 0))
                for z in m.get("z_signals") or ():
                    v ^= value(str(z))
        resolved[name] = v
        return v

    bits = np.zeros((n, n_clbits), dtype=np.int8)  # 沒寫入的 clbit 為 0 / unwritten clbits are 0
    for m in measurements:
        if m.get("clbit") is None:
            continue
        name = str(m["signal"])
        if m.get("basis") == "Z":
            b = raw[name].copy()
            for x in m.get("x_signals") or ():
                b ^= value(str(x))
        else:
            b = value(name)
        bits[:, int(m["clbit"])] = b
    herald_ok = np.ones(n, dtype=bool)
    for h in heralds:
        herald_ok &= _window_clicks(events, t_rel, h, -1e300, 2e300)  # 任何時間 / any time
    cls = np.zeros(n, dtype=np.int8)
    cls[invalid] = 3
    cls[erased] = 2
    cls[~herald_ok] = 1
    bits[cls != 0] = -1
    return DecodedShots(cls, bits)
