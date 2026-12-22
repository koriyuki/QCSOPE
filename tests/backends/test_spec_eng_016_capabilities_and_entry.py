"""SPEC-ENG-016：RealBackend 的能力取自裝置；頂層 ``compile`` 接受非光量子架構（spec §6.5、§10.6、§12）。

SPEC-ENG-016: RealBackend capabilities come from the device (no hard-coded qubit count), and the
top-level ``compile`` accepts non-photonic architectures through their plug-in path generator.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fbqc_helpers import bell

from qcsope.backends import MockLab, RealBackend, VirtualBackend
from qcsope.compiler import compile
from qcsope.compiler.dialects import ArchitectureProgram
from qcsope.hardware import load_device

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.platform_p1
def test_spec_eng_016_real_backend_qubits_from_gate_model() -> None:
    dev = load_device(ROOT / "devices/photonic/p1_postselected_cz.qhdl.yaml")
    rb = RealBackend(dev, MockLab(dev, seed=0).drivers, seed=0)
    cap = rb.capabilities
    assert cap.n_qubits == 2
    assert cap.architecture == "photonic"
    vcap = VirtualBackend(dev, fabrication="known").capabilities
    assert (cap.n_qubits, cap.encoding, cap.platform) == (vcap.n_qubits, vcap.encoding, vcap.platform)
    assert cap.tiers == (rb.identity["twin_level"],)


def test_spec_eng_016_top_level_compile_accepts_plugin_architectures() -> None:
    pytest.importorskip("qcsope_superconducting")
    dev = load_device(ROOT / "devices/superconducting/sc_minimal.qhdl.yaml")
    prog = compile(bell(), dev.realize(0))
    assert isinstance(prog, ArchitectureProgram)
    vb = VirtualBackend(dev, fabrication="known")
    assert prog.physical_ir.sha256() == vb.compile(bell()).physical_ir.sha256()
