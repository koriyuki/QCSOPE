"""SPEC-ENG-010（spec §10.1、§10.7）：``CompilerPass`` ABC 與 ``synthesize_eo_pm``。

SPEC-ENG-010 (spec §10.1, §10.7): the ``CompilerPass`` ABC and ``synthesize_eo_pm``.
"""

from __future__ import annotations

import inspect
import math
from typing import Any

import numpy as np
import pytest

from qcsope.compiler import (
    CompileContext,
    CompileOptions,
    CompilerPass,
    compile_circuit,
    compile_measurement,
    run_passes,
)
from qcsope.compiler.compile import DIRECT_PASSES, CompiledProgram, Decomposed
from qcsope.compiler.modules import ModuleInstruments
from qcsope.compiler.synthesis import synthesize_eo_pm
from qcsope.errors import CompileError
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device
from qcsope.physics import NOMINAL_ENVIRONMENT, build_component, component_params
from qcsope.physics.base import ModeTransfer

P1 = "devices/photonic/p1_single_qubit.qhdl.yaml"
P2 = "devices/photonic/p2_fbqc_small.qhdl.yaml"
B1 = "devices/photonic/b1_polarization.qhdl.yaml"


def _qc() -> QuantumCircuit:
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.rz(0.4, 0)
    qc.measure(0, 0)
    return qc


# -- CompilerPass ---------------------------------------------------------------------------------
def test_spec_eng_010_compiler_pass_is_an_abc() -> None:
    assert inspect.isabstract(CompilerPass)
    with pytest.raises(TypeError):
        CompilerPass()  # type: ignore[abstract]
    names = [p.name for p in DIRECT_PASSES]
    assert names == ["P1_frontend", "P2_decompose", "P4.5_layout", "P5_synthesis", "P6_schedule"]
    assert all(isinstance(p, CompilerPass) for p in DIRECT_PASSES)


def test_spec_eng_010_compile_runs_the_passes_and_keeps_every_stage() -> None:
    rd = load_device(P1, preset="literature_2026").realize(0)
    ctx = CompileContext.create(rd, CompileOptions())
    assert ctx.known.hash() == rd.known().hash()
    prog, stages = run_passes(_qc(), ctx, DIRECT_PASSES)
    assert list(stages) == [p.name for p in DIRECT_PASSES]
    assert isinstance(stages["P2_decompose"], Decomposed)
    assert stages["P6_schedule"] is prog
    ref = compile_circuit(_qc(), rd)
    assert isinstance(prog, CompiledProgram)
    assert prog.physical_ir.dumps() == ref.physical_ir.dumps()
    # 量測基元從 P4.5 開始，P2 的目標由呼叫者給定 / the measurement primitive starts at P4.5
    meas = compile_measurement(load_device(B1, preset="literature_2026").realize(0), 1.1, 0.6)
    assert meas.physical_ir.metadata["synthesis_mode"] == "measure"
    assert meas.target == (1.1, 0.6)


def test_spec_eng_010_custom_pass_sees_the_context() -> None:
    seen: list[Any] = []

    class Spy(CompilerPass):
        name = "spy"

        def run(self, ir: Any, ctx: CompileContext) -> Any:
            seen.append((type(ir).__name__, ctx.options.max_synthesis_residual))
            return ir

    rd = load_device(P1, preset="ideal").realize(0)
    ctx = CompileContext.create(rd, CompileOptions(max_synthesis_residual=0.02))
    run_passes(_qc(), ctx, (DIRECT_PASSES[0], Spy(), *DIRECT_PASSES[1:]))
    assert seen == [("LogicalIR", 0.02)]


# -- synthesize_eo_pm -----------------------------------------------------------------------------
def _model_phase(rd: Any, pm: str, volts: float) -> float:
    m = build_component(rd, pm)
    p = component_params(rd, pm)
    p["voltage"] = type(p["v_pi"])(f"{pm}.voltage", volts, None, "runtime", "test")
    act = m.derive_dynamics(p, NOMINAL_ENVIRONMENT, 925e-9)
    assert isinstance(act, ModeTransfer)
    return float(np.angle(act.matrix[0, 0]))


@pytest.mark.parametrize("phase", [0.0, 0.3, -1.2, math.pi - 1e-3, 2.5 + 2 * math.pi])
def test_spec_eng_010_synthesize_eo_pm_reaches_the_phase(phase: float) -> None:
    known = load_device(P2, preset="literature_2026").realize(0).known()
    syn = synthesize_eo_pm(known, "mxe0_pm", phase, 925e-9)
    ((cid, field, volts, unit),) = syn.settings
    assert (cid, field, unit) == ("mxe0_pm", "voltage", "V")
    assert syn.residual < 1e-9
    got = _model_phase(known, "mxe0_pm", volts)
    assert abs(np.exp(1j * got) - np.exp(1j * phase)) < 1e-9
    # 最小 |V| 分支：|V| ≤ V_π / the smallest-|V| branch
    assert abs(volts) <= 2.0 + 1e-9
    assert math.isnan(syn.predicted_p1)


def test_spec_eng_010_synthesize_eo_pm_out_of_range_is_comp_e050() -> None:
    known = load_device(P2, preset="literature_2026").realize(0).known()
    with pytest.raises(CompileError) as e:
        synthesize_eo_pm(known, "mxe0_pm", math.pi / 2, 925e-9, voltage_range=(-0.1, 0.1))
    assert e.value.code == "COMP-E050"


def test_spec_eng_010_mx_eo_controls_use_synthesize_eo_pm() -> None:
    rd = load_device(P2, preset="literature_2026").realize(0)
    mods = ModuleInstruments(rd)
    angle = 0.9
    ctrl = mods.controls("mx_eo", angle)
    syn = synthesize_eo_pm(mods.known, "mxe0_pm", -angle, mods.wavelength_m)
    assert ctrl["mxe0_pm.voltage"] == pytest.approx(syn.settings[0][2], abs=1e-12)
