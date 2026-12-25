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

from qcsope.engines.t0.fock import (
    FockEngine,
    LinearOpticalNetwork,
    MixedInput,
    check_mixture,
    finish_mixture,
)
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
    dist, trunc = _mixed_output(net, inputs, engine)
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


def _mixed_output(
    net: LinearOpticalNetwork, inputs: Sequence[MixedInput], engine: FockEngine
) -> tuple[dict[tuple[int, ...], float], float]:
    """與 :meth:`FockEngine.mixed_output_distribution` 相同的分布與截斷權重；不可能干涉的光子分開計算。
    The distribution and truncated weight of ``FockEngine.mixed_output_distribution``, with photons that
    cannot interfere solved separately.

    內部態沒有共同支撐的光子群互相獨立，佔據數相加、分布摺積。引擎的 ``max_photons`` 仍對整個組態檢查，
    ``max_modes`` 則限制每次實際求解的大小。同一群光子在許多組態裡重複出現，只算一次。
    Groups of photons whose internal states share no support are independent: their occupations add and
    their distributions are convolved. ``max_photons`` still holds for the whole configuration;
    ``max_modes`` limits the size of each problem actually solved. A group that recurs in many
    configurations is solved once. 權重可以為負（見 :class:`MixedInput`）：抵銷後的捨入誤差設為 0 / weights may
    be negative (see :class:`MixedInput`): rounding left by the cancellation is set to 0.
    """
    check_mixture(inputs)
    solved: dict[tuple[bytes, ...], dict[tuple[int, ...], float]] = {}
    total: dict[tuple[int, ...], float] = {}
    truncated = 0.0
    for inp in inputs:
        if abs(inp.weight) < engine.w_min:
            truncated += inp.weight
            continue
        groups = _independent_groups(inp)
        if len(inp.photons) > engine.max_photons:
            groups = [list(range(len(inp.photons)))]  # SIM-E001
        dist: dict[tuple[int, ...], float] = {}
        for g in groups:
            photons = [np.asarray(inp.photons[j], dtype=np.complex128) for j in g]
            gram = None if inp.gram is None else np.asarray(inp.gram)[np.ix_(g, g)]
            internal = None if inp.internal is None else np.asarray(inp.internal)[:, g]
            key = tuple(a.tobytes() for a in (*photons, gram, internal) if a is not None)
            if key not in solved:
                solved[key] = engine.output_distribution(net, photons, gram, internal)
            dist = _convolve(dist, solved[key]) if dist else solved[key]
        for occ, p in dist.items():
            total[occ] = total.get(occ, 0.0) + inp.weight * p
    return finish_mixture(total), truncated


def _independent_groups(inp: MixedInput) -> list[list[int]]:
    """內部態互不重疊的光子群：群間的 Gram 元素恰為 0，或明確內部態沒有共同的基底分量 / groups of photons
    with no internal overlap: a Gram element of exactly 0, or no common basis component."""
    n = len(inp.photons)
    if n < 2:
        return [list(range(n))]
    if inp.internal is not None:
        a = np.abs(np.asarray(inp.internal))
        linked = (a.T @ a) > 0.0
    elif inp.gram is not None:
        linked = np.asarray(inp.gram) != 0.0
    else:
        return [list(range(n))]
    left = list(range(n))
    groups: list[list[int]] = []
    while left:
        group, queue = [], [left.pop(0)]
        while queue:
            j = queue.pop()
            group.append(j)
            queue += [k for k in left if linked[j, k]]
            left = [k for k in left if not linked[j, k]]
        groups.append(sorted(group))
    return groups


def _convolve(
    a: dict[tuple[int, ...], float], b: dict[tuple[int, ...], float]
) -> dict[tuple[int, ...], float]:
    """兩群獨立光子的佔據數之和的分布 / the distribution of the summed occupations of independent groups."""
    out: dict[tuple[int, ...], float] = {}
    for x, p in a.items():
        for y, q in b.items():
            key = tuple(i + j for i, j in zip(x, y, strict=True))
            out[key] = out.get(key, 0.0) + p * q
    return out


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
