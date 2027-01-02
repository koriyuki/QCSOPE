"""彎曲半徑：檢查不誤報、不漏報，自動版圖符合任何製程的半徑（spec §12.6.3、§23.6 PR-8）。

Bend radii: the check gives neither false alarms nor misses, and the automatic layout keeps the radius of any process
(spec §12.6.3, §23.6 PR-8).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from layout_helpers import CORE, conflicts, min_radius, process, wiring

from qcsope.experiment.presets import device_path
from qcsope.hardware import load_device
from qcsope.integration import LayoutIO, check_design_rules, check_layout_vs_qhdl, load_pdk
from qcsope.integration.layout_io import _bend_radius

gdstk = pytest.importorskip("gdstk")
Point = tuple[float, float]
RULES = (1.0, 5.0, 20.0, 50.0, 200.0, 1000.0)


def _bend(
    radius: float, angle: float, step: float, leg: float, turn: float, grid: float, tangent: bool
) -> list[Point]:
    """兩端接直線的圓弧，畫成折線並捨入到格點；``tangent`` 時頂點是切線的交點，否則在弧上
    An arc between two straight legs, as a polyline rounded to the grid; its vertices are intersections of tangents
    when ``tangent``, else they lie on the arc."""
    t = np.linspace(0.0, angle, max(1, math.ceil(angle / step)) + 1)
    end = radius * np.array([math.sin(angle), 1.0 - math.cos(angle)])
    if tangent:
        mid, r = (t[1:] + t[:-1]) / 2, radius / math.cos((t[1] - t[0]) / 2)
        arc = np.vstack([[0.0, 0.0], np.c_[r * np.sin(mid), radius - r * np.cos(mid)], end])
    else:
        arc = np.c_[radius * np.sin(t), radius * (1.0 - np.cos(t))]
    points = np.vstack([[-leg, 0.0], arc, end + leg * np.array([math.cos(angle), math.sin(angle)])])
    c, s = math.cos(turn), math.sin(turn)
    return [(float(x), float(y)) for x, y in np.round(points @ [[c, s], [-s, c]] / grid) * grid]


@pytest.mark.parametrize("grid", [1e-3, 5e-3])
@pytest.mark.parametrize("rule", RULES)
def test_spec_23_6_a_bend_at_the_limit_is_never_reported(rule: float, grid: float) -> None:
    """半徑不小於規則的彎，只要折線離它不到 0.1 µm，任何角度、方向、取樣與格點都合格 / a bend that keeps the rule passes at
    any angle, direction, sampling and grid, as long as the polyline is within 0.1 µm of it."""
    rng = np.random.default_rng(int(rule))
    for _ in range(150):
        radius = rule * float(rng.choice([1.0, 1.0, 1.3, 4.0]))
        step = min(2 * math.acos(1 - min(0.1 / radius, 1.0)), math.pi / 8) * rng.uniform(0.05, 1.0)
        angle, turn = math.radians(rng.uniform(1, 180)), rng.uniform(0, 2 * math.pi)
        points = _bend(radius, angle, step, float(rng.choice([0.5, 20, 500])), turn, grid, rng.random() < 0.5)
        assert _bend_radius(points, rule, grid) >= 0.999 * rule


@pytest.mark.parametrize("rule", RULES)
def test_spec_23_6_bends_that_are_too_tight_are_reported(rule: float) -> None:
    # 半徑 1 µm 時，1 nm 的格點已占 3 % / at a radius of 1 µm the 1 nm grid alone is worth 3 %
    for share, degrees in ((0.97 if rule > 1 else 0.9, 90.0), (0.9, 45.0), (0.5, 30.0)):
        radius = share * rule
        step = min(math.radians(2.8), 2 * math.acos(1 - 0.02 / radius))
        found = _bend_radius(_bend(radius, math.radians(degrees), step, 50.0, 0.3, 1e-3, False), rule, 1e-3)
        assert 0.99 * radius < found < 0.98 * rule


def test_spec_23_6_corners_between_straight_lines_are_reported() -> None:
    def corner(degrees: float, leg: float = 100.0) -> float:
        a = math.radians(degrees)
        return _bend_radius([(-leg, 0.0), (0.0, 0.0), (leg * math.cos(a), leg * math.sin(a))], 50.0, 1e-3)

    assert all(corner(d) < 30.0 for d in (10.0, 30.0, 90.0, 150.0, 180.0))
    assert corner(90.0, 5000.0) < 1.0  # 直線再長也看得到 / seen however long the straight lines are
    assert corner(2.0) > 50.0  # 離 50 µm 的圓弧不到 0.1 µm / within 0.1 µm of an arc of 50 µm
    assert _bend_radius([(0.0, 0.0), (0.0, 0.0), (10.0, 0.0)], 50.0, 1e-3) == math.inf


def _edited(tmp_path: Path, edit: Any) -> tuple[list[str], list[str]]:
    dev, pdk, f = load_device(device_path("p1_lab_bench")), load_pdk("qcsope-demo-sin"), tmp_path / "chip.gds"
    LayoutIO().export_gds(dev, pdk, f)
    lib = gdstk.read_gds(f, unit=1e-6)
    edit(lib, next(c for c in lib.cells if c.name.startswith("top$")))
    lib.write_gds(f)
    layout = LayoutIO().import_gds(f, pdk)
    return (
        [d.message_en for d in check_layout_vs_qhdl(layout, dev)],
        [d.message_en for d in check_design_rules(layout, pdk)],
    )


def _bent(top: Any) -> Any:
    """最長的有彎走線 / the longest route with bends."""
    return max((p for p in top.paths if len(p.spine()) > 2), key=lambda p: len(p.spine()))


def test_spec_23_6_a_square_corner_in_a_layout_is_reported(tmp_path: Path) -> None:
    def square(_: Any, top: Any) -> None:
        p = _bent(top)
        (x0, y0), (x1, y1) = p.spine()[0], p.spine()[-1]
        mid = float(np.median(p.spine()[:, 0]))
        top.remove(p)
        corners = [(x0, y0), (mid, y0), (mid, y1), (x1, y1)]
        top.add(gdstk.FlexPath(corners, 0.7, simple_path=True, layer=CORE[0], datatype=CORE[1]))

    lvs, drc = _edited(tmp_path, square)
    assert lvs == []
    assert any("bend radius" in d and "too small" in d for d in drc), drc


@pytest.mark.parametrize("polygon", [False, True])
def test_spec_23_6_a_route_may_be_a_cell_of_its_own(tmp_path: Path, polygon: bool) -> None:
    """gdsfactory 的走線各是一個 cell；其中的 path 視為走線，多邊形仍會回報 / gdsfactory puts every route into a cell of
    its own; paths there count as routes, polygons are still reported."""

    def wrap(lib: Any, top: Any) -> None:
        p = _bent(top)
        top.remove(p)
        inner, outer = lib.new_cell("bend_1"), lib.new_cell("route_1")
        inner.add(*(p.to_polygons() if polygon else [p]))
        outer.add(gdstk.Reference(inner))
        top.add(gdstk.Reference(outer))

    lvs, drc = _edited(tmp_path, wrap)
    assert drc == []
    if polygon:
        assert any("cell route_1 on the waveguide layer cannot be interpreted" in d for d in lvs), lvs
        assert any("not connected" in d or "does not reach" in d for d in lvs)
    else:
        assert lvs == []


@pytest.mark.parametrize(
    ("device", "radius"),
    [
        *(("p1_single_qubit", r) for r in (1.0, 5.0, 20.0, 200.0, 500.0, 5000.0)),
        ("p1_postselected_cz", 20.0),
        ("p1_postselected_cz", 500.0),
    ],
)
def test_spec_23_6_the_automatic_layout_fits_any_bend_radius(
    tmp_path: Path, device: str, radius: float
) -> None:
    """耦合器的 S 形彎、折疊的長波導、換道與交叉的夾角都隨製程的半徑調整 / S-bends of couplers, folded long guides, lane
    changes and the angles of crossings follow the radius of the process."""
    dev, f = load_device(device_path(device)), tmp_path / "chip.gds"
    pdk = process(tmp_path, min_radius(radius))
    LayoutIO().export_gds(dev, pdk, f)
    layout = LayoutIO().import_gds(f, pdk)
    assert check_layout_vs_qhdl(layout, dev) == []
    assert check_design_rules(layout, pdk) == []
    assert conflicts(f, pdk.design_rules().min_gap_m * 1e6) == []
    assert (set(layout.edges), set(layout.facets)) == wiring(dev)
