"""晶片版圖測試的共用工具 / shared helpers of the chip-layout tests."""

from __future__ import annotations

import json
import math
import random
from collections.abc import Callable
from itertools import combinations
from pathlib import Path
from typing import Any

import yaml

from qcsope.experiment.presets import device_path
from qcsope.hardware import Device, load_device
from qcsope.hardware.yamlio import load_file
from qcsope.integration import PDKAdapter, load_pdk
from qcsope.integration import pdk as pdk_module
from qcsope.integration.layout_io import ON_CHIP_TYPES

CORE = (1, 0)
MIN_ANGLE = math.radians(25.0)
#: 內建裝置中有晶片的每一個 / every built-in device that has a chip
CHIPS = [
    p
    for p in sorted(device_path("p1_small").parent.glob("*.qhdl.yaml"))
    if any(c.type in ON_CHIP_TYPES for c in load_device(p).components.values())
]


def name(path: Path) -> str:
    return path.name.split(".")[0]


def process(folder: Path, edit: Callable[[dict[str, Any]], Any]) -> PDKAdapter:
    """改動過的示範製程 / the demonstration process after an edit of its file."""
    source = Path(pdk_module.__file__).parent / "datapacks" / "standin" / "pdk" / "demo_sin.pdk.yaml"
    doc = yaml.safe_load(source.read_text(encoding="utf-8"))
    edit(doc)
    f = folder / "process.pdk.yaml"
    f.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return load_pdk(f)


def min_radius(um: float) -> Callable[[dict[str, Any]], Any]:
    return lambda doc: doc["design_rules"].update(min_bend_radius={"value": um, "unit": "um"})


def wiring(device: Device) -> tuple[set[tuple[str, str]], set[str]]:
    """QHDL 中晶片內的連線，以及接到晶片外的光埠 / the connections inside the chip, and the optical ports that leave it."""
    on = {c for c, d in device.components.items() if d.type in ON_CHIP_TYPES}
    inside, outside = set(), set()
    for link in device.connections:
        ends = [link.src, link.dst]
        here = [e for e in ends if e.partition(".")[0] in on]
        if len(here) == 2:
            inside.add((min(ends), max(ends)))
        elif here:
            cid, _, port = here[0].partition(".")
            kind = device.components[cid].port(port)
            if kind is not None and kind.kind.startswith("optical"):
                outside.add(here[0])
    return inside, outside


def waveguides(gds: Path) -> list[tuple[str, float, list[Any]]]:
    """GDS 檔中每條波導的多邊形，不經過 LayoutIO / the polygons of every waveguide in a GDS file, read
    without LayoutIO: (owner, width, polygons)."""
    import gdstk

    lib = gdstk.read_gds(gds, unit=1e-6)
    top = next(c for c in lib.cells if c.name.startswith("top$"))
    out = [(f"route{i}", float(p.widths()[0][0]), p.to_polygons()) for i, p in enumerate(top.paths)]
    for ref in top.references:
        polys = [g for g in ref.get_polygons() if (g.layer, g.datatype) == CORE]
        # 同一元件的兩軌故意靠近，不比對 / the two rails of a component are close on purpose
        if polys:
            out.append((ref.cell.name, 0.7, polys))
    return out


def conflicts(gds: Path, gap: float) -> list[tuple[str, str, float]]:
    """以 gdstk 的多邊形布林運算找出不是交叉的接觸，與繞線程式無關 / contacts that are not crossings, by
    gdstk polygon booleans, independent of the router."""
    import gdstk

    items = []
    for owner, w, polys in waveguides(gds):
        grown = gdstk.offset(polys, gap / 2, join="miter", use_union=True)
        boxes = [g.bounding_box() for g in grown]
        items.append(
            (
                owner,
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


def shuffled(seed: int, folder: Path) -> Device:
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
