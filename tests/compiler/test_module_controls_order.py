"""量測模組的控制量與 instrument 只由角度決定，不受呼叫順序影響（spec §12.2：結果與 worker 數無關，續跑位元
相同）。

A measurement module's controls and instrument depend on the angle alone, not on the order of calls (spec
§12.2: results do not depend on the number of workers, and a resumed run is bit-identical).
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from fbqc_helpers import p2_device

from qcsope.compiler.modules import ModuleInstruments


@pytest.mark.parametrize("kind", ["mx_static", "mx_eo"])
def test_controls_and_instrument_do_not_depend_on_who_asks_first(kind: str) -> None:
    rd = p2_device("ideal")
    angle = -math.pi / 4  # 捨入到 12 位小數後會改變 / changes when rounded to 12 decimals
    first, second = ModuleInstruments(rd), ModuleInstruments(rd)
    first.controls(kind, angle)  # 編譯器先問控制量 / the compiler asks for the controls first
    a, b = first.measurement(kind, angle), second.measurement(kind, angle)
    assert first.controls(kind, angle) == second.controls(kind, angle)
    for label, ks in a.outcomes.items():
        assert all(np.array_equal(p, q) for p, q in zip(ks, b.outcomes[label], strict=True))
