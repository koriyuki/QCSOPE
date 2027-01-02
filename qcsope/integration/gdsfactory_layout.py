"""以 gdsfactory 產生晶片版圖（spec §12.6.3）。需要非預設的選配套件 ``[layout-gdsfactory]``。

Chip layouts made with gdsfactory (spec §12.6.3). Needs the non-default extra ``[layout-gdsfactory]``, which installs
KLayout (GPL-3.0).

擺放與走線由 :func:`~qcsope.integration.layout_io.plan_chip` 決定，與預設的 gdstk 引擎相同，因為 gdsfactory 沒有自動擺放。
這裡把結果交給 gdsfactory：製程成為它的 PDK，元件與走線各是一個有埠的 cell，轉彎用曲率漸變的 Euler 彎。因此版圖可以在
gdsfactory 中接著做（光柵耦合器、金屬走線、晶圓廠的元件與 DRC）。波導仍寫成 GDS 的 path，所以
:func:`~qcsope.integration.layout_io.check_layout_vs_qhdl` 與 :func:`~qcsope.integration.layout_io.check_design_rules`
照樣能檢查寫出的檔案。
Placement and routes come from :func:`~qcsope.integration.layout_io.plan_chip`, as with the default gdstk engine, because
gdsfactory has no automatic placer. This module hands the result to gdsfactory: the process becomes one of its PDKs,
every component and every route a cell with ports, and bends become Euler bends, whose curvature changes gradually. The
layout can therefore be continued in gdsfactory (grating couplers, metal routes, cells and DRC of a foundry). Waveguides
are still written as GDS paths, so :func:`~qcsope.integration.layout_io.check_layout_vs_qhdl` and
:func:`~qcsope.integration.layout_io.check_design_rules` check the file as before.

命名慣例 / naming: 與 :mod:`~qcsope.integration.layout_io` 相同；走線的 cell 為 ``route$<編號>``，埠為 ``o1``、``o2``。頂層
cell 的埠：端面 ``io:<元件>.<埠>``；加熱器與電極的左右兩端依序為 ``<元件>.e1``、``<元件>.e2``……。
As in :mod:`~qcsope.integration.layout_io`; the cells of routes are ``route$<number>`` with the ports ``o1`` and ``o2``.
Ports of the top cell: ``io:<component>.<port>`` at the facets, and ``<component>.e1``, ``<component>.e2``, … at the left
and right ends of heaters and electrodes, in order.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Any

from qcsope.errors import HardwareError
from qcsope.hardware import Device
from qcsope.integration.layout_io import (
    CHIP_LAYER,
    LABEL_LAYER,
    Bends,
    LayoutPath,
    Point,
    bend_radius_um,
    gds_layer,
    plan_chip,
    points_per_corner,
    waveguide_width_um,
)
from qcsope.integration.pdk import PDKAdapter

__all__ = ["export_gdsfactory", "gdsfactory_component", "gdsfactory_pdk"]

_UM = 1e-6


def _packages() -> tuple[Any, Any]:
    """gdsfactory 與 kfactory / gdsfactory and kfactory."""
    try:
        import gdsfactory
        import kfactory
    except ImportError as exc:
        raise HardwareError(
            "HW-E007",
            "沒有安裝 gdsfactory",
            "gdsfactory is not installed",
            'pip install "qcsope[layout-gdsfactory]"（會安裝 GPL-3.0 授權的 KLayout）；預設的 gdstk 引擎不需要它',
            'pip install "qcsope[layout-gdsfactory]" (this installs KLayout, licensed under the GPL-3.0); the '
            "default gdstk engine does without it",
        ) from exc
    return gdsfactory, kfactory


def gdsfactory_pdk(pdk: PDKAdapter) -> Any:
    """製程的 ``gdsfactory.Pdk``：有 GDS 編號的圖層、它們的厚度與高度，以及截面 ``strip``（寬度與最小彎曲半徑）。
    The process as a ``gdsfactory.Pdk``: the layers that have a GDS number, their thickness and height, and the
    cross-section ``strip`` (width and smallest bend radius)."""
    gf, kf = _packages()
    taken = {"layout", "mro", *dir(kf.LayerInfos)}  # Python 已占用的名稱 / names that Python uses itself
    drawn = {
        s.name + "_" * (s.name in taken): (s, s.gds) for s in pdk.layer_stack().layers if s.gds is not None
    }
    numbers = {"label": LABEL_LAYER, "chip": CHIP_LAYER, **{name: gds for name, (_, gds) in drawn.items()}}
    infos = kf.LayerInfos(**{name: kf.kdb.LayerInfo(*gds) for name, gds in numbers.items()})
    levels = {
        name: gf.technology.LayerLevel(
            layer=gds, thickness=s.thickness_m / _UM, zmin=s.z_bottom_m / _UM, material=s.material
        )
        for name, (s, gds) in drawn.items()
    }
    strip = partial(
        gf.cross_section.cross_section,
        width=waveguide_width_um(pdk),
        layer=gds_layer(pdk, "core"),
        radius=bend_radius_um(pdk),
        radius_min=bend_radius_um(pdk),
    )
    return gf.Pdk(
        name=pdk.name,
        version=pdk.version,
        layers=kf.layer.layerenum_from_dict(name="Layers", layers=infos, layout=gf.kcl.layout),
        layer_stack=gf.technology.LayerStack(layers=levels),
        cross_sections={"strip": strip},
    )


@contextmanager
def _active(pdk: Any) -> Iterator[None]:
    """暫時改用 ``pdk``；原本沒有啟用任何 PDK 時，之後仍啟用它 / use ``pdk`` for a while; it stays active when there was
    none before."""
    try:
        before = _packages()[0].get_active_pdk()
    except ValueError:
        before = pdk
    pdk.activate(force=True)
    try:
        yield
    finally:
        before.activate(force=True)


def _euler_bends(radius: float) -> Bends:
    """gdsfactory 的 Euler 彎：曲率由零漸增到 1/radius 再漸減。轉 φ 角時，在轉角兩側各占不到 1.5·radius·tan(φ/2)。
    Euler bends of gdsfactory: the curvature grows from zero to 1/radius and falls again. A bend by φ takes less than
    1.5·radius·tan(φ/2) on either side of its corner."""
    gf, _ = _packages()
    room = 1.5 * radius

    def points(angle: float) -> int:
        """半個彎的點數；整個彎的長度是圓弧的 1.5 倍 / points on half a bend; a whole one is 1.5 times as long as an
        arc."""
        return max(4, math.ceil(0.75 * points_per_corner(radius) * angle / (math.pi / 2)))

    def smooth(corners: Sequence[Point], angle: float) -> list[Point]:
        path = gf.path.smooth(
            corners, radius=radius, bend=gf.path.euler, use_eff=False, npoints=points(angle)
        )
        return [(float(x), float(y)) for x, y in path.points]

    def draw(corners: Sequence[Point]) -> list[Point]:
        height = abs(corners[-1][1] - corners[0][1])
        if len(corners) == 2:
            return list(corners)
        if len(corners) != 4 or height >= 2 * room:
            return smooth(corners, math.pi / 2)
        # 高度差放不下兩個直角彎時走斜線 / a slanted line where two right-angle bends do not fit
        (x0, y0), (lane, _), _, (x1, y1) = corners
        angle = math.acos(1.0 - height / (2.0 * room))
        half = height / 2.0 / math.tan(angle)
        return smooth([(x0, y0), (lane - half, y0), (lane + half, y1), (x1, y1)], angle)

    corner = gf.path.euler(radius=radius, angle=90, use_eff=False, npoints=points(math.pi / 2))
    return Bends(radius, room, float(corner.points[-1].sum() - corner.length()), draw)


def gdsfactory_component(device: Device, pdk: PDKAdapter) -> Any:
    """裝置晶片上的部分，為可以接著設計的 ``gdsfactory.Component``。
    The on-chip part of a device, as a ``gdsfactory.Component`` that can be developed further.

    Raises:
        HardwareError: HW-E007，裝置沒有晶片元件、PDK 沒有所需的圖層，或缺少 gdsfactory / the device has no on-chip
            parts, the PDK lacks a layer, or gdsfactory is missing.
    """
    gf, kf = _packages()
    kdb, core = kf.kdb, gds_layer(pdk, "core")

    def cell(name: str) -> Any:
        c = gf.Component()
        c.kdb_cell.name = name  # 再次產生時沿用同一個名稱 / the same name when it is made again
        return c

    def put(c: Any, layer: tuple[int, int], shape: Any) -> None:
        c.shapes(gf.kcl.layer(*layer)).insert(shape)

    def port(c: Any, name: str, at: Point, side: int, width: float, layer: tuple[int, int]) -> None:
        # 埠寬必須是偶數 nm / the width of a port has to be an even number of nm
        even = 0.002 * math.ceil(width / 0.002 - 1e-6)
        kind = "optical" if layer == core else "electrical"
        c.add_port(name=name, center=at, orientation=side, width=even, layer=layer, port_type=kind)

    def path(c: Any, points: Sequence[Point], width: float) -> None:
        put(c, core, kdb.DPath([kdb.DPoint(x, y) for x, y in points], width))

    with _active(gdsfactory_pdk(pdk)):
        chip = plan_chip(device, pdk, _euler_bends(bend_radius_um(pdk)))
        top = cell(f"top${device.id}")
        for cid, d in chip.drawn.items():
            c = cell(f"{device.components[cid].type}${cid}")
            for points, width in d.paths:
                path(c, points, width)
            for name, at in d.ports.items():
                port(c, name, at, 0 if at[0] > d.width / 2 else 180, chip.width, core)
                put(c, LABEL_LAYER, kdb.DText(name, *at))
            metal = [*(("heater", b) for b in d.heaters), *(("electrode", b) for b in d.electrodes)]
            for n, (role, (x0, y0, x1, y1)) in enumerate(metal):
                layer, y = gds_layer(pdk, role), (y0 + y1) / 2
                put(c, layer, kdb.DBox(x0, y0, x1, y1))
                port(c, f"e{2 * n + 1}", (x0, y), 180, y1 - y0, layer)
                port(c, f"e{2 * n + 2}", (x1, y), 0, y1 - y0, layer)
            placed = top.add_ref(c, name=cid)
            placed.move(chip.plan.origin[cid])
            for n in range(1, 2 * len(metal) + 1):
                top.add_port(name=f"{cid}.e{n}", port=placed.ports[f"e{n}"])
        for n, route in enumerate(chip.plan.routes, 1):
            c, points = cell(f"route${n}"), chip.bends.draw(route.corners)
            path(c, points, chip.width)
            c.info.update(
                {"from": route.src, "to": route.dst, "length": LayoutPath(tuple(points), 0.0).length_m / _UM}
            )
            port(c, "o1", points[0], 180, chip.width, core)
            port(c, "o2", points[-1], 0, chip.width, core)
            placed = top.add_ref(c, name=f"route_{n}")
            for name, end in (("o1", route.src), ("o2", route.dst)):
                if end.startswith("io:"):
                    top.add_port(name=end, port=placed.ports[name])
                    put(top, LABEL_LAYER, kdb.DText(end, *chip.plan.facets[end[3:]]))
        put(top, CHIP_LAYER, kdb.DBox(*chip.plan.outline[0], *chip.plan.outline[1]))
        for text, at in chip.notes:
            put(top, (LABEL_LAYER[0], 1), kdb.DText(text, *at))
    return top


def export_gdsfactory(device: Device, pdk: PDKAdapter, path: str | Path) -> None:
    """以 gdsfactory 把裝置晶片上的部分寫成 GDS；相同輸入產生相同檔案。
    Write the on-chip part of a device as GDS with gdsfactory; the same input gives the same file.

    Raises:
        HardwareError: 同 :func:`gdsfactory_component` / as :func:`gdsfactory_component`.
    """
    chip = gdsfactory_component(device, pdk)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    chip.write_gds(Path(path))
