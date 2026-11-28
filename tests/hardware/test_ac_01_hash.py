"""AC-01.3：``Device.hash()`` 對鍵順序與等價單位寫法不變。

AC-01.3: ``Device.hash()`` is invariant to key order and equivalent unit spellings.
"""

from __future__ import annotations

import random
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st
from qhdl_helpers import NOW, component, minimal_doc

from qcsope.hardware import device_from_mapping


def _shuffled(obj: Any, rng: random.Random) -> Any:
    if isinstance(obj, dict):
        items = list(obj.items())
        rng.shuffle(items)
        return {k: _shuffled(v, rng) for k, v in items}
    if isinstance(obj, list):
        return [_shuffled(v, rng) for v in obj]
    return obj


def _doc() -> dict[str, Any]:
    doc = minimal_doc()
    doc["templates"] = {"xs": {"type": "waveguide", "width": {"value": 700, "unit": "nm"}}}
    component(doc, "wg0")["design"]["cross_section"] = {"ref": "xs"}
    component(doc, "wg0")["fabrication"] = {
        "length_deviation": {"distribution": "normal", "sigma": 10, "unit": "um"}
    }
    return doc


@settings(max_examples=40, deadline=None)
@given(st.integers(min_value=0, max_value=2**31))
def test_ac_01_3_key_order_invariant(seed: int) -> None:
    ref = device_from_mapping(_doc(), now=NOW)
    shuffled = _shuffled(_doc(), random.Random(seed))
    shuffled["components"].reverse()  # 元件順序也不影響 / component order does not matter either
    dev = device_from_mapping(shuffled, now=NOW)
    assert dev.hash() == ref.hash()
    assert dev.design_hash() == ref.design_hash()


def test_ac_01_3_equivalent_units() -> None:
    a = _doc()
    b = _doc()
    component(a, "wg0")["design"]["width"] = {"value": 1000, "unit": "nm"}
    component(b, "wg0")["design"]["width"] = {"value": 1, "unit": "um"}
    component(a, "wg0")["design"]["length"] = {"nominal": 10, "unit": "mm"}
    component(b, "wg0")["design"]["length"] = {"nominal": 1, "unit": "cm"}
    component(b, "wg0")["fabrication"]["length_deviation"] = {
        "distribution": "normal",
        "sigma": 0.01,
        "unit": "mm",
    }
    assert device_from_mapping(a, now=NOW).hash() == device_from_mapping(b, now=NOW).hash()


def test_ac_01_3_hash_changes_with_content() -> None:
    a = _doc()
    b = _doc()
    component(b, "wg0")["design"]["length"] = {"nominal": 11, "unit": "mm"}
    assert device_from_mapping(a, now=NOW).hash() != device_from_mapping(b, now=NOW).hash()


def test_ac_01_3_fidelity_in_device_hash_not_design_hash() -> None:
    a = _doc()
    b = _doc()
    component(b, "wg0")["fidelity"] = "L2"
    da, db = device_from_mapping(a, now=NOW), device_from_mapping(b, now=NOW)
    assert da.hash() != db.hash()
    assert da.design_hash() == db.design_hash()


def test_ac_01_3_runtime_and_calibration_not_in_hash() -> None:
    a = _doc()
    b = _doc()
    component(b, "wg0")["runtime"] = {"temperature": {"value": 300, "unit": "K"}}
    assert device_from_mapping(a, now=NOW).hash() == device_from_mapping(b, now=NOW).hash()
