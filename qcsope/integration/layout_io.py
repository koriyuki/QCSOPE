"""晶片版圖的 GDS 匯出、匯入與一致性檢查（spec §12.6.3）。需要選配套件 ``gdstk``。

GDS export, import and consistency checks of the chip layout (spec §12.6.3). Needs the optional package
``gdstk`` (``pip install qcsope[layout]``).

匯出 / export: 晶片上的元件（波導、耦合器、MZI、相移器、EO 元件）各畫成一個 cell，依光路順序分欄擺放，連線畫成
有彎曲半徑的波導；連到晶片外的埠拉到晶片左右端面，以 127 µm 光纖陣列間距排列。不同連線只會交叉，不會重疊
或貼近（每條縱向走線有自己的位置，左右兩側的水平走線彼此錯開）。加熱器與電極只畫元件本身，電性走線不在此產生。
只有 S 參數檔的 ``photonic_subcircuit`` 是黑盒子：只畫出埠，內部不檢查，製作前要換成真正的 cell。
Every on-chip component becomes a cell, placed in columns along the optical path; connections become
waveguides with a proper bend radius, and ports that leave the chip are brought to the left / right facet
at the 127 µm fibre-array pitch. Different connections only ever cross; they never overlap or run into
each other (every vertical run has its own position and the horizontal runs of both sides are staggered).
Heaters and electrodes are drawn; electrical routing is not generated. A ``photonic_subcircuit``, known by its
S-parameter file only, is a black box: its ports are drawn, its inside is not checked, and the real cell has to
take its place before fabrication.

匯入 / import: 連線由「波導端點落在哪個埠上」這個幾何關係重建，不讀任何附帶的連線表；長度、間隙與寬度由多邊形
路徑量得。因此手動修改或斷開的版圖會被 :func:`check_layout_vs_qhdl` 發現；波導之間不該有的重疊與過小的間距由
:func:`check_design_rules` 回報。只讀 GDS 的 path；波導層上無法解讀的圖形會列為問題，不會被忽略。
Connectivity is rebuilt from geometry (which port each waveguide end touches), never from a stored
netlist, and lengths, gaps and widths are measured from the drawn paths, so :func:`check_layout_vs_qhdl`
notices an edited or broken layout; :func:`check_design_rules` reports waveguides that overlap or come too
close. Only GDS paths are read; shapes on the waveguide layer that cannot be interpreted are reported, not
ignored.

命名慣例 / naming: 頂層 cell ``top$<裝置 id>``；元件 cell ``<型別>$<元件 id>``；cell 內以文字標籤標示埠
（``<埠名>``），端面以 ``io:<元件>.<埠>`` 標示。Top cell ``top$<device id>``; component cells
``<type>$<component id>``; ports are text labels inside the cell and facet positions ``io:<component>.<port>``.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np

from qcsope.errors import HardwareError, QHDLError
from qcsope.hardware import Device, Diagnostic
from qcsope.hardware.binding import ORIGIN_STAND_IN
from qcsope.hardware.model import ComponentDecl
from qcsope.integration.pdk import PDKAdapter

__all__ = [
    "ON_CHIP_TYPES",
    "LayoutComponent",
    "LayoutGraph",
    "LayoutIO",
    "LayoutPath",
    "check_design_rules",
    "check_layout_vs_qhdl",
]

ON_CHIP_TYPES = frozenset(
    {
        "waveguide", "directional_coupler", "mzi", "thermo_optic_phase_shifter", "eo_phase_modulator",
        "eo_switch", "photonic_subcircuit",
    }
)  # fmt: skip
LABEL_LAYER = (100, 0)
CHIP_LAYER = (99, 0)
_UM = 1e-6
_PITCH = 25.0  # 兩軌的最小間距（µm）/ smallest rail pitch (µm)
_SBEND = 100.0  # 耦合器 S 形彎的最短長度（µm）/ shortest S-bend of a coupler (µm)
_FACET_PITCH = 127.0  # 光纖陣列間距（µm）/ fibre-array pitch (µm)
_LANE = 20.0  # 走線通道內的最小間距（µm）/ smallest lane pitch in routing channels (µm)
_CLEAR = 5.0  # 不同連線的平行走線至少相隔（µm）/ least distance of parallel runs of different nets (µm)
_SNAP = 0.5  # 擺放格點（µm）/ placement grid (µm)
_ROW_GAP = 60.0
_TOL = 2e-3  # 端點比對容差（µm）/ endpoint tolerance (µm)
_REACH = (
    _PITCH / 2
)  # 電極內緣離中心線更遠時，同樣靠近另一臂 / an electrode edge farther off is as near the other arm
_MIN_CROSSING_DEG = 25.0  # 夾角更小的相交視為短路 / waveguides that meet at a smaller angle are shorted

Point = tuple[float, float]
Box = tuple[float, float, float, float]


def _gdstk() -> Any:
    try:
        import gdstk
    except ImportError as exc:
        raise HardwareError(
            "HW-E007",
            "版圖匯出入需要 gdstk",
            "layout import/export needs gdstk",
            "pip install qcsope[layout]",
            "pip install qcsope[layout]",
        ) from exc
    return gdstk


# ---------------------------------------------------------------------------- layout graph
@dataclass(frozen=True)
class LayoutPath:
    """一條波導的中心線（µm）與寬度 / a waveguide centre line (µm) and its width."""

    points: tuple[Point, ...]
    width: float

    @property
    def length_m(self) -> float:
        return math.fsum(math.dist(a, b) for a, b in zip(self.points, self.points[1:], strict=False)) * _UM


@dataclass(frozen=True)
class LayoutComponent:
    """版圖中的一個元件 / one component of a layout.

    Attributes:
        geometry: 量得的尺寸（QHDL 欄位名 → SI）/ measured dimensions (QHDL field name → SI).
        ports: 埠 → 晶片座標（µm）/ port → chip coordinates (µm).
        paths: 波導中心線（晶片座標）/ waveguide centre lines in chip coordinates.
        heaters: 加熱器外框 (x0, y0, x1, y1)（µm）/ heater boxes.
        electrodes: 電極外框 / electrode boxes.
        problems: 加熱器與電極畫在不起作用的位置 / heaters and electrodes drawn where they do not act.
    """

    id: str
    type: str
    ports: Mapping[str, Point]
    geometry: Mapping[str, float]
    paths: tuple[LayoutPath, ...] = ()
    heaters: tuple[tuple[float, float, float, float], ...] = ()
    electrodes: tuple[tuple[float, float, float, float], ...] = ()
    problems: tuple[Diagnostic, ...] = ()


@dataclass(frozen=True)
class LayoutGraph:
    """由 GDS 重建的元件與連線 / components and connections rebuilt from a GDS file.

    Attributes:
        edges: 相連的兩個埠（無方向，已排序）/ connected port pairs (undirected, sorted).
        facets: 拉到端面的埠 → 端面座標（µm）/ ports brought to a facet → facet position.
        open_ends: 沒有接到任何埠的波導端點（µm）/ waveguide ends touching no port.
        size_um: 晶片外框 / chip outline.
        problems: 檔案中無法解讀或不該出現的部分 / parts of the file that could not be interpreted or do
            not belong there.
    """

    device_id: str
    components: Mapping[str, LayoutComponent]
    edges: frozenset[tuple[str, str]]
    facets: Mapping[str, Point]
    open_ends: tuple[Point, ...]
    routes: tuple[LayoutPath, ...]
    size_um: Point = (0.0, 0.0)
    problems: tuple[Diagnostic, ...] = ()

    def design_overrides(self) -> dict[str, dict[str, Any]]:
        """畫出的實際幾何，可直接作為 ``load_device(overrides=…)`` 寫入 design 層（spec §12.6.3）。
        MZI 的耦合器與加熱器尺寸來自多個元件共用的 template，無法逐一覆寫，因此不在其中。
        As-drawn geometry in the form ``load_device(overrides=…)`` takes, i.e. for the design layer. The
        coupler and heater dimensions of an MZI come from templates which several components share; they
        cannot be overridden one by one and are left out."""
        return {
            f"{c.id}.design.{name}": {"value": v / _UM, "unit": "um"}
            for c in self.components.values()
            for name, v in sorted(c.geometry.items())
            if "." not in name
        }


# ---------------------------------------------------------------------------- drawing
def _sbend(x0: float, y0: float, x1: float, y1: float, n: int = 48) -> list[Point]:
    return [
        (x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * 0.5 * (1.0 - math.cos(math.pi * i / n)))
        for i in range(n + 1)
    ]


def _sbend_length(height: float, radius: float) -> float:
    """:func:`_sbend` 的長度，使最小曲率半徑 2L²/(π²·高度) 不小於 ``radius``（µm）
    The length of :func:`_sbend` for which its smallest radius of curvature, 2L²/(π²·height), is at least ``radius``
    (µm)."""
    return max(_SBEND, math.pi * math.sqrt(radius * max(height, 0.0) / 2.0))


def _rounded(points: Sequence[Point], radius: float) -> list[Point]:
    """把直角折線的轉角換成圓弧 / replace the corners of a Manhattan polyline by arcs."""
    out: list[Point] = [points[0]]
    for a, b, c in zip(points, points[1:], points[2:], strict=False):
        ua, uc = _unit(b, a), _unit(b, c)
        if abs(ua[0] * uc[1] - ua[1] * uc[0]) < 1e-12:
            out.append(b)
            continue
        r = min(radius, math.dist(a, b) / 2 + 1e-9, math.dist(b, c) / 2 + 1e-9) if radius else 0.0
        centre = (b[0] + r * (ua[0] + uc[0]), b[1] + r * (ua[1] + uc[1]))
        t0 = math.atan2(b[1] + r * ua[1] - centre[1], b[0] + r * ua[0] - centre[0])
        t1 = math.atan2(b[1] + r * uc[1] - centre[1], b[0] + r * uc[0] - centre[0])
        d = (t1 - t0 + math.pi) % (2 * math.pi) - math.pi
        n = points_per_corner(radius)
        out += [
            (centre[0] + r * math.cos(t0 + d * i / n), centre[1] + r * math.sin(t0 + d * i / n))
            for i in range(n + 1)
        ]
    out.append(points[-1])
    return out


def points_per_corner(radius: float) -> int:
    """直角彎的折線段數：折線離圓弧不超過 15 nm / the number of pieces of a right-angle bend that keeps the polyline
    within 15 nm of the arc."""
    return math.ceil(32 * max(1.0, math.sqrt(radius / 50.0)))


def _jog(x: float, y0: float, y1: float, radius: float) -> list[Point]:
    """以 ``x`` 為中心、由兩段圓弧組成的高度偏移（|y1 − y0| ≤ 2 × 半徑）
    A height offset centred at ``x`` made of two arcs (|y1 − y0| ≤ 2 radii)."""
    h, up = abs(y1 - y0), math.copysign(1.0, y1 - y0)
    phi = math.acos(max(1.0 - h / (2.0 * radius), -1.0))
    half = radius * math.sin(phi)
    n = max(1, math.ceil(points_per_corner(radius) * phi / (math.pi / 2)))
    arc = [(radius * math.sin(phi * i / n), radius * (1.0 - math.cos(phi * i / n))) for i in range(n + 1)]
    first = [(x - half + dx, y0 + up * dy) for dx, dy in arc]
    return first + [(x + half - dx, y1 - up * dy) for dx, dy in reversed(arc[:-1])]


def _unit(a: Point, b: Point) -> Point:
    d = math.dist(a, b)
    return ((b[0] - a[0]) / d, (b[1] - a[1]) / d)


@dataclass(frozen=True)
class Bends:
    """波導轉彎的畫法 / how the bends of waveguides are drawn.

    Attributes:
        radius: 最小曲率半徑（µm）/ the smallest radius of curvature (µm).
        room: 直角彎在轉角兩側各占的長度（µm）/ length that a right-angle bend takes on either side of its corner
            (µm).
        saved: 直角彎比沿著轉角走短多少（µm）/ how much shorter a right-angle bend is than the way round its corner
            (µm).
        draw: 由折線的各點得到中心線。四點的折線是換道，高度差可以不到兩個 ``room`` / the centre line for the points
            of a polyline; one with four points is a change of lane, which may be lower than two ``room``.
    """

    radius: float
    room: float
    saved: float
    draw: Callable[[Sequence[Point]], list[Point]]

    @property
    def clear(self) -> float:
        """不同連線的水平走線至少相隔多少（µm）。換道的走線由其中一條彎向另一條，相隔夠遠，穿過別條時的夾角才夠大
        （約 30°）。
        How far apart horizontal runs of different connections are at least (µm): a route that changes lanes has then
        turned far enough to cross the others at a proper angle (about 30°)."""
        return math.ceil(max(_CLEAR, 0.15 * self.room) / _SNAP) * _SNAP

    @property
    def rail(self) -> float:
        """元件兩軌波導的中心距離一半（µm）/ half the distance between the two rails of a component (µm)."""
        return max(_PITCH, self.clear) / 2.0


def _arcs(corners: Sequence[Point], radius: float) -> list[Point]:
    if len(corners) == 4 and abs(corners[0][1] - corners[3][1]) < 2 * radius:
        (x0, y0), (lane, _), _, (x1, y1) = corners
        return [(x0, y0), *_jog(lane, y0, y1, radius), (x1, y1)]
    return _rounded(corners, radius)


def arc_bends(radius: float) -> Bends:
    """圓弧彎 / bends made of arcs."""
    return Bends(radius, radius, (2.0 - math.pi / 2) * radius, lambda corners: _arcs(corners, radius))


@dataclass
class _Drawn:
    """一個元件 cell 的圖形（以輸入側為原點，µm）/ the shapes of a component cell (µm)."""

    width: float
    paths: list[tuple[list[Point], float]] = field(default_factory=list)
    heaters: list[tuple[float, float, float, float]] = field(default_factory=list)
    electrodes: list[tuple[float, float, float, float]] = field(default_factory=list)
    ports: dict[str, Point] = field(default_factory=dict)

    def y_range(self) -> tuple[float, float]:
        ys = [y for pts, _ in self.paths for _, y in pts]
        return min(ys), max(ys)


def _coupler_rails(
    x: float, gap: float, length: float, w: float, bends: Bends
) -> tuple[list[Point], list[Point]]:
    """耦合器的上下兩軌：S 形彎靠近、平行段、S 形彎分開 / the two rails of a coupler."""
    h, near = bends.rail, (gap + w) / 2
    fan = _sbend_length(h - near, bends.radius)
    x1, x2, x3 = x + fan, x + fan + length, x + 2 * fan + length
    up = [*_sbend(x, h, x1, near), *_sbend(x2, near, x3, h)]
    return up, [(px, -py) for px, py in up]


_IN_OUT_2X2 = ("in0", "in1", "out0", "out1")


def _black_box(comp: ComponentDecl, w: float, bends: Bends) -> _Drawn:
    """只有 S 參數檔的元件：內部未知，只畫出埠的位置與短波導 / a part known by its S-parameter file only: its inside is
    unknown, so only the ports are drawn, each with a short waveguide."""
    span, stub = 200.0, 20.0
    d = _Drawn(span)
    for kind, x0, x1 in (("optical_in", 0.0, stub), ("optical_out", span, span - stub)):
        names = [p.name for p in comp.ports if p.kind == kind]
        for k, name in enumerate(names):
            y = (len(names) - 1 - 2 * k) * bends.rail
            d.ports[name] = (x0, y)
            d.paths.append(([(min(x0, x1), y), (max(x0, x1), y)], w))
    return d


def _draw(comp: ComponentDecl, dim: Mapping[str, float], bends: Bends) -> _Drawn:
    """畫一個元件；``dim`` 為 µm / draw one component; ``dim`` is in µm."""
    w, h, ctype = dim["width"], bends.rail, comp.type
    if ctype == "photonic_subcircuit":
        return _black_box(comp, w, bends)
    hw = 2.0  # 加熱器寬 / heater width
    if ctype == "waveguide":
        length = dim["length"]
        span = length
        pts: list[Point] = [(0.0, 0.0), (length, 0.0)]
        folded = max(1000.0, 8 * bends.room)
        deep = (length - folded + 4.0 * bends.saved) / 2.0
        if length > 3000.0 and deep >= 2 * bends.room:
            # 長波導折成一個 U 形：長度 = 跨距 + 2 × 深度 − 四個彎省下的長度 / fold long guides into a U
            span = folded
            a, b = span / 4, 3 * span / 4
            pts = bends.draw([(0.0, 0.0), (a, 0.0), (a, deep), (b, deep), (b, 0.0), (span, 0.0)])
        d = _Drawn(span, [(pts, w)])
        d.ports = {"in": (0.0, 0.0), "out": (span, 0.0)}
        return d
    if ctype == "directional_coupler":
        up, lo = _coupler_rails(0.0, dim["gap"], dim["length"], w, bends)
        span = up[-1][0]
        return _Drawn(span, [(up, w), (lo, w)], ports=_ports_2x2(span, h))
    if ctype == "mzi":
        up, lo = _coupler_rails(0.0, dim["coupler_a.gap"], dim["coupler_a.length"], w, bends)
        x, arm = up[-1][0], dim["arm_length"]
        ps_int, ps_ext = dim["internal_heater"], dim["external_heater"]
        up2, lo2 = _coupler_rails(x + arm, dim["coupler_b.gap"], dim["coupler_b.length"], w, bends)
        x2 = up2[-1][0]
        span = x2 + ps_ext + 40.0
        d = _Drawn(span, [([*up, *up2, (span, h)], w), ([*lo, *lo2, (span, -h)], w)])
        inner = min(ps_int, max(arm - 20.0, 1.0))
        mid = x + arm / 2
        d.heaters = [
            (mid - inner / 2, h - hw / 2, mid + inner / 2, h + hw / 2),
            (x2 + 20.0, h - hw / 2, x2 + 20.0 + ps_ext, h + hw / 2),
        ]
        d.ports = _ports_2x2(span, h)
        return d
    if ctype == "eo_switch":  # 內部以兩個耦合器與兩臂電極示意 / drawn as an MZI with arm electrodes
        up, lo = _coupler_rails(0.0, dim["gap"], dim["coupler_length"], w, bends)
        x, arm = up[-1][0], dim["length"]
        up2, lo2 = _coupler_rails(x + arm, dim["gap"], dim["coupler_length"], w, bends)
        span = up2[-1][0]
        d = _Drawn(span, [([*up, *up2], w), ([*lo, *lo2], w)], ports=_ports_2x2(span, h))
        near, far = h - 9.5, h + 9.5  # 電極內緣離兩臂 9.5 µm / the electrodes end 9.5 µm from the two arms
        d.electrodes = [(x, y0, x + arm, y1) for y0, y1 in ((-near, near), (far, far + 6), (-far - 6, -far))]
        return d
    length = dim["length"]
    span = length + 40.0
    d = _Drawn(span, [([(0.0, 0.0), (span, 0.0)], w)], ports={"in": (0.0, 0.0), "out": (span, 0.0)})
    box = (20.0, -hw / 2, 20.0 + length, hw / 2)
    if ctype == "thermo_optic_phase_shifter":
        d.heaters = [box]
    else:
        d.electrodes = [(20.0, y - 4.0, 20.0 + length, y + 4.0) for y in (8.0, -8.0)]
    return d


def _ports_2x2(span: float, h: float) -> dict[str, Point]:
    return {"in0": (0.0, h), "in1": (0.0, -h), "out0": (span, h), "out1": (span, -h)}


def _dimensions(device: Device, cid: str, pdk: PDKAdapter) -> dict[str, float]:
    """繪圖所需的尺寸（µm），取自 design 層；沒寫的由 PDK 補 / dimensions in µm from the design layer,
    completed by the PDK."""
    rd = device.realize(0).known()
    comp = device.components[cid]

    def get(path: str, default: float | None = None) -> float:
        try:
            return rd.resolve(f"{cid}.{path}").value_si / _UM
        except QHDLError:
            if default is None:
                raise
            return default

    width = get("width", get("waveguide.width", get("cross_section.width", waveguide_width_um(pdk))))
    dim = {"width": width}
    t = comp.type
    if t in ("waveguide", "thermo_optic_phase_shifter"):
        dim["length"] = get("length")
    elif t == "directional_coupler":
        dim.update(gap=get("gap"), length=get("length"))
    elif t == "mzi":
        for k in ("coupler_a.gap", "coupler_a.length", "coupler_b.gap", "coupler_b.length", "arm_length"):
            dim[k] = get(k)
        for which in ("internal", "external"):
            dim[f"{which}_heater"] = get(f"control.{which}_phase.length", 200.0)
    elif t == "eo_phase_modulator":
        dim["length"] = get("length", 5000.0)  # 薄膜 LiNbO₃ 的常見電極長度 / a typical TFLN electrode
    else:
        dim.update(gap=0.3, coupler_length=27.78, length=5000.0)
    return dim


def _levels(ids: Sequence[str], edges: Iterable[tuple[str, str]]) -> dict[str, int]:
    """由光路拓樸決定欄位（最長路徑）/ column of each component by longest path."""
    succ: dict[str, set[str]] = {i: set() for i in ids}
    indeg = dict.fromkeys(ids, 0)
    for a, b in edges:
        if b not in succ[a]:
            succ[a].add(b)
            indeg[b] += 1
    level = dict.fromkeys(ids, 0)
    ready = [i for i in ids if indeg[i] == 0]
    while ready:
        i = ready.pop(0)
        for j in sorted(succ[i]):
            level[j] = max(level[j], level[i] + 1)
            indeg[j] -= 1
            if indeg[j] == 0:
                ready.append(j)
    return level


@dataclass(frozen=True)
class ChipPlan:
    """晶片上要畫的東西，與寫檔的套件無關（µm）/ what is to be drawn on a chip, independent of the package that writes
    the file (µm).

    Attributes:
        drawn: 元件 id → 它的圖形 / component id → its shapes.
        plan: 擺放與走線 / placement and routes.
        bends: 走線轉彎的畫法 / how the bends of the routes are drawn.
        width: 走線的寬度 / width of the routes.
        notes: 給讀版圖的人看的文字與位置 / text for whoever reads the layout, with its position.
    """

    drawn: Mapping[str, _Drawn]
    plan: _Plan
    bends: Bends
    width: float
    notes: tuple[tuple[str, Point], ...]


def plan_chip(device: Device, pdk: PDKAdapter, bends: Bends) -> ChipPlan:
    """畫出每個晶片元件，並決定位置與走線 / draw every on-chip component and decide on places and routes.

    Raises:
        HardwareError: HW-E007，裝置沒有晶片元件 / the device has no on-chip parts.
    """
    ids = [c for c in sorted(device.components) if device.components[c].type in ON_CHIP_TYPES]
    if not ids:
        raise HardwareError(
            "HW-E007",
            f"裝置 {device.id} 沒有晶片上的元件",
            f"device {device.id} has no on-chip parts",
            f"只有晶片上的型別畫得出來：{', '.join(sorted(ON_CHIP_TYPES))}；換一個含這些元件的裝置",
            f"only on-chip types are drawn: {', '.join(sorted(ON_CHIP_TYPES))}; pick a device that has "
            "some of them",
        )
    drawn = {c: _draw(device.components[c], _dimensions(device, c, pdk), bends) for c in ids}
    plan = _Plan(device, ids, drawn, bends)
    notes = [
        (
            f"BLACK BOX {c} - REPLACE WITH THE CELL THAT ITS S-PARAMETERS DESCRIBE",
            (plan.origin[c][0] + drawn[c].width / 2, plan.origin[c][1]),
        )
        for c in ids
        if device.components[c].type == "photonic_subcircuit"
    ]
    if pdk.origin == ORIGIN_STAND_IN:
        x0, y0 = plan.outline[0]
        notes.append(("STAND-IN PDK - NOT FOR FABRICATION", (x0 + 50.0, y0 + 30.0)))
    width = min(d.paths[0][1] for d in drawn.values())
    return ChipPlan(drawn, plan, bends, width, tuple(notes))


def waveguide_width_um(pdk: PDKAdapter) -> float:
    """製程的波導寬度；沒寫時為 0.5 µm / the waveguide width of the process, 0.5 µm when it gives none."""
    cell = pdk.cell_models().get("waveguide")
    return cell.si("width") / _UM if cell is not None and "width" in cell.params else 0.5


def bend_radius_um(pdk: PDKAdapter) -> float:
    """製程的最小彎曲半徑，至少 1 µm / the smallest bend radius of the process, at least 1 µm."""
    return max(pdk.design_rules().min_bend_radius_m / _UM, 1.0)


class LayoutIO:
    """GDS 匯出與匯入（spec §12.6.3）/ GDS export and import (spec §12.6.3)."""

    def export_gds(self, device: Device, pdk: PDKAdapter, path: str | Path) -> None:
        """把裝置晶片上的部分畫成 GDS / draw the on-chip part of a device as GDS.

        Raises:
            HardwareError: HW-E007，裝置沒有晶片元件、PDK 沒有所需的圖層，或缺少 gdstk。
        """
        gdstk = _gdstk()
        chip = plan_chip(device, pdk, arc_bends(bend_radius_um(pdk)))
        plan = chip.plan
        layers = {r: _gds_layer(pdk, r) for r in ("core", "heater", "electrode")}
        grid = min(pdk.design_rules().grid_m, 1e-9)
        lib = gdstk.Library(f"qcsope_{device.id}", unit=1e-6, precision=grid)
        top = lib.new_cell(f"top${device.id}")
        for c, d in chip.drawn.items():
            cell = lib.new_cell(f"{device.components[c].type}${c}")
            for pts, w in d.paths:
                cell.add(_path(gdstk, pts, w, layers["core"]))
            for role, boxes in (("heater", d.heaters), ("electrode", d.electrodes)):
                for x0, y0, x1, y1 in boxes:
                    ly, dt = _need(layers[role], role)
                    cell.add(gdstk.rectangle((x0, y0), (x1, y1), layer=ly, datatype=dt))
            for name, pos in d.ports.items():
                cell.add(gdstk.Label(name, pos, layer=LABEL_LAYER[0], texttype=LABEL_LAYER[1]))
            top.add(gdstk.Reference(cell, plan.origin[c]))
        for route in plan.routes:
            top.add(_path(gdstk, chip.bends.draw(route.corners), chip.width, layers["core"]))
        for name, pos in plan.facets.items():
            top.add(gdstk.Label(f"io:{name}", pos, layer=LABEL_LAYER[0], texttype=LABEL_LAYER[1]))
        (x0, y0), (x1, y1) = plan.outline
        top.add(gdstk.rectangle((x0, y0), (x1, y1), layer=CHIP_LAYER[0], datatype=CHIP_LAYER[1]))
        for text, pos in chip.notes:
            top.add(gdstk.Label(text, pos, layer=LABEL_LAYER[0], texttype=1))
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        # 固定時間戳，讓相同輸入產生相同檔案 / fixed timestamp: same input, same file
        import datetime as _dt

        lib.write_gds(p, timestamp=_dt.datetime(2000, 1, 1))

    def draw(self, device: Device, pdk: PDKAdapter) -> LayoutGraph | None:
        """不經檔案直接產生自動版圖（3D 畫面用）；沒有晶片元件時為 None / the automatic layout without a
        file, for the 3D view; None when the device has no on-chip parts."""
        if not any(c.type in ON_CHIP_TYPES for c in device.components.values()):
            return None
        chip = plan_chip(device, pdk, arc_bends(bend_radius_um(pdk)))
        plan = chip.plan
        (x0, y0), (x1, y1) = plan.outline

        def box(b: tuple[float, float, float, float], o: Point) -> tuple[float, float, float, float]:
            return (b[0] + o[0] - x0, b[1] + o[1] - y0, b[2] + o[0] - x0, b[3] + o[1] - y0)

        comps = {}
        for c, d in chip.drawn.items():
            o = plan.origin[c]
            at = (o[0] - x0, o[1] - y0)
            comps[c] = LayoutComponent(
                c,
                device.components[c].type,
                {n: (p[0] + at[0], p[1] + at[1]) for n, p in d.ports.items()},
                {},
                tuple(LayoutPath(tuple((x + at[0], y + at[1]) for x, y in pts), w) for pts, w in d.paths),
                tuple(box(b, o) for b in d.heaters),
                tuple(box(b, o) for b in d.electrodes),
            )
        lines = [chip.bends.draw(r.corners) for r in plan.routes]
        routes = tuple(LayoutPath(tuple((x - x0, y - y0) for x, y in line), chip.width) for line in lines)
        facets = {n: (p[0] - x0, p[1] - y0) for n, p in plan.facets.items()}
        return LayoutGraph(device.id, comps, frozenset(), facets, (), routes, (x1 - x0, y1 - y0))

    def import_gds(self, path: str | Path, pdk: PDKAdapter) -> LayoutGraph:
        """由 GDS 重建元件、連線與尺寸 / rebuild components, connections and dimensions from a GDS file.

        Raises:
            HardwareError: HW-E007，檔案無法讀取或沒有 ``top$…`` cell / unreadable, or no ``top$…`` cell.
        """
        gdstk = _gdstk()
        if not Path(path).is_file():
            raise HardwareError(
                "HW-E007",
                f"找不到 {path}",
                f"{path} not found",
                "改正路徑，或先以 qcsope layout export --gds 產生這個檔案",
                "correct the path, or make the file with qcsope layout export --gds first",
            )
        try:
            lib = gdstk.read_gds(Path(path), unit=1e-6)
        except (OSError, RuntimeError) as exc:
            raise HardwareError(
                "HW-E007",
                f"無法讀取 {path}：{exc}",
                f"cannot read {path}: {exc}",
                "檔案必須是 GDSII（不是 OASIS 或 DXF）；由版圖軟體重新匯出",
                "the file has to be GDSII, not OASIS or DXF; export it again from the layout editor",
            ) from exc
        tops = [c for c in lib.cells if c.name.startswith("top$")]
        if len(tops) != 1:
            raise HardwareError(
                "HW-E007",
                f"{path} 需要恰好一個名為 top$<裝置 id> 的 cell",
                f"{path} needs exactly one cell named top$<device id>",
                "命名慣例見 qcsope.integration.layout_io",
                "see qcsope.integration.layout_io for the naming convention",
            )
        top = tops[0]
        layers = {r: _gds_layer(pdk, r) for r in ("core", "heater", "electrode")}
        comps: dict[str, LayoutComponent] = {}
        problems = _stray_core(top, top.name, layers["core"])
        lines = list(top.paths)
        for ref in top.references:
            ctype, sep, cid = ref.cell.name.partition("$")
            if not sep or ctype not in ON_CHIP_TYPES:
                # 走線也可以各自是一個 cell / a route may be a cell of its own
                lines += ref.get_paths(depth=None, **_spec(layers["core"]))
                if ref.get_polygons(include_paths=False, depth=None, **_spec(layers["core"])):
                    problems.append(_not_read(f"cell {ref.cell.name}", top.name))
                continue
            if ctype != "photonic_subcircuit":  # 內部不比對 / its inside is not compared
                problems += _stray_core(ref.cell, cid, layers["core"])
            if cid in comps or ref.repetition.size > 1:
                problems.append(
                    _diag(
                        f"元件 '{cid}' 在版圖中放了不只一次",
                        f"component '{cid}' is placed more than once",
                        cid,
                        f"只留一個，或把另一個 cell 改名為 {ctype}$<新的元件 id>",
                        f"keep one, or rename the cell of the other to {ctype}$<new component id>",
                    )
                )
            if abs(float(ref.magnification) - 1.0) > 1e-9:
                problems.append(
                    _diag(
                        f"元件 '{cid}' 以 {float(ref.magnification):g} 倍縮放放置",
                        f"component '{cid}' is placed scaled by {float(ref.magnification):g}",
                        cid,
                        "縮放會改變波導寬度與所有尺寸；請以 1 倍放置",
                        "scaling changes the waveguide width and every dimension; place it at scale 1",
                    )
                )
            comps[cid] = _read_component(cid, ctype, ref, layers)
        ports = {f"{c.id}.{n}": p for c in comps.values() for n, p in c.ports.items()}
        facets = {
            lb.text[3:]: (float(lb.origin[0]), float(lb.origin[1]))
            for lb in top.labels
            if lb.text.startswith("io:")
        }
        ends = _Lookup({**ports, **{f"io:{k}": v for k, v in facets.items()}})
        edges, opens, routes = set(), [], []
        seen_facets: dict[str, Point] = {}
        for p in lines:
            if (p.layers[0], p.datatypes[0]) != layers["core"]:
                continue
            pts = _spine(p)
            routes.append(LayoutPath(pts, float(p.widths()[0][0])))
            a, b = ends.at(pts[0]), ends.at(pts[-1])
            opens += [q for q, hit in ((pts[0], a), (pts[-1], b)) if hit is None]
            if a is None or b is None:
                continue
            for x, y in ((a, b), (b, a)):
                if x.startswith("io:") and not y.startswith("io:"):
                    seen_facets[y] = facets[x[3:]]
            if not a.startswith("io:") and not b.startswith("io:"):
                edges.add((min(a, b), max(a, b)))
        # 直接相接的埠（兩個 cell 緊貼）也算相連 / abutting ports are connected as well
        for name, pos in ports.items():
            other = ends.at(pos, skip=name)
            if other is not None and not other.startswith("io:"):
                edges.add((min(name, other), max(name, other)))
        outline = [g for g in top.polygons if (g.layer, g.datatype) == CHIP_LAYER]
        size = (0.0, 0.0)
        if outline:
            (x0, y0), (x1, y1) = outline[0].bounding_box()
            size = (float(x1 - x0), float(y1 - y0))
        return LayoutGraph(
            top.name[4:],
            comps,
            frozenset(edges),
            seen_facets,
            tuple(opens),
            tuple(routes),
            size,
            tuple(problems),
        )


def _gds_layer(pdk: PDKAdapter, role: str) -> tuple[int, int] | None:
    stack = pdk.layer_stack()
    return stack.role(role).gds if stack.has(role) else None


def _spec(core: tuple[int, int] | None) -> dict[str, int]:
    """gdstk 的圖層篩選 / gdstk layer filter."""
    ly, dt = _need(core, "core")
    return {"layer": ly, "datatype": dt}


def _not_read(what: str, where: str) -> Diagnostic:
    return _diag(
        f"波導層上的 {what} 無法解讀，未納入連線與尺寸檢查",
        f"{what} on the waveguide layer cannot be interpreted; connections and dimensions ignore it",
        where,
        "波導請畫成 path；元件內的波導直接放在元件的 cell 中，不再分子 cell",
        "draw waveguides as paths; those of a component belong directly in its cell, not in a sub-cell",
    )


def _stray_core(cell: Any, where: str, core: tuple[int, int] | None) -> list[Diagnostic]:
    """cell 中不是 path 的波導層圖形 / waveguide-layer shapes of a cell that are not paths."""
    out = []
    n = sum((g.layer, g.datatype) == core for g in cell.polygons)
    if n:
        out.append(_not_read(f"{n} 個多邊形 / polygon(s)", where))
    if where != cell.name and any(r.cell.get_polygons(depth=None, **_spec(core)) for r in cell.references):
        out.append(_not_read("子 cell / sub-cell", where))
    return out


def _need(layer: tuple[int, int] | None, role: str) -> tuple[int, int]:
    if layer is None:
        raise HardwareError(
            "HW-E007",
            f"PDK 的 {role} 層沒有 GDS 圖層編號",
            f"the PDK's {role} layer has no GDS number",
            f"在 PDK 的 layer_stack 為 {role} 層加上 gds: [layer, datatype]",
            f"add gds: [layer, datatype] to the {role} layer in the layer_stack of the PDK",
        )
    return layer


def gds_layer(pdk: PDKAdapter, role: str) -> tuple[int, int]:
    """某一層的 GDS 編號 / the GDS number of a layer.

    Raises:
        HardwareError: HW-E007，PDK 沒有寫它的編號 / the PDK does not give its number.
    """
    return _need(_gds_layer(pdk, role), role)


def _path(gdstk: Any, pts: Sequence[Point], width: float, layer: tuple[int, int] | None) -> Any:
    ly, dt = _need(layer, "core")
    clean = [pts[0]]
    for p in pts[1:]:
        if math.dist(p, clean[-1]) > 1e-6:
            clean.append(p)
    return gdstk.FlexPath(clean, width, simple_path=True, layer=ly, datatype=dt)


def _spine(p: Any) -> tuple[Point, ...]:
    return tuple((float(x), float(y)) for x, y in p.spine())


class _Lookup:
    """以座標查詢埠 / find the port at a coordinate."""

    def __init__(self, points: Mapping[str, Point]) -> None:
        self._grid: dict[tuple[int, int], list[tuple[str, Point]]] = {}
        for name, p in points.items():
            self._grid.setdefault((round(p[0]), round(p[1])), []).append((name, p))

    def at(self, p: Point, skip: str | None = None) -> str | None:
        cx, cy = round(p[0]), round(p[1])
        for dx in (0, -1, 1):
            for dy in (0, -1, 1):
                for name, q in self._grid.get((cx + dx, cy + dy), ()):
                    if name != skip and math.dist(p, q) <= _TOL:
                        return name
        return None


@dataclass(frozen=True)
class _Net:
    """一條連線：由通道 ``k0`` 左側的埠到通道 ``k1`` 右側的埠 / a connection from a port on the left of
    channel ``k0`` to a port on the right of channel ``k1``."""

    src: str
    dst: str
    k0: int
    k1: int


@dataclass(frozen=True)
class _Route:
    """一條走線：兩端的埠（端面為 ``io:<埠>``）與折線的各點 / a route: the ports at its ends (``io:<port>`` at a facet) and
    the points of its polyline."""

    src: str
    dst: str
    corners: tuple[Point, ...]


def _snap(y: float) -> float:
    return math.floor(y / _SNAP) * _SNAP


def _stagger(fixed: Sequence[tuple[int, float]], moving: Sequence[tuple[int, float]], clear: float) -> float:
    """``moving`` 的最小縱向位移，使它與 ``fixed`` 中屬於其他連線的高度至少相隔 ``clear``。
    The smallest vertical shift of ``moving`` that keeps it ``clear`` away from the heights in ``fixed``
    that belong to other nets. Entries are (net, y)."""
    blocked = sorted((yf - ym - clear, yf - ym + clear) for i, yf in fixed for j, ym in moving if i != j)
    lo = hi = 0.0
    for a, b in blocked:  # 往上 / upwards
        if a < hi - 1e-9 and b > hi + 1e-9:
            hi = b
    for a, b in sorted(blocked, key=lambda ab: -ab[1]):  # 往下 / downwards
        if b > lo + 1e-9 and a < lo - 1e-9:
            lo = a
    if any(a < -1e-9 and b > 1e-9 for a, b in blocked):
        return hi if hi <= -lo else lo
    return 0.0


def _lanes(runs: Sequence[tuple[float | None, float | None]], radius: float, pitch: float) -> list[float]:
    """同一通道內各縱向走線的位置（由 0 起算）/ positions of the vertical runs of one channel, from 0.

    每條走線由（左側水平線高度, 右側水平線高度）描述，通往匯流區的一側為 None。a 的左水平線與 b 的右水平線高度
    相近時，a 必須在 b 之前（兩者不重疊），或在 b 之後至少兩個彎曲半徑（兩個彎角不相碰）。
    A run is (height of its left horizontal, height of its right horizontal), None on the side that goes
    to the bus. When the left horizontal of a and the right horizontal of b have similar heights, a comes
    before b (they never share an x), or at least two bend radii after it (the two bends stay apart).
    """
    far = 2.0 * radius
    n = len(runs)
    clash = [
        [
            i != j and left is not None and right is not None and abs(left - right) < far
            for j, (_, right) in enumerate(runs)
        ]
        for i, (left, _) in enumerate(runs)
    ]
    need = [0.0] * n
    before = [sum(clash[j][i] for j in range(n)) for i in range(n)]  # 應排在 i 之前的 / should precede i
    x = [0.0] * n
    todo = list(range(n))
    at = 0.0
    while todo:
        i = min(todo, key=lambda k: (max(need[k], at), before[k], k))
        todo.remove(i)
        x[i] = max(need[i], at)
        at = x[i] + pitch
        for j in todo:
            before[j] -= clash[i][j]
            if clash[j][i]:
                need[j] = max(need[j], x[i] + far)
    return x


class _Plan:
    """元件擺放與走線 / placement and routing.

    不同連線只以足夠大的夾角交叉 / different connections only cross, at a proper angle:
    水平走線的高度由埠決定，每欄整體上下移動，使通道兩側不同連線的埠彼此錯開；縱向走線各有自己的位置
    （:func:`_lanes`）；跨欄的連線在元件下方各有自己的匯流高度。
    Horizontal runs lie at the heights of the ports, and every column is shifted as a whole until the
    ports of different nets on both sides of a channel are staggered; vertical runs have their own
    positions (:func:`_lanes`); connections that skip columns have their own height in the bus below.
    """

    def __init__(self, device: Device, ids: list[str], drawn: Mapping[str, _Drawn], bends: Bends) -> None:
        radius, clear = bends.room, bends.clear
        on = set(ids)
        internal: list[tuple[str, str]] = []
        to_left: list[str] = []
        to_right: list[str] = []
        for link in device.connections:
            a, b = link.src.partition(".")[0], link.dst.partition(".")[0]
            if a in on and b in on:
                internal.append((link.src, link.dst))
            elif b in on and _is_optical(device, link.dst):
                to_left.append(link.dst)
            elif a in on and _is_optical(device, link.src):
                to_right.append(link.src)
        level = _levels(ids, [(a.partition(".")[0], b.partition(".")[0]) for a, b in internal])
        n_col = max(level.values()) + 1
        cols = [[c for c in ids if level[c] == k] for k in range(n_col)]

        def col(port: str) -> int:
            return level[port.partition(".")[0]]

        # 通道 k 在第 k 欄左側；通道 n_col 在最右側 / channel k is left of column k, the last one is rightmost
        nets = [_Net(s, d, col(s) + 1, col(d)) for s, d in internal]
        nets += [_Net(f"io:{d}", d, 0, col(d)) for d in to_left]
        nets += [_Net(s, f"io:{s}", col(s) + 1, n_col) for s in to_right]
        starts = [[(i, n.src) for i, n in enumerate(nets) if n.k0 == k] for k in range(n_col + 1)]
        stops = [[(i, n.dst) for i, n in enumerate(nets) if n.k1 == k] for k in range(n_col + 1)]
        pitch = max(_LANE, 0.5 * radius)
        # 半徑大時，光纖陣列每隔幾根才用一根 / with large radii only every n-th fibre of the array is used
        facet = _FACET_PITCH * math.ceil(clear / _FACET_PITCH)

        # 高度 / heights
        y0: dict[str, float] = {}
        high: dict[str, float] = {}
        y_top = 0.0
        for k, members in enumerate(cols):
            y = 0.0
            for c in members:
                lo, hi = drawn[c].y_range()
                y0[c] = y = _snap(y - hi)
                y += lo - _ROW_GAP - 2 * radius
            here = {f"{c}.{name}": y0[c] + p[1] for c in members for name, p in drawn[c].ports.items()}
            shift = _stagger(
                [(i, high[p]) for i, p in starts[k] if p in high], [(i, here[p]) for i, p in stops[k]], clear
            )
            high.update({name: v + shift for name, v in here.items()})
            for c in members:
                y0[c] += shift
                y_top = min(y_top, y0[c] + drawn[c].y_range()[0])
        for names, pins, k in ((to_left, stops[0], 0), (to_right, starts[n_col], n_col)):
            order = sorted(names, key=lambda n: -high[n])
            mid = _snap(sum(high[n] for n in order) / len(order)) if order else 0.0
            at = {f"io:{n}": mid + ((len(order) - 1) / 2 - i) * facet for i, n in enumerate(order)}
            ends = starts[0] if k == 0 else stops[n_col]
            shift = _stagger([(i, high[p]) for i, p in pins], [(i, at[p]) for i, p in ends], clear)
            high.update({name: v + shift for name, v in at.items()})

        # 縱向走線與橫向位置 / vertical runs and x positions
        lane: dict[tuple[int, int], float] = {}
        width = []
        for k in range(n_col + 1):
            runs: dict[int, tuple[float | None, float | None]] = {}
            for i in sorted({i for i, _ in (*starts[k], *stops[k])}):
                n = nets[i]
                run = (high[n.src] if n.k0 == k else None, high[n.dst] if n.k1 == k else None)
                if (
                    None in run or abs(high[n.src] - high[n.dst]) > 1e-9
                ):  # 直線不需要 / straight ones need none
                    runs[i] = run
            xs = _lanes(list(runs.values()), radius, pitch)
            lane.update({(i, k): v for i, v in zip(runs, xs, strict=True)})
            width.append(4 * radius + pitch + max(xs, default=0.0))
        self.origin: dict[str, Point] = {}
        port: dict[str, Point] = {}
        x = 0.0
        for k in range(n_col + 1):
            for i in {i for i, _ in (*starts[k], *stops[k])}:
                if (i, k) in lane:
                    lane[i, k] += x + 2 * radius + pitch / 2
            if k == n_col:
                break
            x += width[k]
            for c in cols[k]:
                self.origin[c] = (x, y0[c])
                port.update({f"{c}.{n}": (x + p[0], high[f"{c}.{n}"]) for n, p in drawn[c].ports.items()})
            x += max(drawn[c].width for c in cols[k])
        right_edge = x + width[n_col]
        self.facets: dict[str, Point] = {}
        for names, fx in ((to_left, 0.0), (to_right, right_edge)):
            for name in names:
                self.facets[name] = port[f"io:{name}"] = (fx, high[f"io:{name}"])

        bus = min([y_top, *(p[1] for p in self.facets.values())], default=0.0) - 4 * radius
        self.routes: list[_Route] = []
        for i, net in enumerate(nets):
            p, q = port[net.src], port[net.dst]
            corners: tuple[Point, ...]
            if net.k0 != net.k1:
                # 跨欄的連線走晶片下方的匯流通道，不穿過其他元件 / routes that skip columns use a bus below
                # the components instead of running through them
                xa, xb = lane[i, net.k0], lane[i, net.k1]
                corners = (p, (xa, p[1]), (xa, bus), (xb, bus), (xb, q[1]), q)
                bus -= pitch
            elif abs(p[1] - q[1]) < 1e-9:
                corners = (p, q)
            else:
                x = lane[i, net.k0]
                corners = (p, (x, p[1]), (x, q[1]), q)
            self.routes.append(_Route(net.src, net.dst, corners))
        ys = [y for r in self.routes for _, y in r.corners] + [
            o[1] + v for c, o in self.origin.items() for v in drawn[c].y_range()
        ]
        self.outline = ((0.0, min(ys) - 200.0), (right_edge, max(ys) + 200.0))


def _is_optical(device: Device, endpoint: str) -> bool:
    cid, _, pname = endpoint.partition(".")
    port = device.components[cid].port(pname)
    return port is not None and port.kind.startswith("optical")


# ---------------------------------------------------------------------------- reading
def _read_component(
    cid: str, ctype: str, ref: Any, layers: Mapping[str, tuple[int, int] | None]
) -> LayoutComponent:
    ox, oy = float(ref.origin[0]), float(ref.origin[1])
    rot, flip, mag = float(ref.rotation or 0.0), bool(ref.x_reflection), float(ref.magnification)
    cr, sr = mag * math.cos(rot), mag * math.sin(rot)

    def put(p: Any) -> Point:
        x, y = float(p[0]), float(p[1])
        if flip:
            y = -y
        return (ox + cr * x - sr * y, oy + sr * x + cr * y)

    raw = [
        LayoutPath(_spine(p), float(p.widths()[0][0]))
        for p in ref.cell.paths
        if (p.layers[0], p.datatypes[0]) == layers["core"]
    ]
    paths = tuple(LayoutPath(tuple(put(q) for q in p.points), p.width * mag) for p in raw)

    def boxes(role: str) -> list[tuple[float, float, float, float]]:
        out = []
        for g in ref.cell.polygons:
            if (g.layer, g.datatype) == layers[role]:
                (x0, y0), (x1, y1) = g.bounding_box()
                out.append((float(x0), float(y0), float(x1), float(y1)))
        return sorted(out)

    def placed(
        items: list[tuple[float, float, float, float]],
    ) -> tuple[tuple[float, float, float, float], ...]:
        res = []
        for x0, y0, x1, y1 in items:
            (a, b), (c, d) = put((x0, y0)), put((x1, y1))
            res.append((min(a, c), min(b, d), max(a, c), max(b, d)))
        return tuple(res)

    heaters, electrodes, chains = boxes("heater"), boxes("electrode"), _chains(raw)
    labels = {lb.text: (float(lb.origin[0]), float(lb.origin[1])) for lb in ref.cell.labels}
    return LayoutComponent(
        cid,
        ctype,
        {name: put(p) for name, p in labels.items()},
        {k: v * mag for k, v in _measure(ctype, chains, heaters, electrodes).items()},
        paths,
        placed(heaters),
        placed(electrodes),
        tuple(_misplaced(cid, ctype, chains, heaters, electrodes, labels)),
    )


def _chains(paths: Sequence[LayoutPath]) -> list[LayoutPath]:
    """把端點相接的波導段接成一條，並讓每條都由左到右；寬度取最窄處
    Join waveguide pieces whose ends meet, each running left to right; the width is the narrowest one."""
    out: list[LayoutPath] = []
    todo = [p for p in paths if len(p.points) > 1]
    while todo:
        pts, width = list(todo[0].points), todo.pop(0).width
        grown = True
        while grown:
            grown = False
            for i, p in enumerate(todo):
                q = list(p.points)
                if math.dist(pts[-1], q[0]) <= _TOL:
                    pts += q[1:]
                elif math.dist(pts[-1], q[-1]) <= _TOL:
                    pts += q[-2::-1]
                elif math.dist(pts[0], q[-1]) <= _TOL:
                    pts = q[:-1] + pts
                elif math.dist(pts[0], q[0]) <= _TOL:
                    pts = q[:0:-1] + pts
                else:
                    continue
                width = min(width, todo.pop(i).width)
                grown = True
                break
        out.append(LayoutPath(tuple(pts if pts[0] <= pts[-1] else pts[::-1]), width))
    return out


def _parallel_sections(a: LayoutPath, b: LayoutPath) -> list[tuple[float, float, float]]:
    """兩軌的平行直線段：(x 起點, 長度, 中心距)（µm）/ parallel straight sections of two rails."""
    segs = []
    for (x0, y0), (x1, y1) in zip(a.points, a.points[1:], strict=False):
        if abs(y1 - y0) > 1e-9 or x1 - x0 < 1.0:
            continue
        for (u0, v0), (u1, v1) in zip(b.points, b.points[1:], strict=False):
            if abs(v1 - v0) <= 1e-9 and abs(u0 - x0) < _TOL and abs(u1 - x1) < _TOL:
                segs.append((x0, x1 - x0, abs(y0 - v0)))
    return segs


def _straight(p: LayoutPath) -> list[tuple[float, float, float]]:
    """水平直線段：(x 起點, x 終點, y) / horizontal straight runs."""
    pairs = zip(p.points, p.points[1:], strict=False)
    return [(min(a[0], b[0]), max(a[0], b[0]), a[1]) for a, b in pairs if abs(a[1] - b[1]) <= 1e-9]


def _shared(a: Sequence[Point], b: Sequence[Point]) -> float:
    """兩組區間共同涵蓋的長度 / the length that both sets of intervals cover."""

    def covers(spans: Sequence[Point], x: float) -> bool:
        return any(lo <= x <= hi for lo, hi in spans)

    xs = sorted({x for span in (*a, *b) for x in span})
    return math.fsum(
        x1 - x0 for x0, x1 in pairwise(xs) if covers(a, (x0 + x1) / 2) and covers(b, (x0 + x1) / 2)
    )


def _driven_length(p: LayoutPath, electrodes: Sequence[Box]) -> float:
    """波導兩側都有電極的長度（µm）：只有這一段受電場作用
    The length of a waveguide with an electrode on either side (µm); only there does the field act on it."""
    total = 0.0
    for x0, x1, y in _straight(p):
        near = [(max(e[0], x0), min(e[2], x1), e) for e in electrodes if e[0] < x1 and e[2] > x0]
        above = [(a, b) for a, b, e in near if p.width / 2 <= e[1] - y <= _REACH]
        below = [(a, b) for a, b, e in near if p.width / 2 <= y - e[3] <= _REACH]
        total += _shared(above, below)
    return total


def _phase_heaters(
    paths: Sequence[LayoutPath], heaters: Sequence[Box]
) -> dict[str, tuple[tuple[str, str], list[Box]]] | None:
    """MZI 的內部與外部相位加熱器：(應在的位置, 該處的加熱器)；兩個耦合器不完整時為 None
    The internal and external phase heaters of an MZI: (where they belong, the heaters found there); None
    when the two couplers are not complete."""
    if len(paths) != 2:
        return None
    close = sorted(s for s in _parallel_sections(*paths) if s[2] < _PITCH / 2)
    if len(close) != 2:
        return None
    (xa, la, _), (xb, lb, _) = close
    return {
        "internal_phase": (
            ("兩個耦合器之間", "between the couplers"),
            [h for h in heaters if h[0] >= xa + la and h[2] <= xb],
        ),
        "external_phase": (("耦合器 b 之後", "after coupler b"), [h for h in heaters if h[0] >= xb + lb]),
    }


def _misplaced(
    cid: str,
    ctype: str,
    paths: Sequence[LayoutPath],
    heaters: Sequence[Box],
    electrodes: Sequence[Box],
    ports: Mapping[str, Point],
) -> Iterator[Diagnostic]:
    """畫在不起作用之處的加熱器與電極（元件座標）/ heaters and electrodes where they do not act (component
    coordinates)."""
    if ctype == "mzi":
        for name, ((zh, en), found) in (_phase_heaters(paths, heaters) or {}).items():
            which = f"{cid}.control.{name}"
            if len(found) != 1:
                yield _diag(
                    f"{which} 需要恰好一個位於{zh}的加熱器，版圖有 {len(found)} 個",
                    f"{which} needs exactly one heater {en}; the layout has {len(found)}",
                    cid,
                    "每個可調相位畫一個加熱器，圖形的中央要有波導通過",
                    "draw one heater per tunable phase, with the waveguide running through the middle of "
                    "its shape",
                )
                continue
            on = next((p for p in paths if _covers(found[0], p)), None)
            ends = (on.points[0], on.points[-1]) if on is not None and "in0" in ports else ()
            if ends and min(math.dist(end, ports["in0"]) for end in ends) > _TOL:
                yield _diag(
                    f"{which} 的加熱器在 in1–out1 波導上，應在 in0–out0",
                    f"the heater of {which} is on the in1–out1 waveguide; it belongs on in0–out0",
                    cid,
                    "相位的符號會相反",
                    "its phase would have the opposite sign",
                )
    elif ctype in ("eo_phase_modulator", "eo_switch"):
        runs = [(x0, x1, y, p.width / 2) for p in paths for x0, x1, y in _straight(p)]
        for e in electrodes:
            if any(e[0] < x1 and e[2] > x0 and e[1] < y + hw and e[3] > y - hw for x0, x1, y, hw in runs):
                yield _diag(
                    f"{cid} 的電極壓在波導上",
                    f"an electrode of {cid} lies on a waveguide",
                    cid,
                    "把電極移到波導的側邊：壓在波導上的金屬會吸收光",
                    "move the electrode to the side of the waveguide: metal on top of it absorbs the light",
                )
        if not all(_driven_length(p, electrodes) for p in paths):
            yield _diag(
                f"{cid} 的波導兩側沒有成對的電極",
                f"no pair of electrodes runs along both sides of a waveguide of {cid}",
                cid,
                f"電極內緣離波導中心線不超過 {_REACH:g} µm",
                f"the inner edges have to be within {_REACH:g} µm of the centre line of the waveguide",
            )


def _measure(
    ctype: str,
    paths: Sequence[LayoutPath],
    heaters: Sequence[Box],
    electrodes: Sequence[Box],
) -> dict[str, float]:
    """由圖形量出 QHDL 尺寸（SI）/ measure QHDL dimensions (SI) from the shapes."""
    if ctype == "waveguide" and len(paths) == 1:
        return {"length": paths[0].length_m, "width": paths[0].width * _UM}
    if ctype == "thermo_optic_phase_shifter" and heaters:
        return {"length": (heaters[0][2] - heaters[0][0]) * _UM}
    if ctype == "eo_phase_modulator" and len(paths) == 1:
        driven = _driven_length(paths[0], electrodes)
        return {"length": driven * _UM} if driven else {}
    if ctype in ("directional_coupler", "mzi") and len(paths) == 2:
        w = 0.5 * (paths[0].width + paths[1].width)
        close = [s for s in _parallel_sections(*paths) if s[2] < _PITCH / 2]
        if ctype == "directional_coupler" and len(close) == 1:
            return {"gap": (close[0][2] - w) * _UM, "length": close[0][1] * _UM}
        if ctype == "mzi" and len(close) == 2:
            a, b = sorted(close)
            arms = [s for s in _parallel_sections(*paths) if s[2] >= _PITCH / 2 and a[0] < s[0] < b[0]]
            out = {
                "coupler_a.gap": (a[2] - w) * _UM,
                "coupler_a.length": a[1] * _UM,
                "coupler_b.gap": (b[2] - w) * _UM,
                "coupler_b.length": b[1] * _UM,
            }
            if len(arms) == 1:
                out["arm_length"] = arms[0][1] * _UM
            for name, (_, boxes) in (_phase_heaters(paths, heaters) or {}).items():
                if len(boxes) == 1:
                    out[f"control.{name}.length"] = (boxes[0][2] - boxes[0][0]) * _UM
            return out
    return {}


_IO = (("in", "out"),)
_RAILS = (("in0", "out0"), ("in1", "out1"))
_COUPLER = ("coupler_{}.gap", "coupler_{}.length")


@dataclass(frozen=True)
class _Expected:
    """一種元件畫出來應有的東西 / what the drawing of a component type has to contain.

    Attributes:
        rails: 應由連續波導相接的埠對 / port pairs joined by a continuous waveguide.
        heaters, electrodes: 至少應有的個數 / least number of shapes.
        measured: 應能由圖形量出的尺寸 / dimensions that can be measured from the shapes.
    """

    rails: tuple[tuple[str, str], ...]
    heaters: int = 0
    electrodes: int = 0
    measured: tuple[str, ...] = ()


_EXPECTED: dict[str, _Expected] = {
    "waveguide": _Expected(_IO, measured=("length", "width")),
    "directional_coupler": _Expected(_RAILS, measured=("gap", "length")),
    "mzi": _Expected(
        _RAILS,
        heaters=2,
        measured=(*(n.format(k) for k in "ab" for n in _COUPLER), "arm_length"),
    ),
    "thermo_optic_phase_shifter": _Expected(_IO, heaters=1, measured=("length",)),
    "eo_phase_modulator": _Expected(_IO, electrodes=2, measured=("length",)),
    "eo_switch": _Expected(_RAILS, electrodes=3),
}


# ---------------------------------------------------------------------------- checks
def _diag(zh: str, en: str, where: str, hint_zh: str = "", hint_en: str = "") -> Diagnostic:
    return Diagnostic("HW-E007", zh, en, where, hint_zh, hint_en)


def _check_drawing(c: LayoutComponent) -> list[Diagnostic]:
    """元件內部的波導是否連續、加熱器與電極是否都在、尺寸是否量得出來 / whether the waveguides inside a
    component are continuous, its heaters and electrodes are there, and its dimensions can be measured."""
    if c.type == "photonic_subcircuit":  # QHDL 只有它的 S 矩陣，內部無從比對 / the QHDL has its S-matrix only
        return []
    want = _EXPECTED[c.type]
    out: list[Diagnostic] = []
    chains = _chains(c.paths)
    for a, b in want.rails:
        missing = " / ".join(n for n in (a, b) if n not in c.ports)
        if missing:
            out.append(
                _diag(
                    f"{c.id} 缺少埠標籤 {missing}",
                    f"{c.id} has no port label {missing}",
                    c.id,
                    f"在 cell 內的波導端點放上文字標籤 {missing}",
                    f"put the text label(s) {missing} on the waveguide ends inside the cell",
                )
            )
            continue
        hit = next((p for p in chains if _joins(p, c.ports[a], c.ports[b])), None)
        if hit is None:
            out.append(
                _diag(
                    f"{c.id}.{a} 與 {c.id}.{b} 之間沒有連續的波導",
                    f"no continuous waveguide joins {c.id}.{a} and {c.id}.{b}",
                    c.id,
                    "元件 cell 內的波導被切斷、刪除或移位",
                    "the waveguide inside the component cell is cut, deleted or displaced",
                )
            )
        else:
            chains.remove(hit)
    if chains and not out:
        out.append(
            _diag(
                f"{c.id} 內有多餘的波導",
                f"{c.id} contains {len(chains)} extra waveguide shape(s)",
                c.id,
                "刪除多出的 core 圖形；元件之間的走線要畫在 top cell",
                "delete the extra core shapes; routes between components belong in the top cell",
            )
        )
    for zh, en, boxes, n in (
        ("加熱器", "heater", c.heaters, want.heaters),
        ("電極", "electrode", c.electrodes, want.electrodes),
    ):
        if len(boxes) < n:
            out.append(
                _diag(
                    f"{c.id} 少了{zh}",
                    f"{c.id} has {len(boxes)} of its {n} {en}(s)",
                    c.id,
                    f"需要 {n} 個；在 PDK 的{zh}圖層補畫，或以 LayoutIO.export_gds() 重新匯出此元件",
                    f"it needs {n}; draw the missing shape(s) on the {en} layer of the PDK, or export the "
                    "component again with LayoutIO.export_gds()",
                )
            )
    for x0, y0, x1, y1 in c.heaters:
        if not any(_covers((x0, y0, x1, y1), p) for p in c.paths):
            out.append(
                _diag(
                    f"{c.id} 的加熱器不在波導上",
                    f"a heater of {c.id} is not on a waveguide",
                    c.id,
                    "移動加熱器，使波導由左到右通過它的中央",
                    "move the heater so that the waveguide crosses its middle from left to right",
                )
            )
    if not out:
        out += c.problems
    lost = [n for n in want.measured if n not in c.geometry]
    if lost and not out:
        names = ", ".join(lost)
        out.append(
            _diag(
                f"由圖形量不出 {c.id} 的 {names}",
                f"{names} of {c.id} cannot be measured from its shapes",
                c.id,
                "耦合段與干涉臂需為兩條平行直線段",
                "couplers and arms have to be pairs of parallel straight sections",
            )
        )
    return out


def _joins(p: LayoutPath, a: Point, b: Point) -> bool:
    u, v = p.points[0], p.points[-1]
    return min(max(math.dist(u, a), math.dist(v, b)), max(math.dist(u, b), math.dist(v, a))) <= _TOL


def _covers(box: tuple[float, float, float, float], path: LayoutPath) -> bool:
    """中心線是否由左到右通過方框中央 / whether the centre line runs through the middle of the box."""
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    reach = min(box[2] - box[0], box[3] - box[1]) / 2
    p = np.asarray(path.points)
    return float(_to_segments(np.array([[cx, cy]]), p[:-1], p[1:])[0].min()) <= reach


def check_layout_vs_qhdl(layout: LayoutGraph, device: Device, *, tol_m: float = 2e-9) -> list[Diagnostic]:
    """版圖與 QHDL 的一致性檢查（類似 LVS）：元件、元件內部、連線與尺寸 / LVS-like check of a layout
    against the QHDL: components, what is drawn inside them, connections and dimensions.

    Args:
        tol_m: 尺寸容差（預設 2 nm，兩個 GDS 格點）/ dimension tolerance (default 2 nm, two grid steps).
    Returns:
        差異清單；完全一致時為空 / the differences, empty when layout and QHDL agree.
    """
    out: list[Diagnostic] = list(layout.problems)
    want = {c: d.type for c, d in device.components.items() if d.type in ON_CHIP_TYPES}
    for cid in sorted(set(want) - set(layout.components)):
        out.append(
            _diag(
                f"版圖缺少元件 '{cid}'",
                f"component '{cid}' is missing from the layout",
                cid,
                f"在版圖放入名為 {want[cid]}${cid} 的 cell，或從 QHDL 移除此元件",
                f"place a cell named {want[cid]}${cid} in the layout, or remove the component from the QHDL "
                "file",
            )
        )
    for cid in sorted(set(layout.components) - set(want)):
        out.append(
            _diag(
                f"版圖多出元件 '{cid}'",
                f"the layout has an extra component '{cid}'",
                cid,
                f"從版圖刪除它，或在 QHDL 加入 id 為 '{cid}' 的 {layout.components[cid].type}",
                f"delete it from the layout, or add a {layout.components[cid].type} with the id '{cid}' to the "
                "QHDL file",
            )
        )
    edges, facets = set(), set()
    for c in device.connections:
        a, b = c.src.partition(".")[0], c.dst.partition(".")[0]
        if a in want and b in want:
            edges.add((min(c.src, c.dst), max(c.src, c.dst)))
        elif a in want and _is_optical(device, c.src):
            facets.add(c.src)
        elif b in want and _is_optical(device, c.dst):
            facets.add(c.dst)
    for a, b in sorted(edges - layout.edges):
        out.append(
            _diag(
                f"版圖中 {a} 與 {b} 沒有相連",
                f"{a} and {b} are not connected in the layout",
                f"{a} ↔ {b}",
                "檢查兩埠之間的波導是否斷開或錯位",
                "look for a broken or misplaced waveguide between the ports",
            )
        )
    for a, b in sorted(layout.edges - edges):
        out.append(
            _diag(
                f"版圖多出連線 {a} ↔ {b}",
                f"the layout connects {a} and {b}; the QHDL does not",
                a,
                "切斷這條波導，或在 QHDL 的 connections: 加上這條連線",
                "cut this waveguide, or add the connection under connections: in the QHDL file",
            )
        )
    for p in sorted(facets - set(layout.facets)):
        out.append(
            _diag(
                f"埠 {p} 沒有拉到晶片端面",
                f"port {p} does not reach a chip facet",
                p,
                f"QHDL 把它接到晶片外；把波導延伸到晶片邊緣並加上標籤 io:{p}",
                "the QHDL connects it to a part off the chip; extend its waveguide to the chip edge and label "
                f"it io:{p}",
            )
        )
    for x, y in layout.open_ends:
        out.append(
            _diag(
                "波導端點沒有接到任何埠",
                "a waveguide end touches no port",
                f"({x:.3f}, {y:.3f}) µm",
                "把它延長到要連接的埠，或刪除這段波導",
                "extend it to the port it should reach, or delete this piece of waveguide",
            )
        )
    rd = device.realize(0).known()
    for cid, comp in sorted(layout.components.items()):
        if want.get(cid) != comp.type:
            if cid in want:
                out.append(
                    _diag(
                        f"'{cid}' 型別不符",
                        f"'{cid}' is a {comp.type}, not a {want[cid]}",
                        cid,
                        f"換成名為 {want[cid]}${cid} 的 cell，或更改 QHDL 的 type",
                        f"use a cell named {want[cid]}${cid}, or change the type in the QHDL file",
                    )
                )
            continue
        out += _check_drawing(comp)
        for name, drawn in sorted(comp.geometry.items()):
            try:
                design = rd.resolve(f"{cid}.{name}").value_si
            except QHDLError:
                continue
            # 折線近似圓弧的相對誤差 < 1e-4 / polyline approximation of arcs is within 1e-4
            if abs(drawn - design) > max(tol_m, 1e-4 * design):
                out.append(
                    _diag(
                        f"{cid}.{name} 畫成 {drawn * 1e6:.4f} µm，QHDL 為 {design * 1e6:.4f} µm",
                        f"{cid}.{name} is drawn as {drawn * 1e6:.4f} µm; the QHDL says {design * 1e6:.4f} µm",
                        cid,
                        *(_FROM_TEMPLATE if "." in name else _ADOPTABLE),
                    )
                )
    return out


_ADOPTABLE = (
    "以 LayoutGraph.design_overrides()（`qcsope layout … --adopt`）採用版圖的尺寸，或修正版圖",
    "adopt the drawn value with LayoutGraph.design_overrides() (`qcsope layout … --adopt`), or fix the layout",
)
_FROM_TEMPLATE = (
    "此尺寸來自 QHDL 的 template，可能由多個元件共用，--adopt 不會採用；請修改該 template（或讓此元件改用"
    "自己的 template），或修正版圖",
    "this dimension comes from a QHDL template that several components may share, so --adopt leaves it out; "
    "change the template (or give this component a template of its own), or fix the layout",
)


_KINK = 0.1  # 折線可以離它所代表的曲線多遠（µm）/ how far a polyline may be from the curve it stands for (µm)


def _bend_radius(points: Sequence[Point], rule: float, grid: float) -> float:
    """折線所代表的波導中，最小的曲率半徑（µm）；用來與 ``rule`` 比較，不會低估。
    The smallest radius of curvature of the waveguide that a polyline stands for (µm); made for the comparison with
    ``rule``, and never an underestimate.

    在每個頂點 b 的兩側，沿著路徑各取距離 w 的點 a、c：三點決定的圓半徑為 ab·bc/(2h)，h 是 b 到直線 ac 的距離。曲率
    半徑處處不小於 ``rule`` 的曲線，取到的圓（總長不超過 π·rule 時）也不小於 ``rule``。h 先扣掉兩種誤差：座標捨入到格
    點，以及折線與曲線的距離（由線段長度估計，最多 0.1 µm）。各種 w 中取最小：大的 w 不受捨入影響，小的 w 看得到轉角。
    On either side of every vertex b it takes the points a and c at the distance w along the path; the circle through
    the three has the radius ab·bc/(2h), with h the distance of b from the line ac. Where no radius of curvature is
    below ``rule``, no such circle is smaller either (for a total length up to π·rule). Two errors are taken off h first:
    the rounding of the coordinates to the grid, and the distance between the polyline and the curve (estimated from
    the length of the pieces, at most 0.1 µm). The smallest result over several w counts: a large w does not suffer from
    the rounding, a small one sees corners.

    Args:
        rule: 製程的最小彎曲半徑（µm）/ the smallest bend radius of the process (µm).
        grid: 座標的格點（µm）/ the grid of the coordinates (µm).
    """
    p = np.asarray(points, dtype=float)
    step = np.linalg.norm(np.diff(p, axis=0), axis=1)
    p, step = p[np.r_[True, step > 0.0]], step[step > 0.0]
    if len(p) < 3:
        return math.inf
    at = np.r_[0.0, np.cumsum(step)]
    best = math.inf
    for w in rule * 0.5 ** np.arange(1, 7):
        # 弧的頂點若在切線的交點，離弧（較短的相鄰線段）²/(2·半徑) / a vertex where two tangents of an arc meet is
        # (its shorter piece)²/(2 radii) away from the arc
        arms, piece = [], 2.0 * np.minimum(step[:-1], step[1:])
        for s in (np.maximum(at[1:-1] - w, 0.0), np.minimum(at[1:-1] + w, at[-1])):
            arms.append(np.stack([np.interp(s, at, p[:, k]) for k in (0, 1)], axis=1) - p[1:-1])
            piece = np.maximum(piece, step[np.clip(np.searchsorted(at, s) - 1, 0, len(step) - 1)])
        ab, bc, ca = (np.linalg.norm(v, axis=1) for v in (arms[0], arms[1], arms[1] - arms[0]))
        twice_area = np.abs(arms[0][:, 0] * arms[1][:, 1] - arms[0][:, 1] * arms[1][:, 0])
        back = np.einsum("ij,ij->i", *arms) > 0.0  # 轉了 90° 以上 / turned by more than 90°
        h = np.where(back, np.minimum(ab, bc), twice_area / np.maximum(ca, 1e-12))
        h -= math.sqrt(2.0) * grid + np.minimum(piece**2 / (8.0 * rule), _KINK)
        best = min(best, float((ab * bc / np.maximum(2.0 * h, 1e-12)).min()))
    return best


def _to_segments(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """點到線段的距離 / distances of points (n, 2) to segments a–b (m, 2) → (n, m)."""
    d = b - a
    t = np.einsum("nmk,mk->nm", p[:, None] - a, d) / np.maximum(np.einsum("mk,mk->m", d, d), 1e-30)
    return np.asarray(np.linalg.norm(p[:, None] - (a + np.clip(t, 0.0, 1.0)[..., None] * d), axis=2))


def _too_close(
    p: LayoutPath, q: LayoutPath, gap: float, *, may_cross: bool
) -> tuple[str, float, Point] | None:
    """兩條波導的不當接近：(種類, 數值, 位置)；沒有則為 None / how two waveguides get too close, if they do.

    允許的相交是夾角至少 25° 的交叉，且不在任一條的端點 / the only contact allowed is a crossing at 25° or
    more away from the ends of both.

    Args:
        gap: 最小間隙（µm）/ smallest gap (µm).
        may_cross: 這兩條能否交叉；耦合器、相移器等元件的波導不能被穿過 / whether these two may cross;
            waveguides inside couplers, phase shifters and the like may not be crossed.
    """
    need = (p.width + q.width) / 2.0 + gap
    a, b = np.asarray(p.points), np.asarray(q.points)
    lo, hi = np.maximum(a.min(0), b.min(0)) - need, np.minimum(a.max(0), b.max(0)) + need
    if (lo > hi).any():
        return None

    def near(v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        keep = ((np.minimum(v[:-1], v[1:]) <= hi) & (np.maximum(v[:-1], v[1:]) >= lo)).all(axis=1)
        keep &= (v[:-1] != v[1:]).any(axis=1)
        return v[:-1][keep], v[1:][keep]

    (a0, a1), (b0, b1) = near(a), near(b)
    if not len(a0) or not len(b0):
        return None
    ends = np.array([p.points[0], p.points[-1], q.points[0], q.points[-1]])
    # 接在一起的端點是同一條連線 / ends that meet belong to the same connection
    fine = [e for e in ends[:2] if np.linalg.norm(ends[2:] - e, axis=1).min() <= _TOL]
    zone = 4.0 * need  # 相交或相接處附近本來就近 / close to a crossing or a joint anyway
    da, db = a1 - a0, b1 - b0
    cross = da[:, None, 0] * db[None, :, 1] - da[:, None, 1] * db[None, :, 0]
    ab = b0[None] - a0[:, None]
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (ab[..., 0] * db[None, :, 1] - ab[..., 1] * db[None, :, 0]) / cross
        u = (ab[..., 0] * da[:, None, 1] - ab[..., 1] * da[:, None, 0]) / cross
        sine = np.abs(cross) / (np.linalg.norm(da, axis=1)[:, None] * np.linalg.norm(db, axis=1)[None])
    eps = 1e-9
    hit = (sine > 1e-9) & (t >= -eps) & (t <= 1 + eps) & (u >= -eps) & (u <= 1 + eps)
    for i, j in zip(*np.nonzero(hit), strict=True):
        at = a0[i] + t[i, j] * da[i]
        if any(np.linalg.norm(at - f) <= zone for f in fine):
            continue
        where = (float(at[0]), float(at[1]))
        angle = math.degrees(math.asin(min(1.0, float(sine[i, j]))))
        if angle < _MIN_CROSSING_DEG:
            return "shallow", angle, where
        if np.linalg.norm(ends - at, axis=1).min() < need:
            return "end", 0.0, where
        if not may_cross:
            return "inside", angle, where
        fine.append(at)
    for pts, s0, s1 in ((np.concatenate([a0, a1]), b0, b1), (np.concatenate([b0, b1]), a0, a1)):
        dist = _to_segments(pts, s0, s1).min(axis=1)
        for f in fine:
            dist[np.linalg.norm(pts - f, axis=1) <= zone] = math.inf
        k = int(np.argmin(dist))
        if dist[k] < need - 1e-6:
            return "gap", float(dist[k]) - (p.width + q.width) / 2.0, (float(pts[k][0]), float(pts[k][1]))
    return None


def _check_spacing(layout: LayoutGraph, gap: float) -> list[Diagnostic]:
    """不同波導之間的重疊與間距 / overlaps and spacing between separate waveguides."""
    # (名稱, 元件 id 或 None, 可否交叉, 路徑) / (name, component or None, may be crossed, path)
    items: list[tuple[str, str | None, bool, LayoutPath]] = [
        (c.id, c.id, c.type == "waveguide", p)
        for c in layout.components.values()
        for p in c.paths
        if len(p.points) > 1
    ]
    items += [(f"route[{i}]", None, True, p) for i, p in enumerate(layout.routes) if len(p.points) > 1]
    if not items:
        return []
    boxes = np.array([(*np.min(p.points, axis=0), *np.max(p.points, axis=0)) for *_, p in items])
    margin = gap + max(p.width for *_, p in items)
    out: list[Diagnostic] = []
    for i, (name, owner, free, p) in enumerate(items):
        rest = boxes[i + 1 :]
        near = (rest[:, :2] <= boxes[i, 2:] + margin) & (rest[:, 2:] >= boxes[i, :2] - margin)
        for j in (np.nonzero(near.all(axis=1))[0] + i + 1).tolist():
            other, owner2, free2, q = items[j]
            if owner is not None and owner == owner2:
                continue  # 同一元件內的間隙另行量測 / gaps inside a component are measured separately
            hit = _too_close(p, q, gap, may_cross=free and free2)
            if hit is None:
                continue
            kind, value, (x, y) = hit
            zh, en = {
                "shallow": (
                    f"以 {value:.1f}° 的小夾角併在一起",
                    f"they run into each other at only {value:.1f}°",
                ),
                "end": ("一條的端點落在另一條上", "one ends on the other"),
                "inside": ("一條穿過另一個元件的內部", "one runs through the inside of a component"),
                "gap": (
                    f"重疊 {-value:.3f} µm" if value < 0 else f"相距僅 {value:.3f} µm",
                    f"they overlap by {-value:.3f} µm"
                    if value < 0
                    else f"they are only {value:.3f} µm apart",
                ),
            }[kind]
            where = f"{name} ↔ {other} @ ({x:.1f}, {y:.1f}) µm"
            out.append(
                _diag(
                    f"不同波導：{zh}" + (f"（最小間隙 {gap:.3f} µm）" if kind == "gap" else ""),
                    f"separate waveguides: {en}" + (f" (minimum gap {gap:.3f} µm)" if kind == "gap" else ""),
                    where,
                    "會互相耦合或短路；請移開，或改為夾角夠大的交叉",
                    "they couple or short; move them apart or let them cross at a proper angle",
                )
            )
    return out


def check_design_rules(layout: LayoutGraph, pdk: PDKAdapter) -> list[Diagnostic]:
    """檢查線寬、間隙、彎曲半徑，以及不同波導之間的重疊與間距 / check width, gap and bend radius against
    the PDK's design rules, and overlaps and spacing between separate waveguides.

    夾角至少 25° 的交叉視為刻意的波導交叉，不列為錯誤 / crossings at 25° or more count as intended waveguide
    crossings and are not reported.
    """
    r = pdk.design_rules()
    rule, grid = r.min_bend_radius_m / _UM, max(r.grid_m, 1e-9) / _UM
    out: list[Diagnostic] = []
    named = [(c.id, p) for c in layout.components.values() for p in c.paths]
    named += [(f"route[{i}]", p) for i, p in enumerate(layout.routes)]
    for where, p in named:
        if p.width * _UM < r.min_width_m - 1e-12:
            out.append(
                _diag(
                    f"線寬 {p.width:.3f} µm 太窄",
                    f"width {p.width:.3f} µm is too small",
                    where,
                    f"此製程的最小線寬為 {r.min_width_m / _UM:.3f} µm；加寬波導",
                    f"the process minimum is {r.min_width_m / _UM:.3f} µm; widen the waveguide",
                )
            )
        rad = _bend_radius(p.points, rule, grid)
        if rad < 0.98 * rule:
            out.append(
                _diag(
                    f"彎曲半徑 {rad:.1f} µm 太小",
                    f"bend radius {rad:.1f} µm is too small",
                    where,
                    f"此製程的最小半徑為 {r.min_bend_radius_m / _UM:.1f} µm；放大彎曲，或以多段較緩的彎取代",
                    f"the process minimum is {r.min_bend_radius_m / _UM:.1f} µm; use a larger bend or several "
                    "gentler ones",
                )
            )
    for c in layout.components.values():
        for name, v in c.geometry.items():
            if name.rpartition(".")[2] == "gap" and v < r.min_gap_m - 1e-12:
                out.append(
                    _diag(
                        f"間隙 {v * 1e9:.0f} nm 太小",
                        f"gap {v * 1e9:.0f} nm is too small",
                        c.id,
                        f"此製程的最小間隙為 {r.min_gap_m * 1e9:.0f} nm；加大 gap，並加長耦合段以維持分光比",
                        f"the process minimum is {r.min_gap_m * 1e9:.0f} nm; widen the gap and lengthen the "
                        "coupler to keep the split ratio",
                    )
                )
    return out + _check_spacing(layout, r.min_gap_m / _UM)
