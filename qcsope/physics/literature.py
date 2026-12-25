"""文獻預設值與未查證常數（spec §0 ``[verify]``、§5.2、§22、§27.E/F）。

Literature defaults and unverified constants (spec §0 ``[verify]``, §5.2, §22, §27.E/F).

:func:`preset_table` 讀取 ``devices/photonic/presets/<name>.yaml``（§27.E：每個值附文獻 key 與 verified
狀態）。:func:`unverified_constants` 列出一個裝置實際用到、但尚未逐字對照原文的常數：

- 材料色散係數或 dn/dT（``physics/materials/data/materials.yaml`` 的 ``verified`` / ``dn_dT_verified``）；
- 與預設表中 ``verified: false`` 的數值相同的設計參數（裝置沿用了未核對的文獻預設值）；
- 裝置用到的元件型別所引用、標為 ``needs_verify`` 的文獻（``hardware.registry.BIBLIOGRAPHY``）。

:func:`preset_table` reads ``devices/photonic/presets/<name>.yaml`` (§27.E: a bibliography key and a
verified flag for every value). :func:`unverified_constants` lists the constants a device actually uses
that have not been checked word-for-word against their source: material dispersion / dn/dT data,
design parameters equal to an unverified preset-table value, and ``needs_verify`` references cited by
the component types the device uses. Backends copy the list into the run manifest
(``unverified_constants``) and one ``[verify] …`` line per item into ``warnings``.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from qcsope.hardware import Device
from qcsope.hardware.model import FieldValue
from qcsope.hardware.registry import BIBLIOGRAPHY, LAYERS, Layer
from qcsope.hardware.registry.photonic import PHOTONIC_SPECS
from qcsope.hardware.yamlio import safe_load
from qcsope.physics.materials.sellmeier import MATERIALS_FILE
from qcsope.resources import data_dir
from qcsope.units import parse_quantity

__all__ = [
    "DEFAULT_PRESET_DIR",
    "DerivedEntry",
    "PresetEntry",
    "PresetTable",
    "known_deviations",
    "literature_manifest_fields",
    "preset_table",
    "unverified_constants",
]

DEFAULT_PRESET_DIR = data_dir("devices") / "photonic" / "presets"
LITERATURE_DIR = data_dir("data") / "literature"


@dataclass(frozen=True, slots=True)
class PresetEntry:
    """預設表的一列 / one row of the preset table.

    ``layer``：參數所在的 QHDL 層。``design``（預設）；``fabrication`` 的值為分布的 σ；``calibration`` 為校正後的
    典型值，裝置各有自己的量測值 / the QHDL layer of the parameter: ``design`` (default); ``fabrication``,
    where the value is the σ of the distribution; ``calibration``, a typical calibrated value (each device
    has its own measurement).
    """

    type: str
    param: str
    value_si: float
    value: float
    unit: str
    refs: tuple[str, ...]
    verified: bool
    bound: str | None  # None | "min" | "max"
    layer: Layer = "design"

    def device_value(self, layers: Mapping[Layer, Mapping[str, FieldValue]]) -> float | None:
        """裝置在此列的層與參數上的值（SI；fabrication 為 σ）；沒有時為 None / the device's value for this
        row's layer and parameter (SI; σ for fabrication), None if absent."""
        fv = layers.get(self.layer, {}).get(self.param)
        if fv is None:
            return None
        if self.layer == "fabrication":
            return (
                None
                if fv.distribution is None or fv.distribution.kind == "lognormal"
                else fv.distribution.sigma
            )
        return None if fv.value_si is None else float(fv.value_si)

    def matches(self, value_si: float) -> bool:
        """裝置值是否就是這個預設值 / whether a device value is this default."""
        if self.bound == "min":
            return value_si >= self.value_si * (1 - 1e-9)
        if self.bound == "max":
            return value_si <= self.value_si * (1 + 1e-9)
        return math.isclose(value_si, self.value_si, rel_tol=1e-6, abs_tol=0.0)


@dataclass(frozen=True, slots=True)
class DerivedEntry:
    """光源的量測值（由模型推導，不是 QHDL 參數）/ a measured source figure derived by the model."""

    type: str
    quantity: str
    value: float
    tolerance: float
    refs: tuple[str, ...]
    verified: bool


@dataclass(frozen=True, slots=True)
class PresetTable:
    """一個 preset 的文獻預設表 / the literature table of one preset."""

    name: str
    entries: tuple[PresetEntry, ...]
    derived: tuple[DerivedEntry, ...]


def _si(value: float, unit: str) -> float:
    return float(value) if unit == "1" else parse_quantity({"value": value, "unit": unit}, unit)


@cache
def preset_table(name: str = "literature_2026", directory: Path | None = None) -> PresetTable:
    """讀取預設表 / load a preset table."""
    doc = safe_load(((directory or DEFAULT_PRESET_DIR) / f"{name}.yaml").read_text(encoding="utf-8"))
    entries = tuple(
        PresetEntry(
            type=str(e["type"]),
            param=str(e["param"]),
            value_si=_si(float(e["value"]), str(e["unit"])),
            value=float(e["value"]),
            unit=str(e["unit"]),
            refs=tuple(str(r) for r in e.get("refs") or ()),
            verified=bool(e["verified"]),
            bound=None if e.get("bound") is None else str(e["bound"]),
            layer=next(ly for ly in LAYERS if ly == e.get("layer", "design")),
        )
        for e in doc.get("entries") or ()
    )
    derived = tuple(
        DerivedEntry(
            type=str(e["type"]),
            quantity=str(e["quantity"]),
            value=float(e["value"]),
            tolerance=float(e["tolerance"]),
            refs=tuple(str(r) for r in e.get("refs") or ()),
            verified=bool(e["verified"]),
        )
        for e in doc.get("derived") or ()
    )
    return PresetTable(str(doc.get("preset", name)), entries, derived)


@cache
def _material_flags() -> dict[str, tuple[str, bool, bool]]:
    """材料 → (文獻 key, 係數已核對, dn/dT 已核對)；多軸材料取所有軸皆核對 / per-material flags."""
    raw = safe_load(MATERIALS_FILE.read_text(encoding="utf-8"))
    out = {}
    for name, entry in raw.items():
        axes = list((entry.get("axes") or {}).values())
        coeff = all(bool(a.get("verified", False)) for a in axes)
        dndt = all(bool(a.get("dn_dT_verified", False)) for a in axes)
        out[str(name)] = (str(entry.get("reference", "")), coeff, dndt)
    return out


def _blocks(device: Device) -> Iterator[tuple[str, str, Mapping[Layer, Mapping[str, FieldValue]]]]:
    """(名稱, 型別, 層 → 欄位)：元件與 template（只有 design）/ (name, type, layer → fields) of components and
    templates (design only)."""
    for cid, comp in sorted(device.components.items()):
        yield cid, comp.type, comp.values
    for tid, tmpl in sorted(device.templates.items()):
        yield tid, tmpl.type, {"design": tmpl.values}


def unverified_constants(device: Device, preset: str = "literature_2026") -> list[dict[str, Any]]:
    """裝置用到的未查證常數（依種類、名稱排序且去重）/ unverified constants the device uses.

    每筆 / each item: ``{"kind": "material"|"parameter"|"reference", "name", "refs", "detail"}``。
    """
    table = preset_table(preset)
    flags = _material_flags()
    items: dict[tuple[str, str], dict[str, Any]] = {}
    types: set[str] = set()
    for _name, ctype, layers in _blocks(device):
        types.add(ctype)
        for fv in layers.get("design", {}).values():
            if fv.text is not None and fv.text in flags:
                ref, coeff, dndt = flags[fv.text]
                if not (coeff and dndt):
                    what = [w for w, ok in (("dispersion", coeff), ("dn_dT", dndt)) if not ok]
                    items[("material", fv.text)] = {
                        "kind": "material",
                        "name": fv.text,
                        "refs": [ref],
                        "detail": "+".join(what),
                    }
        for e in table.entries:
            used = e.device_value(layers) if e.type == ctype else None
            if e.verified or used is None:
                continue
            if e.matches(used):
                key = f"{e.type}.{e.param}"
                items[("parameter", key)] = {
                    "kind": "parameter",
                    "name": key,
                    "refs": list(e.refs),
                    "detail": f"{e.value:g} {e.unit} ({table.name})",
                }
    for ctype in sorted(types):
        spec = PHOTONIC_SPECS.get(ctype)
        for ref in spec.references if spec is not None else ():
            bib = BIBLIOGRAPHY.get(ref)
            if bib is not None and bib.needs_verify:
                items[("reference", ref)] = {
                    "kind": "reference",
                    "name": ref,
                    "refs": [ref],
                    "detail": bib.citation,
                }
    return [items[k] for k in sorted(items)]


@cache
def _limitations() -> tuple[dict[str, Any], ...]:
    """``data/literature`` 中帶 ``model_limitation`` 的數據（§22 已知偏差）/ data with known deviations."""
    out = []
    for path in sorted(LITERATURE_DIR.glob("*.yaml")):
        doc = safe_load(path.read_text(encoding="utf-8"))
        for d in doc.get("data") or ():
            lim = d.get("model_limitation")
            if lim:
                out.append(
                    {
                        "key": str(d["key"]),
                        "paper": str(doc["paper"]),
                        "quantity": str(d["quantity"]),
                        "literature": float(d["value"]),
                        "predicted": float(lim["predicted"]),
                        "applies_to": {str(k): str(v) for k, v in (lim.get("applies_to") or {}).items()},
                        "reason_zh": str(lim["reason_zh"]),
                        "reason_en": str(lim["reason_en"]),
                    }
                )
    return tuple(out)


def _primitives(device: Device) -> set[str]:
    fb = device.raw.get("fbqc")
    out: set[str] = set()
    if isinstance(fb, Mapping):
        for group in fb.values():
            if isinstance(group, Mapping):
                for v in group.values():
                    if isinstance(v, Mapping) and "primitive" in v:
                        out.add(str(v["primitive"]))
    return out


def known_deviations(device: Device) -> list[dict[str, Any]]:
    """裝置用到的模型層級中，已知與文獻不符的量（§22 誠實量化）/ known literature deviations of the
    model levels this device uses: a component type at a fidelity level, or an FBQC primitive."""
    levels = dict(device.fidelity_levels())
    used = {(device.components[cid].type, lvl) for cid, lvl in levels.items()}
    prims = _primitives(device)
    out = []
    for lim in _limitations():
        a = lim["applies_to"]
        if "primitive" in a:
            hit = a["primitive"] in prims
        else:
            hit = (a.get("component_type", ""), a.get("fidelity", "")) in used
        if hit:
            out.append({k: v for k, v in lim.items() if k != "applies_to"} | {"applies_to": dict(a)})
    return out


def literature_manifest_fields(device: Device, warnings: list[str] | tuple[str, ...] = ()) -> dict[str, Any]:
    """run manifest 的文獻欄位：``unverified_constants``、``calibration_deviations`` 與附加的
    ``warnings``（每項一行 ``[verify]`` / ``[calibration]``）。
    Manifest fields: ``unverified_constants``, ``calibration_deviations`` and ``warnings`` with one
    ``[verify]`` / ``[calibration]`` line per item."""
    items = unverified_constants(device)
    devs = known_deviations(device)
    lines = [f"[verify] {it['kind']} {it['name']}: {it['detail']}" for it in items]
    lines += [
        f"[calibration] {d['key']} {d['quantity']}: model {d['predicted']:g} vs {d['paper']} "
        f"{d['literature']:g} ({d['reason_en']})"
        for d in devs
    ]
    return {"unverified_constants": items, "calibration_deviations": devs, "warnings": [*warnings, *lines]}
