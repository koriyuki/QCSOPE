"""SPEC-API-002（spec §19.1）：公開 Python API 的範例逐行可用。

SPEC-API-002 (spec §19.1): every line of the public Python API example works.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from functools import cache
from pathlib import Path

import qcsope as qs
from qcsope.compiler import MBQCProgram

SVG = "{http://www.w3.org/2000/svg}"


@cache
def _prog() -> MBQCProgram:
    dev = qs.load_device("devices/photonic/p2_fbqc_small.qhdl.yaml", preset="ideal")
    backend = qs.VirtualBackend(dev, seed=42)
    qc = qs.QuantumCircuit(2, name="bell")
    qc.h(0).cx(0, 1).measure_all()
    prog = backend.compile(qc)
    assert isinstance(prog, MBQCProgram)
    return prog


def test_spec_api_002_pattern_draw_is_an_svg_of_the_graph(tmp_path: Path) -> None:
    pat = _prog().pattern
    svg = pat.draw(tmp_path / "bell.svg")
    assert (tmp_path / "bell.svg").read_text(encoding="utf-8") == svg
    root = ET.fromstring(svg)
    assert root.tag == f"{SVG}svg"
    nodes = root.findall(f".//{SVG}circle") + root.findall(f".//{SVG}rect")
    assert len(nodes) == len(pat.nodes)
    assert len(root.findall(f".//{SVG}rect")) == sum(n.is_output for n in pat.nodes.values())
    assert len([e for e in root.findall(f".//{SVG}line") if e.get("class") == "edge"]) == len(pat.edges)
    n_dep = sum(len(n.x_deps) for n in pat.nodes.values())
    assert len([e for e in root.findall(f".//{SVG}path") if e.get("class") == "xdep"]) == n_dep


def test_spec_api_002_physical_ir_to_json_writes_the_file(tmp_path: Path) -> None:
    pir = _prog().physical_ir
    doc = pir.to_json(tmp_path / "bell.pir.json")
    text = (tmp_path / "bell.pir.json").read_text(encoding="utf-8")
    assert json.loads(text) == doc
    assert text == pir.dumps()


def test_spec_api_002_algorithms_and_noise_budget_are_public() -> None:
    assert callable(qs.algorithms.shor_factor)
    assert "algorithms" in qs.__all__
    assert callable(qs.QuantumCircuit.measure_all)
    assert hasattr(qs.results.Result, "noise_budget")
