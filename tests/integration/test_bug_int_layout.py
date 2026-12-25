"""bug.md INT-04、05、19：版圖走線重疊、元件內部的 LVS、採用繪製尺寸。

bug.md INT-04, 05, 19: overlapping routes, LVS inside components, adopting drawn dimensions.
"""

from __future__ import annotations

import json
import math
import random
from collections.abc import Callable
from itertools import combinations, pairwise
from pathlib import Path
from typing import Any

import pytest

from qcsope.cli import main
from qcsope.experiment.presets import device_path
from qcsope.hardware import Device, load_device
from qcsope.hardware.yamlio import load_file
from qcsope.integration import (
    LayoutIO,
    PDKAdapter,
    check_design_rules,
    check_layout_vs_qhdl,
    load_pdk,
)
from qcsope.integration.layout_io import ON_CHIP_TYPES

gdstk = pytest.importorskip("gdstk")

FOLDER = device_path("p1_small").parent
CORE = (1, 0)
MIN_ANGLE = math.radians(25.0)


def _name(path: Path) -> str:
    return path.name.split(".")[0]


CHIPS = [
    p
    for p in sorted(FOLDER.glob("*.qhdl.yaml"))
    if any(c.type in ON_CHIP_TYPES for c in load_device(p).components.values())
]


@pytest.fixture(scope="module")
def pdk() -> PDKAdapter:
    return load_pdk("qcsope-demo-sin")


def _waveguides(gds: Path) -> list[tuple[str, float, list[Any]]]:
    """GDS 檔中每條波導的多邊形，不經過 LayoutIO / the polygons of every waveguide in a GDS file, read
    without LayoutIO: (owner, width, polygons)."""
    lib = gdstk.read_gds(gds, unit=1e-6)
    top = next(c for c in lib.cells if c.name.startswith("top$"))
    out = [(f"route{i}", float(p.widths()[0][0]), p.to_polygons()) for i, p in enumerate(top.paths)]
    for ref in top.references:
        polys = [g for g in ref.get_polygons() if (g.layer, g.datatype) == CORE]
        # 同一元件的兩軌故意靠近，不比對 / the two rails of a component are close on purpose
        if polys:
            out.append((ref.cell.name, 0.7, polys))
    return out


def _conflicts(gds: Path, gap: float) -> list[tuple[str, str, float]]:
    """以 gdstk 的多邊形布林運算找出不是交叉的接觸，與繞線程式無關 / contacts that are not crossings, by
    gdstk polygon booleans, independent of the router."""
    items = []
    for name, w, polys in _waveguides(gds):
        grown = gdstk.offset(polys, gap / 2, join="miter", use_union=True)
        boxes = [g.bounding_box() for g in grown]
        items.append(
            (
                name,
                w,
                grown,
                min(b[0][0] for b in boxes),
                min(b[0][1] for b in boxes),
                max(b[1][0] for b in boxes),
                max(b[1][1] for b in boxes),
            )
        )
    bad = []
    for a, b in combinations(items, 2):
        if a[3] > b[5] or b[3] > a[5] or a[4] > b[6] or b[4] > a[6]:
            continue
        side = max(a[1], b[1]) + gap
        routes = a[0].startswith("route") and b[0].startswith("route")
        # 交叉：邊長 (w + gap) 的菱形；接在埠上：只有加寬的部分相疊
        # a crossing is a rhombus of side (w + gap); at a port only the added margin overlaps
        most = 1.05 * side * side / math.sin(MIN_ANGLE) if routes else 1.5 * side * gap
        for piece in gdstk.boolean(a[2], b[2], "and"):
            if piece.area() > most:
                bad.append((a[0], b[0], round(piece.area(), 3)))
    return bad


# ------------------------------------------------------------------------------------------- INT-04
@pytest.mark.parametrize("path", CHIPS, ids=_name)
def test_bug_int_04_exported_waveguides_never_overlap(tmp_path: Path, pdk: PDKAdapter, path: Path) -> None:
    dev = load_device(path)
    f = tmp_path / "chip.gds"
    LayoutIO().export_gds(dev, pdk, f)
    assert _conflicts(f, pdk.design_rules().min_gap_m * 1e6) == []
    layout = LayoutIO().import_gds(f, pdk)
    assert layout.problems == ()
    assert check_layout_vs_qhdl(layout, dev) == []
    assert check_design_rules(layout, pdk) == []
    again = tmp_path / "again.gds"
    LayoutIO().export_gds(load_device(path), pdk, again)
    assert again.read_bytes() == f.read_bytes()


def _shuffled(seed: int, folder: Path) -> Device:
    """p1_primitives 的元件，任意重新連線 / the components of p1_primitives, connected at random."""
    data = load_file(device_path("p1_primitives"))
    rng = random.Random(seed)
    data["components"] = [c for c in data["components"] if c["type"] in ON_CHIP_TYPES]
    rng.shuffle(data["components"])
    outs: list[str] = []
    links = []
    for i, c in enumerate(data["components"]):
        c["id"] = f"c{i:02d}"  # 欄內順序依 id / the order inside a column follows the id
        for p in c["ports"]:
            if p.startswith("in") and outs and rng.random() < 0.8:
                links.append({"from": outs.pop(rng.randrange(len(outs))), "to": f"{c['id']}.{p}"})
        outs += [f"{c['id']}.{p}" for p in c["ports"] if p.startswith("out")]
    data["connections"] = links
    data.pop("presets", None)
    f = folder / f"shuffled_{seed}.qhdl.yaml"
    f.write_text(json.dumps(data), encoding="utf-8")
    return load_device(f)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_bug_int_04_any_topology_is_routed_without_overlap(
    tmp_path: Path, pdk: PDKAdapter, seed: int
) -> None:
    dev = _shuffled(seed, tmp_path)
    f = tmp_path / "chip.gds"
    LayoutIO().export_gds(dev, pdk, f)
    assert _conflicts(f, pdk.design_rules().min_gap_m * 1e6) == []
    layout = LayoutIO().import_gds(f, pdk)
    assert check_layout_vs_qhdl(layout, dev) == []
    assert check_design_rules(layout, pdk) == []


Edit = Callable[[dict[str, Any]], None]


def _edited(tmp_path: Path, pdk: PDKAdapter, edit: Edit) -> tuple[Device, Any, list[str], list[str]]:
    """改動 p1_lab_bench 的 GDS 後再檢查 / checks of the p1_lab_bench GDS after an edit."""
    dev = load_device(device_path("p1_lab_bench"))
    f = tmp_path / "chip.gds"
    LayoutIO().export_gds(dev, pdk, f)
    lib = gdstk.read_gds(f, unit=1e-6)
    edit({c.name.partition("$")[2] if "top$" not in c.name else "top": c for c in lib.cells})
    lib.write_gds(f)
    layout = LayoutIO().import_gds(f, pdk)
    lvs = [d.message_en for d in check_layout_vs_qhdl(layout, dev)]
    drc = [f"{d.message_en} {d.location}" for d in check_design_rules(layout, pdk)]
    return dev, layout, lvs, drc


def _add(cell: Any, points: list[tuple[float, float]], width: float = 0.7) -> None:
    cell.add(gdstk.FlexPath(points, width, simple_path=True, layer=CORE[0], datatype=CORE[1]))


def _long_run(cells: dict[str, Any]) -> tuple[float, float, float]:
    """某條走線的一段長水平線 (x0, x1, y) / a long horizontal stretch of a route."""
    for p in cells["top"].paths:
        s = p.spine()
        for (x0, y0), (x1, y1) in pairwise(s):
            if y0 == y1 and abs(x1 - x0) > 60:
                return min(x0, x1), max(x0, x1), y0
    raise AssertionError


@pytest.mark.parametrize(
    ("extra", "said"),
    [
        # 疊在同一條線上 / on the same line
        (lambda x0, x1, y: [(x0 + 10, y), (x1 - 10, y)], "separate waveguides"),
        # 平行，間隙 0.1 µm < 0.2 µm / parallel, 0.1 µm gap < 0.2 µm
        (lambda x0, x1, y: [(x0 + 10, y + 0.8), (x1 - 10, y + 0.8)], "only 0.100 µm apart"),
        # 以小夾角穿過 / crossing at a small angle
        (lambda x0, x1, y: [(x0 + 5, y - 3), (x1 - 5, y + 3)], "run into each other at only"),
        # 端點落在別的波導上 / ending on the other waveguide
        (lambda x0, x1, y: [((x0 + x1) / 2, y - 30), ((x0 + x1) / 2, y)], "one ends on the other"),
    ],
)
def test_bug_int_04_design_rules_report_shorted_waveguides(
    tmp_path: Path, pdk: PDKAdapter, extra: Callable[..., list[tuple[float, float]]], said: str
) -> None:
    def edit(cells: dict[str, Any]) -> None:
        _add(cells["top"], extra(*_long_run(cells)))

    _, _, _, drc = _edited(tmp_path, pdk, edit)
    assert any(said in d for d in drc), drc
    assert all("route[" in d for d in drc)


def test_bug_int_04_a_proper_crossing_is_allowed_except_through_a_component(
    tmp_path: Path, pdk: PDKAdapter
) -> None:
    def cross(cells: dict[str, Any]) -> None:
        x0, x1, y = _long_run(cells)
        mid = (x0 + x1) / 2
        _add(cells["top"], [(mid, y - 8), (mid, y + 8)])

    _, _, lvs, drc = _edited(tmp_path, pdk, cross)
    assert drc == []
    assert lvs == ["a waveguide end touches no port"] * 2

    def through(cells: dict[str, Any]) -> None:
        ref = next(r for r in cells["top"].references if r.cell.name.endswith("$mzi_a"))
        x, y = ref.origin
        _add(cells["top"], [(x + 150, y - 60), (x + 150, y + 60)])

    _, _, _, drc = _edited(tmp_path, pdk, through)
    assert len(drc) == 2  # 上下兩軌 / both rails
    assert all("through the inside of a component" in d and "mzi_a" in d for d in drc)


# ------------------------------------------------------------------------------------------- INT-05
def _cut(cell: Any) -> None:
    p = cell.paths[0]
    (x0, y0), (x1, y1) = p.spine()[0], p.spine()[-1]
    cell.remove(p)
    _add(cell, [(x0, y0), (x0 + 0.4 * (x1 - x0), y0)])
    _add(cell, [(x0 + 0.6 * (x1 - x0), y1), (x1, y1)])


def _scale(cells: dict[str, Any]) -> None:
    next(r for r in cells["top"].references if r.cell.name.endswith("$dc_e1")).magnification = 2.0


def _move_heater(cell: Any) -> None:
    cell.polygons[0].translate(0.0, 40.0)


@pytest.mark.parametrize(
    ("edit", "said"),
    [
        (lambda c: _cut(c["wg_e"]), "no continuous waveguide joins wg_e.in and wg_e.out"),
        (lambda c: c["wg_e"].remove(*c["wg_e"].paths), "no continuous waveguide joins wg_e.in and wg_e.out"),
        (
            lambda c: c["dc_h"].remove(c["dc_h"].paths[0]),
            "no continuous waveguide joins dc_h.in0 and dc_h.out0",
        ),
        (
            lambda c: c["mzi_a"].remove(*c["mzi_a"].paths),
            "no continuous waveguide joins mzi_a.in1 and mzi_a.out1",
        ),
        (lambda c: c["mzi_a"].remove(*c["mzi_a"].polygons), "mzi_a has 0 of its 2 heater(s)"),
        (lambda c: _move_heater(c["mzi_a"]), "a heater of mzi_a is not on a waveguide"),
        (lambda c: c["mzi_a"].polygons[0].scale(0.5), "mzi_a.control."),
        (
            lambda c: c["eo_e"].remove(*c["eo_e"].paths),
            "no continuous waveguide joins eo_e.in and eo_e.out",
        ),
        (lambda c: c["eo_e"].remove(c["eo_e"].polygons[0]), "eo_e has 1 of its 2 electrode(s)"),
        (_scale, "component 'dc_e1' is placed scaled by 2"),
        (lambda c: _add(c["wg_e"], [(10.0, 30.0), (90.0, 30.0)]), "wg_e contains 1 extra waveguide"),
        (
            lambda c: c["top"].add(gdstk.Reference(c["mzi_a"], (0.0, 9000.0))),
            "component 'mzi_a' is placed more than once",
        ),
        (
            lambda c: c["top"].add(gdstk.rectangle((0, 0), (500, 1), layer=1, datatype=0)),
            "polygon(s) on the waveguide layer cannot be interpreted",
        ),
    ],
)
def test_bug_int_05_damaged_components_are_reported(
    tmp_path: Path, pdk: PDKAdapter, edit: Edit, said: str
) -> None:
    _, _, lvs, _ = _edited(tmp_path, pdk, edit)
    assert any(said in d for d in lvs), lvs


def test_bug_int_05_a_waveguide_in_joined_pieces_is_fine(tmp_path: Path, pdk: PDKAdapter) -> None:
    """分成兩段但端點相接、方向相反的波導仍是一條 / two pieces that meet, drawn in opposite directions,
    are one waveguide."""

    def edit(cells: dict[str, Any]) -> None:
        cell = cells["wg_e"]
        p = cell.paths[0]
        (x0, y0), (x1, _) = p.spine()[0], p.spine()[-1]
        cell.remove(p)
        _add(cell, [(x0 + 700.0, y0), (x0, y0)])
        _add(cell, [(x0 + 700.0, y0), (x1, y0)])

    _, _, lvs, drc = _edited(tmp_path, pdk, edit)
    assert lvs == []
    assert drc == []


# ------------------------------------------------------------------------------------------- INT-19
def test_bug_int_19_dimensions_that_cannot_be_adopted_are_named(
    tmp_path: Path, pdk: PDKAdapter, capsys: pytest.CaptureFixture[str]
) -> None:
    def edit(cells: dict[str, Any]) -> None:
        for p in list(cells["mzi_a"].paths):  # 兩軌各外移 25 nm，間隙 +50 nm / both rails 25 nm outwards
            pts = [(x, y + math.copysign(0.025, y) if abs(y) < 10 else y) for x, y in p.spine()]
            cells["mzi_a"].remove(p)
            _add(cells["mzi_a"], pts)

    dev, layout, lvs, _ = _edited(tmp_path, pdk, edit)
    assert any("mzi_a.coupler_a.gap is drawn as 0.3500 µm" in d for d in lvs)
    gap = next(d for d in check_layout_vs_qhdl(layout, dev) if "coupler_a.gap" in d.message_en)
    assert "template" in gap.hint_en
    assert "--adopt leaves it out" in gap.hint_en
    adopted = tmp_path / "new" / "drawn.json"
    args = ["--device", str(device_path("p1_lab_bench")), "--gds", str(tmp_path / "chip.gds")]
    assert main(["layout", "check", *args, "--adopt", str(adopted)]) == 1
    out = capsys.readouterr().out
    assert "mzi_a.design.arm_length" in json.loads(adopted.read_text(encoding="utf-8"))
    said = out[out.index(str(adopted)) :]
    assert "mzi_a.coupler_a.gap" in said
    assert "mzi_a.coupler_b.gap" in said


# --------------------------------------------------------------------------------------- bug-2.md G-02
def _boxes(cell: Any) -> list[Any]:
    """元件的加熱器或電極，由左到右、由下到上 / the heaters or electrodes, left to right, bottom to top."""
    return sorted(cell.polygons, key=lambda g: tuple(g.bounding_box()[0]))


def _shift(cid: str, dx: float, dy: float, which: slice = slice(None)) -> Edit:
    def edit(cells: dict[str, Any]) -> None:
        for g in _boxes(cells[cid])[which]:
            g.translate(dx, dy)

    return edit


def _external_onto_internal(cells: dict[str, Any]) -> None:
    first, second = _boxes(cells["mzi_a"])
    second.translate(first.bounding_box()[0][0] - second.bounding_box()[0][0], 0.0)


@pytest.mark.parametrize(
    ("edit", "said"),
    [
        (_shift("eo_e", 0.0, 500.0), ["no pair of electrodes runs along both sides of a waveguide of eo_e"]),
        (_shift("eo_e", 0.0, 8.0), ["an electrode of eo_e lies on a waveguide", "no pair of electrodes"]),
        (_shift("eo_e", 6000.0, 0.0, slice(1)), ["no pair of electrodes runs along both sides"]),
        (
            _external_onto_internal,
            [
                "mzi_a.control.internal_phase needs exactly one heater between the couplers; the layout has 2",
                "mzi_a.control.external_phase needs exactly one heater after coupler b; the layout has 0",
            ],
        ),
        (
            _shift("mzi_a", 0.0, -25.0, slice(1)),
            ["the heater of mzi_a.control.internal_phase is on the in1–out1 waveguide"],
        ),
    ],
    ids=["electrodes-away", "electrode-on-guide", "electrodes-apart", "external-on-arm", "other-arm"],
)
def test_r2_g_02_heaters_and_electrodes_must_be_where_they_act(
    tmp_path: Path, pdk: PDKAdapter, edit: Edit, said: list[str]
) -> None:
    _, _, lvs, _ = _edited(tmp_path, pdk, edit)
    assert len(lvs) == len(said), lvs
    for text, found in zip(said, lvs, strict=True):
        assert text in found


@pytest.mark.parametrize(("quarter_turns", "mirrored"), [(1, False), (2, True), (3, False)])
def test_r2_g_02_a_rotated_or_mirrored_component_is_judged_the_same(
    tmp_path: Path, pdk: PDKAdapter, quarter_turns: int, mirrored: bool
) -> None:
    def turn(cells: dict[str, Any]) -> None:
        for ref in cells["top"].references:
            if ref.cell.name.endswith(("$eo_e", "$mzi_a")):
                ref.rotation, ref.x_reflection = quarter_turns * math.pi / 2, mirrored

    _, layout, _, _ = _edited(tmp_path, pdk, turn)
    for cid in ("eo_e", "mzi_a"):
        assert layout.components[cid].problems == ()
    assert layout.components["eo_e"].geometry["length"] == pytest.approx(5e-3, abs=2e-9)

    def turn_and_shift(cells: dict[str, Any]) -> None:
        turn(cells)
        _shift("eo_e", 0.0, 500.0)(cells)

    _, layout, _, _ = _edited(tmp_path, pdk, turn_and_shift)
    assert len(layout.components["eo_e"].problems) == 1


def test_r2_g_02_only_the_length_with_an_electrode_on_either_side_counts(
    tmp_path: Path, pdk: PDKAdapter
) -> None:
    _, layout, _, _ = _edited(tmp_path, pdk, _shift("eo_e", 1000.0, 0.0, slice(1)))
    dev = load_device(
        device_path("p1_lab_bench"), overrides={"eo_e.design.length": {"value": 5000, "unit": "um"}}
    )
    (found,) = check_layout_vs_qhdl(layout, dev)  # 5000 − 1000 µm
    assert "eo_e.length is drawn as 4000.0000 µm; the QHDL says 5000.0000 µm" in found.message_en


def test_r2_g_02_both_arms_of_a_switch_need_their_electrodes(tmp_path: Path, pdk: PDKAdapter) -> None:
    dev, f = load_device(device_path("p2_fbqc_small")), tmp_path / "chip.gds"
    LayoutIO().export_gds(
        dev, pdk, f
    )  # 未改動時沒有差異：INT-04 的測試 / unedited there is no finding: INT-04's test
    lib = gdstk.read_gds(f, unit=1e-6)
    cell = next(c for c in lib.cells if c.name.startswith("eo_switch$"))
    _boxes(cell)[-1].translate(0.0, 300.0)  # 上臂外側的電極 / the electrode outside the upper arm
    lib.write_gds(f)
    (found,) = check_layout_vs_qhdl(LayoutIO().import_gds(f, pdk), dev)
    assert "no pair of electrodes runs along both sides" in found.message_en


def test_r2_g_02_each_heater_is_drawn_with_its_own_length(tmp_path: Path, pdk: PDKAdapter) -> None:
    data = load_file(device_path("p1_calibration_bench"))
    mzi = next(c for c in data["components"] if c["id"] == "mzi_a")
    shorter = {**data["templates"][mzi["design"]["control"]["external_phase"]["ref"]]}
    shorter["length"] = {"value": 120, "unit": "um"}
    data["templates"]["ps_short"] = shorter
    mzi["design"]["control"]["external_phase"]["ref"] = "ps_short"
    f = tmp_path / "bench.qhdl.yaml"
    f.write_text(json.dumps(data), encoding="utf-8")
    dev = load_device(f)
    LayoutIO().export_gds(dev, pdk, tmp_path / "chip.gds")
    layout = LayoutIO().import_gds(tmp_path / "chip.gds", pdk)
    geometry = layout.components["mzi_a"].geometry
    assert geometry["control.internal_phase.length"] == pytest.approx(200e-6, abs=2e-9)
    assert geometry["control.external_phase.length"] == pytest.approx(120e-6, abs=2e-9)
    assert check_layout_vs_qhdl(layout, dev) == []
