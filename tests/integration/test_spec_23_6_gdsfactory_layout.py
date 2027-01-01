"""以 gdsfactory 產生晶片版圖（spec §12.6.3、§23.6 PR-8）/ chip layouts made with gdsfactory (spec §12.6.3, §23.6 PR-8).

gdsfactory 需要 GPL 授權的 KLayout，所以不在 ``[dev]`` 中；沒有安裝時略過。CI 的 gdsfactory 工作設定
``QCSOPE_REQUIRE_GDSFACTORY=1``，缺少套件就失敗。
gdsfactory needs KLayout (GPL), so ``[dev]`` does not contain it, and without it these tests are skipped. The
gdsfactory job of the CI sets ``QCSOPE_REQUIRE_GDSFACTORY=1``, with which a missing package is a failure.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tomllib
import warnings
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml
from layout_helpers import CHIPS, conflicts, min_radius, name, process, shuffled, wiring
from s_parameter_helpers import p1_from_files

from qcsope.cli import main
from qcsope.errors import HardwareError
from qcsope.experiment.presets import device_path
from qcsope.hardware import Device, load_device
from qcsope.integration import (
    LayoutIO,
    PDKAdapter,
    check_design_rules,
    check_layout_vs_qhdl,
    export_gdsfactory,
    gdsfactory_component,
    gdsfactory_pdk,
    load_pdk,
)
from qcsope.integration.layout_io import LayoutGraph, arc_bends

gdstk = pytest.importorskip("gdstk")
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def gf() -> Any:
    if os.environ.get("QCSOPE_REQUIRE_GDSFACTORY") == "1":
        import gdsfactory

        return gdsfactory
    return pytest.importorskip("gdsfactory")


@pytest.fixture(scope="module")
def pdk() -> PDKAdapter:
    return load_pdk("qcsope-demo-sin")


def _checked(f: Path, device: Device, pdk: PDKAdapter) -> LayoutGraph:
    """匯入並確認版圖與 QHDL、設計規則都沒有差異 / import the file; layout, QHDL and design rules have to agree."""
    layout = LayoutIO().import_gds(f, pdk)
    assert layout.problems == ()
    assert check_layout_vs_qhdl(layout, device) == []
    assert check_design_rules(layout, pdk) == []
    assert (set(layout.edges), set(layout.facets)) == wiring(device)
    return layout


def _layer(doc: Any, layer: str) -> Any:
    return next(s for s in doc["layer_stack"] if s["name"] == layer)


# ------------------------------------------------------------------------------ acceptance (SPEC-OSS-001 §2.8)
@pytest.mark.parametrize("path", CHIPS, ids=name)
def test_spec_23_6_both_engines_give_the_same_chip(
    gf: Any, tmp_path: Path, pdk: PDKAdapter, path: Path
) -> None:
    """LVS 0 錯誤、連線與 QHDL 及 gdstk 引擎完全相同、波導長度誤差 < 1 µm、相同輸入產生相同檔案 / no LVS errors, connections
    identical to the QHDL and to the gdstk engine, waveguide lengths within 1 µm, same input same file."""
    dev, files = load_device(path), [tmp_path / f"{n}.gds" for n in ("one", "two", "gdstk")]
    export_gdsfactory(dev, pdk, files[0])
    export_gdsfactory(load_device(path), pdk, files[1])
    LayoutIO().export_gds(dev, pdk, files[2])
    assert files[0].read_bytes() == files[1].read_bytes()
    got, default = (_checked(f, dev, pdk) for f in (files[0], files[2]))
    assert got.edges == default.edges
    assert {c: p.type for c, p in got.components.items()} == {
        c: p.type for c, p in default.components.items()
    }
    design = dev.realize(0).known()
    for cid, comp in got.components.items():
        if comp.type == "waveguide":
            assert abs(comp.geometry["length"] - design.resolve(f"{cid}.length").value_si) < 2e-9
    assert conflicts(files[0], pdk.design_rules().min_gap_m * 1e6) == []


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_spec_23_6_any_topology_can_be_drawn(gf: Any, tmp_path: Path, pdk: PDKAdapter, seed: int) -> None:
    dev, f = shuffled(seed, tmp_path), tmp_path / "chip.gds"
    export_gdsfactory(dev, pdk, f)
    _checked(f, dev, pdk)
    assert conflicts(f, pdk.design_rules().min_gap_m * 1e6) == []


@pytest.mark.parametrize("radius", [1.0, 5.0, 20.0, 200.0, 500.0, 5000.0])
def test_spec_23_6_any_bend_radius_can_be_drawn(gf: Any, tmp_path: Path, radius: float) -> None:
    pdk = process(tmp_path, min_radius(radius))
    for device in ("p1_single_qubit", "p1_lab_bench") if radius <= 500 else ("p1_single_qubit",):
        dev, f = load_device(device_path(device)), tmp_path / f"{device}.gds"
        export_gdsfactory(dev, pdk, f)
        _checked(f, dev, pdk)
        assert conflicts(f, pdk.design_rules().min_gap_m * 1e6) == []


# ------------------------------------------------------------------------------ the component and its process
@pytest.mark.parametrize("path", CHIPS, ids=name)
def test_spec_23_6_gdsfactory_sees_the_same_netlist(gf: Any, pdk: PDKAdapter, path: Path) -> None:
    """gdsfactory 由埠的位置、方向與寬度自行找出的連線與 QHDL 相同 / the connections that gdsfactory itself finds from the
    positions, directions and widths of the ports are those of the QHDL."""
    dev = load_device(path)
    chip = gdsfactory_component(dev, pdk)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # 沒有接線的輸入埠 / inputs that nothing is connected to
        netlist = chip.get_netlist()
    joined: dict[str, str] = {}
    for net in netlist["nets"]:
        joined |= {net["p1"]: net["p2"], net["p2"]: net["p1"]}
    facets = {v: k.removeprefix("io:") for k, v in netlist["ports"].items() if k.startswith("io:")}
    inside, outside = wiring(dev)
    edges = set()
    for inst in netlist["instances"]:
        if inst.startswith("route_"):
            a, b = (joined.get(f"{inst},{o}", "").replace(",", ".") for o in ("o1", "o2"))
            if a and b:
                edges.add((min(a, b), max(a, b)))
            else:  # 端面 / a facet
                (facet,) = (facets[f"{inst},{o}"] for o in ("o1", "o2") if f"{inst},{o}" in facets)
                assert facet in (a, b)
    assert edges == inside
    assert set(facets.values()) == outside


def test_spec_23_6_ports_and_metadata(gf: Any, tmp_path: Path, pdk: PDKAdapter) -> None:
    dev = load_device(device_path("p1_single_qubit"))
    chip = gdsfactory_component(dev, pdk)
    f = tmp_path / "chip.gds"
    chip.write_gds(f)
    layout = LayoutIO().import_gds(f, pdk)
    ports = {p.name: p for p in chip.ports}
    heaters = layout.components["mzi_q0"].heaters
    assert sorted(ports) == sorted(
        [*(f"io:{p}" for p in layout.facets), *(f"mzi_q0.e{n}" for n in (1, 2, 3, 4))]
    )
    for n, (x0, y0, x1, y1) in enumerate(heaters):
        left, right = ports[f"mzi_q0.e{2 * n + 1}"], ports[f"mzi_q0.e{2 * n + 2}"]
        assert left.center == pytest.approx((x0, (y0 + y1) / 2), abs=2e-3)
        assert right.center == pytest.approx((x1, (y0 + y1) / 2), abs=2e-3)
        assert (left.orientation, right.orientation, left.port_type) == (180, 0, "electrical")
    for port, at in layout.facets.items():
        here = ports[f"io:{port}"]
        assert here.center == pytest.approx(at, abs=2e-3)
        assert here.orientation == (180 if at[0] == 0 else 0)
    routes = {i.name: i.cell for i in chip.insts if i.name.startswith("route_")}
    lengths = sorted(c.info["length"] for c in routes.values())
    assert lengths == pytest.approx(sorted(r.length_m * 1e6 for r in layout.routes), rel=1e-5)
    assert {(c.info["from"], c.info["to"]) for c in routes.values()} >= {("rail0.out", "mzi_q0.in0")}


def test_spec_23_6_bends_start_and_end_without_a_jump_in_curvature(gf: Any, pdk: PDKAdapter) -> None:
    """Euler 彎的曲率由零漸增；圓弧彎一開始就是最大曲率 / the curvature of an Euler bend grows from zero; an arc starts at its
    largest."""
    from qcsope.integration.gdsfactory_layout import _active, _euler_bends

    corners = [(0.0, 0.0), (500.0, 0.0), (500.0, -500.0), (1000.0, -500.0)]
    with _active(gdsfactory_pdk(pdk)):
        euler = _euler_bends(50.0).draw(corners)
        jog = _euler_bends(50.0).draw([(0.0, 0.0), (500.0, 0.0), (500.0, 30.0), (1000.0, 30.0)])

    def curvature(points: list[tuple[float, float]]) -> np.ndarray:
        p = np.asarray(points)[1:-1]
        d = np.diff(p, axis=0)
        turn = np.diff(np.unwrap(np.arctan2(d[:, 1], d[:, 0])))
        step = np.linalg.norm(d, axis=1)
        return np.abs(turn) / ((step[1:] + step[:-1]) / 2)

    for line in (euler, jog):
        k = curvature(line)
        assert k[0] < 0.25 / 50.0
        assert 0.97 / 50.0 < k.max() < 1.001 / 50.0
        assert line[0] == (0.0, 0.0)
        assert line[-1] == pytest.approx((1000.0, line[-1][1]))
    assert curvature(arc_bends(50.0).draw(corners))[0] > 0.99 / 50.0


def test_spec_23_6_the_process_becomes_a_gdsfactory_pdk(gf: Any, tmp_path: Path, pdk: PDKAdapter) -> None:
    kit = gdsfactory_pdk(pdk)
    assert (kit.name, kit.version) == (pdk.name, pdk.version)
    assert {x.name: (x.layer, x.datatype) for x in kit.layers} == {
        "core": (1, 0), "heater": (10, 0), "metal": (11, 0), "electrode": (12, 0), "label": (100, 0),
        "chip": (99, 0),
    }  # fmt: skip
    core = kit.layer_stack.layers["core"]
    assert (core.thickness, core.zmin, core.material) == (pytest.approx(0.3), pytest.approx(0.0), "Si3N4")
    strip = kit.cross_sections["strip"]()
    assert (strip.width, strip.radius) == (pytest.approx(0.7), pytest.approx(50.0))
    # Python 已占用的圖層名稱加上底線 / layer names that Python uses itself get an underscore
    odd = process(tmp_path, lambda doc: _layer(doc, "metal").update(name="layout"))
    assert (11, 0) in {(x.layer, x.datatype) for x in gdsfactory_pdk(odd).layers}
    assert "layout_" in {x.name for x in gdsfactory_pdk(odd).layers}


def test_spec_23_6_the_active_process_stays(gf: Any, tmp_path: Path, pdk: PDKAdapter) -> None:
    """使用者正在用別的 PDK 時，匯出不受影響，之後也沿用原來的 PDK / while the user works with another PDK, the export does not
    depend on it and leaves it active."""
    dev = load_device(device_path("p1_single_qubit"))
    export_gdsfactory(dev, pdk, tmp_path / "a.gds")
    mine = gf.Pdk(name="mine", layers=gdsfactory_pdk(pdk).layers, bend_points_distance=5.0)
    mine.activate(force=True)
    export_gdsfactory(dev, pdk, tmp_path / "b.gds")
    assert gf.get_active_pdk() is mine
    assert (tmp_path / "a.gds").read_bytes() == (tmp_path / "b.gds").read_bytes()
    # 出錯時也一樣：這個製程沒有加熱器的圖層編號 / after an error as well: this process has no number for the heater layer
    odd = process(tmp_path, lambda doc: _layer(doc, "heater").pop("gds"))
    with pytest.raises(HardwareError, match="HW-E007"):
        gdsfactory_component(dev, odd)
    assert gf.get_active_pdk() is mine


def test_spec_23_6_parts_known_by_their_file_are_black_boxes(
    gf: Any, tmp_path: Path, pdk: PDKAdapter
) -> None:
    pytest.importorskip("skrf")
    dev, f = p1_from_files(tmp_path)[1], tmp_path / "chip.gds"
    export_gdsfactory(dev, pdk, f)
    _checked(f, dev, pdk)
    top = next(c for c in gdstk.read_gds(f).cells if c.name.startswith("top$"))
    assert any("BLACK BOX rail1" in label.text for label in top.labels)
    assert any("NOT FOR FABRICATION" in label.text for label in top.labels)


# ------------------------------------------------------------------------------ command line, errors, documentation
def test_spec_23_6_command_line(gf: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    f = tmp_path / "new" / "chip.gds"
    args = ["--device", str(device_path("p1_lab_bench")), "--gds", str(f)]
    assert main(["layout", "export", *args, "--engine", "gdsfactory"]) == 0
    assert "✓" in capsys.readouterr().out
    assert any(c.name.startswith("route$") for c in gdstk.read_gds(f).cells)
    assert main(["layout", "check", *args]) == 0


def test_spec_23_6_documented_example(gf: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """docs/chip-layout.md 的程式範例可以執行 / the code example of docs/chip-layout.md runs."""
    text = (ROOT / "docs" / "chip-layout.md").read_text(encoding="utf-8")
    (code,) = re.findall(r"```python\n(.*?)```", text, re.S)
    monkeypatch.chdir(tmp_path)
    exec(compile(code, "chip-layout.md", "exec"), {})
    lib = gdstk.read_gds(tmp_path / "wafer.gds", unit=1e-6)
    (top,) = (c for c in lib.top_level() if not c.name.startswith("$$$"))
    assert sum(r.cell.name.startswith("straight") for r in top.references) == 4
    _checked(tmp_path / "wafer.gds", load_device(device_path("p1_single_qubit")), load_pdk("qcsope-demo-sin"))


def test_spec_23_6_a_missing_package_is_explained(
    tmp_path: Path, pdk: PDKAdapter, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(sys.modules, "gdsfactory", None)
    with pytest.raises(HardwareError) as exc:
        export_gdsfactory(load_device(device_path("p1_single_qubit")), pdk, tmp_path / "chip.gds")
    assert exc.value.code == "HW-E007"
    for hint in (exc.value.hint_zh, exc.value.hint_en):
        assert 'pip install "qcsope[layout-gdsfactory]"' in hint
        assert "GPL-3.0" in hint
    args = ["--device", str(device_path("p1_single_qubit")), "--gds", str(tmp_path / "chip.gds")]
    assert main(["layout", "export", *args, "--engine", "gdsfactory"]) != 0
    assert main(["layout", "export", *args]) == 0  # 預設引擎不需要它 / the default engine does without it


def test_spec_23_6_no_other_extra_installs_klayout() -> None:
    """KLayout 是 GPL：只有 ``[layout-gdsfactory]`` 會安裝它（spec §23.2）/ KLayout is GPL: only ``[layout-gdsfactory]``
    installs it (spec §23.2)."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    groups = {"core": project["dependencies"], **project["optional-dependencies"]}
    with_klayout = {
        g for g, deps in groups.items() if re.search(r"gdsfactory|kfactory|klayout", " ".join(deps))
    }
    assert with_klayout == {"layout-gdsfactory"}
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    jobs = yaml.safe_load(ci)["jobs"]
    used = {job for job, d in jobs.items() if "gdsfactory" in json.dumps(d)}
    assert used == {"gdsfactory"}
    assert '"QCSOPE_REQUIRE_GDSFACTORY": "1"' in json.dumps(jobs["gdsfactory"])
