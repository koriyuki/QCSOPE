"""SPEC-ENG-016：頂層 ``compile(circuit, device, options)``（spec §10.1）。

SPEC-ENG-016: the top-level ``compile(circuit, device, options)`` of spec §10.1.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fbqc_helpers import bell, p2_cached, p2_device

import qcsope.compiler as qc_compiler
from qcsope.compiler import (
    CompiledProgram,
    CompileOptions,
    MBQCProgram,
    PostselectedProgram,
    compile,
    predicted_success,
)
from qcsope.errors import CompileError
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device

ROOT = Path(__file__).resolve().parents[2]
CZ = ROOT / "devices/photonic/p1_postselected_cz.qhdl.yaml"
OPTS = CompileOptions(multiplexing=4)


def _ry() -> QuantumCircuit:
    qc = QuantumCircuit(1, 1)
    qc.ry(0.4, 0)
    qc.measure(0, 0)
    return qc


def test_spec_eng_016_compile_routes() -> None:
    assert qc_compiler.compile is compile
    rd = p2_cached()
    one = compile(_ry(), load_device(ROOT / "devices/photonic/p1_single_qubit.qhdl.yaml").realize(1))
    assert isinstance(one, CompiledProgram)
    # D-10：原本直接路線固定回報 1；現在與 CostVector 相同，計入光源、光路與探測器 / the direct route always
    # reported 1; it now equals its CostVector and counts source, optics and detectors
    assert one.cost is not None
    assert predicted_success(one) == one.cost.success_probability < 1.0
    two = compile(bell(), rd, OPTS)
    assert isinstance(two, MBQCProgram)
    assert two.native is not None  # 保留中間 IR / intermediate IRs kept
    assert two.pattern is not None
    assert two.network is not None
    assert 0.0 < predicted_success(two) <= 1.0
    cz = load_device(CZ, preset="ideal").realize(1)
    ps = compile(bell(), cz)  # 沒有 fbqc 區塊 → postselected CZ / no fbqc block
    assert isinstance(ps, PostselectedProgram)
    assert isinstance(compile(bell(), cz, CompileOptions(entangling_route="auto")), PostselectedProgram)
    assert 0.0 < predicted_success(ps) < 1.0


def test_spec_eng_016_compile_auto_prefers_higher_success() -> None:
    cz = load_device(CZ, preset="ideal").realize(1)
    fb = p2_cached()

    def merged(d: dict[str, Any]) -> None:
        d.pop("fbqc")

    no_fbqc = p2_device(edit=merged)
    with pytest.raises(CompileError) as exc:
        compile(bell(), no_fbqc, CompileOptions(entangling_route="auto", multiplexing=4))
    assert exc.value.code == "COMP-E020"
    a = compile(bell(), fb, CompileOptions(entangling_route="auto", multiplexing=4))
    assert isinstance(a, MBQCProgram)
    assert predicted_success(a) == pytest.approx(a.predicted_shot_success)
    assert predicted_success(compile(bell(), cz)) < 1 / 9 * 1.5
