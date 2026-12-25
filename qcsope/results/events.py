"""偵測事件串流（spec §13.1）/ detection event stream.

``true_cause`` 只供分析與儀表板；解碼（``qcsope.results.decode``）不得讀取它，因為真實機器沒有這個資訊。
``true_cause`` is for analysis and the dashboard only; decoding must never read it, since a real
machine has no such information.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

__all__ = ["CAUSE_AFTERPULSE", "CAUSE_DARK", "CAUSE_MULTI", "CAUSE_PHOTON", "CAUSE_UNKNOWN", "EventBatch"]

CAUSE_PHOTON, CAUSE_DARK, CAUSE_AFTERPULSE, CAUSE_MULTI = 0, 1, 2, 3
#: 經由實驗室驅動讀到的點擊：沒有儀器知道成因 / clicks read through lab drivers: no instrument knows the cause
CAUSE_UNKNOWN = -1


@dataclass(frozen=True, slots=True)
class EventBatch:
    """欄式事件表 / columnar event table.

    Attributes:
        shot: int64[N] shot 編號 / shot index.
        detector: int32[N] 探測器在 ``detector_table`` 的索引 / detector index.
        t_click_s: float64[N] 點擊時間（含抖動，絕對時間）/ click time incl. jitter (absolute).
        true_cause: int8[N] 0 光子、1 暗計數、2 afterpulse、3 多光子（僅模擬可得）；−1 未知（經由實驗室驅動讀到，
            含 MockLab）/ ground truth: 0 photon, 1 dark, 2 afterpulse, 3 multi-photon (simulation only);
            −1 unknown (read through lab drivers, MockLab included).
        detector_table: 探測器 id / detector ids.
        n_shots: 總 shot 數（含沒有事件的 shot）/ total shots incl. shots without events.
        slot_s: 時槽長度 / slot length.
    """

    shot: NDArray[np.int64]
    detector: NDArray[np.int32]
    t_click_s: NDArray[np.float64]
    true_cause: NDArray[np.int8]
    detector_table: tuple[str, ...]
    n_shots: int
    slot_s: float

    def __len__(self) -> int:
        return int(self.shot.size)

    def measured(self) -> EventBatch:
        """儀器看得到的部分：沒有 ``true_cause`` / what an instrument sees: without ``true_cause``."""
        return replace(self, true_cause=np.full(len(self), CAUSE_UNKNOWN, dtype=np.int8))

    @staticmethod
    def concatenate(batches: list[EventBatch]) -> EventBatch:
        """串接（shot 編號依序位移）/ concatenate with shot indices offset."""
        if not batches:
            raise ValueError("no batches")
        offset = 0
        shots, dets, ts, causes = [], [], [], []
        # 各批的偵測器表可以不同（例如實驗室 FBQC 執行依點擊動態建表），所以取聯集並重新編號 /
        # tables may differ between batches (e.g. the lab's FBQC runs build theirs from the clicks), so
        # take the union and re-index
        table: list[str] = list(batches[0].detector_table)
        for b in batches[1:]:
            table += [d for d in b.detector_table if d not in table]
        col = {d: i for i, d in enumerate(table)}
        for b in batches:
            remap = np.array([col[d] for d in b.detector_table], dtype=np.int32)
            shots.append(b.shot + offset)
            dets.append(remap[b.detector] if b.detector.size else b.detector)
            ts.append(b.t_click_s + offset * b.slot_s)
            causes.append(b.true_cause)
            offset += b.n_shots
        return EventBatch(
            np.concatenate(shots).astype(np.int64),
            np.concatenate(dets).astype(np.int32),
            np.concatenate(ts),
            np.concatenate(causes).astype(np.int8),
            tuple(table),
            offset,
            batches[0].slot_s,
        )

    def save(self, path: str | Path) -> Path:
        """存為 NPZ（allow_pickle=False，spec §21.1）/ save as NPZ."""
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            p,
            shot=self.shot,
            detector=self.detector,
            t_click_s=self.t_click_s,
            true_cause=self.true_cause,
            detector_table=np.array(self.detector_table, dtype=np.str_),
            meta=np.array([self.n_shots, self.slot_s], dtype=np.float64),
        )
        return p

    @staticmethod
    def load(path: str | Path) -> EventBatch:
        """讀取 NPZ / load an NPZ file."""
        with np.load(Path(path), allow_pickle=False) as z:
            meta = z["meta"]
            return EventBatch(
                z["shot"].astype(np.int64),
                z["detector"].astype(np.int32),
                z["t_click_s"].astype(np.float64),
                z["true_cause"].astype(np.int8),
                tuple(str(x) for x in z["detector_table"]),
                int(meta[0]),
                float(meta[1]),
            )
