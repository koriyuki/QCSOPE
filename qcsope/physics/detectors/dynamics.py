"""探測器的時間記憶：dead time、reset 恢復、afterpulse 與飽和曲線（spec §7.12、§7.16）。

Detector time memory: dead time, reset recovery, afterpulsing and saturation curves.

::

    SNSPD（recovery）：     η(Δ) = η0 (1 − e^{−Δ/τ_reset})
    SPAD（non-paralyzable）：Δ < t_dead 時 η = 0，被忽略的光子不延長 dead time
    paralyzable：           dead time 內被吸收的光子重新開始 dead time
    afterpulse：            每次點擊後以機率 p_ap 在 t0 + t_dead + Exp(τ_ap) 產生額外點擊

解析計數率（入射泊松率 R、吸收率 r = R η0）/ analytic count rates::

    non-paralyzable:  R_c = r / (1 + r τ)
    paralyzable:      R_c = r e^{−r τ}
    recovery:         R_c = 1 / ∫_0^∞ S(t) dt,  S(t) = exp(−r (t − τ (1 − e^{−t/τ})))   （更新過程 / renewal）

:func:`apply_memory` 對已排序的候選點擊（以 η0 抽出）做「稀疏化」：在上次點擊後 Δ 時以機率
η(Δ)/η0 接受，這對單光子事件是精確的。
:func:`apply_memory` thins time-sorted candidate clicks (drawn with η0): a candidate Δ after the
last click is kept with probability η(Δ)/η0, which is exact for single-photon events.
"""

from __future__ import annotations

import heapq
import math

import numpy as np
from numpy.typing import NDArray
from scipy.integrate import quad

from qcsope.physics.base import DetectorResponse

__all__ = [
    "apply_memory",
    "count_rate",
    "count_rate_non_paralyzable",
    "count_rate_paralyzable",
    "count_rate_recovery",
    "simulate_poisson_clicks",
]


def count_rate_non_paralyzable(absorbed_rate: float, dead_time_s: float) -> float:
    """R_c = r / (1 + r τ)."""
    return absorbed_rate / (1.0 + absorbed_rate * dead_time_s)


def count_rate_paralyzable(absorbed_rate: float, dead_time_s: float) -> float:
    """R_c = r e^{−r τ}."""
    return absorbed_rate * math.exp(-absorbed_rate * dead_time_s)


def count_rate_recovery(absorbed_rate: float, reset_time_s: float) -> float:
    """指數恢復的更新過程計數率 / renewal count rate with exponential recovery."""
    r, tau = absorbed_rate, reset_time_s

    def surv(t: float) -> float:
        return math.exp(-r * (t + tau * math.expm1(-t / tau)))

    scale = tau + 1.0 / r
    mean, _ = quad(surv, 0.0, 60.0 * scale, limit=400)
    return 1.0 / mean


def count_rate(resp: DetectorResponse, incident_rate: float) -> float:
    """解析計數率（不含暗計數與 afterpulse）/ analytic count rate without darks and afterpulses."""
    r = incident_rate * resp.efficiency
    if resp.memory == "recovery":
        return count_rate_recovery(r, resp.recovery_time_s)
    if resp.memory == "non_paralyzable":
        return count_rate_non_paralyzable(r, resp.recovery_time_s)
    if resp.memory == "paralyzable":
        return count_rate_paralyzable(r, resp.recovery_time_s)
    return r


def apply_memory(
    times_s: NDArray[np.float64], resp: DetectorResponse, rng: np.random.Generator
) -> tuple[NDArray[np.bool_], NDArray[np.float64]]:
    """對已排序的候選點擊套用記憶 / apply detector memory to time-sorted candidate clicks.

    Args:
        times_s: 候選點擊時間（已以 η0 抽出，遞增）/ candidate clicks drawn with η0, increasing.
        resp: 探測器響應 / detector response.
        rng: 亂數 / generator.

    Returns:
        (保留遮罩, afterpulse 時間) / (kept mask, afterpulse times).
    """
    t = np.asarray(times_s, dtype=float)
    keep = np.zeros(t.size, dtype=bool)
    if resp.memory == "none" and resp.afterpulse_probability <= 0:
        keep[:] = True
        return keep, np.empty(0)
    u = rng.random(t.size)
    last = -math.inf
    dead_until = -math.inf  # paralyzable
    pending: list[float] = []
    afterpulses: list[float] = []

    def fire(at: float) -> None:
        nonlocal last
        last = at
        if resp.afterpulse_probability > 0 and rng.random() < resp.afterpulse_probability:
            heapq.heappush(pending, at + resp.recovery_time_s + rng.exponential(resp.afterpulse_time_s))

    for k in range(t.size):
        while pending and pending[0] <= t[k]:
            ap = heapq.heappop(pending)
            if float(resp.recovery(ap - last)) > 0.0:
                afterpulses.append(ap)
                fire(ap)
        if resp.memory == "paralyzable":
            if t[k] >= dead_until:
                keep[k] = True
                fire(t[k])
            dead_until = t[k] + resp.recovery_time_s
            continue
        if u[k] < float(resp.recovery(t[k] - last)):
            keep[k] = True
            fire(t[k])
    while pending:
        ap = heapq.heappop(pending)
        if float(resp.recovery(ap - last)) > 0.0:
            afterpulses.append(ap)
            fire(ap)
    return keep, np.asarray(afterpulses, dtype=float)


def simulate_poisson_clicks(
    resp: DetectorResponse, incident_rate: float, duration_s: float, rng: np.random.Generator
) -> NDArray[np.float64]:
    """連續泊松光照下的點擊時間（含暗計數與 afterpulse）/ click times under CW Poisson light.

    光子以 η0 吸收；暗計數為獨立泊松過程；再套用記憶 / photons absorbed with η0, Poisson darks,
    then the memory model.
    """
    rate = incident_rate * resp.efficiency + resp.dark_count_rate_hz
    n = rng.poisson(rate * duration_s)
    cand = np.sort(rng.random(n) * duration_s)
    keep, ap = apply_memory(cand, resp, rng)
    return np.sort(np.concatenate([cand[keep], ap]))
