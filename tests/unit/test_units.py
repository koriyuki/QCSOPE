"""AC-00.3：``parse_quantity`` 轉換 spec §6.2 全部單位；維度錯誤拋出 QHDL-E010。

AC-00.3: ``parse_quantity`` converts every spec §6.2 unit; dimension errors raise QHDL-E010.
"""

from __future__ import annotations

import math
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from qcsope.errors import QCSOPEError, QHDLUnitError
from qcsope.units import format_quantity, parse_quantity

LN10_10 = math.log(10.0) / 10.0
EV = 1.602176634e-19


def q(value: float, unit: str) -> dict[str, Any]:
    return {"value": value, "unit": unit}


# (obj, expected_dimension, SI value). 涵蓋每個符號、每個字首、指數、乘除與特殊損耗單位。
# Covers every symbol, every prefix, exponents, products/quotients and special loss units.
CASES: list[tuple[Any, str, float]] = [
    # --- base symbols 基本符號 ---
    (q(925.0, "nm"), "length", 925e-9),
    (q(1.0, "m"), "length", 1.0),
    (q(5.0, "g"), "mass", 5e-3),
    (q(2.0, "kg"), "mass", 2.0),
    (q(3.0, "s"), "time", 3.0),
    (q(0.5, "A"), "current", 0.5),
    (q(293.15, "K"), "temperature", 293.15),
    (q(2.0, "mol"), "amount", 2.0),
    (q(4.0, "cd"), "luminous_intensity", 4.0),
    (q(80.0, "MHz"), "frequency", 80e6),
    (q(30.0, "mW"), "power", 30e-3),
    (q(1.0, "J"), "energy", 1.0),
    (q(2.0, "V"), "voltage", 2.0),
    (q(50.0, "Ohm"), "resistance", 50.0),
    (q(101325.0, "Pa"), "pressure", 101325.0),
    (q(3.1416, "rad"), "angle", 3.1416),
    (q(22.5, "deg"), "angle", math.radians(22.5)),
    (q(90.0, "degree"), "angle", math.pi / 2),
    (q(25.0, "dB"), "decibel", 25.0),
    (q(1.0, "eV"), "energy", EV),
    (q(0.95, "1"), "dimensionless", 0.95),
    # --- every prefix 每個字首 ---
    (q(1.0, "ym"), "length", 1e-24),
    (q(1.0, "zm"), "length", 1e-21),
    (q(1.0, "am"), "length", 1e-18),
    (q(1.0, "fs"), "time", 1e-15),
    (q(5.0, "ps"), "time", 5e-12),
    (q(0.15, "ns"), "time", 0.15e-9),
    (q(300.0, "um"), "length", 300e-6),
    (q(300.0, "µm"), "length", 300e-6),
    (q(300.0, "μm"), "length", 300e-6),
    (q(10.0, "mm"), "length", 10e-3),
    (q(2.0, "cm"), "length", 2e-2),
    (q(1.0, "km"), "length", 1e3),
    (q(1.0, "MW"), "power", 1e6),
    (q(0.1, "GHz"), "frequency", 0.1e9),
    (q(1.0, "THz"), "frequency", 1e12),
    (q(1.0, "mK"), "temperature", 1e-3),
    (q(1.0, "meV"), "energy", 1e-3 * EV),
    (q(1.0, "mrad"), "angle", 1e-3),
    # A-17（第二輪稽核）：spec §6.2 的文法讓 deg、degree、dB 也能加字首；這裡原本把 kdeg、mdB 列為錯誤寫法
    # A-17 (round-2 audit): the spec §6.2 grammar gives deg, degree and dB prefixes too; kdeg and mdB used to
    # be listed here as malformed
    (q(20.0, "mdeg"), "angle", math.radians(0.020)),
    (q(1.0, "kdeg"), "angle", math.radians(1000.0)),
    (q(3.0, "udegree/s"), "angular_rate", math.radians(3e-6)),
    (q(5.0, "mdB"), "decibel", 5e-3),
    # --- exponents, products, quotients 指數、乘除 ---
    (q(0.027, "ps^2"), "s^2", 0.027e-24),
    (q(0.05, "1/ns"), "rate", 0.05e9),
    (q(2.2, "1/ps"), "1/s", 2.2e12),
    (q(1.2e4, "K/W"), "K/W", 1.2e4),
    (q(2.45e-5, "1/K"), "K^-1", 2.45e-5),
    (q(1.0, "m^-1"), "attenuation", 1.0),
    (q(20.0, "deg/s"), "angular_rate", math.radians(20.0)),
    (q(3.0, "kg*m/s^2"), "kg*m*s^-2", 3.0),
    (q(1.0, "W/m^2"), "kg*s^-3", 1.0),
    (q(1.0, "mW/mA"), "V", 1.0),
    (q(10.0, "V*A"), "W", 10.0),
    (q(1.0, "J/s"), "power", 1.0),
    (q(1.0, "um^2"), "m^2", 1e-12),
    # --- special loss units 特殊損耗單位 (spec §6.2) ---
    (q(0.5, "dB/cm"), "attenuation", 0.5 * LN10_10 * 100.0),
    (q(2.0, "dB/km"), "attenuation", 2.0 * LN10_10 / 1000.0),
    (q(1.0, "dB/m"), "1/m", LN10_10),
    # --- bare numbers and nominal 純數字與 nominal ---
    (0.95, "dimensionless", 0.95),
    (1, "dimensionless", 1.0),
    ({"nominal": 700, "unit": "nm"}, "length", 700e-9),
    ({"value": 0.8}, "dimensionless", 0.8),
]


@pytest.mark.parametrize(("obj", "dim", "expected"), CASES, ids=[str(c[0]) for c in CASES])
def test_ac_00_3_parse_quantity(obj: Any, dim: str, expected: float) -> None:
    got = parse_quantity(obj, dim)
    assert isinstance(got, float)
    assert got == pytest.approx(expected, rel=1e-12, abs=0.0)


def test_ac_00_3_case_count() -> None:
    assert len(CASES) >= 40


def test_ac_00_3_db_per_cm_formula() -> None:
    # spec §6.2：α[1/m] = value · ln(10)/10 · 100
    assert parse_quantity(q(0.5, "dB/cm"), "attenuation") == pytest.approx(0.5 * math.log(10) / 10 * 100)
    # 損耗一致性：10 cm 的 0.5 dB/cm 波導 → 5 dB → 透射 10^(-0.5)
    alpha = parse_quantity(q(0.5, "dB/cm"), "attenuation")
    assert math.exp(-alpha * 0.10) == pytest.approx(10 ** (-0.5), rel=1e-12)


MISMATCHES: list[tuple[Any, str]] = [
    (q(925.0, "nm"), "time"),
    (q(30.0, "mW"), "energy"),
    (q(1.0, "Hz"), "length"),
    (q(0.5, "dB/cm"), "decibel"),
    (q(25.0, "dB"), "dimensionless"),
    (q(1.0, "K"), "dimensionless"),
    (0.5, "length"),
    ({"value": 3.0}, "length"),
    (q(1.0, "1/ns"), "time"),
    (q(1.0, "V"), "W"),
]


@pytest.mark.parametrize(("obj", "dim"), MISMATCHES, ids=[f"{c[0]}->{c[1]}" for c in MISMATCHES])
def test_ac_00_3_dimension_mismatch_raises_e010(obj: Any, dim: str) -> None:
    with pytest.raises(QHDLUnitError) as info:
        parse_quantity(obj, dim)
    err = info.value
    assert err.code == "QHDL-E010"
    assert isinstance(err, QCSOPEError)
    assert err.message_zh
    assert err.message_en
    assert err.hint_en
    assert "QHDL-E010" in str(err)


MALFORMED: list[Any] = [
    q(1.0, "furlong"),
    q(1.0, "xm"),
    q(1.0, "k1"),
    q(1.0, "1/m1"),
    q(1.0, ""),
    q(1.0, "m//s"),
    q(1.0, "m^"),
    q(1.0, "m^0"),
    q(1.0, "*m"),
    {"unit": "nm"},
    {"value": "925", "unit": "nm"},
    {"value": True, "unit": "1"},
    {"value": float("nan"), "unit": "m"},
    {"value": 1.0, "unit": 5},
    "925 nm",
    None,
]


@pytest.mark.parametrize("obj", MALFORMED, ids=[repr(m) for m in MALFORMED])
def test_ac_00_3_malformed_raises_e010(obj: Any) -> None:
    with pytest.raises(QHDLUnitError) as info:
        parse_quantity(obj, "length")
    assert info.value.code == "QHDL-E010"


def test_ac_00_3_unknown_expected_dimension_raises() -> None:
    with pytest.raises(QHDLUnitError):
        parse_quantity(q(1.0, "m"), "furlongs")


def test_ac_00_3_whitespace_tolerated() -> None:
    assert parse_quantity(q(1.0, " K / W "), "K/W") == 1.0


def test_ac_00_3_negative_and_infinite_values_pass_through() -> None:
    # 物理合理性（負長度等）由 QHDL 驗證檢查（QHDL-E006），不是單位層的責任
    # Physical sanity (negative length etc.) is QHDL validation's job (QHDL-E006), not the unit layer's.
    assert parse_quantity(q(-50.0, "GHz"), "frequency") == -50e9
    assert math.isinf(parse_quantity(q(math.inf, "s"), "time"))


@pytest.mark.parametrize(
    "unit", ["nm", "mW", "GHz", "dB/cm", "dB/km", "deg", "1/ns", "K/W", "ps^2", "eV", "dB", "1", "µm"]
)
def test_ac_00_3_format_round_trip(unit: str) -> None:
    value_si = parse_quantity(q(1.2345, unit), _dim_of(unit))
    out = format_quantity(value_si, unit)
    assert out["unit"] == unit
    assert out["value"] == pytest.approx(1.2345, rel=1e-12)


def _dim_of(unit: str) -> str:
    return unit  # any unit expression is also a valid expected dimension / 單位運算式本身即可作為維度


@given(
    value=st.floats(min_value=-1e12, max_value=1e12, allow_nan=False, allow_infinity=False),
    unit=st.sampled_from(["nm", "um", "mm", "km", "ps", "ns", "MHz", "mW", "dB/cm", "deg", "K/W"]),
)
def test_ac_00_3_round_trip_property(value: float, unit: str) -> None:
    si = parse_quantity(q(value, unit), unit)
    back = format_quantity(si, unit)["value"]
    assert back == pytest.approx(value, rel=1e-12, abs=1e-300)


@pytest.mark.parametrize(
    ("obj", "dim"),
    [
        (45, "angle"),
        ({"value": 45}, "angle"),
        ({"value": 90, "unit": "deg"}, "dimensionless"),
        ({"value": 1.0, "unit": "rad"}, "dimensionless"),
        ({"value": 1.0, "unit": "1/s"}, "angular_rate"),
    ],
)
def test_edr_angle_is_not_dimensionless(obj: object, dim: str) -> None:
    """EDR DEF-ENG-007：無單位角度與角度／無因次互換一律 QHDL-E010 / unitless angles and
    angle↔dimensionless mix-ups raise QHDL-E010."""
    with pytest.raises(QHDLUnitError) as exc:
        parse_quantity(obj, dim)
    assert exc.value.code == "QHDL-E010"
