"""跨語言交換用的 JSON 值型別（spec §23.5 規則 2、4）。

JSON value types for cross-language exchange (spec §23.5 rules 2 and 4): dataclass fields that hold
manifests, metadata or other JSON documents use these explicit types instead of ``Any``. They map to
a tagged variant in Mojo / C++.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TypeAlias

__all__ = ["JSONObject", "JSONScalar", "JSONValue", "as_float", "as_int", "as_list", "as_object", "as_str"]

#: JSON 純量 / a JSON scalar
JSONScalar: TypeAlias = str | int | float | bool | None
#: 任意 JSON 值（遞迴）/ any JSON value (recursive)
JSONValue: TypeAlias = "JSONScalar | Sequence[JSONValue] | Mapping[str, JSONValue]"
#: JSON 物件 / a JSON object
JSONObject: TypeAlias = Mapping[str, JSONValue]


def as_object(v: JSONValue) -> JSONObject:
    """把 JSON 值視為物件（不是物件時回傳空物件）/ the value as an object (empty when it is not one)."""
    return v if isinstance(v, Mapping) else {}


def as_list(v: JSONValue) -> Sequence[JSONValue]:
    """把 JSON 值視為陣列（字串與非陣列回傳空陣列）/ the value as an array (empty for strings and scalars)."""
    return v if isinstance(v, Sequence) and not isinstance(v, str) else ()


def as_float(v: JSONValue, default: float = float("nan")) -> float:
    """JSON 數值轉 float（非數值回傳 ``default``）/ a JSON number as float (``default`` otherwise)."""
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else default


def as_int(v: JSONValue, default: int = 0) -> int:
    """JSON 整數（非數值回傳 ``default``；浮點數取整）/ a JSON integer (``default`` otherwise)."""
    return int(v) if isinstance(v, int | float) and not isinstance(v, bool) else default


def as_str(v: JSONValue, default: str = "") -> str:
    """JSON 字串（非字串回傳 ``default``）/ a JSON string (``default`` otherwise)."""
    return v if isinstance(v, str) else default
