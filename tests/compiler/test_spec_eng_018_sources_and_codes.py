"""SPEC-ENG-018：光源不再硬寫、COMP-E060 只用於成本模型限制、結果來源標記（§10.9、§11、§21.1）。

SPEC-ENG-018: the PIR trigger sources come from the device's primitives, COMP-E060 is used only for
cost-model constraints, and the run source distinguishes simulation, MockLab and hardware.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fbqc_helpers import bell, p2_cached, p2_device

from qcsope.backends.real import run_source
from qcsope.channels.primitives import P1_PRIMITIVES
from qcsope.compiler import compile_postselected
from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.linear_optics import gate_model_layout
from qcsope.compiler.mbqc import compile_mbqc
from qcsope.compiler.modules import ModuleInstruments
from qcsope.errors import CompileError
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import QHDLValidationError, device_from_mapping, load_device
from qcsope.hardware.yamlio import safe_load

ROOT = Path(__file__).resolve().parents[2]
CZ = ROOT / "devices/photonic/p1_postselected_cz.qhdl.yaml"


def _code(fn: Callable[[], Any]) -> str:
    with pytest.raises(CompileError) as exc:
        fn()
    return exc.value.code


def test_spec_eng_018_trigger_sources_from_primitives() -> None:
    rd = p2_cached()
    prog = compile_mbqc(bell(), rd, CompileOptions(multiplexing=4))
    triggered = {i.target for i in prog.physical_ir.instructions if i.op == "trigger_source"}
    mods = ModuleInstruments(rd.known())
    expected = {P1_PRIMITIVES[p].source for p, _ in mods.inv.generators.values()}
    expected |= {P1_PRIMITIVES[p].source for p, _ in mods.inv.fusion.values() if P1_PRIMITIVES[p].ancillas}
    assert triggered == expected == set(mods.photon_sources())
    assert triggered <= set(rd.device.components)


def test_spec_eng_018_plugin_generator_source() -> None:
    mods = ModuleInstruments(p2_cached().known())
    kind = next(iter(mods.inv.generators))
    gens = {**mods.inv.generators, kind: ("plugin:spin", 1)}
    mods.inv = replace(mods.inv, generators=gens, generator_config={kind: {"source": "qd_elsewhere"}})
    assert _code(mods.photon_sources) == "COMP-E020"
    # 沒有 config.source 時取裝置上所有光源 / without config.source: every source component
    mods.inv = replace(mods.inv, generator_config={})
    comps = mods.rd.device.components
    srcs = {c for c, comp in comps.items() if comp.type in ("qd_single_photon_source", "spdc_source")}
    assert srcs <= set(mods.photon_sources())


def _cz_device(edit: Callable[[dict[str, Any]], None]) -> Any:
    doc = dict(safe_load(CZ.read_text(encoding="utf-8")))
    edit(doc)
    return device_from_mapping(doc, preset="ideal", base_dir=CZ.parent).realize(1)


def test_spec_eng_018_gate_model_errors_are_not_e060() -> None:
    def drop(d: dict[str, Any]) -> None:
        d.pop("gate_model")

    assert _code(lambda: gate_model_layout(_cz_device(drop))) == "COMP-E020"

    def missing_part(d: dict[str, Any]) -> None:
        d["gate_model"]["qubits"][0]["source"] = "no_such_source"

    # 稽核 A-05：載入時就報 E009，不必等到編譯 / audit A-05: reported at load, not only when compiling
    with pytest.raises(QHDLValidationError) as err:
        _cz_device(missing_part)
    assert [d.code for d in err.value.diagnostics if d.severity == "error"] == ["QHDL-E009"]
    known = load_device(CZ, preset="ideal").realize(1).known()
    qc3 = QuantumCircuit(3, 3)
    qc3.h(2)
    assert _code(lambda: compile_postselected(qc3, known)) == "COMP-E030"


def test_spec_eng_018_run_source() -> None:
    assert run_source({"lab": "MockLab", "twin_level": "V3-mock"}) == "mocklab"
    assert run_source({"lab": "SimulatedLab"}) == "simulation"
    assert run_source({"lab": "Lab-7 Swabian+Xilinx"}) == "hardware"
    assert run_source({"lab": "MockLab", "source": "hardware"}) == "hardware"


def test_spec_eng_016_detector_shortage_is_e030() -> None:
    """spec §10.5：偵測器不足也是 COMP-E030 / missing detectors are COMP-E030 too."""

    def drop_detector(d: dict[str, Any]) -> None:
        d["components"] = [c for c in d["components"] if c["id"] != "mz1_d1"]
        d["connections"] = [c for c in d["connections"] if not str(c["to"]).startswith("mz1_d1.")]

    rd = p2_device(edit=drop_detector)
    inv = ModuleInstruments(rd.known()).inv
    assert inv.detectors["measurement.mz"] == (2, 0)
    with pytest.raises(CompileError) as exc:
        compile_mbqc(bell(), rd, CompileOptions(multiplexing=4))
    assert exc.value.code == "COMP-E030"
    assert "detectors.measurement.mz" in exc.value.message_en
