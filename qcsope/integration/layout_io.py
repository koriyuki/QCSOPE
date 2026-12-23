"""晶片版圖的 GDS 匯出、匯入與一致性檢查（spec §12.6.3）。需要選配套件 ``gdstk``。

GDS export, import and consistency checks of the chip layout (spec §12.6.3). Needs the optional package
``gdstk`` (``pip install qcsope[layout]``).

匯出 / export: 晶片上的元件（波導、耦合器、MZI、相移器、EO 元件）各畫成一個 cell，依光路順序分欄擺放，連線畫成
有彎曲半徑的波導；連到晶片外的埠拉到晶片左右端面，以 127 µm 光纖陣列間距排列。加熱器與電極只畫元件本身，
電性走線不在此產生。
Every on-chip component becomes a cell, placed in columns along the optical path; connections become
waveguides with a proper bend radius, and ports that leave the chip are brought to the left / right facet
at the 127 µm fibre-array pitch. Heaters and electrodes are drawn; electrical routing is not generated.

匯入 / import: 連線由「波導端點落在哪個埠上」這個幾何關係重建，不讀任何附帶的連線表；長度、間隙與寬度由多邊形
路徑量得。因此手動修改或斷開的版圖會被 :func:`check_layout_vs_qhdl` 發現。
Connectivity is rebuilt from geometry (which port each waveguide end touches), never from a stored
netlist, and lengths, gaps and widths are measured from the drawn paths, so :func:`check_layout_vs_qhdl`
notices an edited or broken layout.

命名慣例 / naming: 頂層 cell ``top$<裝置 id>``；元件 cell ``<型別>$<元件 id>``；cell 內以文字標籤標示埠
（``<埠名>``），端面以 ``io:<元件>.<埠>`` 標示。Top cell ``top$<device id>``; component cells
``<type>$<component id>``; ports are text labels inside the cell and facet positions ``io:<component>.<port>``.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from qcsope.errors import HardwareError, QHDLError
from qcsope.hardware import Device, Diagnostic
from qcsope.hardware.binding import ORIGIN_STAND_IN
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
        "eo_switch",
    }
)  # fmt: skip
LABEL_LAYER = (100, 0)
CHIP_LAYER = (99, 0)
_UM = 1e-6
_PITCH = 25.0  # 兩軌間距（µm）/ rail pitch (µm)
_SBEND = 100.0  # S 形彎長度（µm）/ S-bend length (µm)
_FACET_PITCH = 127.0  # 光纖陣列間距（µm）/ fibre-array pitch (µm)
_LANE = 20.0  # 走線通道內的間距（µm）/ lane pitch in routing channels (µm)
_ROW_GAP = 60.0
_TOL = 2e-3  # 端點比對容差（µm）/ endpoint tolerance (µm)

Point = tuple[float, float]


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
    """

    id: str
    type: str
    ports: Mapping[str, Point]
    geometry: Mapping[str, float]
    paths: tuple[LayoutPath, ...] = ()
    heaters: tuple[tuple[float, float, float, float], ...] = ()
    electrodes: tuple[tuple[float, float, float, float], ...] = ()


@dataclass(frozen=True)
class LayoutGraph:
    """由 GDS 重建的元件與連線 / components and connections rebuilt from a GDS file.

    Attributes:
        edges: 相連的兩個埠（無方向，已排序）/ connected port pairs (undirected, sorted).
        facets: 拉到端面的埠 → 端面座標（µm）/ ports brought to a facet → facet position.
        open_ends: 沒有接到任何埠的波導端點（µm）/ waveguide ends touching no port.
        size_um: 晶片外框 / chip outline.
    """

    device_id: str
    components: Mapping[str, LayoutComponent]
    edges: frozenset[tuple[str, str]]
    facets: Mapping[str, Point]
    open_ends: tuple[Point, ...]
    routes: tuple[LayoutPath, ...]
    size_um: Point = (0.0, 0.0)

    def design_overrides(self) -> dict[str, dict[str, Any]]:
        """畫出的實際幾何，可直接作為 ``load_device(overrides=…)`` 寫入 design 層（spec §12.6.3）。
        As-drawn geometry in the form ``load_device(overrides=…)`` takes, i.e. for the design layer."""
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
        n = 32
        out += [
            (centre[0] + r * math.cos(t0 + d * i / n), centre[1] + r * math.sin(t0 + d * i / n))
            for i in range(n + 1)
        ]
    out.append(points[-1])
    return out


def _unit(a: Point, b: Point) -> Point:
    d = math.dist(a, b)
    return ((b[0] - a[0]) / d, (b[1] - a[1]) / d)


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


def _coupler_rails(x: float, gap: float, length: float, w: float) -> tuple[list[Point], list[Point]]:
    """耦合器的上下兩軌：S 形彎靠近、平行段、S 形彎分開 / the two rails of a coupler."""
    h, near = _PITCH / 2, (gap + w) / 2
    x1, x2, x3 = x + _SBEND, x + _SBEND + length, x + 2 * _SBEND + length
    up = [*_sbend(x, h, x1, near), *_sbend(x2, near, x3, h)]
    return up, [(px, -py) for px, py in up]


_IN_OUT_2X2 = ("in0", "in1", "out0", "out1")


def _draw(cid: str, ctype: str, dim: Mapping[str, float], radius: float) -> _Drawn:
    """畫一個元件；``dim`` 為 µm / draw one component; ``dim`` is in µm."""
    w = dim["width"]
    hw = 2.0  # 加熱器寬 / heater width
    if ctype == "waveguide":
        length = dim["length"]
        span = length
        pts: list[Point] = [(0.0, 0.0), (length, 0.0)]
        slack = (8.0 - 2.0 * math.pi) * radius
        if length > 3000.0 and length > 1000.0 + 4 * radius:
            # 長波導折成一個 U 形：長度 = 跨距 + 2h − 四個圓角省下的長度 / fold long guides into a U
            span = max(1000.0, 8 * radius)
            h = (length - span + slack) / 2.0
            a, b = span / 4, 3 * span / 4
            pts = _rounded([(0.0, 0.0), (a, 0.0), (a, h), (b, h), (b, 0.0), (span, 0.0)], radius)
        d = _Drawn(span, [(pts, w)])
        d.ports = {"in": (0.0, 0.0), "out": (span, 0.0)}
        return d
    if ctype == "directional_coupler":
        up, lo = _coupler_rails(0.0, dim["gap"], dim["length"], w)
        span = up[-1][0]
        return _Drawn(span, [(up, w), (lo, w)], ports=_ports_2x2(span))
    if ctype == "mzi":
        up, lo = _coupler_rails(0.0, dim["coupler_a.gap"], dim["coupler_a.length"], w)
        x, arm, ps = up[-1][0], dim["arm_length"], dim["heater_length"]
        up2, lo2 = _coupler_rails(x + arm, dim["coupler_b.gap"], dim["coupler_b.length"], w)
        x2 = up2[-1][0]
        span = x2 + ps + 40.0
        h = _PITCH / 2
        d = _Drawn(span, [([*up, *up2, (span, h)], w), ([*lo, *lo2, (span, -h)], w)])
        inner = min(ps, max(arm - 20.0, 1.0))
        mid = x + arm / 2
        d.heaters = [
            (mid - inner / 2, h - hw / 2, mid + inner / 2, h + hw / 2),
            (x2 + 20.0, h - hw / 2, x2 + 20.0 + ps, h + hw / 2),
        ]
        d.ports = _ports_2x2(span)
        return d
    if ctype == "eo_switch":  # 內部以兩個耦合器與兩臂電極示意 / drawn as an MZI with arm electrodes
        up, lo = _coupler_rails(0.0, dim["gap"], dim["coupler_length"], w)
        x, arm = up[-1][0], dim["length"]
        up2, lo2 = _coupler_rails(x + arm, dim["gap"], dim["coupler_length"], w)
        span = up2[-1][0]
        d = _Drawn(span, [([*up, *up2], w), ([*lo, *lo2], w)], ports=_ports_2x2(span))
        d.electrodes = [(x, y - 3.0, x + arm, y + 3.0) for y in (0.0, _PITCH, -_PITCH)]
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


def _ports_2x2(span: float) -> dict[str, Point]:
    h = _PITCH / 2
    return {"in0": (0.0, h), "in1": (0.0, -h), "out0": (span, h), "out1": (span, -h)}


def _dimensions(device: Device, cid: str, pdk: PDKAdapter) -> dict[str, float]:
    """繪圖所需的尺寸（µm），取自 design 層；沒寫的由 PDK 補 / dimensions in µm from the design layer,
    completed by the PDK."""
    rd = device.realize(0).known()
    comp = device.components[cid]
    cells = pdk.cell_models()

    def get(path: str, default: float | None = None) -> float:
        try:
            return rd.resolve(f"{cid}.{path}").value_si / _UM
        except QHDLError:
            if default is None:
                raise
            return default

    wg_cell = cells.get("waveguide")
    w_pdk = wg_cell.si("width") / _UM if wg_cell is not None and "width" in wg_cell.params else 0.5
    width = get("width", get("waveguide.width", get("cross_section.width", w_pdk)))
    dim = {"width": width}
    t = comp.type
    if t in ("waveguide", "thermo_optic_phase_shifter"):
        dim["length"] = get("length")
    elif t == "directional_coupler":
        dim.update(gap=get("gap"), length=get("length"))
    elif t == "mzi":
        for k in ("coupler_a.gap", "coupler_a.length", "coupler_b.gap", "coupler_b.length", "arm_length"):
            dim[k] = get(k)
        dim["heater_length"] = get("control.internal_phase.length", 200.0)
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


class LayoutIO:
    """GDS 匯出與匯入（spec §12.6.3）/ GDS export and import (spec §12.6.3)."""

    def export_gds(self, device: Device, pdk: PDKAdapter, path: str | Path) -> None:
        """把裝置晶片上的部分畫成 GDS / draw the on-chip part of a device as GDS.

        Raises:
            HardwareError: HW-E007，裝置沒有晶片元件、PDK 沒有所需的圖層，或缺少 gdstk。
        """
        gdstk = _gdstk()
        ids = [c for c in sorted(device.components) if device.components[c].type in ON_CHIP_TYPES]
        if not ids:
            raise HardwareError(
                "HW-E007", f"裝置 {device.id} 沒有晶片上的元件", f"device {device.id} has no on-chip parts"
            )
        layers = {r: _gds_layer(pdk, r) for r in ("core", "heater", "electrode")}
        rules = pdk.design_rules()
        radius = max(rules.min_bend_radius_m / _UM, 1.0)
        drawn = {c: _draw(c, device.components[c].type, _dimensions(device, c, pdk), radius) for c in ids}
        plan = _Plan(device, ids, drawn, radius)
        lib = gdstk.Library(f"qcsope_{device.id}", unit=1e-6, precision=min(rules.grid_m, 1e-9))
        top = lib.new_cell(f"top${device.id}")
        for c in ids:
            cell = lib.new_cell(f"{device.components[c].type}${c}")
            d = drawn[c]
            for pts, w in d.paths:
                cell.add(_path(gdstk, pts, w, layers["core"]))
            for role, boxes in (("heater", d.heaters), ("electrode", d.electrodes)):
                for x0, y0, x1, y1 in boxes:
                    ly, dt = _need(layers[role], role)
                    cell.add(gdstk.rectangle((x0, y0), (x1, y1), layer=ly, datatype=dt))
            for name, pos in d.ports.items():
                cell.add(gdstk.Label(name, pos, layer=LABEL_LAYER[0], texttype=LABEL_LAYER[1]))
            top.add(gdstk.Reference(cell, plan.origin[c]))
        wr = min((d.paths[0][1] for d in drawn.values()), default=0.5)
        for pts in plan.routes:
            top.add(_path(gdstk, pts, wr, layers["core"]))
        for name, pos in plan.facets.items():
            top.add(gdstk.Label(f"io:{name}", pos, layer=LABEL_LAYER[0], texttype=LABEL_LAYER[1]))
        (x0, y0), (x1, y1) = plan.outline
        top.add(gdstk.rectangle((x0, y0), (x1, y1), layer=CHIP_LAYER[0], datatype=CHIP_LAYER[1]))
        if pdk.origin == ORIGIN_STAND_IN:
            note = "STAND-IN PDK - NOT FOR FABRICATION"
            top.add(gdstk.Label(note, (x0 + 50.0, y0 + 30.0), layer=LABEL_LAYER[0], texttype=1))
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        # 固定時間戳，讓相同輸入產生相同檔案 / fixed timestamp: same input, same file
        import datetime as _dt

        lib.write_gds(p, timestamp=_dt.datetime(2000, 1, 1))

    def draw(self, device: Device, pdk: PDKAdapter) -> LayoutGraph | None:
        """不經檔案直接產生自動版圖（3D 畫面用）；沒有晶片元件時為 None / the automatic layout without a
        file, for the 3D view; None when the device has no on-chip parts."""
        ids = [c for c in sorted(device.components) if device.components[c].type in ON_CHIP_TYPES]
        if not ids:
            return None
        radius = max(pdk.design_rules().min_bend_radius_m / _UM, 1.0)
        dims = {c: _dimensions(device, c, pdk) for c in ids}
        drawn = {c: _draw(c, device.components[c].type, dims[c], radius) for c in ids}
        plan = _Plan(device, ids, drawn, radius)
        (x0, y0), (x1, y1) = plan.outline

        def box(b: tuple[float, float, float, float], o: Point) -> tuple[float, float, float, float]:
            return (b[0] + o[0] - x0, b[1] + o[1] - y0, b[2] + o[0] - x0, b[3] + o[1] - y0)

        comps = {}
        for c in ids:
            d, o = drawn[c], plan.origin[c]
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
        wr = min((d.paths[0][1] for d in drawn.values()), default=0.5)
        routes = tuple(LayoutPath(tuple((x - x0, y - y0) for x, y in r), wr) for r in plan.routes)
        facets = {n: (p[0] - x0, p[1] - y0) for n, p in plan.facets.items()}
        return LayoutGraph(device.id, comps, frozenset(), facets, (), routes, (x1 - x0, y1 - y0))

    def import_gds(self, path: str | Path, pdk: PDKAdapter) -> LayoutGraph:
        """由 GDS 重建元件、連線與尺寸 / rebuild components, connections and dimensions from a GDS file.

        Raises:
            HardwareError: HW-E007，檔案無法讀取或沒有 ``top$…`` cell / unreadable, or no ``top$…`` cell.
        """
        gdstk = _gdstk()
        if not Path(path).is_file():
            raise HardwareError("HW-E007", f"找不到 {path}", f"{path} not found")
        try:
            lib = gdstk.read_gds(Path(path), unit=1e-6)
        except (OSError, RuntimeError) as exc:
            raise HardwareError("HW-E007", f"無法讀取 {path}：{exc}", f"cannot read {path}: {exc}") from exc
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
        for ref in top.references:
            ctype, sep, cid = ref.cell.name.partition("$")
            if sep and ctype in ON_CHIP_TYPES:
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
        for p in top.paths:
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
            top.name[4:], comps, frozenset(edges), seen_facets, tuple(opens), tuple(routes), size
        )


def _gds_layer(pdk: PDKAdapter, role: str) -> tuple[int, int] | None:
    stack = pdk.layer_stack()
    return stack.role(role).gds if stack.has(role) else None


def _need(layer: tuple[int, int] | None, role: str) -> tuple[int, int]:
    if layer is None:
        raise HardwareError(
            "HW-E007", f"PDK 的 {role} 層沒有 GDS 圖層編號", f"the PDK's {role} layer has no GDS number"
        )
    return layer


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


class _Plan:
    """元件擺放與走線 / placement and routing."""

    def __init__(self, device: Device, ids: list[str], drawn: Mapping[str, _Drawn], radius: float) -> None:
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
        # 通道 k 在第 k 欄左側；通道 n_col 在最右側 / channel k is left of column k
        demand = [0] * (n_col + 1)
        plan: list[tuple[str, str | None, int, int]] = []  # 起點、終點、起訖通道 / start, end, channels
        for s, d in internal:
            k0, k1 = level[s.partition(".")[0]] + 1, level[d.partition(".")[0]]
            plan.append((s, d, k0, k1))
        for d in to_left:
            plan.append((f"io:{d}", d, 0, level[d.partition(".")[0]]))
        for s in to_right:
            plan.append((s, f"io:{s}", level[s.partition(".")[0]] + 1, n_col))
        for _, _, k0, k1 in plan:
            demand[k0] += 1
            if k1 != k0:
                demand[k1] += 1
        channel = [4 * radius + _LANE * max(n, 1) for n in demand]
        self.origin: dict[str, Point] = {}
        port: dict[str, Point] = {}
        x = 0.0
        left = []
        y_top = 0.0
        for k, col in enumerate(cols):
            left.append(x)
            x += channel[k]
            y = 0.0
            for c in col:
                lo, hi = drawn[c].y_range()
                y -= hi
                self.origin[c] = (x, y)
                for name, (px, py) in drawn[c].ports.items():
                    port[f"{c}.{name}"] = (x + px, y + py)
                y_top = min(y_top, y + lo)
                y += lo - _ROW_GAP - 2 * radius
            x += max(drawn[c].width for c in col)
        left.append(x)
        right_edge = x + channel[n_col]
        self.facets: dict[str, Point] = {}
        for names, fx in ((to_left, 0.0), (to_right, right_edge)):
            order = sorted(names, key=lambda n: -port[n][1])
            mid = sum(port[n][1] for n in order) / len(order) if order else 0.0
            for i, n in enumerate(order):
                fy = mid + ((len(order) - 1) / 2 - i) * _FACET_PITCH
                self.facets[n] = (fx, fy)
                port[f"io:{n}"] = (fx, fy)
        lane = [0] * (n_col + 1)

        def next_lane(k: int) -> float:
            lane[k] += 1
            return left[k] + 2 * radius + _LANE * (lane[k] - 0.5)

        low = min([y_top, *(p[1] for p in self.facets.values())], default=0.0)
        bus = low - 4 * radius
        self.routes: list[list[Point]] = []
        for s, d_name, k0, k1 in plan:
            assert d_name is not None
            p, q = port[s], port[d_name]
            if k0 == k1:
                self.routes.append(_route(p, q, next_lane(k0), radius))
                continue
            # 跨欄的連線走晶片下方的匯流通道，不穿過其他元件 / routes that skip columns use a bus below
            # the components instead of running through them
            xa, xb = next_lane(k0), next_lane(k1)
            self.routes.append(_rounded([p, (xa, p[1]), (xa, bus), (xb, bus), (xb, q[1]), q], radius))
            bus -= _LANE
        ys = [y for r in self.routes for _, y in r] + [
            o[1] + v for c, o in self.origin.items() for v in drawn[c].y_range()
        ]
        self.outline = ((0.0, min(ys) - 200.0), (right_edge, max(ys) + 200.0))


def _route(p: Point, q: Point, lane_x: float, radius: float) -> list[Point]:
    if abs(p[1] - q[1]) < 1e-9:
        return [p, q]
    if abs(p[1] - q[1]) >= 2 * radius:
        return _rounded([p, (lane_x, p[1]), (lane_x, q[1]), q], radius)
    # 高度差小於兩個半徑：以 S 形彎連接，長度取到符合最小彎曲半徑 / S-bend long enough for the radius
    need = math.pi * math.sqrt(radius * abs(p[1] - q[1]) / 2.0) * 1.05
    a = max(p[0], min(lane_x - need / 2, q[0] - need))
    return (
        [p, *_sbend(a, p[1], a + need, q[1]), q] if a > p[0] else [*_sbend(p[0], p[1], p[0] + need, q[1]), q]
    )


def _is_optical(device: Device, endpoint: str) -> bool:
    cid, _, pname = endpoint.partition(".")
    port = device.components[cid].port(pname)
    return port is not None and port.kind.startswith("optical")


# ---------------------------------------------------------------------------- reading
def _read_component(
    cid: str, ctype: str, ref: Any, layers: Mapping[str, tuple[int, int] | None]
) -> LayoutComponent:
    ox, oy = float(ref.origin[0]), float(ref.origin[1])
    rot, flip = float(ref.rotation or 0.0), bool(ref.x_reflection)
    cr, sr = math.cos(rot), math.sin(rot)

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
    paths = tuple(LayoutPath(tuple(put(q) for q in p.points), p.width) for p in raw)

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

    heaters, electrodes = boxes("heater"), boxes("electrode")
    return LayoutComponent(
        cid,
        ctype,
        {lb.text: put(lb.origin) for lb in ref.cell.labels},
        _measure(ctype, raw, heaters, electrodes),
        paths,
        placed(heaters),
        placed(electrodes),
    )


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


def _measure(
    ctype: str,
    paths: Sequence[LayoutPath],
    heaters: Sequence[tuple[float, float, float, float]],
    electrodes: Sequence[tuple[float, float, float, float]],
) -> dict[str, float]:
    """由圖形量出 QHDL 尺寸（SI）/ measure QHDL dimensions (SI) from the shapes."""
    if ctype == "waveguide" and len(paths) == 1:
        return {"length": paths[0].length_m, "width": paths[0].width * _UM}
    if ctype == "thermo_optic_phase_shifter" and heaters:
        return {"length": (heaters[0][2] - heaters[0][0]) * _UM}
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
            return out
    return {}


# ---------------------------------------------------------------------------- checks
def _diag(zh: str, en: str, where: str, hint_zh: str = "", hint_en: str = "") -> Diagnostic:
    return Diagnostic("HW-E007", zh, en, where, hint_zh, hint_en)


def check_layout_vs_qhdl(layout: LayoutGraph, device: Device, *, tol_m: float = 2e-9) -> list[Diagnostic]:
    """版圖與 QHDL 的一致性檢查（類似 LVS）：元件、連線與尺寸 / LVS-like check of a layout against the
    QHDL: components, connections and dimensions.

    Args:
        tol_m: 尺寸容差（預設 2 nm，兩個 GDS 格點）/ dimension tolerance (default 2 nm, two grid steps).
    Returns:
        差異清單；完全一致時為空 / the differences, empty when layout and QHDL agree.
    """
    out: list[Diagnostic] = []
    want = {c: d.type for c, d in device.components.items() if d.type in ON_CHIP_TYPES}
    for cid in sorted(set(want) - set(layout.components)):
        out.append(_diag(f"版圖缺少元件 '{cid}'", f"component '{cid}' is missing from the layout", cid))
    for cid in sorted(set(layout.components) - set(want)):
        out.append(_diag(f"版圖多出元件 '{cid}'", f"the layout has an extra component '{cid}'", cid))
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
        out.append(_diag(f"版圖多出連線 {a} ↔ {b}", f"the layout connects {a} and {b}; the QHDL does not", a))
    for p in sorted(facets - set(layout.facets)):
        out.append(_diag(f"埠 {p} 沒有拉到晶片端面", f"port {p} does not reach a chip facet", p))
    for x, y in layout.open_ends:
        out.append(
            _diag("波導端點沒有接到任何埠", "a waveguide end touches no port", f"({x:.3f}, {y:.3f}) µm")
        )
    rd = device.realize(0).known()
    for cid, comp in sorted(layout.components.items()):
        if want.get(cid) != comp.type:
            if cid in want:
                out.append(_diag(f"'{cid}' 型別不符", f"'{cid}' is a {comp.type}, not a {want[cid]}", cid))
            continue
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
                        "以 LayoutGraph.design_overrides() 採用版圖的尺寸，或修正版圖",
                        "adopt the drawn value with LayoutGraph.design_overrides(), or fix the layout",
                    )
                )
    return out


def _min_radius(points: Sequence[Point]) -> float:
    """折線的最小彎曲半徑（三點外接圓，µm）/ smallest bend radius of a polyline (µm)."""
    best = math.inf
    for a, b, c in zip(points, points[1:], points[2:], strict=False):
        ab, bc, ca = math.dist(a, b), math.dist(b, c), math.dist(c, a)
        area2 = abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
        if area2 > 1e-9 and min(ab, bc) > 1e-9:
            best = min(best, ab * bc * ca / (2.0 * area2))
    return best


def check_design_rules(layout: LayoutGraph, pdk: PDKAdapter) -> list[Diagnostic]:
    """檢查線寬、間隙與彎曲半徑 / check width, gap and bend radius against the PDK's design rules."""
    r = pdk.design_rules()
    out: list[Diagnostic] = []
    named = [(c.id, p) for c in layout.components.values() for p in c.paths]
    named += [(f"route[{i}]", p) for i, p in enumerate(layout.routes)]
    for where, p in named:
        if p.width * _UM < r.min_width_m - 1e-12:
            out.append(_diag(f"線寬 {p.width:.3f} µm 太窄", f"width {p.width:.3f} µm is too small", where))
        rad = _min_radius(p.points)
        if rad * _UM < r.min_bend_radius_m * 0.98:
            out.append(_diag(f"彎曲半徑 {rad:.1f} µm 太小", f"bend radius {rad:.1f} µm is too small", where))
    for c in layout.components.values():
        for name, v in c.geometry.items():
            if name.rpartition(".")[2] == "gap" and v < r.min_gap_m - 1e-12:
                out.append(_diag(f"間隙 {v * 1e9:.0f} nm 太小", f"gap {v * 1e9:.0f} nm is too small", c.id))
    return out
