"""SPEC-ENG-016：P5 ``ControlProgram``（spec §4.2「FusionNetwork ──P5──▶ ControlProgram ──P6──▶
PhysicalIR」、§10.7）。

每個需要控制的量測都有控制量與合成殘差；Physical IR 的靜態設定取自它，與模組 instrument 的反解一致。
SPEC-ENG-016: P5 ``ControlProgram``. Every controlled measurement has controls and a synthesis
residual; the Physical IR's static settings come from it and agree with the module inversion.
"""

from __future__ import annotations

from functools import cache
from typing import Any

import pytest
from fbqc_helpers import grover2, p2_backend

from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.control import CONTROLLED, ControlProgram
from qcsope.compiler.synthesis import MAX_RESIDUAL

OPTS = CompileOptions(multiplexing=64)


@cache
def _prog(preset: str) -> tuple[Any, Any]:
    vb = p2_backend(preset, seed=3)
    return vb, vb.compile(grover2(), OPTS)


@pytest.mark.parametrize("preset", ["ideal", "literature_2026"])
def test_spec_eng_016_every_controlled_measurement_has_controls(preset: str) -> None:
    vb, prog = _prog(preset)
    cp = prog.control_program
    assert isinstance(cp, ControlProgram)
    controlled = [m for m in prog.network.measurements if m.module in CONTROLLED]
    assert controlled
    assert [e.measurement for e in cp.entries] == [m.id for m in controlled]
    mods = vb.module_instruments()
    for e in cp.entries:
        ms = prog.network.measurements[e.measurement]
        assert e.module == ms.module
        assert e.angle == ms.angle
        assert dict(e.controls) == pytest.approx(mods.controls(ms.module, ms.angle, e.copy), abs=1e-9)
        assert 0.0 <= e.residual <= MAX_RESIDUAL
    assert cp.max_residual == max(e.residual for e in cp.entries)
    assert prog.summary()["control_max_residual"] == cp.max_residual
    doc = cp.to_json()
    assert len(doc["entries"]) == len(cp.entries)


def test_spec_eng_016_pir_static_settings_come_from_p5() -> None:
    _vb, prog = _prog("ideal")
    settings = {(s.component, s.field): s.value for s in prog.physical_ir.static_settings}
    for e in prog.control_program.entries:
        for k, v in e.controls:
            c, f = k.split(".", 1)
            if c.endswith("_mzi"):
                assert settings[(c, f)] == v


def test_spec_eng_016_ideal_controls_are_exact() -> None:
    _vb, prog = _prog("ideal")
    assert prog.control_program.max_residual < 1e-6
