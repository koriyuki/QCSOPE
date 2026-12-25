"""D-12：熱光量測模組的角度是靜態設定（spec §7.4：τ_th ~ 10 µs ≫ t_slot）/ the angle of a thermo-optic
measurement module is a static setting."""

from __future__ import annotations

import math
from typing import Any

import pytest
from fbqc_helpers import REAL_ELECTRONICS, p2_device

from qcsope.compiler import CompileOptions, MBQCProgram
from qcsope.compiler.mbqc import compile_mbqc
from qcsope.errors import CompileError
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import RealizedDevice


def _device(modules: int) -> RealizedDevice:
    def edit(doc: dict[str, Any]) -> None:
        doc["fbqc"]["measurement"]["mx_static"].update(count=modules)

    return p2_device("ideal", overrides=REAL_ELECTRONICS, edit=edit)


def _circuit() -> QuantumCircuit:
    """角度 0 與 π 的靜態量測在相隔數十 ns 的時槽 / static measurements at 0 and π, tens of ns apart."""
    return QuantumCircuit(2).rx(0.4, 0).rz(0.7, 0).rx(0.9, 0).cz(0, 1).h(0).rz(math.pi, 1).h(1).measure_all()


def _uses(prog: MBQCProgram) -> dict[float, dict[int, int]]:
    """角度 → 時槽 → 同時使用數 / angle → slot → simultaneous uses."""
    out: dict[float, dict[int, int]] = {}
    sched = prog.schedule
    for m in prog.network.measurements:
        if m.module == "mx_static":
            slots = out.setdefault(round(m.angle % (2 * math.pi), 6), {})
            k = round(sched.time_s[m.id] / sched.slot_s)
            slots[k] = slots.get(k, 0) + 1
    return out


def test_r2_d_12_one_angle_per_static_module() -> None:
    opts = CompileOptions(multiplexing=8)
    prog = compile_mbqc(_circuit(), _device(128), opts)
    uses = _uses(prog)
    per_slot = max(sum(s.get(k, 0) for s in uses.values()) for s0 in uses.values() for k in s0)
    needed = sum(max(slots.values()) for slots in uses.values())
    assert needed > per_slot  # 每時槽的數目不足以說明需求 / the per-slot count understates the need
    peak = prog.schedule.peak_modules
    assert peak["measurement.mx_static"] == needed
    assert peak["detectors.measurement.mx_static"] == 2 * needed  # 每個模組兩個探測器 / two detectors each
    # 剛好夠：可編譯；少一個：某個模組得在約 100 ns 內換角度，裝置資源不足 / exactly enough compiles; with one
    # fewer, a module would have to change its angle within about 100 ns: insufficient resources
    compile_mbqc(_circuit(), _device(needed), opts)
    with pytest.raises(CompileError) as e:
        compile_mbqc(_circuit(), _device(needed - 1), opts)
    assert e.value.code == "COMP-E030"
    assert "mx_static" in e.value.message_en
