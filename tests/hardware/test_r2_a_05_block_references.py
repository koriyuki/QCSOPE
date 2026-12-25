"""A-05：``fbqc`` 與 ``gate_model`` 區塊的名稱在載入時檢查（E009），不再等到編譯才 KeyError。

A-05: the names in the ``fbqc`` and ``gate_model`` blocks are checked at load (E009) instead of ending in
a raw KeyError while compiling.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from qcsope.channels.primitives import P1_PRIMITIVES
from qcsope.hardware import validate_qhdl
from qcsope.hardware.qhdl_parser import FBQC_PRIMITIVES
from qcsope.hardware.yamlio import safe_load

DEV = Path(__file__).resolve().parents[2] / "devices" / "photonic"
Doc = dict[str, Any]


def _doc(name: str) -> Doc:
    d: Doc = safe_load((DEV / f"{name}.qhdl.yaml").read_text(encoding="utf-8"))
    d["presets"] = {}
    return d


def _errors(path: Path) -> list[tuple[str, str]]:
    return [(d.code, d.location.split(".yaml:", 1)[1]) for d in validate_qhdl(path) if d.severity == "error"]


@pytest.mark.parametrize(
    ("edit", "code", "where"),
    [
        (lambda f: f["fusion"]["II"].update(primitive="fusoin"), "QHDL-E009", "fbqc.fusion.II.primitive"),
        (
            lambda f: f["generators"]["ghz3"].update(primitive="fusion_II"),  # 不是製備 / not a preparation
            "QHDL-E009",
            "fbqc.generators.ghz3.primitive",
        ),
        (
            lambda f: f["generators"].update(x={"plugin": "p", "config": {"source": "no"}, "count": 1}),
            "QHDL-E009",
            "fbqc.generators.x.config.source",
        ),
        (
            lambda f: f["measurement"]["mz"].update(modules=["mz9"]),
            "QHDL-E009",
            "fbqc.measurement.mz.modules",
        ),
        (lambda f: f["switch"].update(component="nope"), "QHDL-E009", "fbqc.switch.component"),
        (
            lambda f: f["delay_lines"][1].update(component="nope"),
            "QHDL-E009",
            "fbqc.delay_lines[1].component",
        ),
        (
            lambda f: f["feedforward"]["fpga"].update(tagger="ghost"),
            "QHDL-E009",
            "fbqc.feedforward.fpga.tagger",
        ),
        (
            lambda f: f["feedforward"]["host"].update(controller="ghost"),
            "QHDL-E009",
            "fbqc.feedforward.host.controller",
        ),
        # 缺少必要的 key 原本也是 KeyError / a missing key used to be a KeyError too
        (lambda f: f["fusion"]["II"].pop("primitive"), "QHDL-E011", "fbqc.fusion.II"),
        (lambda f: f["generators"]["ghz3"].pop("primitive"), "QHDL-E011", "fbqc.generators.ghz3"),
        (lambda f: f["measurement"]["mz"].pop("modules"), "QHDL-E011", "fbqc.measurement.mz"),
        (lambda f: f["switch"].pop("component"), "QHDL-E011", "fbqc.switch"),
        (lambda f: f["delay_lines"][0].pop("component"), "QHDL-E011", "fbqc.delay_lines[0]"),
    ],
)
def test_r2_a_05_fbqc_names(
    write_device: Callable[..., Path], edit: Callable[[Doc], object], code: str, where: str
) -> None:
    d = _doc("p2_fbqc_small")
    edit(d["fbqc"])
    found = _errors(write_device(d))
    assert set(found) == {(code, where)}


@pytest.mark.parametrize(
    ("edit", "where"),
    [
        (lambda g: g["qubits"][0].update(source="nope"), "qubits[0].source"),
        (lambda g: g["qubits"][1].update(herald="nope"), "qubits[1].herald"),
        (lambda g: g["qubits"][1]["detectors"].__setitem__(1, "nope"), "qubits[1].detectors"),
        (lambda g: g["layers"][0]["cells"][1].update(mzi="nope"), "layers[0].cells[1].mzi"),
        (lambda g: g["layers"][1]["cells"][0].update(target=2), "layers[1].cells[0].target"),
    ],
)
def test_r2_a_05_gate_model_names(
    write_device: Callable[..., Path], edit: Callable[[Doc], object], where: str
) -> None:
    d = _doc("p1_postselected_cz")
    edit(d["gate_model"])
    assert _errors(write_device(d)) == [("QHDL-E009", f"gate_model.{where}")]


def test_r2_a_05_known_primitives_are_the_implemented_ones() -> None:
    """hardware 層不能匯入 channels，所以名稱表寫在兩處；這裡確認一致 / the two lists of names agree."""
    assert set(FBQC_PRIMITIVES["generators"]) == {
        n for n, p in P1_PRIMITIVES.items() if p.kind == "preparation"
    }
    assert set(FBQC_PRIMITIVES["fusion"]) == {n for n, p in P1_PRIMITIVES.items() if p.rule == "bell"}
