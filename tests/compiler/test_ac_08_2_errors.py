"""AC-08.2：§10.9 每個編譯器錯誤碼在 MBQC/FBQC 路線上都有觸發測試。

AC-08.2: every compiler error code of §10.9 has a triggering test on the MBQC/FBQC route.
（直接路線的觸發見 tests/compiler/test_ac_03_1_pir.py 與 tests/no_ideal_leak / direct-route
triggers live in tests/compiler/test_ac_03_1_pir.py and tests/no_ideal_leak.）
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fbqc_helpers import REAL_ELECTRONICS, bell, p2_cached, p2_device, ry_wires

from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.fusion import build_fusion_network
from qcsope.compiler.mbqc import compile_mbqc
from qcsope.compiler.native import decompose
from qcsope.compiler.pattern import build_pattern
from qcsope.errors import CompileError
from qcsope.frontend import LogicalIR, QuantumCircuit
from qcsope.frontend.ir import LogicalOp

OPTS = CompileOptions(multiplexing=4)


def _code(fn: Callable[[], Any]) -> str:
    with pytest.raises(CompileError) as exc:
        fn()
    return exc.value.code


def test_ac_08_2_e001_unknown_gate() -> None:
    ir = LogicalIR(1, 1, (LogicalOp("frobnicate", (0,)),), "bad")
    assert _code(lambda: decompose(ir)) == "COMP-E001"


def test_ac_08_2_e010_encoding() -> None:
    def polarization(d: dict[str, Any]) -> None:
        d["device"]["encoding"] = {"primary": "polarization"}

    assert _code(lambda: compile_mbqc(bell(), p2_device(edit=polarization), OPTS)) == "COMP-E010"


def test_ac_08_2_e020_no_feasible_route() -> None:
    def no_fbqc(d: dict[str, Any]) -> None:
        d.pop("fbqc")

    assert _code(lambda: compile_mbqc(bell(), p2_device(edit=no_fbqc), OPTS)) == "COMP-E020"
    # 仍活著（未量測）的 qubit 不得 reset；量測後的 reset 是新光子（EDR DEF-PHYS-002）/ a live
    # (unmeasured) qubit must not be reset; a reset after a measurement is a fresh photon
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.append("reset", (0,))
    assert _code(lambda: decompose(qc)) == "COMP-E020"
    qc2 = QuantumCircuit(1, 1)
    qc2.measure(0, 0)
    qc2.h(0)
    assert _code(lambda: decompose(qc2)) == "COMP-E020"


def test_ac_08_2_e021_thermo_optic_feedforward() -> None:
    def no_eo(d: dict[str, Any]) -> None:
        d["fbqc"]["measurement"].pop("mx_eo")

    assert _code(lambda: compile_mbqc(ry_wires(1), p2_device(edit=no_eo), OPTS)) == "COMP-E021"


def test_ac_08_2_e030_insufficient_resources() -> None:
    def few_generators(d: dict[str, Any]) -> None:
        for g in d["fbqc"]["generators"].values():
            g["count"] = 2

    dev = p2_device(edit=few_generators)
    assert _code(lambda: compile_mbqc(bell(), dev, CompileOptions(multiplexing=64))) == "COMP-E030"
    # 多工度無法達到目標 / unreachable target success
    opts = CompileOptions(multiplexing="auto", min_success_probability=0.9999)
    assert _code(lambda: compile_mbqc(bell(), p2_cached(), opts)) == "COMP-E030"
    assert (
        _code(lambda: build_fusion_network(build_pattern(decompose(bell())), multiplexing=0)) == "COMP-E030"
    )


def test_ac_08_2_e040_delay_lines_exhausted() -> None:
    """同一時槽進入同一種延遲線的光子多於裝置數量 / more photons enter one line type in a slot than exist."""

    def lines(n20: int, n_long: int) -> Any:
        def edit(d: dict[str, Any]) -> None:
            d["fbqc"]["delay_lines"] = [
                {"component": "dl_20m", "count": n20},
                {"component": "dl_50m", "count": n_long},
                {"component": "dl_100m", "count": n_long},
            ]

        return edit

    def dev(n20: int, n_long: int) -> Any:
        return p2_device(edit=lines(n20, n_long), overrides=REAL_ELECTRONICS)

    enough = compile_mbqc(ry_wires(1), dev(2, 2), OPTS)
    assert enough.schedule.lines_used["dl_20m"] == 2
    # 最短的線已滿時改用較長的線（CP10）/ a full shortest line falls back to a longer one (CP10)
    spill = compile_mbqc(ry_wires(1), dev(1, 2), OPTS)
    assert spill.schedule.lines_used["dl_20m"] == 1
    assert spill.schedule.lines_used.get("dl_50m", 0) >= 1
    assert _code(lambda: compile_mbqc(ry_wires(1), dev(1, 0), OPTS)) == "COMP-E040"


def test_ac_08_2_e041_deadline() -> None:
    slow = {
        **REAL_ELECTRONICS,
        "fpga0.design.io_latency": {"value": 5, "unit": "us"},
        "dec0.design.fixed_latency": {"value": 5, "unit": "us"},
    }
    assert _code(lambda: compile_mbqc(ry_wires(1), p2_device(overrides=slow), OPTS)) == "COMP-E041"


def test_ac_08_2_e050_synthesis() -> None:
    dead = {"ps_default.dn_dT": {"value": 0, "unit": "1/K"}}
    assert _code(lambda: compile_mbqc(ry_wires(1), p2_device(overrides=dead), OPTS)) == "COMP-E050"


def test_ac_08_2_e060_cost_constraints() -> None:
    dev = p2_cached()
    opts = CompileOptions(multiplexing=4, fusion_boosting=True, allow_ancilla=False)
    assert _code(lambda: compile_mbqc(bell(), dev, opts)) == "COMP-E060"
    opts = CompileOptions(multiplexing=4, max_latency=1e-9)
    real = p2_device(overrides=REAL_ELECTRONICS)  # L0 電子學是瞬時的 / L0 electronics are instantaneous
    assert _code(lambda: compile_mbqc(ry_wires(1), real, opts)) == "COMP-E060"
    opts = CompileOptions(multiplexing=4, min_success_probability=0.99)
    with pytest.raises(CompileError) as exc:
        compile_mbqc(bell(), dev, opts)
    assert exc.value.code == "COMP-E060"
    assert "0.99" in str(exc.value)
