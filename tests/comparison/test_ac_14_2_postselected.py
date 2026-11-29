"""AC-14.2：postselected CZ 路線（Bell、Grover-2）與 FBQC 的比較。

AC-14.2: the post-selected CZ route on Bell and Grover-2, compared with FBQC.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from functools import cache
from pathlib import Path

import pytest
from fbqc_helpers import bell, grover2

from qcsope.analysis import compare_routes
from qcsope.analysis.comparison import postselected_exact
from qcsope.backends import VirtualBackend
from qcsope.backends.executor import ExecutionSettings
from qcsope.compiler import PostselectedProgram, compile_postselected
from qcsope.compiler.linear_optics import CZ_BAR_FRACTION, gate_model_layout
from qcsope.errors import QCSOPEError
from qcsope.frontend import QuantumCircuit

ROOT = Path(__file__).resolve().parents[2]
CZ = ROOT / "devices/photonic/p1_postselected_cz.qhdl.yaml"


@cache
def _backend(preset: str) -> VirtualBackend:
    return VirtualBackend(CZ, preset=preset, tier="T0", fabrication="known")


def _codes(prog: PostselectedProgram) -> set[str]:
    return {d.split(" ", 1)[0].rstrip(":") for d in prog.diagnostics}


def test_ac_14_2_layout_and_routing() -> None:
    be = _backend("ideal")
    lay = gate_model_layout(be.model.known())
    assert lay.n_qubits == 2
    assert lay.n_cz_layers == 2
    prog = be.compile(bell())
    assert isinstance(prog, PostselectedProgram)
    assert prog.physical_ir.metadata["route"] == "postselected_cz"
    assert prog.n_cz == 1
    assert be.capabilities.n_qubits == 2


def test_ac_14_2_ideal_bell_is_exact() -> None:
    be = _backend("ideal")
    prog = be.compile(bell())
    r = postselected_exact(be, prog)
    # Ralph CZ：理想接受率 1/9 / ideal acceptance 1/9
    assert math.isclose(prog.ideal_success_probability, 1 / 9, rel_tol=1e-6)
    assert math.isclose(r.accepted_fraction, 1 / 9, rel_tol=1e-6)
    assert math.isclose(r.distribution.get("00", 0.0), 0.5, abs_tol=1e-6)
    assert math.isclose(r.distribution.get("11", 0.0), 0.5, abs_tol=1e-6)
    assert r.truncated_weight < 1e-12
    assert not _codes(prog) & {"COMP-W060", "COMP-W061", "COMP-W062"}


def test_ac_14_2_cascaded_cz_leaks_and_is_flagged() -> None:
    """兩個串接的 postselected CZ：前一個 CZ 的聚束事件在下一個 CZ 重新符合（COMP-W062）。
    Two cascaded post-selected CZs leak; the compiler warns with COMP-W062."""
    be = _backend("ideal")
    prog = be.compile(grover2())
    assert prog.n_cz == 2
    assert "COMP-W062" in _codes(prog)
    r = postselected_exact(be, prog)
    p11 = r.distribution.get("11", 0.0)
    assert 0.5 < p11 < 0.8


def test_ac_14_2_literature_bell_and_resources() -> None:
    be = _backend("literature_2026")
    prog = be.compile(bell())
    r = postselected_exact(be, prog)
    assert 0.0 < r.accepted_fraction < 1 / 9
    succ = r.distribution.get("00", 0.0) + r.distribution.get("11", 0.0)
    assert 0.8 < succ < 0.999
    res = prog.resources()
    assert res["photons"] == 2
    assert res["cz_cells_used"] == 1
    assert res["fusions"] == 0
    assert res["feedforward"] == 0
    assert res["detectors"] == 4


def test_ac_14_2_run_manifest() -> None:
    be = _backend("ideal")
    man = be.run(bell(), shots=200, seed=3).result().manifest
    assert man["route"] == "postselected_cz"
    assert man["n_cz"] == 1


def test_ac_14_2_errors() -> None:
    be = _backend("ideal")
    qc = QuantumCircuit(3, 3)
    qc.cz(0, 1)
    qc.cz(1, 2)
    with pytest.raises(QCSOPEError) as ei:
        compile_postselected(qc, be.model.known())
    assert ei.value.code == "COMP-E061"
    qc2 = QuantumCircuit(2, 2)
    for _ in range(3):
        qc2.cz(0, 1)
    with pytest.raises(QCSOPEError) as ei:
        compile_postselected(qc2, be.model.known())
    assert ei.value.code == "COMP-E061"
    assert CZ_BAR_FRACTION == pytest.approx(1 / 3)  # noqa: SIM300


def test_ac_14_2_compile_is_hash_seed_independent() -> None:
    code = (
        "from qcsope.backends import VirtualBackend;import sys;"
        f"sys.path.insert(0,{str(ROOT / 'tests')!r});from fbqc_helpers import grover2;"
        f"be=VirtualBackend({str(CZ)!r},preset='literature_2026',tier='T0',fabrication='known');"
        "p=be.compile(grover2());"
        "print(p.physical_ir.dumps())"
    )
    outs = set()
    for seed in ("0", "12345"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        outs.add(
            subprocess.run(
                [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
            ).stdout
        )
    assert len(outs) == 1


def test_ac_14_2_max_source_occupation_truncates() -> None:
    be = _backend("literature_2026")
    prog = be.compile(bell())
    full = postselected_exact(be, prog)
    capped = postselected_exact(be, prog, ExecutionSettings(max_source_occupation=1))
    assert capped.truncated_weight >= full.truncated_weight
    assert capped.accepted_fraction <= full.accepted_fraction + 1e-12


@pytest.mark.slow
def test_ac_14_2_compare_routes() -> None:
    fb = VirtualBackend(
        ROOT / "devices/photonic/p2_fbqc_small.qhdl.yaml", preset="literature_2026", tier="T0"
    )
    comp = compare_routes(
        {"bell": bell(), "grover2": grover2()}, fb, _backend("literature_2026"), fbqc_shots=300
    )
    ps = comp.get("postselected_cz", "bell")
    fq = comp.get("fbqc", "bell")
    assert ps.exact
    assert not ps.heralded
    assert fq.heralded
    assert fq.log10_accepted < math.log10(ps.accepted_fraction)
    js = json.dumps(comp.to_json())
    assert "postselected_cz" in js
    assert "grover2" in comp.show()
