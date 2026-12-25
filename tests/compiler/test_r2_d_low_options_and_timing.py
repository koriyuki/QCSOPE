"""D-08..D-11：選項正規化、執行時間、自動路線與時槽內偏移 / option normalisation, duration, the automatic
route and in-slot offsets (spec §5.4, §10.1, §10.6)."""

from __future__ import annotations

import copy
import dataclasses
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fbqc_helpers import bell, p2_cached

from qcsope.backends import ExecutionSettings, VirtualBackend
from qcsope.backends.mocklab import MockLab
from qcsope.calibration.session import LabSession
from qcsope.compiler import CompileOptions, MBQCProgram, PostselectedProgram, compile, route_cost
from qcsope.compiler.pir import (
    Instruction,
    PhysicalIR,
    photon_sequence,
    sequence_duration,
    split_slot,
    validate_pir_against_device,
)
from qcsope.errors import PIRError
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import RealizedDevice, device_from_mapping, load_device
from qcsope.hardware.yamlio import safe_load

DEVICES = Path(__file__).parents[2] / "devices" / "photonic"
SLOT = 12.5e-9


def _one() -> QuantumCircuit:
    return QuantumCircuit(1).ry(1.0, 0).measure(0)


# ------------------------------------------------------------------------------------- D-08
@pytest.mark.parametrize("off", [False, 0, np.False_])
def test_r2_d_08_every_false_disables_boosting(off: Any) -> None:
    opts = CompileOptions(multiplexing=512, fusion_boosting=off, allow_ancilla=np.True_)  # type: ignore[arg-type]
    assert opts == CompileOptions(multiplexing=512, fusion_boosting=False)
    assert json.loads(json.dumps(opts.to_json()))["fusion_boosting"] in (False, 0)  # manifest
    prog = compile(bell(), p2_cached("ideal"), opts)
    assert isinstance(prog, MBQCProgram)
    assert "fusion_II" in [c.id for c in prog.plan.chosen]


@pytest.mark.parametrize("on", [True, 1, np.True_])
def test_r2_d_08_every_true_forces_boosting(on: Any) -> None:
    prog = compile(bell(), p2_cached("ideal"), CompileOptions(multiplexing=512, fusion_boosting=on))
    assert isinstance(prog, MBQCProgram)
    fusions = {c.id for c in prog.plan.chosen if c.id.startswith("fusion_II")}
    assert fusions == {"fusion_II_boosted"}


# ------------------------------------------------------------------------------------- D-09
@pytest.mark.parametrize(
    "device",
    [
        "p1_single_qubit",
        pytest.param("b1_polarization", marks=pytest.mark.platform_b1),
        "p1_postselected_cz",
    ],
)
@pytest.mark.parametrize("preset", ["ideal", "literature_2026"])
def test_r2_d_09_duration_is_the_slots_of_one_shot(device: str, preset: str) -> None:
    """執行時間 = 時槽數 × t_slot；與執行器用來重複 shot 的週期相同 / duration = slots × t_slot, the period
    with which the executor repeats the shots."""
    be = VirtualBackend(DEVICES / f"{device}.qhdl.yaml", preset=preset, fabrication="known", seed=3)
    prog = be.compile(_one())
    cost = route_cost(prog)  # type: ignore[arg-type]
    assert cost is not None
    pir = prog.physical_ir  # type: ignore[union-attr]
    ends = [i.slot * SLOT + i.offset_s + float(i.width_s or 0.0) for i in pir.instructions]
    n = round(cost.duration_s / SLOT)
    assert cost.duration_s == pytest.approx(n * SLOT, rel=1e-12)
    assert (n - 1) * SLOT < max(ends) <= n * SLOT * (1 + 1e-12)


# ------------------------------------------------------------------------------------- D-10
def _merged(preset: str) -> RealizedDevice:
    """同時有 fbqc 與 gate_model 區塊的裝置 / a device with both an fbqc and a gate_model block."""
    a = safe_load((DEVICES / "p2_fbqc_small.qhdl.yaml").read_text(encoding="utf-8"))
    b = safe_load((DEVICES / "p1_postselected_cz.qhdl.yaml").read_text(encoding="utf-8"))
    a, b = copy.deepcopy(a), copy.deepcopy(b)
    a["gate_model"] = b["gate_model"]
    a["components"] += b["components"]
    a["connections"] = [*a.get("connections", []), *b["connections"]]
    a["templates"] = {**b.get("templates", {}), **a.get("templates", {})}
    return device_from_mapping(a, preset=preset, base_dir=DEVICES).realize(1)


@pytest.mark.parametrize(
    ("preset", "objective", "expected"),
    [
        ("ideal", "minimize_total_failure", MBQCProgram),
        ("ideal", "minimize_resources", PostselectedProgram),
        ("literature_2026", "minimize_total_failure", PostselectedProgram),
        ("literature_2026", "maximize_fidelity", PostselectedProgram),
    ],
)
def test_r2_d_10_auto_route_follows_the_objective(preset: str, objective: Any, expected: type) -> None:
    """ "auto" 以整個程式的 CostVector 與使用者的目標比較兩條路線 / "auto" compares the two routes by the whole
    program's CostVector and the user's objective."""
    dev = _merged(preset)
    opts = CompileOptions(entangling_route="auto", multiplexing=64, optimization_objective=objective)
    chosen = compile(bell(), dev, opts)
    assert isinstance(chosen, expected)
    field = {
        "minimize_total_failure": lambda c: c.total_failure,
        "minimize_resources": lambda c: c.resource_total(),
        "maximize_fidelity": lambda c: c.infidelity,
    }[objective]
    costs = [
        route_cost(compile(bell(), dev, dataclasses.replace(opts, entangling_route=r)))
        for r in ("fbqc", "postselected_cz")
    ]
    cost = route_cost(chosen)
    assert cost is not None
    assert field(cost) == min(field(c) for c in costs if c is not None)


# ------------------------------------------------------------------------------------- D-11
def test_r2_d_11_a_window_before_the_trigger_delays_the_whole_sequence() -> None:
    """到達時間 0、寬 1 ns：觸發延後半個視窗；相對時間不變 / arrival at 0 with a 1 ns window: the trigger moves
    by half a window and the relative times stay."""
    trig = [Instruction(0, 0.0, "trigger_source", "s"), Instruction(0, 0.0, "set_switch", "x", 1.0)]
    seq = photon_sequence(trig, {"a": (0.0, 1e-9), "b": (12.4e-9, 1e-9), "c": (30e-9, 1e-9)}, SLOT)
    at = {i.target: i.slot * SLOT + i.offset_s for i in seq}
    assert all(i.slot >= 0 and 0.0 <= i.offset_s < SLOT for i in seq)
    assert at["s"] == at["x"] == pytest.approx(0.5e-9, abs=1e-18)
    for det, t in (("a", 0.0), ("b", 12.4e-9), ("c", 30e-9)):
        assert at[det] + 0.5e-9 - at["s"] == pytest.approx(t, abs=1e-17)
    assert sequence_duration(seq, SLOT) == pytest.approx(3 * SLOT)
    # 不需要時不移動 / no shift when none is needed
    late = photon_sequence(trig[:1], {"a": (5e-9, 1e-9)}, SLOT)
    assert (late[0].slot, late[0].offset_s) == (0, 0.0)


@pytest.mark.parametrize("k", [1, 3, 7, 1001])
def test_r2_d_11_split_slot_is_exact_at_slot_boundaries(k: int) -> None:
    slot, offset = split_slot(k * SLOT, SLOT)
    assert slot == k
    assert 0.0 <= offset < 1e-9 * SLOT


@pytest.mark.parametrize(
    "device",
    [
        "p1_single_qubit",
        pytest.param("b1_polarization", marks=pytest.mark.platform_b1),
        "p1_postselected_cz",
    ],
)
@pytest.mark.parametrize("preset", ["ideal", "literature_2026"])
def test_r2_d_11_offsets_lie_in_the_slot_and_the_windows_catch_the_photons(device: str, preset: str) -> None:
    dev = load_device(DEVICES / f"{device}.qhdl.yaml", preset=preset).realize(1)
    prog = compile(_one(), dev)
    pir = prog.physical_ir  # type: ignore[union-attr]
    assert all(0.0 <= i.offset_s < pir.slot_s for i in pir.instructions)
    validate_pir_against_device(pir, dev.device)
    # 執行器的到達時間（含觸發時間）在視窗正中 / the executor's arrival times (trigger included) are centred
    phys = VirtualBackend(dev.device, fabrication="known").physics(prog, ExecutionSettings())
    for det, (start, width) in pir.windows().items():
        assert phys.arrival_s[det] == pytest.approx(start + width / 2.0, abs=1e-15)


@pytest.mark.parametrize("offset", [-5e-10, SLOT, float("nan")])
def test_r2_d_11_the_validator_checks_the_offset(offset: float) -> None:
    dev = load_device(DEVICES / "p1_single_qubit.qhdl.yaml").realize(1)
    pir: PhysicalIR = compile(_one(), dev).physical_ir  # type: ignore[union-attr,assignment]
    bad = dataclasses.replace(pir.instructions[-1], offset_s=offset)
    with pytest.raises(PIRError) as e:
        validate_pir_against_device(
            dataclasses.replace(pir, instructions=(*pir.instructions[:-1], bad)), dev.device
        )
    assert e.value.code == "PIR-E003"


def test_r2_d_11_calibration_measurements_use_the_same_sequence() -> None:
    """校正量測的 PIR 也遵守 0 ≤ 偏移 < slot_s（2 ns 視窗、到達時間近 0）/ the calibration measurements' PIR
    obeys 0 ≤ offset < slot_s too (2 ns windows, arrivals near 0)."""
    dev = load_device(DEVICES / "p1_postselected_cz.qhdl.yaml", preset="ideal").realize(1)
    session = LabSession(MockLab(dev.device, seed=1).drivers, dev.known())
    pir = session.pir(["qd_c"], ["d_q0_0", "d_q0_1"], {})
    assert all(i.slot >= 0 and 0.0 <= i.offset_s < pir.slot_s for i in pir.instructions)
    start, width = pir.windows()["d_q0_0"]
    trig = next(i for i in pir.instructions if i.op == "trigger_source")
    assert trig.offset_s == pytest.approx(start + width / 2.0, abs=1e-15)
