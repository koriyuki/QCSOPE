"""單位邊界：把 QHDL 數量轉為 SI float64，或反向格式化（spec §3 P3、§6.2）。

Unit boundary: convert QHDL quantities to SI float64 and back (spec §3 P3, §6.2).

核心內部只使用 SI float64，不存在單位物件；單位只出現在解析與輸出的邊界。
Inside the core everything is SI float64 with no unit objects; units exist only at the
parsing/output boundary.

單位運算式文法（spec §6.2）/ Unit-expression grammar (spec §6.2)::

    unit_expr := term (("*" | "/") term)*
    term      := prefix? symbol ("^" signed_int)?
    prefix    := y z a f p n u µ m c k M G T         (every symbol but 1 takes one)
    symbol    := m g s A K mol cd Hz W J V Ohm Pa rad deg degree dB eV 1
    special   := dB/cm | dB/km | dB/m     (power attenuation → 1/m)

約定 / Conventions:

* 角度（rad、deg）有自己的偽維度 ``rad``，與無因次嚴格區隔：無單位的角度與角度／無因次互換都報
  QHDL-E010（EDR DEF-ENG-007）；``deg`` 轉換為 rad。
  Angles (rad, deg) carry their own pseudo-dimension ``rad``, strictly separate from dimensionless:
  unitless angles and angle/dimensionless mix-ups raise QHDL-E010; ``deg`` converts to rad.
* ``dB`` 單獨出現時是對數比值，保留其 dB 數值，維度為獨立的 "dB"。
  A bare ``dB`` is a logarithmic ratio: its value is kept in dB and it has its own "dB" dimension.
* ``dB/cm``、``dB/km``、``dB/m`` 轉為功率衰減係數 α [1/m]：α = value · ln(10)/10 / L_unit。
  ``dB/cm``, ``dB/km``, ``dB/m`` convert to the power attenuation coefficient α [1/m]:
  α = value · ln(10)/10 / L_unit (spec §6.2: dB/cm → value · ln(10)/10 · 100).
"""

from __future__ import annotations

import math
import numbers
import re
from collections.abc import Mapping
from functools import lru_cache
from typing import Any

from qcsope.errors import QHDLUnitError

__all__ = ["format_quantity", "parse_quantity", "si_unit", "unit_example"]

# 維度向量的基底順序 / Base order of the dimension vector:
# (m, kg, s, A, K, mol, cd, dB, rad)
_Dim = tuple[int, int, int, int, int, int, int, int, int]
_BASE_NAMES = ("m", "kg", "s", "A", "K", "mol", "cd", "dB", "rad")
_DIMLESS: _Dim = (0, 0, 0, 0, 0, 0, 0, 0, 0)


def _d(
    m: int = 0,
    kg: int = 0,
    s: int = 0,
    a: int = 0,
    k: int = 0,
    mol: int = 0,
    cd: int = 0,
    db: int = 0,
    rad: int = 0,
) -> _Dim:
    return (m, kg, s, a, k, mol, cd, db, rad)


# 符號 → (換算到 SI 的係數, 維度) / symbol → (factor to SI, dimension)
_SYMBOLS: Mapping[str, tuple[float, _Dim]] = {
    "m": (1.0, _d(m=1)),
    "g": (1e-3, _d(kg=1)),
    "s": (1.0, _d(s=1)),
    "A": (1.0, _d(a=1)),
    "K": (1.0, _d(k=1)),
    "mol": (1.0, _d(mol=1)),
    "cd": (1.0, _d(cd=1)),
    "Hz": (1.0, _d(s=-1)),
    "W": (1.0, _d(m=2, kg=1, s=-3)),
    "J": (1.0, _d(m=2, kg=1, s=-2)),
    "V": (1.0, _d(m=2, kg=1, s=-3, a=-1)),
    "Ohm": (1.0, _d(m=2, kg=1, s=-3, a=-2)),
    "Pa": (1.0, _d(m=-1, kg=1, s=-2)),
    "rad": (1.0, _d(rad=1)),
    "deg": (math.pi / 180.0, _d(rad=1)),
    "degree": (math.pi / 180.0, _d(rad=1)),
    "dB": (1.0, _d(db=1)),
    "eV": (1.602176634e-19, _d(m=2, kg=1, s=-2)),  # CODATA exact (2019 SI redefinition)
    "1": (1.0, _DIMLESS),
}

# 不可加字首的符號：``k1``、``m1`` 是縮放過的「無單位」，只會是打字錯誤 / symbols that take no prefix: ``k1``
# and ``m1`` are a scaled "no unit", which is only ever a typing error
_NO_PREFIX = frozenset({"1"})

_PREFIXES: Mapping[str, float] = {
    "y": 1e-24,
    "z": 1e-21,
    "a": 1e-18,
    "f": 1e-15,
    "p": 1e-12,
    "n": 1e-9,
    "u": 1e-6,
    "µ": 1e-6,  # U+00B5 micro sign
    "μ": 1e-6,  # U+03BC Greek mu (accepted as an alias / 視為同義)
    "m": 1e-3,
    "c": 1e-2,
    "k": 1e3,
    "M": 1e6,
    "G": 1e9,
    "T": 1e12,
}

_DB_PER_NEPER_POWER = math.log(10.0) / 10.0  # dB → 1/m power coefficient factor (spec §6.2)
_SPECIAL: Mapping[str, tuple[float, _Dim]] = {
    "dB/cm": (_DB_PER_NEPER_POWER * 100.0, _d(m=-1)),
    "dB/km": (_DB_PER_NEPER_POWER / 1000.0, _d(m=-1)),
    "dB/m": (_DB_PER_NEPER_POWER, _d(m=-1)),
}

# 具名維度 → 代表單位 / named dimensions → representative unit
_NAMED_DIMENSIONS: Mapping[str, str] = {
    "dimensionless": "1",
    "angle": "rad",
    "angular_rate": "rad/s",
    "length": "m",
    "mass": "g",
    "time": "s",
    "frequency": "Hz",
    "rate": "1/s",
    "current": "A",
    "temperature": "K",
    "amount": "mol",
    "luminous_intensity": "cd",
    "power": "W",
    "energy": "J",
    "voltage": "V",
    "resistance": "Ohm",
    "pressure": "Pa",
    "attenuation": "1/m",
    "decibel": "dB",
}

_TERM_RE = re.compile(r"^(?P<body>[A-Za-zµμ1]+)(?:\^(?P<exp>[+-]?\d+))?$")


def _err(zh: str, en: str, hint_zh: str = "", hint_en: str = "") -> QHDLUnitError:
    return QHDLUnitError(zh, en, hint_zh, hint_en)


def _parse_term(term: str) -> tuple[float, _Dim]:
    match = _TERM_RE.match(term)
    if match is None:
        raise _err(
            f"無法解析單位項 '{term}'",
            f"cannot parse unit term '{term}'",
            "請依 spec §6.2 的文法書寫",
            "write units per the spec §6.2 grammar",
        )
    body = match.group("body")
    exp = int(match.group("exp")) if match.group("exp") is not None else 1
    if body in _SYMBOLS:  # 完整符號優先（例如 m、mol、cd）/ whole symbols first (m, mol, cd)
        factor, dim = _SYMBOLS[body]
    else:
        prefix, symbol = body[0], body[1:]
        if prefix not in _PREFIXES or symbol not in _SYMBOLS or symbol in _NO_PREFIX:
            raise _err(
                f"未知的單位 '{body}'",
                f"unknown unit '{body}'",
                "可用的符號見 spec §6.2",
                "see spec §6.2 for allowed symbols",
            )
        base_factor, dim = _SYMBOLS[symbol]
        factor = _PREFIXES[prefix] * base_factor
    if exp == 0:
        raise _err(
            f"單位項 '{term}' 的指數為 0",
            f"unit term '{term}' has exponent 0",
            "刪除該項，或寫出不為 0 的指數；無因次量的單位是 '1'",
            "drop the term or give it a non-zero exponent; the unit of a dimensionless value is '1'",
        )
    scaled_dim: _Dim = (
        dim[0] * exp,
        dim[1] * exp,
        dim[2] * exp,
        dim[3] * exp,
        dim[4] * exp,
        dim[5] * exp,
        dim[6] * exp,
        dim[7] * exp,
        dim[8] * exp,
    )
    return factor**exp, scaled_dim


@lru_cache(maxsize=512)
def _parse_unit(expr: str) -> tuple[float, _Dim]:
    """解析單位運算式 → (SI 係數, 維度)。 / Parse a unit expression → (SI factor, dimension)."""
    text = expr.strip().replace(" ", "")
    if not text:
        raise _err(
            "單位字串為空",
            "empty unit string",
            "無因次量寫 '1' 或省略 unit，其他寫出單位，例如 'nm'",
            "write '1' or omit the unit for a dimensionless value, otherwise give the unit, e.g. 'nm'",
        )
    if text in _SPECIAL:
        return _SPECIAL[text]
    tokens = re.split(r"([*/])", text)
    factor = 1.0
    dim = list(_DIMLESS)
    sign = 1
    for i, tok in enumerate(tokens):
        if i % 2 == 1:
            sign = 1 if tok == "*" else -1
            continue
        if tok == "":
            raise _err(
                f"單位運算式 '{expr}' 格式錯誤",
                f"malformed unit expression '{expr}'",
                "每個 '*' 與 '/' 的兩側都要有單位，例如 'ps/(nm*km)' 寫成 'ps/nm/km'",
                "put a unit on both sides of every '*' and '/', and write 'ps/(nm*km)' as 'ps/nm/km'",
            )
        try:
            f, dm = _parse_term(tok)
            factor = factor * f if sign > 0 else factor / f
        except ArithmeticError:
            factor = math.inf
        if not 0.0 < factor < math.inf:
            raise _err(
                f"單位 '{expr}' 的指數太大",
                f"the exponents of unit '{expr}' are too large",
                "降低指數，或改用較接近該量級的字首",
                "lower the exponents or choose prefixes closer to the size of the quantity",
            )
        for j in range(len(dim)):
            dim[j] += sign * dm[j]
    return factor, (dim[0], dim[1], dim[2], dim[3], dim[4], dim[5], dim[6], dim[7], dim[8])


def _expected_dim(expected_dimension: str) -> _Dim:
    unit = _NAMED_DIMENSIONS.get(expected_dimension, expected_dimension)
    return _parse_unit(unit)[1]


def si_unit(expected_dimension: str) -> str:
    """維度（具名維度或單位運算式）的 SI 單位字串，例如 ``length`` → ``m``、``dimensionless`` → ``1``。
    The SI unit string of a dimension, e.g. ``length`` → ``m``, ``dimensionless`` → ``1``."""
    return _dim_str(_expected_dim(expected_dimension))


def unit_example(expected_dimension: str) -> str:
    """可以寫進 QHDL 的單位，例如 ``length`` → ``m``；單位運算式原樣回傳 / a unit that QHDL accepts for the
    dimension, e.g. ``length`` → ``m``; a unit expression is returned as it is."""
    return _NAMED_DIMENSIONS.get(expected_dimension, expected_dimension)


def _dim_str(dim: _Dim) -> str:
    parts = [f"{n}^{e}" if e != 1 else n for n, e in zip(_BASE_NAMES, dim, strict=True) if e != 0]
    return "·".join(parts) if parts else "1"


def _as_float(value: Any, what: str) -> float:
    # numbers.Real 包含 NumPy 的純量（np.int64、np.float32），不含 np.bool_ / covers NumPy scalars, not np.bool_
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise _err(
            f"{what} 不是數字：{value!r}",
            f"{what} is not a number: {value!r}",
            "寫成不加引號的數字，單位分開寫：{value: 5, unit: nm}",
            "write a plain number without quotes and keep the unit apart: {value: 5, unit: nm}",
        )
    try:
        v = float(value)
    except OverflowError as exc:
        raise _err(
            f"{what} 太大",
            f"{what} is too large",
            "使用絕對值小於 1.8e308 的數字，或改用較大的單位",
            "use a number below 1.8e308 in magnitude, or a larger unit",
        ) from exc
    if math.isnan(v):
        raise _err(
            f"{what} 為 NaN",
            f"{what} is NaN",
            "改成實際的數字；不知道的值請整個省略該欄位",
            "put in the real number, or leave the whole field out when the value is unknown",
        )
    return v


def parse_quantity(obj: Any, expected_dimension: str) -> float:
    """把 QHDL 數量轉為 SI float64。
    Convert a QHDL quantity to an SI float64.

    Args:
        obj: ``{value: <number>, unit: <unit-expr>}``（亦接受 ``nominal`` 代替 ``value``），
            或無因次欄位的純數字 / ``{value, unit}`` (``nominal`` accepted instead of ``value``),
            or a bare number for dimensionless fields.
        expected_dimension: 預期維度：具名維度（如 ``"length"``、``"power"``、``"dimensionless"``）
            或任一單位運算式（如 ``"W"``、``"1/s"``、``"K/W"``）/ expected dimension: a named
            dimension (``"length"``, ``"power"``, ``"dimensionless"``, …) or any unit expression
            (``"W"``, ``"1/s"``, ``"K/W"``).
    Returns:
        SI 值 / the SI value.
    Raises:
        QHDLUnitError: 維度不符或格式錯誤（QHDL-E010）/ dimension mismatch or malformed input (QHDL-E010).
    """
    want = _expected_dim(expected_dimension)
    if isinstance(obj, Mapping):
        if "value" in obj:
            raw = obj["value"]
        elif "nominal" in obj:
            raw = obj["nominal"]
        else:
            raise _err(
                "數量缺少 'value'",
                "quantity has no 'value'",
                "寫成 {value: <數字>, unit: <單位>}",
                "write {value: <number>, unit: <unit>}",
            )
        value = _as_float(raw, "value")
        unit = obj.get("unit", "1")
        if not isinstance(unit, str):
            raise _err(
                f"unit 必須是字串：{unit!r}",
                f"unit must be a string: {unit!r}",
                "把單位寫成文字，例如 unit: nm；無因次量寫 unit: '1'（要加引號）或省略",
                "write the unit as text, e.g. unit: nm; for a dimensionless value write unit: '1' (with "
                "the quotes) or omit it",
            )
    else:
        value = _as_float(obj, "quantity")
        unit = "1"
    factor, dim = _parse_unit(unit)
    if dim != want:
        raise _err(
            f"單位 '{unit}' 的維度 [{_dim_str(dim)}] 與預期 [{_dim_str(want)}] 不符",
            f"unit '{unit}' has dimension [{_dim_str(dim)}], expected [{_dim_str(want)}]",
            f"請改用維度為 '{expected_dimension}' 的單位，例如 {unit_example(expected_dimension)}",
            f"use a unit of dimension '{expected_dimension}', e.g. {unit_example(expected_dimension)}",
        )
    return value * factor


def format_quantity(value_si: float, unit: str) -> dict[str, Any]:
    """把 SI 值格式化為指定單位的 QHDL 數量。
    Format an SI value as a QHDL quantity in the given unit.

    Args:
        value_si: SI 值 / SI value.
        unit: 輸出單位運算式 / output unit expression.
    Returns:
        ``{"value": <float>, "unit": unit}``，滿足 ``parse_quantity`` 往返 / round-trips through
        ``parse_quantity``.
    """
    factor, _ = _parse_unit(unit)
    return {"value": float(value_si) / factor, "unit": unit}
