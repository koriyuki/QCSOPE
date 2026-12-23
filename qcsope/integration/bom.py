"""物料清單（BOM）匯出（spec §12.6.2 規則 4、``qcsope bom``）/ bill-of-materials export."""

from __future__ import annotations

import csv
import io
import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields
from typing import Any, Literal

from qcsope.hardware import Device
from qcsope.hardware.binding import bound_parts
from qcsope.integration.catalog import PartCatalog

__all__ = ["BomLine", "bom_lines", "bom_warnings", "export_bom"]


@dataclass(frozen=True)
class BomLine:
    """BOM 的一列 / one BOM line.

    Attributes:
        origin: ``real``、``stand_in``，或 ``unbound``（沒有綁定零件）/ or ``unbound`` (no part bound).
    """

    quantity: int
    component_type: str
    manufacturer: str
    part_number: str
    revision: str
    lifecycle: str
    origin: str
    sha256: str
    datasheet_url: str
    components: str


def _counts(device: Device) -> Mapping[str, int]:
    """每個元件的實體數量：FBQC 模組的 ``count`` 倍數（spec §10.5）/ physical copies of each component:
    the ``count`` of the FBQC module it belongs to (spec §10.5)."""
    out = dict.fromkeys(device.components, 1)
    fbqc: Any = device.raw.get("fbqc") or {}
    lines = fbqc.get("delay_lines") or []
    for item in [fbqc.get("switch"), *lines]:
        if isinstance(item, Mapping) and item.get("component") in out:
            out[str(item["component"])] = int(item["count"])
    return out


def bom_lines(device: Device, catalog: PartCatalog, *, scale_modules: bool = False) -> list[BomLine]:
    """依零件彙總（預設數量 = QHDL 中的元件數）/ one line per part (quantity = components in the QHDL).

    Args:
        scale_modules: 延遲線與開關乘上 ``fbqc`` 區塊宣告的 ``count`` / multiply delay lines and
            switches by the ``count`` declared in the ``fbqc`` block.
    """
    parts = bound_parts(device.raw)
    per = _counts(device) if scale_modules else dict.fromkeys(device.components, 1)
    groups: dict[tuple[str, str], list[str]] = {}
    for cid, comp in sorted(device.components.items()):
        groups.setdefault((comp.type, str(parts.get(cid, {}).get("part", ""))), []).append(cid)
    out = []
    for (ctype, ref), ids in sorted(groups.items()):
        rec = parts.get(ids[0], {}) if ref else {}
        url = catalog.parts[ref].provenance.url if ref in catalog.parts else ""
        out.append(
            BomLine(
                sum(per[i] for i in ids),
                ctype,
                str(rec.get("manufacturer", "")),
                str(rec.get("part_number", "")),
                str(rec.get("revision", "")),
                str(rec.get("lifecycle", "")),
                str(rec.get("origin", "unbound")),
                str(rec.get("sha256", "")),
                url,
                " ".join(ids),
            )
        )
    return out


def bom_warnings(lines: list[BomLine]) -> list[str]:
    """停產、不建議採用、替代或未綁定的零件 / obsolete, NRND, stand-in or unbound parts."""
    out = []
    for ln in lines:
        name = f"{ln.manufacturer}:{ln.part_number}@{ln.revision}"
        if ln.lifecycle == "obsolete":
            out.append(f"{name} 已停產（{ln.quantity} 個）/ is obsolete ({ln.quantity} used)")
        elif ln.lifecycle == "nrnd":
            out.append(f"{name} 不建議用於新設計 / is not recommended for new designs")
    n = Counter({"stand_in": 0, "unbound": 0})
    for ln in lines:
        n[ln.origin] += ln.quantity
    if n["stand_in"]:
        out.append(
            f"{n['stand_in']} 個元件使用替代零件，不可採購 / components use stand-in parts, not orderable"
        )
    if n["unbound"]:
        out.append(f"{n['unbound']} 個元件沒有綁定零件 / components have no part bound")
    return out


def export_bom(
    device: Device,
    catalog: PartCatalog,
    fmt: Literal["csv", "json"] = "csv",
    *,
    scale_modules: bool = False,
) -> str:
    """匯出 BOM（spec §12.6.2）/ export the BOM (spec §12.6.2). Raises: ValueError 未知格式."""
    lines = bom_lines(device, catalog, scale_modules=scale_modules)
    if fmt == "json":
        doc = {
            "schema": "qcsope.bom/0.1",
            "device_id": device.id,
            "device_hash": device.hash(),
            "data_pack": (device.data_pack() or {}).get("name"),
            "lines": [asdict(ln) for ln in lines],
            "warnings": bom_warnings(lines),
        }
        return json.dumps(doc, indent=1, ensure_ascii=False)
    if fmt != "csv":
        raise ValueError(f"unknown BOM format {fmt!r} / 未知的 BOM 格式（csv | json）")
    buf = io.StringIO()
    w = csv.DictWriter(buf, [f.name for f in fields(BomLine)], lineterminator="\n")
    w.writeheader()
    w.writerows(asdict(ln) for ln in lines)
    return buf.getvalue()
