"""QHDL ``environment`` 溫度漂移設定（spec §7.14 規則 1–4、§27.E）。

QHDL ``environment`` temperature-drift settings (spec §7.14 rules 1–4, §27.E): the OU σ and
correlation time of the chip and room temperatures, the defaults used when ``correlation_time`` is
absent, and the ``environment_assumptions`` strings the run manifest records (§21.1). Parse-time
validation of ``correlation_time`` (QHDL-E010 / QHDL-E006) lives in :func:`check_environment`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from qcsope.errors import QHDLUnitError
from qcsope.hardware.diagnostics import DiagnosticList
from qcsope.units import parse_quantity

__all__ = [
    "DEFAULT_CORRELATION_TIME_S",
    "TemperatureDrift",
    "check_environment",
    "environment_assumptions",
    "temperature_drifts",
]

#: QHDL 未給 ``correlation_time`` 時的 OU 相關時間（spec §7.14 規則 1、§27.E）；鍵為環境模型的
#: 溫度鍵 / default OU correlation times when QHDL gives none, keyed by environment-model key.
DEFAULT_CORRELATION_TIME_S: Mapping[str, float] = {"chip_temperature": 60.0, "air_temperature": 600.0}

# 環境模型鍵 → (QHDL 節點, σ 欄位) / model key → (QHDL node, std field)
_NODES: Mapping[str, tuple[str, str]] = {
    "chip_temperature": ("chip_temperature", "residual_std"),
    "air_temperature": ("room_temperature", "fluctuation_std"),
}


@dataclass(frozen=True, slots=True)
class TemperatureDrift:
    """一個溫度的 OU 漂移設定 / OU drift settings of one temperature.

    Attributes:
        qhdl_key: QHDL 節點名稱（``chip_temperature`` / ``room_temperature``）/ QHDL node name.
        std_k: σ（K）/ standard deviation (K).
        correlation_time_s: τ_corr（s）/ correlation time (s).
        defaulted: τ_corr 是否取自預設值 / whether the correlation time is the default.
    """

    qhdl_key: str
    std_k: float
    correlation_time_s: float
    defaulted: bool


def _q(node: Any, dim: str) -> float | None:
    if node is None:
        return None
    try:
        return parse_quantity(node, dim)
    except QHDLUnitError:
        return None


def temperature_drifts(env: Mapping[str, Any]) -> dict[str, TemperatureDrift]:
    """有漂移的溫度（σ > 0）→ 設定；σ 為 0 或未給時該溫度為常數、不列出（§7.14 規則 3）。
    Temperatures that drift (σ > 0) → settings; constant temperatures are left out (rule 3)."""
    out: dict[str, TemperatureDrift] = {}
    for key, (node_key, std_key) in _NODES.items():
        node = env.get(node_key)
        if not isinstance(node, Mapping) or _q(node, "temperature") is None:
            continue
        sd = _q(node.get(std_key), "temperature")
        if not sd:
            continue
        tau = _q(node.get("correlation_time"), "time")
        defaulted = tau is None
        out[key] = TemperatureDrift(
            node_key, sd, DEFAULT_CORRELATION_TIME_S[key] if tau is None else tau, defaulted
        )
    return out


def environment_assumptions(env: Mapping[str, Any]) -> tuple[str, ...]:
    """RunManifest ``environment_assumptions``：使用到的預設值（§7.14 規則 1、§21.1）。
    The defaults used, as recorded in the RunManifest field ``environment_assumptions``."""
    return tuple(
        f"{d.qhdl_key}.correlation_time = {d.correlation_time_s:g} s (default)"
        for d in temperature_drifts(env).values()
        if d.defaulted
    )


def check_environment(env: Any, source: str, diags: DiagnosticList) -> None:
    """解析期驗證 ``correlation_time``：維度不是時間 → QHDL-E010；非正或非有限 → QHDL-E006。
    Parse-time check of ``correlation_time`` (§7.14 rule 2, §6.6)."""
    if not isinstance(env, Mapping):
        return
    for node_key, _ in _NODES.values():
        node = env.get(node_key)
        if not isinstance(node, Mapping) or "correlation_time" not in node:
            continue
        loc = f"{source}:environment.{node_key}.correlation_time"
        try:
            tau = parse_quantity(node["correlation_time"], "time")
        except QHDLUnitError as exc:
            diags.add("QHDL-E010", exc.message_zh, exc.message_en, loc)
            continue
        if not (math.isfinite(tau) and tau > 0.0):
            diags.add(
                "QHDL-E006",
                f"correlation_time 必須為正且有限：{tau:g} s",
                f"correlation_time must be positive and finite: {tau:g} s",
                loc,
            )
