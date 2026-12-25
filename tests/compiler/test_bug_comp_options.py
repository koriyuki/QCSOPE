"""COMP-02/06/09/10/11/12/13/16：選項、限制與多工 / options, constraints and multiplexing (bug.md)."""

from __future__ import annotations

import math
from typing import Any

import pytest
from fbqc_helpers import p2_cached, p2_device

from qcsope.compiler import CompileOptions, compile, compile_mbqc
from qcsope.errors import CompileError
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import RealizedDevice, load_device

DEV = "devices/photonic/{}.qhdl.yaml"


def _dev(name: str, preset: str = "ideal") -> RealizedDevice:
    return load_device(DEV.format(name), preset=preset).realize(1)


def _generators(n: int) -> Any:
    def edit(doc: dict[str, Any]) -> None:
        for g in doc["fbqc"]["generators"].values():
            g["count"] = n

    return edit


BELL = QuantumCircuit(2).h(0).cx(0, 1).measure_all()
GHZ = QuantumCircuit(3).h(0).cx(0, 1).cx(1, 2).measure_all()
H = QuantumCircuit(1).h(0).measure(0)
ROT = QuantumCircuit(1).h(0).t(0).h(0).t(0).h(0).t(0).h(0).measure(0)


def test_bug_comp_02_auto_multiplexing_reselects_paths() -> None:
    dev, target = p2_cached(), 1e-5
    qc = QuantumCircuit(3).h(0).h(1).ccx(0, 1, 2).measure_all()
    auto = compile(qc, dev, CompileOptions(min_success_probability=target))
    boosted = compile(qc, dev, CompileOptions(min_success_probability=target, fusion_boosting=True))
    assert auto.predicted_shot_success >= target  # type: ignore[union-attr]
    assert auto.multiplexing <= boosted.multiplexing  # type: ignore[union-attr]


def test_bug_comp_09_modules_are_shared_over_time() -> None:
    plenty = compile_mbqc(ROT, p2_device(edit=_generators(100000)), CompileOptions(multiplexing=40))
    peak = plenty.schedule.peak_modules["generators.ghz3h"]
    assert peak <= 120
    compile_mbqc(ROT, p2_device(edit=_generators(120)), CompileOptions(multiplexing=40))


def test_bug_comp_10_auto_multiplexing_is_minimal_and_device_bounded() -> None:
    opts = CompileOptions(min_success_probability=0.3)
    m = compile_mbqc(GHZ, p2_cached(), opts).multiplexing
    assert compile_mbqc(GHZ, p2_cached(), CompileOptions(multiplexing=m)).predicted_shot_success >= 0.3
    assert compile_mbqc(GHZ, p2_cached(), CompileOptions(multiplexing=m - 1)).predicted_shot_success < 0.3
    tight = p2_device(edit=_generators(3 * m))
    assert compile_mbqc(GHZ, tight, opts).multiplexing == m


@pytest.mark.parametrize(
    "limits",
    [{"max_resources": {"detectors": 1}}, {"min_success_probability": 0.99}, {"max_photon_loss": 1e-6}],
)
@pytest.mark.parametrize("name", ["p1_single_qubit", "p1_postselected_cz"])
def test_bug_comp_06_every_route_honours_the_limits(name: str, limits: dict[str, Any]) -> None:
    dev = _dev(name, "literature_2026")
    with pytest.raises(CompileError) as ei:
        compile(H if name == "p1_single_qubit" else BELL, dev, CompileOptions(**limits))
    assert ei.value.code == "COMP-E060"


def test_bug_comp_13_whole_program_resources_are_checked() -> None:
    qc = QuantumCircuit(1).h(0).t(0).h(0).t(0).h(0).measure(0)
    opts = CompileOptions(route="mbqc", multiplexing=8, max_resources={"delay_lines": 0})
    with pytest.raises(CompileError) as ei:
        compile(qc, p2_cached(), opts)
    assert ei.value.code == "COMP-E060"
    assert "delay_lines" in str(ei.value)


@pytest.mark.parametrize(
    "bad",
    [
        {"optimization_objective": "bogus"},
        {"route": "bogus"},
        {"entangling_route": "bogus"},
        {"cost_model_tier": "bogus"},
        {"max_resources": {"source": 1}},
        {"optimization_objective": "weighted", "weights": {"sorces": 1.0}},
        {"multiplexing": 2.7},
        {"max_node_degree": -1},
        {"optimization_level": 99},
        {"detection_window_s": -1.0},
        {"detection_window_s": math.nan},
        {"max_photon_loss": math.nan},
    ],
    ids=lambda d: "+".join(d),
)
def test_bug_comp_11_bad_options_are_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="CompileOptions"):
        CompileOptions(**bad)


def test_bug_comp_12_detection_window_reaches_every_route() -> None:
    opts = CompileOptions(detection_window_s=5e-9, multiplexing=4)
    for qc, dev in ((H, _dev("p1_single_qubit")), (BELL, _dev("p1_postselected_cz")), (BELL, p2_cached())):
        widths = {
            i.width_s for i in compile(qc, dev, opts).physical_ir.instructions if i.op == "detect_window"
        }
        assert widths == {5e-9}


def test_bug_comp_16_the_real_reason_is_reported() -> None:
    # ry 需要 3 個 J，成功率到不了 0.5；原本用的 x 只要 2 個 J，現在可以編譯（D-03）/ ry takes three J's and
    # cannot reach the 0.5 target; the original x takes two and compiles now (D-03)
    qc = QuantumCircuit(1, 2).h(0).measure(0, 0).reset(0).ry(0.4, 0).measure(0, 1)
    with pytest.raises(CompileError) as ei:
        compile(qc, p2_cached())
    assert ei.value.code != "COMP-E001"
    lead = QuantumCircuit(1).reset(0).x(0).measure(0)  # 開頭的 reset 是空操作 / a leading reset is a no-op
    assert compile(lead, _dev("p1_single_qubit")).cost is not None
