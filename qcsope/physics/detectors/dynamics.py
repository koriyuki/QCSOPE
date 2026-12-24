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

from qcsope.physics.base import DetectorPOVM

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
    """指數恢復的更新過程計數率 / renewal count rate with exponential recovery.

    極限 / limits: r τ ≪ 1 → r；r τ ≫ 1 → √(2 r / (π τ))。
    """
    r, tau = absorbed_rate, reset_time_s
    if r <= 0.0 or tau <= 0.0:
        return max(r, 0.0)

    def surv(t: float) -> float:
        return math.exp(-r * (t + tau * math.expm1(-t / tau)))

    # 兩次點擊的平均間隔量級：慢速率為 1/r，快速率為 √(τ/r)（S ≈ e^{−r t²/2τ}）；以它為單位積分
    # the mean interval is of order 1/r at low and √(τ/r) at high rate (S ≈ e^{−r t²/2τ}): integrate in
    # units of it
    scale = 1.0 / r + math.sqrt(tau / r)
    mean, _ = quad(lambda x: surv(x * scale), 0.0, 60.0, limit=400, points=(1.0, 5.0))
    return min(1.0 / (mean * scale), r)


def count_rate(resp: DetectorPOVM, incident_rate: float) -> float:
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
    times_s: NDArray[np.float64],
    resp: DetectorPOVM,
    rng: np.random.Generator,
    duration_s: float = math.inf,
) -> tuple[NDArray[np.bool_], NDArray[np.float64]]:
    """對已排序的候選點擊套用記憶 / apply detector memory to time-sorted candidate clicks.

    事件邏輯（EDR DEF-PHYS-010.6）：每次點擊（含 afterpulse）都更新上次點擊時間；癱瘓型探測器的
    dead time 由每個被吸收的光子與每次點擊延長，afterpulse 也必須落在 dead time 之外才會點擊並重新
    開始 dead time；超過 ``duration_s`` 的 afterpulse 不屬於這段量測，捨棄。
    Event logic: every click (afterpulses included) updates the last-click time; for a paralyzable
    detector every absorbed photon and every click extends the dead time, and an afterpulse fires
    only outside the dead time and then restarts it; afterpulses beyond ``duration_s`` are outside
    the record and dropped.

    Args:
        times_s: 候選點擊時間（已以 η0 抽出，遞增）/ candidate clicks drawn with η0, increasing.
        resp: 探測器響應 / detector response.
        rng: 亂數 / generator.
        duration_s: 量測長度；之後的 afterpulse 捨棄 / record length; later afterpulses are dropped.

    Returns:
        (保留遮罩, afterpulse 時間) / (kept mask, afterpulse times).
    """
    t = np.asarray(times_s, dtype=float)
    keep = np.zeros(t.size, dtype=bool)
    if resp.memory == "none" and resp.afterpulse_probability <= 0:
        keep[:] = True
        return keep, np.empty(0)
    u = rng.random(t.size)
    paralyzable = resp.memory == "paralyzable"
    last = -math.inf
    dead_until = -math.inf  # 癱瘓型的 dead time 終點 / end of the paralyzable dead time
    pending: list[float] = []
    afterpulses: list[float] = []

    def fire(at: float) -> None:
        nonlocal last, dead_until
        last = at
        if paralyzable:
            dead_until = max(dead_until, at + resp.recovery_time_s)
        if resp.afterpulse_probability > 0 and rng.random() < resp.afterpulse_probability:
            when = at + resp.recovery_time_s + rng.exponential(resp.afterpulse_time_s)
            if when <= duration_s:
                heapq.heappush(pending, when)

    def armed(at: float, v: float) -> bool:
        if paralyzable:
            return at >= dead_until
        return v < float(resp.recovery(at - last))

    def drain(until: float) -> None:
        while pending and pending[0] <= until:
            ap = heapq.heappop(pending)
            # afterpulse 是被困載子的雪崩：探測器重新就緒才會點擊 / fires only once re-armed
            if armed(ap, 0.0):
                afterpulses.append(ap)
                fire(ap)

    for k in range(t.size):
        drain(t[k])
        if paralyzable:
            if t[k] >= dead_until:
                keep[k] = True
                fire(t[k])
            else:
                dead_until = t[k] + resp.recovery_time_s  # 吸收的光子重新開始 dead time / restarts it
            continue
        if armed(t[k], u[k]):
            keep[k] = True
            fire(t[k])
    drain(math.inf)
    return keep, np.asarray(afterpulses, dtype=float)


def simulate_poisson_clicks(
    resp: DetectorPOVM, incident_rate: float, duration_s: float, rng: np.random.Generator
) -> NDArray[np.float64]:
    """連續泊松光照下的點擊時間（含暗計數與 afterpulse）/ click times under CW Poisson light.

    光子以 η0 吸收；暗計數為獨立泊松過程；再套用記憶 / photons absorbed with η0, Poisson darks,
    then the memory model.
    """
    rate = incident_rate * resp.efficiency + resp.dark_count_rate_hz
    n = rng.poisson(rate * duration_s)
    cand = np.sort(rng.random(n) * duration_s)
    keep, ap = apply_memory(cand, resp, rng, duration_s)
    return np.sort(np.concatenate([cand[keep], ap]))
