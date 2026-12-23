"""漂移追蹤與下一次校正的時間（spec §12.6.6，AC-19.4）/ drift tracking and the time of the next calibration.

下一次校正取兩者中較早的 / the next calibration is due at the earlier of:

* 校正過期：最舊的校正值滿 ``calibration_validity``，也就是 QHDL-W003 出現的時刻 / expiry: the oldest value in
  use reaches ``calibration_validity``, the moment QHDL-W003 appears;
* 漂移：由最近幾次校正估計每個參數的漂移率，漂移量到達容許值的時刻 / drift: the rate of every parameter is
  estimated from the latest calibrations; due when the drift reaches the parameter's tolerance.

容許值是讓單 qubit 結果的 TVD 改變 τ（``tvd_threshold``）的參數變化 / the tolerance is the parameter change
that moves a single-qubit result by a TVD of τ (``tvd_threshold``)::

    P = sin²(θ/2)  →  |dP/dθ| ≤ 1/2        相位 / phase:            δθ = 2τ
    θ = π·P/P_π,  θ = π·V/V_π                (在 θ = π / at θ = π)    δ(P_π)/P_π = 2τ/π
    P₀ = η₀/(η₀+η₁) → |dP₀| = δη/(4η)       效率 / efficiency:       δη/η = 4τ

其他參數只依過期時間排程 / other parameters are scheduled by expiry only.
"""

from __future__ import annotations

import datetime as _dt
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from qcsope.integration.history import CalibrationHistory, HistoryEntry, utc_text

__all__ = ["DriftRate", "DriftTracker", "Schedule"]


@dataclass(frozen=True, slots=True)
class DriftRate:
    """一個參數的漂移率（SI/s）/ the drift rate of one parameter (SI/s)."""

    parameter: str
    rate: float
    sigma: float
    tolerance: float

    @property
    def significant(self) -> bool:
        """超過 3σ 才算漂移，雜訊不觸發校正 / a drift only beyond 3σ; noise never triggers a calibration."""
        return abs(self.rate) > 3.0 * self.sigma

    @property
    def seconds(self) -> float:
        """到達容許值的時間 / time to reach the tolerance."""
        return self.tolerance / abs(self.rate) if self.rate else math.inf


@dataclass(frozen=True, slots=True)
class Schedule:
    """下一次校正 / the next calibration.

    Attributes:
        due_at: 到期時間 / when it is due.
        reason: ``"uncalibrated"``、``"expiry"`` 或 ``"drift"``。
        parameter: 決定時間的參數 / the parameter that sets the time.
        rates: 所有可追蹤參數的漂移率 / the drift rates of all tracked parameters.
    """

    due_at: _dt.datetime
    reason: str
    parameter: str | None = None
    rates: Mapping[str, DriftRate] = field(default_factory=dict)

    def is_due(self, now: _dt.datetime) -> bool:
        return now >= self.due_at

    def text(self) -> str:
        why = {
            "uncalibrated": "尚未校正 / not calibrated yet",
            "expiry": f"{self.parameter} 的校正到期（QHDL-W003）/ expires",
            "drift": f"{self.parameter} 的漂移到達容許值 / drift reaches its tolerance",
        }[self.reason]
        return f"下一次校正 / next calibration: {utc_text(self.due_at)} — {why}"


class DriftTracker:
    """由校正紀錄排程 / schedules from the calibration history.

    Args:
        validity_s: ``device.calibration_validity``（秒）/ in seconds.
        tvd_threshold: 閉環的 TVD 門檻 / the loop's TVD threshold.
        window: 估計漂移率所用的最近版本數 / number of latest versions used for the rates.
    """

    def __init__(self, validity_s: float, tvd_threshold: float, window: int = 6) -> None:
        self.validity_s = float(validity_s)
        self.tau = float(tvd_threshold)
        self.window = int(window)

    def tolerance(self, parameter: str, value: float, unit: str | None) -> float | None:
        """參數的容許變化；沒有解析式時為 None / the tolerated change, None without an analytic rule."""
        leaf = parameter.rsplit(".", 1)[-1]
        if leaf in ("offset", "angle_offset") and unit == "rad":
            # 波片轉 δ，偏振在 Bloch 球上轉 4δ / turning a plate by δ turns the polarization by 4δ
            return 2.0 * self.tau / (4.0 if leaf == "angle_offset" else 1.0)
        if leaf in ("power_per_pi", "v_pi"):
            return 2.0 * self.tau / math.pi * abs(value)
        if leaf in ("system_efficiency", "detection_efficiency"):
            return 4.0 * self.tau * abs(value)
        return None

    def rates(self, entries: Sequence[HistoryEntry]) -> dict[str, DriftRate]:
        """最近幾次校正的加權直線斜率 / weighted straight-line slopes over the latest calibrations."""
        measured = [e for e in entries if e.parameters][-self.window :]
        out = {}
        for name in sorted({p for e in measured for p in e.parameters}):
            pts = [(e.when.timestamp(), e.parameters[name]) for e in measured if name in e.parameters]
            tol = self.tolerance(name, pts[-1][1].value, pts[-1][1].unit)
            if tol is None or len(pts) < 2 or pts[-1][0] <= pts[0][0]:
                continue
            t = np.array([p[0] for p in pts]) - pts[-1][0]
            y = np.array([p[1].value for p in pts])
            if name.endswith("offset"):  # 相位以 2π 為週期 / phases are periodic
                y = np.unwrap(y)
            s = np.array([max(p[1].sigma, 1e-3 * tol) for p in pts])
            w = 1.0 / s**2
            tm, ym = float(np.sum(w * t) / np.sum(w)), float(np.sum(w * y) / np.sum(w))
            sxx = float(np.sum(w * (t - tm) ** 2))
            slope = float(np.sum(w * (t - tm) * (y - ym)) / sxx)
            out[name] = DriftRate(name, slope, math.sqrt(1.0 / sxx), tol)
        return out

    def schedule(self, history: CalibrationHistory, now: _dt.datetime) -> Schedule:
        """下一次校正的時間 / when the next calibration is due."""
        active = history.active
        stamps = [] if active is None else _stamps(active)
        rates = self.rates(history.entries)
        if active is None or not stamps:
            return Schedule(now, "uncalibrated", None, rates)
        oldest, path = min(stamps)
        best = Schedule(oldest + _dt.timedelta(seconds=self.validity_s), "expiry", path, rates)
        since = dict((p, t) for t, p in stamps)
        for r in rates.values():
            if not r.significant or r.parameter not in since:
                continue
            left = (best.due_at - since[r.parameter]).total_seconds()
            if r.seconds < left:
                due = since[r.parameter] + _dt.timedelta(seconds=r.seconds)
                best = Schedule(due, "drift", r.parameter, rates)
        return best


def _stamps(entry: HistoryEntry) -> list[tuple[_dt.datetime, str]]:
    """使用中每個值的校正時間（後面的 overlay 優先）/ calibration time of every value in use (later overlays
    win)."""
    latest: dict[str, str] = {}
    for ov in entry.overlays:
        for path, raw in ov.entries.items():
            if isinstance(raw, Mapping) and raw.get("calibrated_at"):
                latest[path] = str(raw["calibrated_at"])
    return [(_dt.datetime.fromisoformat(s.replace("Z", "+00:00")), p) for p, s in latest.items()]
