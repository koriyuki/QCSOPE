"""晶圓廠製程資料（PDK）的轉接（spec §12.6.3）。

Process design kit (PDK) adapters (spec §12.6.3).

``PDKAdapter`` 是外掛介面（entry point ``qcsope.pdks``）。多數情況不需要寫程式：把晶圓廠的層堆疊、元件模型、
製程變異與設計規則寫成一個 ``*.pdk.yaml``，由 :class:`YamlPDK` 讀取。
``PDKAdapter`` is the plug-in interface (entry point ``qcsope.pdks``). Usually no code is needed: write
the foundry's layer stack, cell models, process variation and design rules into one ``*.pdk.yaml`` and
:class:`YamlPDK` reads it.

PDK 的值怎麼進入模擬 / how PDK data reaches the simulation:

* 層堆疊 → 波導的 ``core``、``cladding``、``height``（材料色散模型，spec §7.1）/ layer stack → waveguide
  ``core``, ``cladding`` and ``height`` (material dispersion models, spec §7.1).
* 元件模型 → 對應型別的元件與 template 的 design 欄位 / cell models → design fields of components and
  templates of that type.
* 製程角與統計分布 → fabrication 層 / corners and statistical distributions → the fabrication layer.
"""

from __future__ import annotations

import hashlib
import math
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

import yaml

from qcsope.errors import HardwareError, QHDLUnitError, choices
from qcsope.hardware import Device, FabricationOverlay
from qcsope.hardware.binding import ORIGIN_REAL, ORIGIN_STAND_IN
from qcsope.hardware.registry import REGISTRY, get_spec
from qcsope.hardware.s_parameters import S_PARAMETERS, replaced_by_file
from qcsope.hardware.yamlio import safe_load
from qcsope.integration.profiles import as_mapping, check_fields
from qcsope.physics.materials import Material, get_material, material_names
from qcsope.units import parse_quantity

__all__ = [
    "CORNER_STATISTICAL",
    "CORNER_TYPICAL",
    "CellModel",
    "DesignRules",
    "LayerStack",
    "PDKAdapter",
    "StackLayer",
    "YamlPDK",
    "fabrication_overlay",
    "load_pdk",
    "pdk_fields",
]

CORNER_TYPICAL = "typical"
CORNER_STATISTICAL = "statistical"
_OPTICAL_ROLES = ("core", "cladding")
_ROLES = (*_OPTICAL_ROLES, "substrate", "heater", "metal", "electrode", "opening")
_PDK_KEYS = frozenset(
    {
        "pdk_schema", "name", "version", "foundry", "description", "origin", "design_wavelength",
        "layer_stack", "cells", "process_variation", "design_rules",
    }
)  # fmt: skip


def _error(source: str, zh: str, en: str, hint_zh: str = "", hint_en: str = "") -> HardwareError:
    return HardwareError("HW-E007", f"{source}：{zh}", f"{source}: {en}", hint_zh, hint_en)


@dataclass(frozen=True)
class StackLayer:
    """一層材料 / one layer of the stack.

    Attributes:
        role: ``core``、``cladding``、``substrate``、``heater``、``metal``、``electrode`` 或 ``opening``。
        z_bottom_m / thickness_m: 高度位置與厚度（以埋氧層頂面為 0）/ position and thickness (0 = top of
            the buried oxide).
        gds: GDS (layer, datatype)；沒有圖樣的整面材料為 None / None for unpatterned films.
    """

    name: str
    material: str
    role: str
    thickness_m: float
    z_bottom_m: float
    gds: tuple[int, int] | None = None


@dataclass(frozen=True)
class LayerStack:
    """層堆疊 / the layer stack."""

    layers: tuple[StackLayer, ...]

    def role(self, role: str) -> StackLayer:
        """Raises: KeyError 沒有該角色的層 / no layer with that role."""
        for ly in self.layers:
            if ly.role == role:
                return ly
        raise KeyError(role)

    def has(self, role: str) -> bool:
        return any(ly.role == role for ly in self.layers)

    def materials(self) -> Mapping[str, Material]:
        """光學層 → 材料色散模型（spec §7.1）/ optical layer → material dispersion model (spec §7.1)."""
        return {ly.name: get_material(ly.material) for ly in self.layers if ly.role in _OPTICAL_ROLES}


@dataclass(frozen=True)
class CellModel:
    """晶圓廠元件的模型：QHDL design 欄位的值 / a foundry cell's model: values of QHDL design fields."""

    component_type: str
    params: Mapping[str, Any]
    footprint_m: tuple[float, float] | None = None

    def si(self, name: str) -> float:
        """參數的 SI 值 / a parameter in SI. Raises: KeyError."""
        spec = get_spec(self.component_type)
        assert spec is not None
        return parse_quantity(self.params[name], spec.design_fields[name].dimension)

    def coupling_per_m(self, gap_m: float) -> float:
        """方向耦合器 κ(gap) = κ₀·exp(−(gap − gap₀)/d)（1/m）/ directional-coupler κ(gap) in 1/m."""
        return self.si("kappa0") * math.exp(-(gap_m - self.si("kappa_gap0")) / self.si("decay_length"))


@dataclass(frozen=True)
class DesignRules:
    """設計規則（SI）/ design rules (SI)."""

    min_width_m: float
    min_gap_m: float
    min_bend_radius_m: float
    grid_m: float = 1e-9


class PDKAdapter(ABC):
    """一個晶圓廠製程（spec §12.6.3）/ one foundry process (spec §12.6.3)."""

    name: str
    version: str
    origin: str = ORIGIN_REAL

    @abstractmethod
    def layer_stack(self) -> LayerStack: ...

    @abstractmethod
    def process_variation(self, corner: str = CORNER_STATISTICAL) -> FabricationOverlay:
        """製程變異；條目的鍵為 ``<元件型別>.<fabrication 欄位>``，以 :func:`fabrication_overlay` 展開到
        裝置 / process variation keyed by ``<component type>.<fabrication field>``; expand it onto a
        device with :func:`fabrication_overlay`."""

    @abstractmethod
    def cell_models(self) -> Mapping[str, CellModel]: ...

    @abstractmethod
    def design_rules(self) -> DesignRules: ...

    def corners(self) -> tuple[str, ...]:
        """可用的製程角 / the available corners."""
        return (CORNER_TYPICAL, CORNER_STATISTICAL)

    @property
    def ref(self) -> str:
        """provenance 的來源字串 / source string for provenance."""
        tag = " [stand-in]" if self.origin == ORIGIN_STAND_IN else ""
        return f"pdk:{self.name}@{self.version}{tag}"


class YamlPDK(PDKAdapter):
    """由 ``*.pdk.yaml`` 建立的 PDK / a PDK read from a ``*.pdk.yaml``.

    Raises:
        HardwareError: HW-E007 格式錯誤、未知材料，或欄位不存在 / malformed file, unknown material or field.
    """

    def __init__(self, doc: Any, source: str, *, origin: str = ORIGIN_REAL, sha256: str = "") -> None:
        if not isinstance(doc, Mapping):
            raise _error(
                source,
                "PDK 檔必須是對應表",
                "a PDK file must be a mapping",
                f"第一層要是 pdk_schema:、name: 這類「鍵: 值」，目前是 {type(doc).__name__}",
                "the outermost level holds keys such as pdk_schema: and name:, but here it is a "
                f"{type(doc).__name__}",
            )
        extra = sorted(set(doc) - _PDK_KEYS)
        if extra:
            raise _error(
                source,
                f"含未知鍵 {extra}",
                f"unknown keys {extra}",
                f"可用的鍵：{', '.join(sorted(_PDK_KEYS))}",
                f"available keys: {', '.join(sorted(_PDK_KEYS))}",
            )
        if str(doc.get("pdk_schema", "")).split(".")[0] != "1":
            raise _error(
                source,
                "pdk_schema 必須是 1.x",
                "pdk_schema must be 1.x",
                f"目前為 {doc.get('pdk_schema')!r}；依 1.0 的格式寫檔並設 pdk_schema: '1.0'",
                f"got {doc.get('pdk_schema')!r}; write the file in the 1.0 format and set pdk_schema: '1.0'",
            )
        for key in ("name", "version", "layer_stack", "design_rules"):
            if not doc.get(key):
                raise _error(
                    source,
                    f"缺少 {key}",
                    f"missing {key}",
                    f"加上 {key}: ；寫法見內建範例 datapacks/standin/pdk/demo_sin.pdk.yaml",
                    f"add {key}:, written as in the built-in example datapacks/standin/pdk/demo_sin.pdk.yaml",
                )
        self.name, self.version = str(doc["name"]), str(doc["version"])
        self.origin = ORIGIN_STAND_IN if ORIGIN_STAND_IN in (origin, doc.get("origin")) else ORIGIN_REAL
        self.sha256 = sha256
        self.source = source
        self._stack = self._parse_stack(doc["layer_stack"])
        self._cells = self._parse_cells(self._map(doc.get("cells"), "cells"))
        self._variation = self._parse_variation(self._map(doc.get("process_variation"), "process_variation"))
        r = self._map(doc["design_rules"], "design_rules")
        self._rules = DesignRules(
            self._positive(r.get("min_width"), "design_rules.min_width"),
            self._positive(r.get("min_gap"), "design_rules.min_gap"),
            self._positive(r.get("min_bend_radius"), "design_rules.min_bend_radius"),
            self._positive(r.get("grid", {"value": 1, "unit": "nm"}), "design_rules.grid"),
        )

    def _map(self, raw: Any, name: str) -> dict[str, Any]:
        return as_mapping(raw, f"{self.source}: {name}", "HW-E007")

    def _len(self, raw: Any, name: str) -> float:
        try:
            return parse_quantity(raw, "length")
        except QHDLUnitError as exc:
            raise _error(
                self.source,
                f"{name}：{exc.message_zh}",
                f"{name}: {exc.message_en}",
                exc.hint_zh,
                exc.hint_en,
            ) from exc

    def _positive(self, raw: Any, name: str) -> float:
        x = self._len(raw, name)
        if not (math.isfinite(x) and x > 0):
            raise _error(
                self.source,
                f"{name} 必須大於 0，得到 {raw}",
                f"{name} must be positive, got {raw}",
                "給有限的長度，例如 {value: 300, unit: nm}",
                "give a finite length, e.g. {value: 300, unit: nm}",
            )
        return x

    def _parse_stack(self, raw: Any) -> LayerStack:
        if not isinstance(raw, list):
            raise _error(
                self.source,
                "layer_stack 必須是各層的清單",
                "layer_stack must be a list of layers",
                "每層一項，以 - 開頭，例如 - {name: core, material: Si3N4, role: core, thickness: {value: "
                "300, unit: nm}}",
                "write one item per layer, e.g. - {name: core, material: Si3N4, role: core, thickness: "
                "{value: 300, unit: nm}}",
            )
        out = []
        for i, entry in enumerate(raw, 1):
            ly = self._map(entry, f"layer_stack[{i}]")
            if not ly.get("name"):
                raise _error(
                    self.source,
                    f"layer_stack 第 {i} 層缺少 name",
                    f"layer {i} of layer_stack has no name",
                    "為它加上名稱，例如 name: core",
                    "give it a name, e.g. name: core",
                )
            where = f"layer_stack[{ly['name']}]"
            role, mat = str(ly.get("role")), str(ly.get("material"))
            if role not in _ROLES:
                raise _error(
                    self.source,
                    f"未知的層角色 '{role}'",
                    f"unknown layer role '{role}'",
                    f"可用的角色：{', '.join(_ROLES)}",
                    f"available roles: {', '.join(_ROLES)}",
                )
            if role in _OPTICAL_ROLES and mat not in material_names():
                raise _error(
                    self.source,
                    f"沒有材料 '{mat}' 的色散模型",
                    f"no dispersion model for material '{mat}'",
                    f"可用：{', '.join(material_names())}",
                    f"available: {', '.join(material_names())}",
                )
            gds = ly.get("gds")
            if gds is not None and not (
                isinstance(gds, list) and len(gds) == 2 and all(type(v) is int and v >= 0 for v in gds)
            ):
                raise _error(
                    self.source,
                    f"{where}.gds 必須是 [layer, datatype]，得到 {gds!r}",
                    f"{where}.gds must be [layer, datatype], got {gds!r}",
                    "寫成兩個非負整數，例如 gds: [1, 0]；沒有圖樣的整面材料省略 gds",
                    "write two non-negative integers, e.g. gds: [1, 0], and omit gds for an unpatterned film",
                )
            out.append(
                StackLayer(
                    str(ly["name"]),
                    mat,
                    role,
                    self._positive(ly.get("thickness"), f"{where}.thickness"),
                    self._len(ly.get("z_bottom", {"value": 0, "unit": "um"}), f"{where}.z_bottom"),
                    (int(gds[0]), int(gds[1])) if gds is not None else None,
                )
            )
        stack = LayerStack(tuple(out))
        for role in _OPTICAL_ROLES:
            if not stack.has(role):
                raise _error(
                    self.source,
                    f"layer_stack 沒有 {role} 層",
                    f"layer_stack has no {role} layer",
                    f"加上一層 role: {role}；計算導模需要 core 與 cladding 兩者",
                    f"add a layer with role: {role}; the guided mode needs both a core and a cladding",
                )
        return stack

    def _parse_cells(self, raw: Mapping[str, Any]) -> dict[str, CellModel]:
        out = {}
        for ctype, entry in raw.items():
            spec = get_spec(ctype)
            cell = self._map(entry, f"cells.{ctype}")
            params = self._map(cell.get("params"), f"cells.{ctype}.params")
            bad = [p for p in params if spec is None or p not in spec.design_fields]
            if spec is None or bad:
                raise _error(
                    self.source,
                    f"cells.{ctype} 的型別或欄位不存在：{bad}",
                    f"cells.{ctype}: unknown type or fields {bad}",
                    f"{f'此型別的 design 欄位：{choices(spec.design_fields, bad[0])}' if spec else f'最接近的型別：{choices(REGISTRY, ctype, 4)}'}",
                    f"{f'design fields of this type: {choices(spec.design_fields, bad[0])}' if spec else f'closest types: {choices(REGISTRY, ctype, 4)}'}",
                )
            check_fields(ctype, "design", params, f"{self.source}: cells.{ctype}", "HW-E007")
            fp = cell.get("footprint")
            if fp is not None and not (isinstance(fp, list) and len(fp) == 2):
                raise _error(
                    self.source,
                    f"cells.{ctype}.footprint 必須是兩個長度 [寬, 高]",
                    f"cells.{ctype}.footprint must be two lengths [width, height]",
                    "寫成例如 footprint: [{value: 400, unit: um}, {value: 60, unit: um}]",
                    "write e.g. footprint: [{value: 400, unit: um}, {value: 60, unit: um}]",
                )
            size = [self._positive(v, f"cells.{ctype}.footprint") for v in fp or []]
            out[ctype] = CellModel(ctype, params, (size[0], size[1]) if size else None)
        return out

    def _parse_variation(self, raw: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {CORNER_TYPICAL: {}, CORNER_STATISTICAL: {}}
        blocks = {
            CORNER_STATISTICAL: raw.get(CORNER_STATISTICAL),
            **self._map(raw.get("corners"), "process_variation.corners"),
        }
        for corner, block in blocks.items():
            entries = self._map(block, f"process_variation.{corner}")
            for key, val in entries.items():
                ctype, _, fname = key.partition(".")
                spec = get_spec(ctype)
                if spec is None or fname not in spec.fabrication_fields:
                    raise _error(
                        self.source,
                        f"process_variation 的 '{key}' 不是 fabrication 欄位",
                        f"process_variation '{key}' is not a fabrication field",
                        "鍵的格式為 <型別>.<欄位>；"
                        f"{f'可用的欄位：{choices(spec.fabrication_fields, fname)}' if spec else f'最接近的型別：{choices(REGISTRY, ctype, 4)}'}",
                        "keys read <type>.<field>; "
                        f"{f'available fields: {choices(spec.fabrication_fields, fname)}' if spec else f'closest types: {choices(REGISTRY, ctype, 4)}'}",
                    )
                if corner != CORNER_STATISTICAL and "value" not in self._map(val, f"corners.{corner}.{key}"):
                    raise _error(
                        self.source,
                        f"corners.{corner}.{key} 需要 value 與 unit（固定的偏移）",
                        f"corners.{corner}.{key} needs value and unit (a fixed shift)",
                        f"寫成例如 {key}: {{value: 15, unit: nm}}；分布（distribution）只用在 statistical",
                        f"write e.g. {key}: {{value: 15, unit: nm}}; distributions belong under "
                        "statistical only",
                    )
            if corner == CORNER_STATISTICAL:
                out[corner] = entries
            else:  # 製程角是固定的偏移 / a corner is a fixed shift
                out[corner] = {
                    k: {
                        "distribution": "normal",
                        "mean": v["value"],
                        "sigma": 0.0,
                        "unit": v.get("unit", "1"),
                    }
                    for k, v in entries.items()
                }
            for key, val in out[corner].items():
                ctype, _, fname = key.partition(".")
                where = f"{self.source}: process_variation.{corner}.{ctype}"
                check_fields(ctype, "fabrication", {fname: val}, where, "HW-E007")
        return out

    def layer_stack(self) -> LayerStack:
        return self._stack

    def corners(self) -> tuple[str, ...]:
        return tuple(self._variation)

    def process_variation(self, corner: str = CORNER_STATISTICAL) -> FabricationOverlay:
        if corner not in self._variation:
            raise _error(
                self.source,
                f"沒有製程角 '{corner}'",
                f"no process corner '{corner}'",
                f"可用：{', '.join(self._variation)}",
                f"available: {', '.join(self._variation)}",
            )
        return FabricationOverlay(
            layer="fabrication",
            entries=dict(self._variation[corner]),
            lot=f"{self.name}:{corner}",
            source=self.ref,
        )

    def cell_models(self) -> Mapping[str, CellModel]:
        return dict(self._cells)

    def design_rules(self) -> DesignRules:
        return self._rules


@dataclass(frozen=True)
class _Loaded:
    sha: str
    pdk: YamlPDK = field(compare=False)


_CACHE: dict[tuple[Path, str], _Loaded] = {}


def load_pdk(ref: str | Path, *, origin: str = ORIGIN_REAL) -> PDKAdapter:
    """載入 ``*.pdk.yaml``，或以名稱載入 ``qcsope.pdks`` 外掛 / load a ``*.pdk.yaml``, or a
    ``qcsope.pdks`` plug-in by name. Raises: HardwareError (HW-E007)."""
    p = Path(ref)
    if p.suffix in (".yaml", ".yml"):
        try:
            data = p.read_bytes().replace(b"\r\n", b"\n")
            sha = hashlib.sha256(data).hexdigest()
            hit = _CACHE.get((p, origin))
            if hit is None or hit.sha != sha:
                hit = _Loaded(
                    sha, YamlPDK(safe_load(data.decode("utf-8")), p.name, origin=origin, sha256=sha)
                )
                _CACHE[(p, origin)] = hit
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
            raise _error(
                str(p),
                f"無法讀取：{exc}",
                f"cannot read: {exc}",
                "確認路徑，並把檔案存成 UTF-8 的 YAML（以空格縮排）",
                "check the path, and save the file as UTF-8 YAML indented with spaces",
            ) from exc
        return hit.pdk
    names = []
    for ep in entry_points(group="qcsope.pdks"):
        names.append(ep.name)
        if ep.name == str(ref):
            pdk = ep.load()()
            if not isinstance(pdk, PDKAdapter):
                raise _error(
                    str(ref),
                    "外掛沒有回傳 PDKAdapter",
                    "the plug-in did not return a PDKAdapter",
                    f"qcsope.pdks 進入點要指向不帶參數、回傳 PDKAdapter 的函式；得到 {type(pdk).__name__}",
                    "the qcsope.pdks entry point must name a function without arguments that returns a "
                    f"PDKAdapter; got {type(pdk).__name__}",
                )
            return pdk
    raise _error(str(ref), "找不到 PDK", "PDK not found", f"已安裝：{names}", f"installed: {names}")


def demo_pdk() -> PDKAdapter:
    """``qcsope.pdks`` 範例外掛：內建的開放示範製程（替代資料）/ the example ``qcsope.pdks`` plug-in: the
    built-in open demonstration process (stand-in data)."""
    here = Path(__file__).resolve().parent / "datapacks" / "standin" / "pdk" / "demo_sin.pdk.yaml"
    return load_pdk(here, origin=ORIGIN_STAND_IN)


def fabrication_overlay(
    pdk: PDKAdapter, device: Device, corner: str = CORNER_STATISTICAL
) -> FabricationOverlay:
    """把製程變異展開成某裝置的 fabrication overlay；S 參數檔描述的是做出來的元件，沒有製程變異 / expand process
    variation into a device's fabrication overlay; a part described by an S-parameter file is the part as made and
    has none."""
    ov = pdk.process_variation(corner)
    entries = {
        f"{cid}.{fname}": value
        for key, value in ov.entries.items()
        for ctype, _, fname in (key.partition("."),)
        for cid, comp in device.components.items()
        if comp.type == ctype
        and not replaced_by_file(
            comp, device.templates, comp.spec.param_of("fabrication", fname), measured=False
        )
    }
    return FabricationOverlay(
        layer="fabrication", entries=entries, design_hash=device.design_hash(), lot=ov.lot, source=ov.source
    )


def _stack_params(pdk: PDKAdapter) -> dict[str, Any]:
    stack = pdk.layer_stack()
    core = stack.role("core")
    return {
        "core": core.material,
        "cladding": stack.role("cladding").material,
        "height": {"value": core.thickness_m * 1e9, "unit": "nm"},
    }


def pdk_fields(pdk: PDKAdapter, corner: str, doc: Mapping[str, Any]) -> list[dict[str, Any]]:
    """PDK 對一份 QHDL 文件提供的欄位值（``data_pack.fields`` 的格式）/ the field values a PDK supplies to
    a QHDL document (in ``data_pack.fields`` form)."""
    cells = pdk.cell_models()
    variation = pdk.process_variation(corner).entries
    templates = doc.get("templates") or {}
    out: list[dict[str, Any]] = []

    def put(target: str, kind: str, layer: str, name: str, value: Any) -> None:
        out.append(
            {
                "target": target, "kind": kind, "layer": layer, "field": name, "value": value,
                "ref": pdk.ref, "origin": pdk.origin,
            }
        )  # fmt: skip

    def as_made(design: Mapping[str, Any], fname: str) -> bool:
        """S 參數檔（元件自己的，或 MZI 兩個耦合器的）描述做出來的元件，沒有製程變異 / an S-parameter file (of the part,
        or of both couplers of an MZI) describes the part as made: no spread."""
        couplers = [(design.get(c) or {}).get("ref") for c in ("coupler_a", "coupler_b")]
        return S_PARAMETERS in design or (
            fname == "coupler_gap_deviation"
            and all(S_PARAMETERS in (templates.get(ref) or {}) for ref in couplers)
        )

    targets = [
        (str(c.get("id")), "component", str(c.get("type")), c.get("design") or {})
        for c in doc.get("components") or []
        if isinstance(c, Mapping)
    ] + [
        (str(tid), "template", str(t.get("type")), t)
        for tid, t in templates.items()
        if isinstance(t, Mapping)
    ]
    for target, kind, ctype, design in targets:
        params = dict(cells[ctype].params) if ctype in cells else {}
        # 以 cross_section 指向 template 的波導，截面由該 template 提供 / a waveguide that names a
        # cross_section template takes its cross-section from there
        if ctype == "waveguide" and "cross_section" not in design:
            params = {**_stack_params(pdk), **params}
        for name, value in params.items():
            put(target, kind, "design", name, value)
        if kind == "component":
            for key, value in variation.items():
                t, _, fname = key.partition(".")
                if t == ctype and not as_made(design, fname):
                    put(target, kind, "fabrication", fname, value)
    return out
