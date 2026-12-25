"""QHDL ``environment`` 溫度漂移設定（spec §7.14 規則 1–4、§27.E）。

QHDL ``environment`` temperature-drift settings (spec §7.14 rules 1–4, §27.E): the OU σ and
correlation time of the chip and room temperatures, the defaults used when ``correlation_time`` is
absent, and the ``environment_assumptions`` strings the run manifest records (§21.1). Parse-time
validation of the whole block (QHDL-E006 / E010 / E011 / E013) lives in :func:`check_environment`; every
consumer reads the block through :func:`environment_quantity`, which never swallows a unit error.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from qcsope.errors import QHDLUnitError, choices
from qcsope.hardware.diagnostics import DiagnosticList
from qcsope.units import parse_quantity, si_unit

__all__ = [
    "DEFAULT_CORRELATION_TIME_S",
    "VIBRATION_BAND_HZ",
    "TemperatureDrift",
    "check_environment",
    "environment_assumptions",
    "environment_quantity",
    "psd_integral",
    "temperature_drifts",
    "vibration_psd_table",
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
    "vibration": ("enabled", "psd_model", "psd_table"),
    "vibration.band": (),
    "pump_drift": (),
}
#: ``vibration.psd_table`` 每一點的欄位 → 維度 / fields of a ``vibration.psd_table`` point → dimension
_PSD_POINT: Mapping[str, str] = {"frequency": "frequency", "psd": "m^2/Hz"}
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


def vibration_psd_table(env: Mapping[str, Any]) -> tuple[tuple[float, float], ...]:
    """``vibration.psd_table``：(頻率 Hz, 單邊位移 PSD m²/Hz) 的點；沒寫時為空。
    ``vibration.psd_table`` as points (frequency in Hz, one-sided displacement PSD in m²/Hz); empty if absent.

    Raises:
        QHDLUnitError: QHDL-E010，單位錯誤或缺單位 / wrong or missing unit.
    """
    points = _node(env, "vibration.psd_table") or ()
    return tuple(
        (parse_quantity(_core(p["frequency"]), "frequency"), parse_quantity(_core(p["psd"]), "m^2/Hz"))
        for p in points
    )


def psd_integral(points: Sequence[tuple[float, float]]) -> tuple[float, ...]:
    """相鄰兩點間 PSD 的積分（變異數）/ the integral of a PSD between neighbouring points (variances).

    兩點間在雙對數座標內插，即冪次律 S = S₁ (f/f₁)^p / between two points the PSD is interpolated on a
    log–log scale, i.e. as a power law.
    """
    out = []
    for (f1, s1), (f2, s2) in itertools.pairwise(points):
        lf = math.log(f2 / f1)
        a = (math.log(s2 / s1) / lf + 1.0) * lf  # ∫ = S₁ f₁ ln(f₂/f₁) · (e^a − 1)/a
        out.append(s1 * f1 * lf * (math.expm1(a) / a if abs(a) > 1e-12 else 1.0))
    return tuple(out)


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


def environment_assumptions(env: Mapping[str, Any], noisy_lasers: Sequence[str] = ()) -> tuple[str, ...]:
    """RunManifest ``environment_assumptions``：使用到的預設值（§7.14 規則 1、§21.1）與沒有算進去的雷射功率起伏。
    The defaults used, and the laser power noise left out, as recorded in the RunManifest field
    ``environment_assumptions``.

    Args:
        env: QHDL ``environment`` 區塊 / the QHDL ``environment`` block.
        noisy_lasers: ``power_rms_fraction`` 不為 0 的雷射 id。它的時間尺度不在 QHDL 中，所以功率起伏只由
            ``pump_drift`` 描述 / ids of the lasers with a non-zero ``power_rms_fraction``. QHDL does not give
            its time scale, so only ``pump_drift`` describes a power fluctuation.
    """
    out = [
        f"{d.qhdl_key}.correlation_time = {d.correlation_time_s:g} s (default)"
        for d in temperature_drifts(env).values()
        if d.defaulted
    ]
    if environment_quantity(env, "pump_drift.std") is None:
        out += [
            f"{cid}.power_rms_fraction not applied: give environment.pump_drift (std, correlation_time)"
            for cid in noisy_lasers
        ]
    return tuple(out)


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
        diags.add(
            "QHDL-E011",
            "environment 必須是對應表",
            "environment must be a mapping",
            base,
            "寫成 environment: 底下縮排的欄位；可用："
            f"{', '.join(sorted({k.split('.')[0] for k in _NUMBERS}))}",
            "write indented fields under environment:; available: "
            f"{', '.join(sorted({k.split('.')[0] for k in _NUMBERS}))}",
        )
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
            diags.add(
                "QHDL-E011",
                f"'{sub}' 必須是對應表",
                f"'{sub}' must be a mapping",
                loc,
                f"寫成 {sub}: 底下縮排的欄位；可用："
                f"{choices(k[len(sub) + 1 :] for k in _NUMBERS if k.startswith(sub + '.'))}",
                f"write indented fields under {sub}:; available: "
                f"{choices(k[len(sub) + 1 :] for k in _NUMBERS if k.startswith(sub + '.'))}",
            )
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
            diags.add(
                "QHDL-E013",
                f"數量含未知鍵 {extra}",
                f"quantity has unknown keys {extra}",
                loc,
                f"移除 {extra}；{path} 只需要 value 與 unit，出處寫在 source 或 note",
                f"remove {extra}; {path} needs only value and unit, and its origin goes in source or note",
            )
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
            f"以絕對的 SI 量給值（{si_unit(spec.dimension)}）；溫度用 K，不是 °C",
            f"the range is in SI units ({si_unit(spec.dimension)}); a temperature is absolute, in K and "
            "not in °C",
        )


def _check_psd_table(vib: Mapping[str, Any], used: bool, base: str, diags: DiagnosticList) -> None:
    """``psd_table`` 的結構：至少兩點、頻率嚴格遞增、PSD 為正；只能與 ``psd_model: table`` 並用。
    The structure of ``psd_table``: two points or more, strictly increasing frequencies, positive PSD; it goes
    with ``psd_model: table`` only."""
    loc = f"{base}.psd_table"
    points = vib.get("psd_table")
    if not used:
        if points is not None:
            diags.add(
                "QHDL-E011",
                "psd_table 只能與 psd_model: table 並用",
                "psd_table is only used with psd_model: table",
                loc,
                "移除 psd_table，或設 psd_model: table",
                "remove psd_table, or set psd_model: table",
            )
        return
    if "band" in vib:
        diags.add(
            "QHDL-E011",
            "psd_model: table 的頻帶由 psd_table 的頻率範圍決定，不可另給 band",
            "with psd_model: table the band is the frequency range of psd_table; do not give band",
            f"{base}.band",
            "移除 band；要限制頻帶時縮短 psd_table",
            "remove band; to limit the band, shorten psd_table",
        )
    if not isinstance(points, list | tuple) or len(points) < 2:
        diags.add(
            "QHDL-E011",
            "psd_model: table 需要 psd_table：至少兩個 {frequency, psd} 點",
            "psd_model: table needs psd_table: a list of two or more {frequency, psd} points",
            loc,
            "例如 [{frequency: {value: 1, unit: Hz}, psd: {value: 1.0e-2, unit: nm^2/Hz}}, …]",
            "for example [{frequency: {value: 1, unit: Hz}, psd: {value: 1.0e-2, unit: nm^2/Hz}}, ...]",
        )
        return
    last = 0.0
    for i, point in enumerate(points):
        if not isinstance(point, Mapping) or set(point) != set(_PSD_POINT):
            diags.add(
                "QHDL-E011",
                "psd_table 的每一點必須恰有 frequency 與 psd",
                "every psd_table point needs exactly the keys frequency and psd",
                f"{loc}[{i}]",
                "寫成 {frequency: {value: 1, unit: Hz}, psd: {value: 1.0e-2, unit: nm^2/Hz}}",
                "write {frequency: {value: 1, unit: Hz}, psd: {value: 1.0e-2, unit: nm^2/Hz}}",
            )
            continue
        for key, dimension in _PSD_POINT.items():
            try:
                x = parse_quantity(_core(point[key]), dimension)
            except QHDLUnitError as exc:
                diags.add(
                    "QHDL-E010",
                    exc.message_zh,
                    exc.message_en,
                    f"{loc}[{i}].{key}",
                    exc.hint_zh,
                    exc.hint_en,
                )
                continue
            low = last if key == "frequency" else 0.0
            if not (math.isfinite(x) and x > low):
                diags.add(
                    "QHDL-E006",
                    f"{key} = {x:g}（SI）必須有限且大於 {low:g}"
                    + ("（頻率須嚴格遞增）" if key == "frequency" else ""),
                    f"{key} = {x:g} (SI) must be finite and above {low:g}"
                    + (" (frequencies must increase)" if key == "frequency" else ""),
                    f"{loc}[{i}].{key}",
                    f"{'依頻率由小到大排列各點，並移除重複的頻率' if key == 'frequency' else 'PSD 用線性單位（例如 nm^2/Hz），不是 dB；沒有訊號的頻段從表中移除'}",
                    f"{'sort the points by frequency and drop repeated ones' if key == 'frequency' else 'give the PSD in linear units (e.g. nm^2/Hz), not dB, and drop the points without signal'}",
                )
            elif key == "frequency":
                last = x


def _check_vibration_and_drift(env: Mapping[str, Any], base: str, diags: DiagnosticList) -> None:
    vib = env.get("vibration")
    if isinstance(vib, Mapping):
        if not isinstance(vib.get("enabled", True), bool):
            loc = f"{base}.vibration.enabled"
            diags.add(
                "QHDL-E011",
                "enabled 必須是 true/false",
                "enabled must be true/false",
                loc,
                f"目前為 {vib['enabled']!r}；改成 true 或 false（YAML 1.2 的 yes、on 是文字）",
                f"got {vib['enabled']!r}; write true or false (yes and on are text in YAML 1.2)",
            )
        model = vib.get("psd_model", _PSD_MODELS[0])
        if model not in _PSD_MODELS:
            diags.add(
                "QHDL-E006",
                f"psd_model {model!r} 不在允許值 {list(_PSD_MODELS)} 內",
                f"psd_model {model!r} is not one of {list(_PSD_MODELS)}",
                f"{base}.vibration.psd_model",
                "1/f 位移雜訊用 one_over_f，平坦頻譜用 white，量測的頻譜用 table",
                "one_over_f is 1/f displacement noise, white a flat spectrum, table a measured spectrum",
            )
        else:
            _check_psd_table(vib, model == "table", f"{base}.vibration", diags)
    drift = env.get("pump_drift")
    if isinstance(drift, Mapping) and "std" in drift and "correlation_time" not in drift:
        diags.add(
            "QHDL-E011",
            "pump_drift 需要 correlation_time",
            "pump_drift needs correlation_time",
            f"{base}.pump_drift",
            "加上例如 correlation_time: {value: 1, unit: s}；功率起伏的快慢決定同一 shot 內的脈衝是否相關",
            "add e.g. correlation_time: {value: 1, unit: s}; it decides whether pulses of one shot "
            "fluctuate together",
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
            f"對調兩者，或只給一端：min 的預設為 {VIBRATION_BAND_HZ[0]:g} Hz，max 為 "
            f"{VIBRATION_BAND_HZ[1]:g} Hz",
            f"swap them; an end left out defaults to {VIBRATION_BAND_HZ[0]:g} Hz (min) or "
            f"{VIBRATION_BAND_HZ[1]:g} Hz (max)",
        )
