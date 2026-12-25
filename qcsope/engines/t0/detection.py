"""探測器端的光子數合併與點擊機率（spec §7.12、§8.1）。

Detector-side photon-number aggregation and click probabilities (spec §7.12, §8.1).

供執行器（逐 shot 抽樣）與通道萃取（精確機率）共用。
Shared by the executor (per-shot sampling) and channel extraction (exact probabilities).
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray

from qcsope.engines.t0.fock import FockEngine, LinearOpticalNetwork, MixedInput
from qcsope.physics.base import DetectorPOVM

__all__ = ["DetectorOccupations", "capture_probability", "click_pattern_distribution", "detector_occupations"]


class DetectorOccupations:
    """各探測器光子數的聯合分布 / joint photon-number distribution over detectors.

    Attributes:
        detectors: 探測器 id / detector ids.
        occupations: int64[K, n_det].
        probabilities: float64[K]，已正規化 / normalized.
        truncated_weight: 輸入組態缺少的權重（光源與引擎截斷）/ weight missing from the inputs.
        below_w_min: 其中因低於引擎的 ``w_min`` 而略過的部分 / the part of it that the engine skipped for
            being below its ``w_min``.
        mode_detector: 每個網路輸出模式所屬的探測器索引 / detector index of each network output mode.
    """

    def __init__(
        self,
        detectors: tuple[str, ...],
        occupations: NDArray[np.int64],
        probabilities: NDArray[np.float64],
        truncated_weight: float,
        mode_detector: tuple[int, ...],
        below_w_min: float = 0.0,
    ) -> None:
        self.detectors = detectors
        self.occupations = occupations
        self.probabilities = probabilities
        self.truncated_weight = truncated_weight
        self.mode_detector = mode_detector
        self.below_w_min = below_w_min


def detector_occupations(
    net: LinearOpticalNetwork,
    inputs: Sequence[MixedInput],
    engine: FockEngine,
    extra_detectors: Sequence[str] = (),
) -> DetectorOccupations:
    """以 Fock 引擎求輸出分布，再依探測器合併偏振模式（標籤 ``探測器:偏振``）。
    Output distribution from the Fock engine, polarization modes merged per detector."""
    det_ids = tuple(sorted({lab.split(":", 1)[0] for lab in net.modes_out} | set(extra_detectors)))
    col = tuple(det_ids.index(lab.split(":", 1)[0]) for lab in net.modes_out)
    dist, trunc = engine.mixed_output_distribution(net, inputs)
    agg: dict[tuple[int, ...], float] = {}
    for occ, p in dist.items():
        key = [0] * len(det_ids)
        for m, n_m in enumerate(occ):
            key[col[m]] += n_m
        t = tuple(key)
        agg[t] = agg.get(t, 0.0) + p
    keys = sorted(agg)
    probs = np.array([agg[k] for k in keys], dtype=np.float64)
    total = float(probs.sum())
    if total <= 0.0:
        raise ValueError("network output has zero probability / 光路輸出機率為 0")
    occ_arr = np.array(keys, dtype=np.int64).reshape(len(keys), len(det_ids))
    # trunc 已包含在 1 − total / trunc is included in 1 − total
    return DetectorOccupations(det_ids, occ_arr, probs / total, max(0.0, 1.0 - total), col, trunc)


def capture_probability(resp: DetectorPOVM, arrival_s: float, window: tuple[float, float]) -> float:
    """高斯抖動下光子點擊落在視窗內的機率 / probability a jittered photon click lands in the window."""
    start, width = window
    if resp.jitter_sigma_s <= 0.0:
        return 1.0 if start <= arrival_s <= start + width else 0.0
    s = resp.jitter_sigma_s * math.sqrt(2.0)
    return 0.5 * (math.erf((start + width - arrival_s) / s) - math.erf((start - arrival_s) / s))


def click_pattern_distribution(
    occupations: NDArray[np.int64],
    probabilities: NDArray[np.float64],
    efficiency: NDArray[np.float64],
    p_dark: NDArray[np.float64],
) -> tuple[NDArray[np.bool_], NDArray[np.float64]]:
    """各點擊樣式的精確機率（threshold 探測器，彼此獨立）/ exact click-pattern probabilities.

    P(click | n) = 1 − (1 − η)^n (1 − p_dark).

    Returns:
        (patterns bool[2^n_det, n_det], probabilities float[2^n_det]).
    """
    n_det = occupations.shape[1]
    p_click = 1.0 - (1.0 - efficiency[None, :]) ** occupations * (1.0 - p_dark[None, :])
    patterns = np.array(list(itertools.product([False, True], repeat=n_det)), dtype=bool).reshape(-1, n_det)
    out = np.array(
        [
            float(np.sum(probabilities * np.prod(np.where(pat[None, :], p_click, 1.0 - p_click), axis=1)))
            for pat in patterns
        ]
    )
    return patterns, out
