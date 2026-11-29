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

import numpy as np
from numpy.typing import NDArray

from qcsope.results.events import EventBatch

__all__ = ["SHOT_CLASSES", "DecodedShots", "classify_clicks", "decode_events"]

SHOT_CLASSES = ("accepted", "aborted_herald", "erased", "invalid")


@dataclass(frozen=True, slots=True)
class DecodedShots:
    """每個 shot 的分類與位元串 / per-shot class and bitstring."""

    shot_class: NDArray[np.int8]  # SHOT_CLASSES 的索引 / index into SHOT_CLASSES
    bits: NDArray[np.int8]  # [n_shots, n_clbits]，未接受者為 −1 / −1 where not accepted

    def counts(self) -> dict[str, int]:
        """接受的 shot：位元串 → 次數 / accepted shots: bitstring → count."""
        acc = self.bits[self.shot_class == 0]
        out: dict[str, int] = {}
        for row in acc:
            key = "".join(str(int(b)) for b in row)
            out[key] = out.get(key, 0) + 1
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
        detector_table: 欄位對應的探測器 / detector of each column.
    """
    idx = {d: j for j, d in enumerate(detector_table)}
    n = clicked.shape[0]
    cls = np.zeros(n, dtype=np.int8)
    bits = np.full((n, n_clbits), -1, dtype=np.int8)
    herald_ok = np.ones(n, dtype=bool)
    for h in heralds:
        herald_ok &= clicked[:, idx[h]]
    erased = np.zeros(n, dtype=bool)
    invalid = np.zeros(n, dtype=bool)
    for clbit, (r0, r1) in logical_bits:
        c0, c1 = clicked[:, idx[r0]], clicked[:, idx[r1]]
        bits[c0 & ~c1, clbit] = 0
        bits[c1 & ~c0, clbit] = 1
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
) -> DecodedShots:
    """解碼事件 / decode events.

    Args:
        logical_bits: (clbit, (rail0 探測器, rail1 探測器))。
        heralds: 必須點擊的 herald 探測器 / herald detectors that must click.
        windows: 探測器 → (視窗起點, 寬度)（相對於 shot 起點）/ detector → (start, width) from shot start.
    """
    return classify_clicks(_clicked(events, windows), events.detector_table, logical_bits, heralds, n_clbits)
