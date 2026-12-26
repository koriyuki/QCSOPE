"""V-05（第二輪覆核）：束搜尋考慮其餘操作至少要用的資源，不會剪掉 ``max_resources`` 下唯一可行的計畫（spec §10.6）。

V-05 (review of round 2): the beam search counts what the remaining ops need at least, so it does not
prune the only plans that fit ``max_resources`` (spec §10.6).
"""

from __future__ import annotations

import pytest
from fbqc_helpers import p2_device

from qcsope.compiler import CompileOptions
from qcsope.compiler.mbqc import compile_mbqc
from qcsope.errors import CompileError
from qcsope.frontend import QuantumCircuit


def rotations() -> QuantumCircuit:
    return QuantumCircuit(1).rx(1.9, 0).rx(0.62, 0).ry(1.25, 0).ry(2.84, 0).ry(1.15, 0).measure_all()


def detectors(**options: object) -> int:
    prog = compile_mbqc(rotations(), p2_device("ideal"), CompileOptions(multiplexing=10, **options))  # type: ignore[arg-type]
    return prog.plan.program_cost.resources["detectors"]


def test_r2_v_05_a_resource_limit_finds_the_plan_that_fits() -> None:
    free, plain = detectors(), detectors(fusion_boosting=False)
    assert plain < free  # boosted fusion 成功率較高但用較多探測器 / boosted fusions use more detectors
    for limit in (plain, (plain + free) // 2, free - 1):
        assert plain <= detectors(max_resources={"detectors": limit}) <= limit
    with pytest.raises(CompileError) as e:
        detectors(max_resources={"detectors": plain - 1})
    assert e.value.code == "COMP-E060"
