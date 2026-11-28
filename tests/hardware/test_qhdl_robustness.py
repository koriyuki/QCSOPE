"""解析器穩健性：格式錯誤的輸入只產生診斷，不會崩潰（CP1 補充測試）。

Parser robustness: malformed input yields diagnostics, never crashes (CP1 supplementary tests).
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from qhdl_helpers import NOW, minimal_doc, write_yaml

from qcsope.hardware import validate_qhdl
from qcsope.hardware.diagnostics import DiagnosticList
from qcsope.hardware.overlays import overlay_from_mapping

Codes = Callable[..., list[str]]


def _set(doc: dict[str, Any], path: tuple[Any, ...], value: Any) -> dict[str, Any]:
    out = copy.deepcopy(doc)
    node: Any = out
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    return out


MALFORMED = [
    ((("components",)), "not a list"),
    ((("components", 0)), "just a string"),
    ((("components", 0, "design")), [1, 2, 3]),
    ((("components", 0, "design", "length")), "ten millimetres"),
    ((("components", 0, "design", "length")), {"value": "x", "unit": "mm"}),
    ((("components", 0, "design", "length")), {"value": 1, "unit": "furlong"}),
    ((("components", 0, "design", "length")), {"value": 1}),
    ((("components", 0, "fabrication")), {"length_deviation": {"distribution": "cauchy", "unit": "mm"}}),
    ((("components", 0, "fabrication")), {"length_deviation": {"distribution": "normal", "unit": "mm"}}),
    ((("components", 0, "fabrication")), {"length_deviation": {"distribution": "normal", "sigma": -1, "unit": "mm"}}),
    ((("components", 0, "fabrication")), {"length_deviation": {"distribution": "uniform", "min": 2, "max": 1, "unit": "mm"}}),
    ((("components", 0, "fabrication")), {"length_deviation": {"distribution": "table", "values": [1], "probs": [0.5], "unit": "mm"}}),
    ((("components", 0, "fabrication")), {"length_deviation": {"distribution": "normal", "sigma": 1, "unit": "mm", "correlation": {"group": "g", "rho": 2}}}),
    ((("components", 0, "ports")), "in,out"),
    ((("components", 0, "ports", "in")), {"kind": "tachyon_in"}),
    ((("components", 0, "fidelity")), "L9"),
    ((("components", 0, "id")), "1bad id"),
    ((("connections",)), [{"from": "wg0.out"}]),
    ((("connections",)), ["wg0.out -> det0.in"]),
    ((("connections", 0, "medium")), {"length": {"value": 1, "unit": "s"}}),
    ((("device", "architecture")), "steam"),
    ((("device", "calibration_validity")), {"value": 1, "unit": "m"}),
    ((("qhdl_version",)), "9.9"),
    ((("presets",)), {"p": "not a mapping"}),
    ((("templates",)), {"t": "not a mapping"}),
    ((("templates",)), {"t": {"no_type": 1}}),
    ((("include",)), ["does_not_exist.qhdl.yaml"]),
]  # fmt: skip


@pytest.mark.parametrize(("path", "value"), MALFORMED, ids=[f"m{i}" for i in range(len(MALFORMED))])
def test_malformed_input_gives_error_diagnostic(codes_of: Codes, path: tuple[Any, ...], value: Any) -> None:
    codes = codes_of(_set(minimal_doc(), path, value))
    assert any("-E" in c for c in codes), codes


@pytest.mark.parametrize("text", ["", "- just\n- a list\n", "a: [unclosed\n", "\x00binary"])
def test_non_mapping_or_broken_yaml(tmp_path: Path, text: str) -> None:
    p = tmp_path / "x.qhdl.yaml"
    p.write_text(text, encoding="utf-8")
    diags = validate_qhdl(p, now=NOW)
    assert any(d.severity == "error" for d in diags)


def test_missing_file(tmp_path: Path) -> None:
    diags = validate_qhdl(tmp_path / "nope.qhdl.yaml", now=NOW)
    assert any(d.severity == "error" for d in diags)


@pytest.mark.parametrize(
    "doc",
    [
        "str",
        {"layer": "galaxy", "entries": {}},
        {"layer": "calibration", "entries": ["a"]},
        {"layer": "calibration", "entries": {"no_dot": 1}},
        {"layer": "calibration", "entries": {}, "applies_to": "x"},
        {"layer": "instance", "entries": {}},
        {"layer": "calibration", "entries": {}, "bogus": 1},
    ],
)
def test_malformed_overlay(doc: Any) -> None:
    diags = DiagnosticList()
    overlay_from_mapping(doc, "<t>", diags)
    assert diags.errors


_junk = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-(10**6), 10**6),
    st.floats(allow_nan=True, allow_infinity=True),
    st.text(max_size=8),
    st.lists(st.integers(), max_size=3),
    st.dictionaries(st.text(max_size=4), st.integers(), max_size=3),
)


def _leaf_paths(obj: Any, prefix: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    if isinstance(obj, dict):
        return [p for k, v in obj.items() for p in _leaf_paths(v, (*prefix, k))] + (
            [prefix] if prefix else []
        )
    if isinstance(obj, list):
        return [p for i, v in enumerate(obj) for p in _leaf_paths(v, (*prefix, i))] + (
            [prefix] if prefix else []
        )
    return [prefix]


_PATHS = _leaf_paths(minimal_doc())


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.sampled_from(_PATHS), _junk)
def test_fuzz_never_crashes(tmp_path: Path, path: tuple[Any, ...], junk: Any) -> None:
    """任意位置換成任意值：validate_qhdl 只回傳診斷，不拋例外。
    Any value at any position: validate_qhdl returns diagnostics and never raises."""
    doc = _set(minimal_doc(), path, junk)
    p = write_yaml(tmp_path / "fuzz.qhdl.yaml", doc)
    diags = validate_qhdl(p, now=NOW)
    assert isinstance(diags, list)
