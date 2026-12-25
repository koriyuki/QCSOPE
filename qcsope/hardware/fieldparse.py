"""把 YAML 欄位解析為 ``FieldValue``（spec §6.2–§6.3）。

Parse YAML fields into ``FieldValue`` objects (spec §6.2-§6.3).
"""

from __future__ import annotations

import datetime as _dt
import json
import math
import sys
from collections.abc import Mapping
from typing import Any

from qcsope.errors import QHDLUnitError
from qcsope.hardware.diagnostics import DiagnosticList
from qcsope.hardware.model import Distribution, FieldValue
from qcsope.hardware.registry import LAYERS, ComponentSpec, FieldSpec, Layer, get_spec
from qcsope.units import parse_quantity

__all__ = ["CALIBRATION_META_KEYS", "parse_layer", "parse_layer_into", "timestamp_text"]

# quantity 物件允許的鍵 / keys allowed inside a quantity object
_QUANTITY_KEYS = frozenset(
    {
        "value",
        "nominal",
        "unit",
        "uncertainty",
        "range",
        "calibrated_at",
        "routine",
        "source",
        "conditions",
        "fluctuation_std",
        "residual_std",
        "correlation_time",
        "stabilization",
        "note",
    }
)
# 校正時的 runtime 條件（spec §6.3 規則 3）：晶片溫度，以及任意名稱的其他條件 / the runtime conditions of a
# calibration (spec §6.3 rule 3): the chip temperature and other conditions under free names
_CONDITION_KEYS = frozenset({"chip_temperature", "conditions"})
# calibration 層可在群組層級宣告、由子欄位繼承的中繼資料 / group-level metadata inherited by leaves
CALIBRATION_META_KEYS = frozenset({"calibrated_at", "routine"}) | _CONDITION_KEYS
_DIST_KINDS = ("normal", "lognormal", "uniform", "truncated_normal", "table")
_DIST_KEYS = frozenset(
    {"distribution", "unit", "mean", "sigma", "median", "sigma_log", "min", "max", "values", "probs"}
    | {"correlation", "lot", "note"}
)


def timestamp_text(value: Any) -> str | None:
    """把 YAML 時間（字串或 datetime）轉為 ISO-8601 UTC 字串；無法解析時回傳 None。
    Normalize a YAML timestamp (string or datetime) to ISO-8601 UTC; None if unparseable."""
    if isinstance(value, _dt.datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=_dt.UTC)
    elif isinstance(value, str):
        try:
            dt = _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_dt.UTC)
    else:
        return None
    return dt.astimezone(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_num(x: Any) -> bool:
    """float64 能表示的數字（不含布林與過大的整數）/ a number float64 can hold: no booleans, no huge integers."""
    if isinstance(x, bool) or not isinstance(x, int | float):
        return False
    return isinstance(x, float) or abs(x) <= sys.float_info.max


class _Ctx:
    """單一欄位的解析上下文 / parsing context of one field."""

    def __init__(self, diags: DiagnosticList, location: str) -> None:
        self.diags = diags
        self.location = location

    def err(self, code: str, zh: str, en: str, hint_zh: str = "", hint_en: str = "") -> None:
        self.diags.add(code, zh, en, self.location, hint_zh, hint_en)

    def quantity(self, obj: Any, dim: str) -> float | None:
        try:
            return parse_quantity(obj, dim)
        except QHDLUnitError as exc:
            self.err("QHDL-E010", exc.message_zh, exc.message_en, exc.hint_zh, exc.hint_en)
            return None


def _parse_range(ctx: _Ctx, raw: Any, unit: str | None, spec: FieldSpec) -> tuple[float, float] | None:
    """``{min, max, unit}``：維度與物理範圍同它所屬的欄位；沒寫單位時沿用 ``unit`` / same dimension and
    physical range as the field it belongs to; without a unit of its own it inherits ``unit``."""
    if not isinstance(raw, Mapping) or "min" not in raw or "max" not in raw:
        ctx.err("QHDL-E011", "range 必須是 {min, max, unit}", "range must be {min, max, unit}")
        return None
    extra = sorted(str(k) for k in set(raw) - {"min", "max", "unit"})
    if extra:
        ctx.err("QHDL-E013", f"range 含未知鍵 {extra}", f"range has unknown keys {extra}")
    u = raw.get("unit", unit if unit is not None else "1")
    if not isinstance(u, str):
        ctx.err("QHDL-E011", "range 的 unit 必須是字串", "range unit must be a string")
        return None
    lo = ctx.quantity({"value": raw["min"], "unit": u}, spec.dimension)
    hi = ctx.quantity({"value": raw["max"], "unit": u}, spec.dimension)
    if lo is None or hi is None:
        return None
    if not (math.isfinite(lo) and math.isfinite(hi)):  # 它也是實驗室的安全限制 / also a lab safety limit
        ctx.err("QHDL-E006", "range 的 min 與 max 必須有限", "range min and max must be finite")
        return None
    if lo > hi:
        ctx.err("QHDL-E006", "range 的 min 大於 max", "range min exceeds max")
        return None
    if spec.physical is not None and not (spec.physical[0] <= lo and hi <= spec.physical[1]):
        ctx.err(
            "QHDL-E006",
            f"range [{lo:g}, {hi:g}]（SI）超出物理範圍 {spec.physical}",
            f"range [{lo:g}, {hi:g}] (SI) leaves the physical range {spec.physical}",
            "檢查數值與單位",
            "check the values and their unit",
        )
        return None
    return (lo, hi)


def _conditions(ctx: _Ctx, raw: Mapping[str, Any]) -> dict[str, str]:
    """檢查校正條件並轉為文字：``chip_temperature`` 為 "<K> K"，``conditions`` 為 JSON / check the calibration
    conditions and turn them into text: ``chip_temperature`` as "<K> K", ``conditions`` as JSON."""
    out: dict[str, str] = {}
    if "chip_temperature" in raw:
        t = ctx.quantity(raw["chip_temperature"], "temperature")
        if t is not None and not (math.isfinite(t) and t > 0.0):
            ctx.err(
                "QHDL-E006",
                "chip_temperature 必須是有限的正值",
                "chip_temperature must be finite and positive",
            )
        elif t is not None:
            out["chip_temperature"] = f"{t!r} K"
    if "conditions" in raw:
        given = raw["conditions"]
        if not isinstance(given, Mapping) or not all(isinstance(k, str) for k in given):
            ctx.err(
                "QHDL-E011",
                "conditions 必須是 {名稱: 數字、文字或 {value, unit}}",
                "conditions must be {name: number, text or {value, unit}}",
            )
            return out
        ok = True
        for name, v in given.items():
            if isinstance(v, Mapping):
                unit = v.get("unit")
                if not set(v) <= {"value", "unit"} or not isinstance(unit, str):
                    ctx.err(
                        "QHDL-E011",
                        f"條件 '{name}' 必須是 {{value, unit}}",
                        f"condition '{name}' must be {{value, unit}}",
                    )
                    ok = False
                else:
                    ok = ctx.quantity(v, unit) is not None and ok
            elif not isinstance(v, str | bool | int | float):
                ctx.err(
                    "QHDL-E011",
                    f"條件 '{name}' 必須是數字、文字或 {{value, unit}}",
                    f"condition '{name}' must be a number, text or {{value, unit}}",
                )
                ok = False
        if ok and given:
            out["conditions"] = json.dumps(
                {k: dict(v) if isinstance(v, Mapping) else v for k, v in given.items()},
                sort_keys=True,
                ensure_ascii=False,
            )
    return out


def _parse_numeric(
    ctx: _Ctx, layer: Layer, name: str, param: str, spec: FieldSpec, raw: Any, meta: Mapping[str, Any]
) -> FieldValue | None:
    dim = spec.dimension
    uncertainty: float | None = None
    rng: tuple[float, float] | None = None
    md: dict[str, str] = {}
    for k, v in meta.items():  # 群組的條件已由 walk 檢查並轉為文字 / group conditions are text already (walk)
        text = timestamp_text(v) if k == "calibrated_at" else (v if isinstance(v, str) else None)
        if text is not None:
            md[k] = text
    if isinstance(raw, Mapping):
        allowed = _QUANTITY_KEYS | _CONDITION_KEYS if layer == "calibration" else _QUANTITY_KEYS
        extra = sorted(str(k) for k in set(raw) - allowed)
        if extra:
            ctx.err("QHDL-E013", f"數量含未知鍵 {extra}", f"quantity has unknown keys {extra}")
        core = {k: raw[k] for k in ("value", "nominal", "unit") if k in raw}
        value = ctx.quantity(core, dim)
        unit = raw.get("unit", "1") if isinstance(raw.get("unit", "1"), str) else "1"
        if "uncertainty" in raw:
            uncertainty = ctx.quantity({"value": raw["uncertainty"], "unit": unit}, dim)
            if uncertainty is not None and not 0.0 <= uncertainty < math.inf:
                ctx.err(
                    "QHDL-E006",
                    "不確定度必須是有限的非負值",
                    "the uncertainty must be finite and non-negative",
                )
        if "range" in raw:
            rng = _parse_range(ctx, raw["range"], unit, spec)
        for k in ("calibrated_at", "routine", "source", "stabilization", "note"):
            if k in raw:
                text = timestamp_text(raw[k]) if k == "calibrated_at" else str(raw[k])
                if text is None:
                    ctx.err("QHDL-E011", f"無法解析時間 {raw[k]!r}", f"cannot parse timestamp {raw[k]!r}")
                else:
                    md[k] = text
        md |= _conditions(ctx, {k: v for k, v in raw.items() if k in allowed})
    else:
        value = ctx.quantity(raw, dim)
    if value is None:
        return None
    if not math.isfinite(value):
        ctx.err("QHDL-E006", "數值不是有限值", "value is not finite")
        return None
    return FieldValue(
        layer, name, param, spec.kind, value_si=value, uncertainty_si=uncertainty, range_si=rng, meta=md
    )


def _check_distribution_range(
    ctx: _Ctx,
    kind: str,
    physical: tuple[float, float],
    mean: float,
    median: float,
    low: float,
    high: float,
    values: tuple[float, ...],
) -> None:
    """絕對值分布的中心（或整個範圍）必須在物理範圍內；尾端由抽樣截斷 / the centre (or the whole support) of
    an absolute distribution must be physical; its tails are truncated when sampling."""
    a, b = physical
    if kind == "truncated_normal":
        bad = max(low, a) > min(high, b)
    else:
        points = {"normal": (mean,), "lognormal": (median,), "uniform": (low, high), "table": values}[kind]
        bad = any(not a <= x <= b for x in points)
    if bad:
        ctx.err(
            "QHDL-E006",
            f"分布的數值不符物理範圍 {physical}（SI）",
            f"the distribution lies outside the physical range {physical} (SI)",
            "檢查數值與單位",
            "check the values and their unit",
        )


def _parse_distribution(
    ctx: _Ctx, layer: Layer, name: str, param: str, spec: FieldSpec, raw: Any
) -> FieldValue | None:
    if not isinstance(raw, Mapping) or raw.get("distribution") not in _DIST_KINDS:
        ctx.err(
            "QHDL-E011",
            f"fabrication 欄位需要 distribution ∈ {_DIST_KINDS}",
            f"fabrication field needs distribution in {_DIST_KINDS}",
        )
        return None
    extra = sorted(set(raw) - _DIST_KEYS)
    if extra:
        ctx.err("QHDL-E013", f"分布含未知鍵 {extra}", f"distribution has unknown keys {extra}")
    kind = raw["distribution"]
    unit = raw.get("unit", "1")
    if not isinstance(unit, str):
        ctx.err("QHDL-E011", "unit 必須是字串", "unit must be a string")
        return None
    mode = spec.mode or "absolute"
    dim = spec.dimension

    def get(key: str, *, required: bool, default: float = 0.0, scaled: bool = True) -> float:
        if key not in raw:
            if required:
                ctx.err("QHDL-E011", f"{kind} 分布缺少 '{key}'", f"{kind} distribution needs '{key}'")
            return default
        if not scaled:
            v = raw[key]
            if not _is_num(v):
                ctx.err("QHDL-E011", f"'{key}' 必須是數字", f"'{key}' must be a number")
                return default
            return float(v)
        got = ctx.quantity({"value": raw[key], "unit": unit}, dim)
        return default if got is None else got

    n_err = len(ctx.diags.errors)
    mean_req = mode == "absolute" and kind in ("normal", "truncated_normal")
    mean = get("mean", required=mean_req)
    sigma = get("sigma", required=kind in ("normal", "truncated_normal"))
    median = get("median", required=kind == "lognormal")
    sigma_log = get("sigma_log", required=kind == "lognormal", scaled=False)
    low = get("min", required=kind in ("uniform", "truncated_normal"))
    high = get("max", required=kind in ("uniform", "truncated_normal"))
    values: tuple[float, ...] = ()
    probs: tuple[float, ...] = ()
    if kind == "table":
        rv, rp = raw.get("values"), raw.get("probs")
        if not isinstance(rv, list) or not isinstance(rp, list) or len(rv) != len(rp) or not rv:
            ctx.err(
                "QHDL-E011", "table 分布需要等長的 values 與 probs", "table needs equal-length values/probs"
            )
        else:
            vs = [ctx.quantity({"value": x, "unit": unit}, dim) for x in rv]
            if all(_is_num(p) for p in rp) and None not in vs:
                values = tuple(float(v) for v in vs if v is not None)
                probs = tuple(float(p) for p in rp)
                if min(probs) < 0 or abs(sum(probs) - 1.0) > 1e-9:
                    ctx.err(
                        "QHDL-E006", "probs 必須非負且總和為 1", "probs must be non-negative and sum to 1"
                    )
            else:
                ctx.err("QHDL-E011", "probs 必須是數字", "probs must be numbers")
    numbers = [mean, sigma, median, sigma_log, *values, *probs]
    if kind != "truncated_normal":  # 截斷窗可以單側無限 / a truncation window may be one-sided
        numbers += [low, high]
    if not all(math.isfinite(x) for x in numbers):
        ctx.err("QHDL-E006", "分布參數必須有限", "distribution parameters must be finite")
    if sigma < 0 or sigma_log < 0:
        ctx.err("QHDL-E006", "sigma 不得為負", "sigma must be non-negative")
    if kind == "lognormal" and median <= 0:
        ctx.err("QHDL-E006", "lognormal 的 median 必須為正", "lognormal median must be positive")
    if kind in ("uniform", "truncated_normal") and low > high:
        ctx.err("QHDL-E006", "min 大於 max", "min exceeds max")
    if spec.physical is not None and mode == "absolute":
        _check_distribution_range(ctx, kind, spec.physical, mean, median, low, high, values)
    group: str | None = None
    rho = 0.0
    if "correlation" in raw:
        corr = raw["correlation"]
        if (
            not isinstance(corr, Mapping)
            or not isinstance(corr.get("group"), str)
            or not _is_num(corr.get("rho"))
            or not 0.0 <= float(corr["rho"]) <= 1.0
        ):
            ctx.err(
                "QHDL-E011",
                "correlation 必須是 {group: 名稱, rho: 0..1}",
                "correlation must be {group: name, rho: 0..1}",
            )
        else:
            group, rho = corr["group"], float(corr["rho"])
    lot = raw.get("lot")
    if len(ctx.diags.errors) > n_err:
        return None
    dist = Distribution(
        kind=kind,
        mode=mode,
        mean=mean,
        sigma=sigma,
        median=median,
        sigma_log=sigma_log,
        low=low,
        high=high,
        values=values,
        probs=probs,
        correlation_group=group,
        rho=rho,
        lot=str(lot) if lot is not None else None,
    )
    return FieldValue(layer, name, param, "distribution", distribution=dist)


def _parse_scalar(
    ctx: _Ctx, layer: Layer, name: str, param: str, spec: FieldSpec, raw: Any
) -> FieldValue | None:
    kind = spec.kind
    if kind == "int":
        if not isinstance(raw, int) or not _is_num(raw):
            ctx.err("QHDL-E011", f"'{name}' 必須是整數", f"'{name}' must be an integer")
            return None
        return FieldValue(layer, name, param, kind, value_si=float(raw))
    if kind == "bool":
        if not isinstance(raw, bool):
            ctx.err("QHDL-E011", f"'{name}' 必須是 true/false", f"'{name}' must be true/false")
            return None
        return FieldValue(layer, name, param, kind, flag=raw)
    if kind in ("string", "component_ref"):
        if not isinstance(raw, str):
            ctx.err("QHDL-E011", f"'{name}' 必須是字串", f"'{name}' must be a string")
            return None
        return FieldValue(layer, name, param, kind, text=raw)
    if kind == "enum":
        if not isinstance(raw, str) or raw not in spec.choices:
            ctx.err(
                "QHDL-E006",
                f"'{name}' 的值 {raw!r} 不在允許值 {list(spec.choices)} 內",
                f"'{name}' value {raw!r} is not one of {list(spec.choices)}",
            )
            return None
        return FieldValue(layer, name, param, kind, text=raw)
    if kind == "ref":
        if not isinstance(raw, Mapping) or set(raw) != {"ref"} or not isinstance(raw["ref"], str):
            ctx.err("QHDL-E011", f"'{name}' 必須是 {{ref: <template id>}}", f"'{name}' must be {{ref: <id>}}")
            return None
        return FieldValue(layer, name, param, kind, text=raw["ref"])
    if kind == "control":
        if not isinstance(raw, Mapping) or not isinstance(raw.get("actuator"), str):
            ctx.err(
                "QHDL-E011",
                f"'{name}' 必須是 {{actuator, ref, range}}",
                f"'{name}' must be {{actuator, ref, range}}",
            )
            return None
        extra = sorted(set(raw) - {"actuator", "ref", "range"})
        if extra:
            ctx.err("QHDL-E013", f"控制宣告含未知鍵 {extra}", f"control declaration has unknown keys {extra}")
        actuator = raw["actuator"]
        if get_spec(actuator) is None:
            ctx.err("QHDL-E001", f"未知的致動器型別 '{actuator}'", f"unknown actuator type '{actuator}'")
            return None
        md = {"actuator": actuator}
        if "ref" in raw:
            if not isinstance(raw["ref"], str):
                ctx.err("QHDL-E011", "ref 必須是字串", "ref must be a string")
                return None
            md["ref"] = raw["ref"]
        rng = _parse_range(ctx, raw["range"], None, spec) if "range" in raw else None
        return FieldValue(layer, name, param, kind, text=actuator, range_si=rng, meta=md)
    raise AssertionError(f"unhandled field kind {kind}")  # pragma: no cover


def _parse_one(
    ctx: _Ctx, comp: ComponentSpec, layer: Layer, name: str, raw: Any, meta: Mapping[str, Any]
) -> FieldValue | None:
    spec = comp.layer_fields(layer)[name]
    param = spec.param if spec.param is not None else name
    if spec.kind in ("quantity", "dimensionless"):
        fv = _parse_numeric(ctx, layer, name, param, spec, raw, meta)
    elif spec.kind == "distribution":
        fv = _parse_distribution(ctx, layer, name, param, spec, raw)
    else:
        fv = _parse_scalar(ctx, layer, name, param, spec, raw)
    if fv is None:
        return None
    _check_ranges(ctx, comp, spec, fv)
    if layer == "calibration":
        missing = [k for k in ("calibrated_at", "routine") if k not in fv.meta]
        if fv.uncertainty_si is None and fv.kind in ("quantity", "dimensionless"):
            missing.insert(0, "uncertainty")
        if missing:
            ctx.err(
                "QHDL-E011",
                f"校正值缺少 {missing}（spec §6.3 規則 3）",
                f"calibration value lacks {missing} (spec §6.3 rule 3)",
                "加上 uncertainty、calibrated_at、routine",
                "add uncertainty, calibrated_at and routine",
            )
    return fv


def _check_ranges(ctx: _Ctx, comp: ComponentSpec, spec: FieldSpec, fv: FieldValue) -> None:
    v = fv.value_si
    if v is None:
        return
    if spec.physical is not None and not spec.physical[0] <= v <= spec.physical[1]:
        ctx.err(
            "QHDL-E006",
            f"'{fv.field}' = {v:g}（SI）不符物理範圍 {spec.physical}",
            f"'{fv.field}' = {v:g} (SI) is outside the physical range {spec.physical}",
            "檢查數值與單位",
            "check the value and its unit",
        )
        return
    if spec.typical is not None and not spec.typical[0] <= v <= spec.typical[1]:
        ctx.err(
            "QHDL-W002",
            f"'{fv.field}' = {v:g}（SI）超出文獻常見範圍 {spec.typical}",
            f"'{fv.field}' = {v:g} (SI) is outside the typical literature range {spec.typical}",
        )
    vr = comp.validity.ranges.get(fv.param)
    if vr is not None and not vr[0] <= v <= vr[1]:
        ctx.err(
            "QHDL-W004",
            f"'{fv.param}' = {v:g}（SI）超出模型適用範圍 {vr}（spec §7.17）",
            f"'{fv.param}' = {v:g} (SI) is outside the model validity domain {vr} (spec §7.17)",
        )


def _other_layer_of(comp: ComponentSpec, layer: Layer, path: str) -> Layer | None:
    for other in LAYERS:
        if other != layer and path in comp.layer_fields(other):
            return other
    return None


def parse_layer_into(
    out: dict[str, FieldValue],
    comp: ComponentSpec,
    layer: Layer,
    raw: Any,
    location: str,
    source: str,
    diags: DiagnosticList,
) -> None:
    """解析一層的 YAML 區塊並寫入 ``out``（後寫覆蓋）。
    Parse one layer's YAML block into ``out`` (later entries override)."""
    if raw is None:
        return
    if not isinstance(raw, Mapping):
        diags.add("QHDL-E011", f"'{layer}' 必須是對應表", f"'{layer}' must be a mapping", location)
        return
    fields = comp.layer_fields(layer)
    prefixes = {f.rsplit(".", 1)[0] for f in fields if "." in f}
    expanded: set[str] = set()
    for p in prefixes:
        parts = p.split(".")
        expanded.update(".".join(parts[: i + 1]) for i in range(len(parts)))

    def walk(node: Mapping[Any, Any], prefix: str, meta: Mapping[str, Any]) -> None:
        local = dict(meta)
        if layer == "calibration":
            for k in ("calibrated_at", "routine"):
                if k in node:
                    local[k] = node[k]
            local |= _conditions(_Ctx(diags, f"{location}.{layer}.{prefix}".rstrip(".")), node)
        for key, val in node.items():
            k = str(key)
            path = prefix + k
            if layer == "calibration" and k in CALIBRATION_META_KEYS:
                continue
            loc = f"{location}.{layer}.{path}"
            if path in fields:
                fv = _parse_one(_Ctx(diags, loc), comp, layer, path, val, local)
                if fv is not None:
                    out[path] = FieldValue(
                        fv.layer,
                        fv.field,
                        fv.param,
                        fv.kind,
                        fv.value_si,
                        fv.uncertainty_si,
                        fv.text,
                        fv.flag,
                        fv.distribution,
                        fv.range_si,
                        fv.meta,
                        loc,  # location 已含檔名 / location already includes the file
                    )
            elif path in expanded and isinstance(val, Mapping):
                walk(val, path + ".", local)
            else:
                other = _other_layer_of(comp, layer, path)
                if other is not None:
                    diags.add(
                        "QHDL-E013",
                        f"欄位 '{path}' 屬於 '{other}' 層，不得寫在 '{layer}' 層",
                        f"field '{path}' belongs to the '{other}' layer, not '{layer}'",
                        loc,
                        f"移到 {other}: 區塊",
                        f"move it into the {other}: block",
                    )
                else:
                    diags.add(
                        # 校正指向不存在的欄位是 E012（spec §6.6）/ a calibration of an unknown field is E012
                        "QHDL-E012" if layer == "calibration" else "QHDL-E013",
                        f"型別 '{comp.type_name}' 的 '{layer}' 層沒有欄位 '{path}'",
                        f"type '{comp.type_name}' has no '{layer}' field '{path}'",
                        loc,
                        f"可用欄位：{sorted(fields)}",
                        f"available fields: {sorted(fields)}",
                    )

    walk(raw, "", {})


def parse_layer(
    comp: ComponentSpec, layer: Layer, raw: Any, location: str, source: str, diags: DiagnosticList
) -> dict[str, FieldValue]:
    """解析一層並回傳新字典 / parse one layer into a new dict."""
    out: dict[str, FieldValue] = {}
    parse_layer_into(out, comp, layer, raw, location, source, diags)
    return out
