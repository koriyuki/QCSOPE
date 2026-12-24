"""QHDL ``environment`` 溫度漂移設定（spec §7.14 規則 1–4、§27.E）。

QHDL ``environment`` temperature-drift settings (spec §7.14 rules 1–4, §27.E): the OU σ and
correlation time of the chip and room temperatures, the defaults used when ``correlation_time`` is
absent, and the ``environment_assumptions`` strings the run manifest records (§21.1). Parse-time
validation of the whole block (QHDL-E006 / E010 / E011 / E013) lives in :func:`check_environment`; every
consumer reads the block through :func:`environment_quantity`, which never swallows a unit error.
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
    "VIBRATION_BAND_HZ",
    "TemperatureDrift",
    "check_environment",
    "environment_assumptions",
    "environment_quantity",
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


@dataclass(frozen=True, slots=True)
class _Number:
    """``environment`` 中一個數值欄位的維度與允許範圍 / dimension and allowed range of a numeric field."""

    dimension: str
    low: float = 0.0
    high: float = math.inf
    low_open: bool = False  # 範圍不含下限 / the lower bound itself is excluded


_POSITIVE_TIME = _Number("time", low_open=True)
#: 數值欄位（點路徑）/ numeric fields by dotted path
_NUMBERS: Mapping[str, _Number] = {
    "chip_temperature": _Number("temperature", low_open=True),
    "chip_temperature.residual_std": _Number("temperature"),
    "chip_temperature.correlation_time": _POSITIVE_TIME,
    "room_temperature": _Number("temperature", low_open=True),
    "room_temperature.fluctuation_std": _Number("temperature"),
    "room_temperature.correlation_time": _POSITIVE_TIME,
    "cryostat.epsilon": _Number("temperature"),
    "air.pressure": _Number("pressure"),
    "air.humidity": _Number("dimensionless", 0.0, 1.0),
    "air.co2_ppm": _Number("dimensionless", 0.0, 1e6),
    "vibration.amplitude_rms": _Number("length"),
    "vibration.band.min": _Number("frequency", low_open=True),
    "vibration.band.max": _Number("frequency", low_open=True),
    "pump_drift.std": _Number("dimensionless"),
    "pump_drift.correlation_time": _POSITIVE_TIME,
}
_PSD_MODELS = ("one_over_f", "white", "table")
#: 對應表節點 → 允許的非數值鍵 / mapping nodes → their non-numeric keys
_NODE_KEYS: Mapping[str, tuple[str, ...]] = {
    "": (),
    "chip_temperature": ("value", "nominal", "unit", "uncertainty", "stabilization", "source", "note"),
    "room_temperature": ("value", "nominal", "unit", "uncertainty", "stabilization", "source", "note"),
    "cryostat": (),
    "air": (),
    "vibration": ("enabled", "psd_model"),
    "vibration.band": (),
    "pump_drift": (),
}
#: 振動頻帶的預設值（Hz）/ default vibration band (Hz)
VIBRATION_BAND_HZ = (1.0, 1e3)


def _node(env: Mapping[str, Any], path: str) -> Any:
    node: Any = env
    for part in path.split("."):
        node = node.get(part) if isinstance(node, Mapping) else None
    return node


def environment_quantity(env: Mapping[str, Any], path: str) -> float | None:
    """``environment`` 中一個數值欄位的 SI 值（點路徑，例如 ``air.pressure``）；沒寫時為 None。
    The SI value of a numeric ``environment`` field (dotted path, e.g. ``air.pressure``); None if absent.

    Raises:
        QHDLUnitError: QHDL-E010，單位錯誤或缺單位（解析期已由 :func:`check_environment` 檢查）/ wrong or
            missing unit (already checked at parse time).
    """
    node = _node(env, path)
    return None if node is None else parse_quantity(_core(node), _NUMBERS[path].dimension)


def _core(node: Any) -> Any:
    """數量節點中屬於數量的鍵（溫度節點另有 σ、相關時間）/ the quantity keys of a node."""
    if not isinstance(node, Mapping):
        return node
    return {k: node[k] for k in ("value", "nominal", "unit") if k in node}


def temperature_drifts(env: Mapping[str, Any]) -> dict[str, TemperatureDrift]:
    """有漂移的溫度（σ > 0）→ 設定；σ 為 0 或未給時該溫度為常數、不列出（§7.14 規則 3）。
    Temperatures that drift (σ > 0) → settings; constant temperatures are left out (rule 3)."""
    out: dict[str, TemperatureDrift] = {}
    for key, (node_key, std_key) in _NODES.items():
        if environment_quantity(env, node_key) is None:
            continue
        sd = environment_quantity(env, f"{node_key}.{std_key}")
        if not sd:
            continue
        tau = environment_quantity(env, f"{node_key}.correlation_time")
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
    """解析期驗證整個 ``environment`` 區塊（spec §6.2、§6.6、§7.14 規則 2）：單位維度不符或缺單位 →
    QHDL-E010；非物理值（負 σ、非正的相關時間、濕度 ∉ [0, 1]…）→ QHDL-E006；未知鍵 → QHDL-E013；
    結構錯誤 → QHDL-E011。錯誤的值不會被悄悄換成預設值。
    Parse-time check of the whole ``environment`` block: wrong or missing units (E010), non-physical
    values (E006), unknown keys (E013) and structure errors (E011); a bad value is never silently
    replaced by a default."""
    if env is None:
        return
    base = f"{source}:environment"
    if not isinstance(env, Mapping):
        diags.add("QHDL-E011", "environment 必須是對應表", "environment must be a mapping", base)
        return
    _check_node(env, "", base, diags)
    _check_vibration_and_drift(env, base, diags)


def _check_node(node: Mapping[str, Any], path: str, base: str, diags: DiagnosticList) -> None:
    prefix = f"{path}." if path else ""
    children = {p[len(prefix) :] for p in (*_NUMBERS, *_NODE_KEYS) if p.startswith(prefix) and p}
    allowed = {c for c in children if "." not in c} | set(_NODE_KEYS[path])
    for key, val in node.items():
        sub = f"{prefix}{key}"
        loc = f"{base}.{sub}"
        if key not in allowed:
            diags.add(
                "QHDL-E013",
                f"environment 沒有欄位 '{sub}'",
                f"environment has no field '{sub}'",
                loc,
                f"可用欄位：{sorted(allowed)}",
                f"available fields: {sorted(allowed)}",
            )
            continue
        if sub in _NODE_KEYS and sub not in _NUMBERS and not isinstance(val, Mapping):
            diags.add("QHDL-E011", f"'{sub}' 必須是對應表", f"'{sub}' must be a mapping", loc)
            continue
        if sub in _NUMBERS:
            _check_number(val, sub, loc, diags)
        if sub in _NODE_KEYS and isinstance(val, Mapping):
            _check_node(val, sub, base, diags)


def _check_number(val: Any, path: str, loc: str, diags: DiagnosticList) -> None:
    spec = _NUMBERS[path]
    if isinstance(val, Mapping) and path not in _NODE_KEYS:
        extra = sorted(
            str(k) for k in set(val) - {"value", "nominal", "unit", "uncertainty", "source", "note"}
        )
        if extra:
            diags.add("QHDL-E013", f"數量含未知鍵 {extra}", f"quantity has unknown keys {extra}", loc)
    try:
        x = parse_quantity(_core(val), spec.dimension)
    except QHDLUnitError as exc:
        hint = (exc.hint_zh, exc.hint_en)
        if path == "air.humidity":
            hint = (
                "寫成 0 到 1 的比值，例如 45 % 寫 0.45",
                "write a fraction from 0 to 1, e.g. 0.45 for 45 %",
            )
        diags.add("QHDL-E010", exc.message_zh, exc.message_en, loc, *hint)
        return
    low_ok = x > spec.low if spec.low_open else x >= spec.low
    if not (math.isfinite(x) and low_ok and x <= spec.high):
        name = path.rsplit(".", 1)[-1]
        span = f"{'(' if spec.low_open else '['}{spec.low:g}, {spec.high:g}]"
        diags.add(
            "QHDL-E006",
            f"{name} = {x:g}（SI）不在允許範圍 {span}",
            f"{name} = {x:g} (SI) is outside the allowed range {span}",
            loc,
        )


def _check_vibration_and_drift(env: Mapping[str, Any], base: str, diags: DiagnosticList) -> None:
    vib = env.get("vibration")
    if isinstance(vib, Mapping):
        if not isinstance(vib.get("enabled", True), bool):
            loc = f"{base}.vibration.enabled"
            diags.add("QHDL-E011", "enabled 必須是 true/false", "enabled must be true/false", loc)
        model = vib.get("psd_model", _PSD_MODELS[0])
        if model not in _PSD_MODELS:
            diags.add(
                "QHDL-E006",
                f"psd_model {model!r} 不在允許值 {list(_PSD_MODELS)} 內",
                f"psd_model {model!r} is not one of {list(_PSD_MODELS)}",
                f"{base}.vibration.psd_model",
            )
    drift = env.get("pump_drift")
    if isinstance(drift, Mapping) and "std" in drift and "correlation_time" not in drift:
        diags.add(
            "QHDL-E011",
            "pump_drift 需要 correlation_time",
            "pump_drift needs correlation_time",
            f"{base}.pump_drift",
        )
    if diags.errors:
        return
    lo = environment_quantity(env, "vibration.band.min") or VIBRATION_BAND_HZ[0]
    hi = environment_quantity(env, "vibration.band.max") or VIBRATION_BAND_HZ[1]
    if lo >= hi:
        diags.add(
            "QHDL-E006",
            f"振動頻帶的 min（{lo:g} Hz）必須小於 max（{hi:g} Hz）",
            f"vibration band min ({lo:g} Hz) must be below max ({hi:g} Hz)",
            f"{base}.vibration.band",
        )
