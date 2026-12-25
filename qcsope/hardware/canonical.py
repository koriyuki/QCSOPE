"""QHDL 的 canonical JSON 與雜湊（spec §6.6 ``Device.hash``）。

Canonical JSON and hashing of QHDL documents (spec §6.6 ``Device.hash``).

規則 / Rules:

* 鍵排序、無空白 / sorted keys, no whitespace.
* 所有 ``{value|nominal, unit}`` 與分布參數轉為 SI，數值取 12 位有效數字，使等價寫法
  （``1000 nm`` 與 ``1 um``）得到相同雜湊。
  Every ``{value|nominal, unit}`` and distribution parameter is converted to SI and rounded to 12
  significant digits, so equivalent spellings (``1000 nm`` vs ``1 um``) hash identically.
* 單位以 SI 維度字串記錄（不記錄原始單位）；沒寫單位的 ``{value: …}`` 與解析器相同，視為無因次。
  Units are recorded as SI dimension strings; a ``{value: …}`` without a unit is dimensionless, as in
  the parser.
* ``components`` 依 id 排序，``connections`` 依 (from, to) 排序。
  ``components`` sorted by id, ``connections`` by (from, to).
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
from collections.abc import Mapping
from typing import Any

from qcsope.units import _dim_str, _parse_unit  # boundary helpers / 邊界輔助（同套件內部使用）

__all__ = ["canonical_json", "canonicalize", "sha256_of"]

# 會隨單位縮放的鍵 / keys scaled by the unit factor
_SCALED_KEYS = frozenset(
    {"value", "nominal", "sigma", "median", "mean", "min", "max", "uncertainty", "values"}
)
# 有這些鍵的對應表是數量或分布 / a mapping with one of these keys is a quantity or a distribution
_QUANTITY_MARKS = frozenset({"value", "nominal", "distribution"})


def _round(x: float) -> float:
    return float(f"{x:.12g}")


def _canon_number(x: Any) -> Any:
    if isinstance(x, bool):
        return x
    if isinstance(x, int | float):
        try:
            return _round(float(x))
        except (
            OverflowError
        ):  # 超過 float64 的整數由驗證器回報 / the validator reports integers beyond float64
            return hex(int(x))
    return x


def _canon_quantity(obj: Mapping[str, Any]) -> Any:
    unit = obj.get("unit", "1")
    try:
        factor, dim = _parse_unit(unit)
    except Exception:  # 單位錯誤由驗證器回報；此處保留原樣 / unit errors are reported by the validator
        return {k: canonicalize(v) for k, v in sorted(obj.items())}
    out: dict[str, Any] = {}
    for k, v in obj.items():
        if k == "unit":
            continue
        if k == "range" and isinstance(v, Mapping) and "unit" not in v:
            v = {**v, "unit": unit}  # 沿用數量的單位，與解析器相同 / inherits the unit, as in the parser
        key = "value" if k == "nominal" else k
        if k in _SCALED_KEYS:
            if isinstance(v, list):
                out[key] = [_scaled(x, factor) if _is_num(x) else canonicalize(x) for x in v]
            elif _is_num(v):
                out[key] = _scaled(v, factor)
            else:
                out[key] = canonicalize(v)
        else:
            out[key] = canonicalize(v)
    dim_text = _dim_str(dim)
    if dim_text == "1" and set(out) == {"value"}:
        return out["value"]  # {value: 0.9, unit: "1"} ≡ {value: 0.9} ≡ 0.9
    out["dim"] = dim_text
    return dict(sorted(out.items()))


def _scaled(x: float, factor: float) -> Any:
    try:
        return _canon_number(float(x) * factor)
    except OverflowError:
        return _canon_number(x)


def _is_num(x: Any) -> bool:
    return isinstance(x, int | float) and not isinstance(x, bool)


def canonicalize(obj: Any) -> Any:
    """把 YAML 物件轉為 canonical 形式（遞迴）/ canonical form of a YAML object (recursive)."""
    if isinstance(obj, Mapping):
        if isinstance(obj.get("unit", "1"), str) and ("unit" in obj or not _QUANTITY_MARKS.isdisjoint(obj)):
            return _canon_quantity(obj)
        return {str(k): canonicalize(v) for k, v in sorted(obj.items(), key=lambda kv: str(kv[0]))}
    if isinstance(obj, list | tuple):
        return [canonicalize(v) for v in obj]
    if isinstance(obj, _dt.datetime):
        # 沒有時區視為 UTC，與解析器相同 / a naive time is UTC, as in the parser
        aware = obj if obj.tzinfo is not None else obj.replace(tzinfo=_dt.UTC)
        return aware.astimezone(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(obj, _dt.date):
        return obj.isoformat()
    return _canon_number(obj)


def canonical_json(obj: Any) -> str:
    """Canonical JSON 字串 / canonical JSON string."""
    return json.dumps(canonicalize(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_of(obj: Any) -> str:
    """``"sha256:<hex>"`` of the canonical JSON."""
    return "sha256:" + hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()
