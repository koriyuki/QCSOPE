"""QHDL 載入與驗證（spec §6.1、§6.6）。

QHDL loading and validation (spec §6.1, §6.6).

流程 / Pipeline: 讀 YAML → 合併 ``include`` → 套用 preset 與 overrides → JSON Schema 結構檢查 →
逐元件解析各狀態層 → 參照、連線、overlay 檢查 → ``Device``。
read YAML → merge ``include`` → apply preset and overrides → JSON Schema structure check → parse
every component's state layers → reference, connection and overlay checks → ``Device``.
"""

from __future__ import annotations

import copy
import datetime as _dt
import fnmatch
import json
import math
import os
from collections.abc import Mapping, MutableMapping
from dataclasses import replace
from importlib.resources import files
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from qcsope.errors import QHDLError, QHDLUnitError
from qcsope.hardware.binding import DATA_PACK_KEY, bound_field_refs, has_real_data, impose_fields
from qcsope.hardware.diagnostics import DiagnosticList
from qcsope.hardware.environment import check_environment
from qcsope.hardware.fieldparse import parse_layer, parse_layer_into
from qcsope.hardware.model import ComponentDecl, Connection, FieldValue, OpticalGraph, TemplateDecl
from qcsope.hardware.overlays import Overlay, overlay_from_mapping
from qcsope.hardware.registry import LAYERS, REGISTRY, ComponentSpec, Layer, PortSpec, get_spec
from qcsope.hardware.thermal import parse_crosstalk
from qcsope.hardware.yamlio import load_file
from qcsope.units import parse_quantity

__all__ = [
    "DEFAULT_CALIBRATION_VALIDITY_S",
    "ParsedDocument",
    "apply_overrides",
    "check_calibration_staleness",
    "load_document",
    "merge_overlay_entries",
    "parse_document",
    "schema_diagnostics",
    "set_dotted",
]

DEFAULT_CALIBRATION_VALIDITY_S = 24 * 3600.0  # spec §6.3 rule 3: default 24 h
_COMPONENT_KEYS = frozenset({"id", "type", "fidelity", "ports", "binding", "description", *LAYERS})
_FIDELITY = ("L0", "L1", "L2", "L3")
_PORT_KINDS = (
    "optical_in",
    "optical_out",
    "electrical_in",
    "electrical_out",
    "microwave_in",
    "microwave_out",
)


def _schema() -> Mapping[str, Any]:
    text = files("qcsope.hardware").joinpath("schema/qhdl-0.2.json").read_text(encoding="utf-8")
    schema: Mapping[str, Any] = json.loads(text)
    return schema


# ---------------------------------------------------------------------------- YAML + include
def _read_yaml(path: Path, diags: DiagnosticList) -> Any:
    try:
        return load_file(path)
    except OSError as exc:
        diags.add("QHDL-E011", f"無法讀取檔案：{exc}", f"cannot read file: {exc}", str(path))
    except yaml.YAMLError as exc:
        diags.add("QHDL-E011", f"YAML 語法錯誤：{exc}", f"YAML syntax error: {exc}", str(path))
    return None


#: 逐 key 合併的層數；未列出的對應表區塊為 1 / levels merged key by key; other mapping blocks: 1
_MERGE_DEPTH: Mapping[str, int] = {"environment": 2, "fbqc": 2}
#: 區塊中串接而非取代的清單 / lists inside blocks that concatenate instead of being replaced
_MERGE_LISTS = frozenset({"overlays.fabrication", "overlays.instance", "overlays.calibration"})
_MERGE_LISTS |= {"thermal.crosstalk"}


def _merge_block(
    base: MutableMapping[str, Any], inc: Mapping[str, Any], path: str, depth: int, conflicts: list[str]
) -> None:
    """把 ``inc`` 補進 ``base``（base 優先）；同一路徑的值不同時記入 ``conflicts``。帶 ``value`` 的數量不可分割。
    Fill ``base`` from ``inc`` (base wins) and note paths whose values differ; a quantity is atomic."""
    for key, val in inc.items():
        here = f"{path}.{key}"
        mine = base.get(key)
        if mine is None:
            base[key] = copy.deepcopy(val)
        elif here in _MERGE_LISTS and isinstance(mine, list) and isinstance(val, list):
            base[key] = copy.deepcopy(val) + mine
        elif (
            depth > 1
            and isinstance(mine, MutableMapping)
            and isinstance(val, Mapping)
            and not {"value", "nominal"} & (set(mine) | set(val))
        ):
            _merge_block(mine, val, here, depth - 1, conflicts)
        elif val is not None and mine != val:
            conflicts.append(here)


def _merge_include(base: dict[str, Any], inc: Mapping[str, Any]) -> list[str]:
    """把 include 的內容併入 base：清單串接、對應表逐 key 補缺（base 優先），presets 也由 base 勝出。回傳兩邊
    值不同的路徑。/ Merge an included document: lists concatenate, mappings fill gaps key by key (base
    wins), and base's presets win. Returns the paths where both sides differ."""
    conflicts: list[str] = []
    for key, val in inc.items():
        if key in ("include", "qhdl_version") or val is None:
            continue
        if key in ("components", "connections"):
            base[key] = list(val) + list(base.get(key) or [])
        elif key == "presets":
            base[key] = {**val, **(base.get(key) or {})}
        elif not isinstance(base.get(key), MutableMapping) or not isinstance(val, Mapping):
            if base.get(key) is None:
                base[key] = copy.deepcopy(val)
            elif base[key] != val:
                conflicts.append(key)
        else:
            _merge_block(base[key], val, key, _MERGE_DEPTH.get(key, 1), conflicts)
    return conflicts


def _has_path(doc: Mapping[str, Any], path: str) -> bool:
    node: Any = doc
    for part in path.split("."):
        if not isinstance(node, Mapping) or node.get(part) is None:
            return False
        node = node[part]
    return True


def _check_sections(doc: dict[str, Any], source: str, diags: DiagnosticList) -> None:
    """合併前移除型別錯誤的區塊並回報（QHDL-E011）/ drop and report blocks of the wrong type before merging."""
    for key in [k for k in doc if k not in ("include", "qhdl_version") and doc[k] is not None]:
        want: type = list if key in ("components", "connections") else Mapping
        if not isinstance(doc[key], want):
            zh, en = ("清單", "a list") if want is list else ("對應表", "a mapping")
            diags.add("QHDL-E011", f"'{key}' 必須是{zh}", f"'{key}' must be {en}", f"{source}:{key}")
            del doc[key]


def _relocate_overlays(doc: dict[str, Any], folder: Path, root: Path) -> None:
    """被 include 的檔案所列的 overlay 以該檔的資料夾為準；改寫成相對於主檔資料夾的路徑。
    Overlay paths of an included file are relative to that file; rewrite them relative to the main file."""
    lists = doc.get("overlays")
    if folder == root or not isinstance(lists, Mapping):
        return

    def moved(rel: Any) -> str:
        target = (folder / str(rel)).resolve()
        try:
            return Path(os.path.relpath(target, root)).as_posix()
        except ValueError:  # Windows：不同磁碟機 / another drive
            return str(target)

    doc["overlays"] = {k: [moved(r) for r in v] if isinstance(v, list) else v for k, v in lists.items()}


def load_document(path: str | Path, diags: DiagnosticList, _stack: tuple[Path, ...] = ()) -> dict[str, Any]:
    """載入 QHDL 檔並展開 include（偵測循環 QHDL-E008）。
    Load a QHDL file and expand includes (detects cycles, QHDL-E008).

    重複的元件 id 在合併後由 ``parse_document`` 以 QHDL-E002 回報。
    Duplicate component ids after merging are reported by ``parse_document`` as QHDL-E002.
    """
    p = Path(path).resolve()
    if p in _stack:
        chain = " → ".join(s.name for s in (*_stack, p))
        diags.add("QHDL-E008", f"include 循環：{chain}", f"include cycle: {chain}", str(p))
        return {}
    doc = _read_yaml(p, diags)
    if doc is None:
        return {}
    if not isinstance(doc, dict):
        diags.add(
            "QHDL-E011", "QHDL 檔的頂層必須是對應表", "the top level of a QHDL file must be a mapping", str(p)
        )
        return {}
    includes = doc.get("include") or []
    if not isinstance(includes, list):
        diags.add("QHDL-E011", "include 必須是清單", "include must be a list", str(p))
        includes = []
    # include 依序合併：後者的 presets 覆蓋；其他區塊的值不同就是錯誤（spec §6.1）/ merged in order: later
    # presets win, any other block that differs is an error (spec §6.1)
    result = dict(doc)
    result.pop("include", None)
    if includes or _stack:
        _check_sections(result, str(p), diags)
    if _stack:
        _relocate_overlays(result, p.parent, _stack[0].parent)
    merged_includes: dict[str, Any] = {}
    for inc in includes:
        sub = load_document(p.parent / str(inc), diags, (*_stack, p))
        for path_ in _merge_include(sub, merged_includes):
            if not _has_path(result, path_):  # 主檔自己定義時以主檔為準 / this file's own value settles it
                diags.add(
                    "QHDL-E002",
                    f"多個 include 對 '{path_}' 給了不同的值",
                    f"several includes define '{path_}' differently",
                    f"{p}:include[{inc}]",
                    "只留一份，或在主檔中定義",
                    "keep one of them, or define it in the including file",
                )
        merged_includes = sub
    _merge_include(result, merged_includes)
    return result


# ---------------------------------------------------------------------------- presets / overrides
def set_dotted(mapping: MutableMapping[str, Any], dotted: str, value: Any) -> None:
    """以點路徑設定巢狀值；若已有同名的扁平鍵（例如 ``internal_phase.power``）則取代它。
    Set a nested value by dotted path; replaces an existing flat dotted key if present."""
    if dotted in mapping:
        mapping[dotted] = value
        return
    head, _, rest = dotted.partition(".")
    if not rest:
        mapping[dotted] = value
        return
    # 尋找最長的扁平前綴鍵 / longest existing flat-key prefix
    parts = dotted.split(".")
    for i in range(len(parts) - 1, 0, -1):
        key = ".".join(parts[:i])
        sub = mapping.get(key)
        if isinstance(sub, MutableMapping):
            set_dotted(sub, ".".join(parts[i:]), value)
            return
    sub = mapping.setdefault(head, {})
    if not isinstance(sub, MutableMapping):
        sub = {}
        mapping[head] = sub
    set_dotted(sub, rest, value)


def _positive(raw: Any, dimension: str, location: str, diags: DiagnosticList) -> float | None:
    """有限的正數（SI）；不是時回報並回傳 None / a finite positive SI value, or None after a diagnostic."""
    try:
        value = parse_quantity(raw, dimension)
    except QHDLUnitError as exc:
        diags.add("QHDL-E010", exc.message_zh, exc.message_en, location)
        return None
    if not 0.0 < value < math.inf:
        name = location.rpartition(".")[2]
        diags.add("QHDL-E006", f"{name} 必須是有限的正值", f"{name} must be finite and positive", location)
        return None
    return value


def apply_overrides(
    doc: dict[str, Any], overrides: Mapping[str, Any], origin: str, diags: DiagnosticList
) -> None:
    """套用 preset 或 overrides（spec §6.1 ``presets``）。路徑形式：
    Apply a preset or overrides (spec §6.1 ``presets``). Path forms:

    * ``<id-glob>.fidelity``
    * ``<id-glob>.<layer>.<field>``（明確層 / explicit layer）
    * ``<id-glob>.<field>``（design 層 / design layer）
    * ``<template-id-glob>.<field>``（template 參數 / template parameter）

    沒有任何目標的路徑為 QHDL-E009。/ A path matching nothing is QHDL-E009.
    """
    components = [c for c in (doc.get("components") or []) if isinstance(c, dict)]
    templates = doc.get("templates") or {}
    for path, value in overrides.items():
        head, _, rest = str(path).partition(".")
        if not rest:
            diags.add(
                "QHDL-E009",
                f"override 路徑 '{path}' 缺少欄位",
                f"override path '{path}' has no field",
                origin,
            )
            continue
        hits = 0
        for comp in components:
            if not fnmatch.fnmatchcase(str(comp.get("id", "")), head):
                continue
            hits += 1
            first, _, tail = rest.partition(".")
            if rest == "fidelity":
                comp["fidelity"] = value
            elif first in LAYERS and tail:
                layer_block = comp.setdefault(first, {})
                if isinstance(layer_block, MutableMapping):
                    set_dotted(layer_block, tail, copy.deepcopy(value))
            else:
                block = comp.setdefault("design", {})
                if isinstance(block, MutableMapping):
                    set_dotted(block, rest, copy.deepcopy(value))
        if isinstance(templates, MutableMapping):
            for tid, tmpl in templates.items():
                if (
                    fnmatch.fnmatchcase(str(tid), head)
                    and isinstance(tmpl, MutableMapping)
                    and rest != "fidelity"
                ):
                    hits += 1
                    set_dotted(tmpl, rest, copy.deepcopy(value))
        if hits == 0:
            diags.add(
                "QHDL-E009",
                f"override 路徑 '{path}' 沒有對應的元件或 template",
                f"override path '{path}' matches no component or template",
                origin,
            )


def merge_overlay_entries(
    doc: dict[str, Any], overlay: Overlay, diags: DiagnosticList, *, into_raw: bool = True
) -> dict[str, dict[str, Any]]:
    """把 overlay 條目依元件分組為巢狀的層區塊；``into_raw`` 時同時寫入 doc 的元件。
    Group overlay entries per component as nested layer blocks; with ``into_raw`` also write them
    into the document's components. Unknown components → QHDL-E012."""
    by_id = {str(c.get("id")): c for c in (doc.get("components") or []) if isinstance(c, dict)}
    grouped: dict[str, dict[str, Any]] = {}
    for key, value in overlay.entries.items():
        cid, _, field_path = key.partition(".")
        if cid not in by_id:
            diags.add(
                "QHDL-E012",
                f"overlay 條目 '{key}' 指向不存在的元件 '{cid}'",
                f"overlay entry '{key}' targets unknown component '{cid}'",
                overlay.source,
            )
            continue
        block = grouped.setdefault(cid, {})
        set_dotted(block, field_path, copy.deepcopy(value))
        if into_raw:
            layer_block = by_id[cid].setdefault(overlay.layer, {})
            if isinstance(layer_block, MutableMapping):
                set_dotted(layer_block, field_path, copy.deepcopy(value))
    return grouped


# ---------------------------------------------------------------------------- parsed document
class ParsedDocument:
    """``parse_document`` 的結果（供 ``Device`` 使用）/ result of ``parse_document`` (used by ``Device``)."""

    def __init__(self) -> None:
        self.raw: dict[str, Any] = {}
        self.components: dict[str, ComponentDecl] = {}
        self.templates: dict[str, TemplateDecl] = {}
        self.connections: list[Connection] = []
        self.graph = OpticalGraph((), ())
        self.overlays: dict[str, list[Overlay]] = {"fabrication": [], "instance": [], "calibration": []}
        self.f_rep_hz: float | None = None
        self.calibration_validity_s = DEFAULT_CALIBRATION_VALIDITY_S
        self.device_id = ""
        self.architecture = ""


def schema_diagnostics(doc: Mapping[str, Any], source: str, diags: DiagnosticList) -> None:
    validator = jsonschema.Draft202012Validator(_schema())
    for err in sorted(validator.iter_errors(doc), key=lambda e: list(e.absolute_path)):
        where = "/".join(str(p) for p in err.absolute_path)
        loc = f"{source}:{where}" if where else source
        code = "QHDL-E013" if err.validator == "additionalProperties" else "QHDL-E011"
        diags.add(code, f"結構錯誤：{err.message}", f"structure error: {err.message}", loc)


def _unknown_type_hint(architecture: str) -> tuple[str, str]:
    """未知型別的修正建議：非光量子架構且沒有任何已安裝的型別時，提示安裝 plugin（spec §5.5、§19.3）。
    Hint for an unknown type: for a non-photonic architecture with no installed types, name the plug-in."""
    arch = architecture.strip()
    if arch and arch != "photonic" and not any(s.architecture == arch for s in REGISTRY.values()):
        pkg = "qcsope-" + arch.replace("_", "-")
        return (
            f"裝置架構 '{arch}' 的 plugin 沒有安裝：pip install {pkg}（或 repo 內的 plugins/{pkg}）",
            f"no plug-in is installed for architecture '{arch}': pip install {pkg} (or plugins/{pkg} in the repo)",
        )
    return (
        "可用型別見 qcsope.hardware.registry.REGISTRY",
        "see qcsope.hardware.registry.REGISTRY for known types",
    )


def _parse_component(
    raw: Mapping[str, Any], index: int, source: str, diags: DiagnosticList, architecture: str = ""
) -> ComponentDecl | None:
    cid = str(raw.get("id", f"#{index}"))
    loc = f"components[{cid}]"
    type_name = raw.get("type")
    spec = get_spec(str(type_name)) if isinstance(type_name, str) else None
    if spec is None:
        diags.add(
            "QHDL-E001",
            f"未知的 component type '{type_name}'",
            f"unknown component type '{type_name}'",
            f"{source}:{loc}",
            *_unknown_type_hint(architecture),
        )
        return None
    for key in raw:
        if key not in _COMPONENT_KEYS:
            other = next((lay for lay in LAYERS if str(key) in spec.layer_fields(lay)), None)
            hint = f" (belongs in the {other}: block / 應放在 {other}: 區塊)" if other else ""
            diags.add(
                "QHDL-E013",
                f"元件鍵 '{key}' 不在任何狀態層區塊中",
                f"component key '{key}' is not inside a state-layer block{hint}",
                f"{source}:{loc}",
            )
    fidelity = str(raw.get("fidelity", "L1"))
    if fidelity not in _FIDELITY or fidelity not in spec.fidelity_levels:
        diags.add(
            "QHDL-E007",
            f"型別 '{spec.type_name}' 不支援精度層級 '{fidelity}'（支援 {list(spec.fidelity_levels)}）",
            f"type '{spec.type_name}' does not support fidelity '{fidelity}' (supports {list(spec.fidelity_levels)})",
            f"{source}:{loc}",
        )
    values: dict[Layer, dict[str, FieldValue]] = {}
    for layer in LAYERS:
        values[layer] = parse_layer(spec, layer, raw.get(layer), f"{source}:{loc}", source, diags)
    for name, fs in spec.design_fields.items():
        if fs.required and name not in values["design"]:
            diags.add(
                "QHDL-E011",
                f"缺少必要的 design 欄位 '{name}'",
                f"missing required design field '{name}'",
                f"{source}:{loc}.design",
            )
    ports = list(spec.ports)
    declared = raw.get("ports") or {}
    if isinstance(declared, Mapping):
        for pname, pdef in declared.items():
            kind = pdef.get("kind") if isinstance(pdef, Mapping) else None
            existing = spec.port(str(pname))
            if existing is not None:
                if kind is not None and kind != existing.kind:
                    diags.add(
                        "QHDL-E004",
                        f"埠 '{pname}' 的種類應為 {existing.kind}，寫成 {kind}",
                        f"port '{pname}' must be {existing.kind}, declared {kind}",
                        f"{source}:{loc}.ports",
                    )
            elif kind in _PORT_KINDS and kind in spec.extra_port_kinds:
                ports.append(PortSpec(str(pname), kind))
            else:
                diags.add(
                    "QHDL-E004",
                    f"型別 '{spec.type_name}' 不能宣告埠 '{pname}'（{kind}）",
                    f"type '{spec.type_name}' cannot declare port '{pname}' ({kind})",
                    f"{source}:{loc}.ports",
                )
    else:
        diags.add(
            "QHDL-E011",
            "ports 必須是 {埠名: {kind: ...}}",
            "ports must be {port name: {kind: ...}}",
            f"{source}:{loc}.ports",
        )
    return ComponentDecl(cid, spec.type_name, fidelity, spec, values, tuple(ports), source)


def _parse_template(tid: str, raw: Any, source: str, diags: DiagnosticList) -> TemplateDecl | None:
    loc = f"{source}:templates[{tid}]"
    if not isinstance(raw, Mapping) or not isinstance(raw.get("type"), str):
        diags.add("QHDL-E011", "template 需要 type", "a template needs a type", loc)
        return None
    spec = get_spec(raw["type"])
    if spec is None:
        diags.add(
            "QHDL-E001",
            f"未知的 template type '{raw['type']}'",
            f"unknown template type '{raw['type']}'",
            loc,
        )
        return None
    body = {k: v for k, v in raw.items() if k != "type"}
    values = parse_layer(spec, "design", body, loc, source, diags)
    return TemplateDecl(tid, spec.type_name, values, source)


def _check_refs(pd: ParsedDocument, diags: DiagnosticList) -> None:
    def check(owner_loc: str, fv: FieldValue, expected_type: str | None) -> None:
        target = fv.meta.get("ref") if fv.kind == "control" else fv.text
        if target is None:
            return
        tmpl = pd.templates.get(target)
        if tmpl is None:
            diags.add(
                "QHDL-E009",
                f"'{fv.field}' 參照不存在的 template '{target}'",
                f"'{fv.field}' references missing template '{target}'",
                owner_loc,
            )
        elif expected_type is not None and tmpl.type != expected_type:
            diags.add(
                "QHDL-E009",
                f"'{fv.field}' 需要 {expected_type} template，'{target}' 是 {tmpl.type}",
                f"'{fv.field}' needs a {expected_type} template; '{target}' is {tmpl.type}",
                owner_loc,
            )

    for comp in pd.components.values():
        for layer in LAYERS:
            for fv in comp.layer(layer).values():
                loc = f"{comp.source}:components[{comp.id}].{layer}.{fv.field}"
                if fv.kind == "ref":
                    check(loc, fv, comp.spec.layer_fields(layer)[fv.field].ref_type)
                elif fv.kind == "control":
                    check(loc, fv, fv.meta.get("actuator"))
                elif fv.kind == "component_ref" and fv.text not in pd.components:
                    diags.add(
                        "QHDL-E009",
                        f"'{fv.field}' 參照不存在的元件 '{fv.text}'",
                        f"'{fv.field}' references missing component '{fv.text}'",
                        loc,
                    )
    for tmpl in pd.templates.values():
        spec = get_spec(tmpl.type)
        assert spec is not None
        for fv in tmpl.values.values():
            if fv.kind == "ref":
                check(
                    f"{tmpl.source}:templates[{tmpl.id}].{fv.field}",
                    fv,
                    spec.design_fields[fv.field].ref_type,
                )


def _check_companions(pd: ParsedDocument, diags: DiagnosticList) -> None:
    """每個 ``FieldSpec.needs``：不為 0 的值所需的其他參數也要有，可以來自元件本身或它的 template。
    Every ``FieldSpec.needs``: the parameters a non-zero value needs must be given too, by the component
    itself or by its template."""

    def check(spec: ComponentSpec, values: list[tuple[str, FieldValue]]) -> None:
        given = {fv.param for _, fv in values}
        for location, fv in values:
            field = spec.design_fields.get(fv.param)
            missing = [p for p in field.needs if p not in given] if field is not None else []
            if missing and fv.value_si != 0.0 and (location, fv.param) not in seen:
                seen.add((location, fv.param))
                diags.add(
                    "QHDL-E011",
                    f"'{fv.param}' 需要 {missing}，單獨給不會有作用",
                    f"'{fv.param}' has no effect without {missing}",
                    location,
                    f"加上 {missing}，或移除 '{fv.param}'",
                    f"add {missing}, or remove '{fv.param}'",
                )

    def walk(spec: ComponentSpec, values: list[tuple[str, FieldValue]], active: tuple[str, ...]) -> None:
        values = list(values)
        for _, fv in tuple(values):
            tmpl = pd.templates.get(fv.text or "") if fv.kind == "ref" else None
            inner = get_spec(tmpl.type) if tmpl is not None else None
            if tmpl is None or inner is None or tmpl.id in active:
                continue
            block = [(f"{tmpl.source}:templates[{tmpl.id}].{tv.field}", tv) for tv in tmpl.values.values()]
            if tmpl.type == spec.type_name:  # 例如波導的 cross_section / a waveguide's cross_section, say
                values += block
            else:
                walk(inner, block, (*active, tmpl.id))
        check(spec, values)

    seen: set[tuple[str, str]] = set()
    for comp in pd.components.values():
        root = f"{comp.source}:components[{comp.id}]"
        layers: tuple[Layer, ...] = ("design", "fabrication")
        walk(comp.spec, [(f"{root}.{ly}.{v.field}", v) for ly in layers for v in comp.layer(ly).values()], ())


#: ``fbqc`` 可用的基元名稱（即 ``qcsope.channels.primitives`` 中適用者）/ the primitive names an ``fbqc``
#: block may use (those of ``qcsope.channels.primitives`` that fit)
FBQC_PRIMITIVES: Mapping[str, tuple[str, ...]] = {
    "generators": ("bell_pair_heralded", "ghz3_heralded", "ghz3h_heralded"),
    "fusion": ("fusion_II", "fusion_II_boosted", "fusion_II_boosted1", "fusion_II_boosted_evl"),
}
#: 量測模組的光路零件 ``<原型>_<字尾>`` / the optical parts ``<prototype>_<suffix>`` of a measurement module
_MODULE_PARTS: Mapping[str, tuple[str, ...]] = {
    "mx_static": ("mzi", "ps"),
    "mx_eo": ("mzi", "pm"),
    "mz": ("w0", "w1"),
}


def _component_ref(target: Any, pd: ParsedDocument, loc: str, diags: DiagnosticList) -> None:
    if not isinstance(target, str) or target not in pd.components:
        diags.add(
            "QHDL-E009",
            f"參照不存在的元件 '{target}'",
            f"references missing component '{target}'",
            loc,
        )


def _check_fbqc(raw: Any, pd: ParsedDocument, loc: str, diags: DiagnosticList) -> None:
    """``fbqc`` 區塊的每個名稱都要存在；缺探測器的原型由編譯器回報 COMP-E030。
    Every name in the ``fbqc`` block must exist; prototypes without detectors are reported by the
    compiler (COMP-E030)."""
    if not isinstance(raw, Mapping):
        return  # 沒有這個區塊，或結構錯誤已由 schema 回報 / absent, or already reported by the schema

    def entries(key: str) -> list[tuple[str, Mapping[str, Any]]]:
        block = raw.get(key)
        if key == "switch":
            block = {} if block is None else {"": block}
        items = enumerate(block) if isinstance(block, list) else (block or {}).items()
        return [
            (f"{loc}.{key}" + (f"[{k}]" if isinstance(k, int) else f".{k}" if k else ""), v)
            for k, v in items
            if isinstance(v, Mapping)
        ]

    def needs(entry: Mapping[str, Any], at: str, *keys: str) -> bool:
        if any(k in entry for k in keys):
            return True
        names = " / ".join(f"'{k}'" for k in keys)
        diags.add("QHDL-E011", f"缺少 {names}", f"needs {names}", at)
        return False

    for group, known in FBQC_PRIMITIVES.items():
        for at, entry in entries(group):
            keys = ("primitive", "plugin") if group == "generators" else ("primitive",)
            if not needs(entry, at, *keys):
                continue
            if "primitive" in entry and entry["primitive"] not in known:
                diags.add(
                    "QHDL-E009",
                    f"沒有名為 '{entry['primitive']}' 的基元",
                    f"there is no primitive '{entry['primitive']}'",
                    f"{at}.primitive",
                    f"可用：{', '.join(known)}",
                    f"available: {', '.join(known)}",
                )
            config = entry.get("config")
            if "primitive" not in entry and isinstance(config, Mapping) and config.get("source") is not None:
                _component_ref(config["source"], pd, f"{at}.config.source", diags)
    for at, entry in entries("measurement"):
        if needs(entry, at, "modules") and isinstance(entry["modules"], list):
            for proto in entry["modules"]:
                for part in _MODULE_PARTS.get(at.rsplit(".", 1)[-1], ()):
                    _component_ref(f"{proto}_{part}", pd, f"{at}.modules", diags)
    for key in ("switch", "delay_lines"):
        for at, entry in entries(key):
            if needs(entry, at, "component"):
                _component_ref(entry["component"], pd, f"{at}.component", diags)
    for at, entry in entries("feedforward"):
        for k in ("tagger", "controller"):
            if k in entry:  # 缺少時 schema 已回報 / the schema reports a missing key
                _component_ref(entry[k], pd, f"{at}.{k}", diags)


def _check_gate_model(raw: Any, pd: ParsedDocument, loc: str, diags: DiagnosticList) -> None:
    """``gate_model`` 的每個元件與 qubit 編號都要存在 / every component and qubit index of the ``gate_model``
    block must exist."""
    if not isinstance(raw, Mapping):
        return
    qubits = [q for q in raw.get("qubits") or [] if isinstance(q, Mapping)]
    for i, q in enumerate(qubits):
        at = f"{loc}.qubits[{i}]"
        dets = q.get("detectors")
        for key, target in (
            ("source", q.get("source")),
            ("herald", q.get("herald")),
            *(("detectors", d) for d in (dets if isinstance(dets, list) else [])),
        ):
            if target is not None:
                _component_ref(target, pd, f"{at}.{key}", diags)
    for j, layer in enumerate(raw.get("layers") or []):
        cells = layer.get("cells") if isinstance(layer, Mapping) else None
        for k, cell in enumerate(cells if isinstance(cells, list) else []):
            for key, target in cell.items() if isinstance(cell, Mapping) else ():
                at = f"{loc}.layers[{j}].cells[{k}].{key}"
                if key not in ("control", "target"):
                    _component_ref(target, pd, at, diags)
                elif not isinstance(target, int) or not 0 <= target < len(qubits):
                    diags.add(
                        "QHDL-E009",
                        f"參照不存在的 qubit {target!r}（共 {len(qubits)} 個）",
                        f"references missing qubit {target!r} (there are {len(qubits)})",
                        at,
                    )


def _parse_medium(
    raw: Any, optical: bool, loc: str, diags: DiagnosticList
) -> tuple[str | None, float | None]:
    """連線的 ``medium: {type, length}`` / a connection's ``medium: {type, length}``."""
    if raw is None:
        return None, None
    if not isinstance(raw, Mapping):
        diags.add("QHDL-E011", "medium 必須是對應表", "medium must be a mapping", loc)
        return None, None
    extra = sorted(str(k) for k in set(raw) - {"type", "length"})
    if extra:
        diags.add("QHDL-E013", f"medium 含未知鍵 {extra}", f"medium has unknown keys {extra}", loc)
    allowed = ("fiber", "free_space") if optical else ("electrical",)
    mtype = raw.get("type")
    if mtype not in allowed:
        kind_zh, kind_en = ("光學", "optical") if optical else ("非光學", "non-optical")
        diags.add(
            "QHDL-E011",
            f"{kind_zh}連線的 medium type 必須是 {' 或 '.join(allowed)}，不是 {mtype!r}",
            f"{kind_en} connections need the medium type {' or '.join(allowed)}, not {mtype!r}",
            loc,
            "晶片上的波導請用 waveguide 元件（連線沒有損耗與折射率參數）",
            "use a waveguide component for an on-chip guide (a connection has no loss or index parameters)",
        )
        mtype = None
    length: float | None = None
    if "length" in raw:
        try:
            length = parse_quantity(raw["length"], "length")
        except QHDLUnitError as exc:
            diags.add("QHDL-E010", exc.message_zh, exc.message_en, loc)
        if length is not None and not 0.0 <= length < math.inf:
            diags.add(
                "QHDL-E006",
                "介質長度必須是有限的非負值",
                "the medium length must be finite and not negative",
                loc,
            )
    return mtype, length


def _parse_connections(pd: ParsedDocument, raw_list: Any, source: str, diags: DiagnosticList) -> None:
    inputs_used: dict[str, int] = {}
    outputs_used: dict[str, str] = {}
    for i, raw in enumerate(raw_list or []):
        loc = f"{source}:connections[{i}]"
        if (
            not isinstance(raw, Mapping)
            or not isinstance(raw.get("from"), str)
            or not isinstance(raw.get("to"), str)
        ):
            diags.add("QHDL-E011", "連線需要 from 與 to", "a connection needs from and to", loc)
            continue
        ends: list[PortSpec | None] = []
        for end in (raw["from"], raw["to"]):
            cid, _, pname = end.partition(".")
            comp = pd.components.get(cid)
            port = comp.port(pname) if comp is not None else None
            if port is None:
                diags.add(
                    "QHDL-E003",
                    f"連線端點 '{end}' 不存在",
                    f"connection endpoint '{end}' does not exist",
                    loc,
                    "格式為 <元件 id>.<埠名>",
                    "use <component id>.<port name>",
                )
            ends.append(port)
        src, dst = ends
        if src is None or dst is None:
            continue
        s_family, s_dir = src.kind.rsplit("_", 1)
        d_family, d_dir = dst.kind.rsplit("_", 1)
        if s_dir != "out" or d_dir != "in" or s_family != d_family:
            diags.add(
                "QHDL-E004",
                f"連線 {raw['from']}（{src.kind}）→ {raw['to']}（{dst.kind}）方向或種類不符",
                f"connection {raw['from']} ({src.kind}) → {raw['to']} ({dst.kind}) has a direction/kind mismatch",
                loc,
                "連線必須由 *_out 到同種類的 *_in",
                "connections must go from *_out to *_in of the same kind",
            )
            continue
        inputs_used[raw["to"]] = inputs_used.get(raw["to"], 0) + 1
        if inputs_used[raw["to"]] > 1:
            diags.add(
                "QHDL-E005",
                f"輸入埠 '{raw['to']}' 有多於一條連線",
                f"input port '{raw['to']}' has more than one connection",
                loc,
            )
        # 被動連線不能複製光子模式；電訊號與雷射的古典光束可以分接 / a passive connection cannot copy a
        # photon mode; electrical signals and a laser's classical beam may fan out
        first = outputs_used.setdefault(raw["from"], raw["to"])
        laser = pd.components[raw["from"].partition(".")[0]].type.endswith("laser")
        if s_family == "optical" and not laser and first != raw["to"]:
            diags.add(
                "QHDL-E005",
                f"光學輸出埠 '{raw['from']}' 同時接到 '{first}' 與 '{raw['to']}'",
                f"optical output port '{raw['from']}' feeds both '{first}' and '{raw['to']}'",
                loc,
                "分光請使用耦合器或分束器元件",
                "split light with a coupler or beam-splitter component",
            )
        mtype, length = _parse_medium(raw.get("medium"), s_family == "optical", f"{loc}.medium", diags)
        pd.connections.append(Connection(raw["from"], raw["to"], mtype, length))
    nodes = sorted(f"{c.id}.{p.name}" for c in pd.components.values() for p in c.ports)
    pd.graph = OpticalGraph(tuple(nodes), tuple(pd.connections))
    connected_out = {c.src for c in pd.connections}
    for comp in pd.components.values():
        for p in comp.ports:
            if p.kind == "optical_out" and f"{comp.id}.{p.name}" not in connected_out:
                diags.add(
                    "QHDL-W001",
                    f"光學輸出埠 '{comp.id}.{p.name}' 未連線，視為被吸收",
                    f"optical output '{comp.id}.{p.name}' is unconnected and treated as absorbed",
                    f"{comp.source}:components[{comp.id}]",
                )


def _raw_field(node: Any, dotted: str) -> Any:
    """讀取點路徑的原始值（扁平鍵優先）/ the raw value at a dotted path (flat keys first)."""
    if not isinstance(node, Mapping):
        return None
    if dotted in node:
        return node[dotted]
    parts = dotted.split(".")
    for i in range(len(parts) - 1, 0, -1):
        key = ".".join(parts[:i])
        if key in node:
            return _raw_field(node[key], ".".join(parts[i:]))
    return None


def _label_bound_fields(pd: ParsedDocument, doc: Mapping[str, Any]) -> None:
    """把仍等於資料表值的欄位標上零件來源（使用者 override 過的欄位維持原來源）/ mark fields that still
    hold the datasheet value with the part they came from (overridden fields keep their own source)."""
    refs = bound_field_refs(doc)
    if not refs:
        return
    raw = {str(c.get("id")): c for c in doc.get("components") or [] if isinstance(c, Mapping)}
    for (target, layer, name), (value, ref) in refs.items():
        comp, tmpl = pd.components.get(target), pd.templates.get(target)
        if comp is not None:
            fields = comp.values.get(layer, {})  # type: ignore[call-overload]
            if name in fields and _raw_field(raw[target].get(layer), name) == value:
                new = {**fields, name: replace(fields[name], source_ref=ref)}
                values: dict[Layer, Mapping[str, FieldValue]] = {**comp.values, layer: new}  # type: ignore[dict-item]
                pd.components[target] = replace(comp, values=values)
        elif (
            tmpl is not None
            and name in tmpl.values
            and _raw_field((doc.get("templates") or {}).get(target), name) == value
        ):
            tv = {**tmpl.values, name: replace(tmpl.values[name], source_ref=ref)}
            pd.templates[target] = replace(tmpl, values=tv)


def check_calibration_staleness(
    values: Mapping[str, FieldValue],
    validity_s: float,
    now: _dt.datetime,
    location: str,
    diags: DiagnosticList,
) -> None:
    """校正值過期時發出 QHDL-W003（spec §6.3 規則 3）；沒有時區的 ``now`` 視為 UTC / QHDL-W003 for stale
    calibration values; a naive ``now`` is UTC."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=_dt.UTC)
    for fv in values.values():
        stamp = fv.meta.get("calibrated_at")
        if stamp is None:
            continue
        when = _dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        age = (now - when).total_seconds()
        if age > validity_s:
            diags.add(
                "QHDL-W003",
                f"校正值 '{fv.field}' 已過期（{age / 3600:.1f} h > {validity_s / 3600:.1f} h）",
                f"calibration value '{fv.field}' is stale ({age / 3600:.1f} h > {validity_s / 3600:.1f} h)",
                location,
                "重新執行校正流程",
                "re-run the calibration routine",
            )


def parse_document(
    doc: dict[str, Any],
    *,
    source: str,
    base_dir: Path,
    preset: str | None,
    overrides: Mapping[str, Any] | None,
    now: _dt.datetime | None,
    diags: DiagnosticList,
) -> ParsedDocument:
    """解析已展開 include 的文件（會就地修改 doc：preset、overrides、fab overlay）。
    Parse an include-expanded document (mutates doc: preset, overrides, fab overlays)."""
    pd = ParsedDocument()
    presets = doc.get("presets") or {}
    if preset is not None:
        if not isinstance(presets, Mapping) or preset not in presets:
            names = sorted(presets) if isinstance(presets, Mapping) else []
            diags.add(
                "QHDL-E009",
                f"未定義的 preset '{preset}'（可用：{names}）",
                f"undefined preset '{preset}' ({names})",
                source,
            )
        elif isinstance(presets[preset], Mapping):
            apply_overrides(doc, presets[preset], f"{source}:presets[{preset}]", diags)
            # 資料表的值優先於 preset 的文獻值（spec §12.6）/ datasheet values beat the preset's
            impose_fields(doc)
    if overrides:
        apply_overrides(doc, overrides, f"{source}:overrides", diags)
    pd.raw = copy.deepcopy(doc)
    schema_diagnostics(doc, source, diags)
    if diags.errors:
        return pd
    device = doc.get("device") or {}
    pd.device_id = str(device.get("id", ""))
    pd.architecture = str(device.get("architecture", ""))
    if "calibration_validity" in device:
        validity = _positive(
            device["calibration_validity"], "time", f"{source}:device.calibration_validity", diags
        )
        pd.calibration_validity_s = validity if validity is not None else DEFAULT_CALIBRATION_VALIDITY_S
    timing = doc.get("timing") or {}
    if "f_rep" in timing:
        pd.f_rep_hz = _positive(timing["f_rep"], "frequency", f"{source}:timing.f_rep", diags)
    check_environment(doc.get("environment"), source, diags)

    # overlays 檔 / overlay files
    overlay_lists = doc.get("overlays") or {}
    for layer in ("fabrication", "instance", "calibration"):
        for rel in overlay_lists.get(layer, []) or []:
            p = (base_dir / str(rel)).resolve()
            sub = DiagnosticList()
            raw_ov = _read_yaml(p, sub)
            # 空檔也是錯誤：校正會無聲無息地消失 / an empty file is an error too, or the data it should
            # hold would silently be missing
            ov = overlay_from_mapping(raw_ov, str(p), sub) if not sub.errors else None
            diags.extend(sub.items)
            if ov is None:
                continue
            if ov.layer != layer:
                diags.add(
                    "QHDL-E013",
                    f"overlay 檔的 layer 是 '{ov.layer}'，卻列在 overlays.{layer}",
                    f"overlay file has layer '{ov.layer}' but is listed under overlays.{layer}",
                    str(p),
                )
                continue
            if ov.origin == "example" and has_real_data(doc):
                # 示意的「量測值」不可蓋過真實資料表 / made-up "measurements" must not hide real datasheets
                note = f"{rel}: 略過示意 overlay / example overlay skipped"
                pd.raw[DATA_PACK_KEY].setdefault("warnings", []).append(note)
                continue
            pd.overlays[layer].append(ov)

    # 元件與 template / components and templates
    for i, raw in enumerate(doc.get("components") or []):
        comp = _parse_component(raw, i, source, diags, pd.architecture)
        if comp is None:
            continue
        if comp.id in pd.components:
            diags.add(
                "QHDL-E002", f"重複的元件 id '{comp.id}'", f"duplicate component id '{comp.id}'", source
            )
            continue
        pd.components[comp.id] = comp
    for tid, raw in (doc.get("templates") or {}).items():
        if str(tid) in pd.components:
            diags.add(
                "QHDL-E002",
                f"template id '{tid}' 與元件重複",
                f"template id '{tid}' duplicates a component id",
                source,
            )
            continue
        tmpl = _parse_template(str(tid), raw, source, diags)
        if tmpl is not None:
            pd.templates[tmpl.id] = tmpl
    _check_refs(pd, diags)
    _check_fbqc(doc.get("fbqc"), pd, f"{source}:fbqc", diags)
    _check_gate_model(doc.get("gate_model"), pd, f"{source}:gate_model", diags)
    _parse_connections(pd, doc.get("connections"), source, diags)

    try:
        parse_crosstalk(doc.get("thermal"), "design", pd.components)
    except QHDLError as exc:
        diags.add(exc.code, exc.message_zh, exc.message_en, f"{source}:thermal.crosstalk")

    _label_bound_fields(pd, doc)

    # fabrication overlays 併入元件 / merge fabrication overlays into components
    for ov in pd.overlays["fabrication"]:
        grouped = merge_overlay_entries(pd.raw, ov, diags)
        for cid, block in grouped.items():
            comp = pd.components.get(cid)
            if comp is None:
                continue
            fab = dict(comp.layer("fabrication"))
            parse_layer_into(
                fab, comp.spec, "fabrication", block, f"{ov.source}:entries[{cid}]", ov.source, diags
            )
            new_values = dict(comp.values)
            new_values["fabrication"] = fab
            pd.components[cid] = ComponentDecl(
                comp.id, comp.type, comp.fidelity, comp.spec, new_values, comp.ports, comp.source
            )
    _check_companions(pd, diags)
    if now is not None:
        for comp in pd.components.values():
            check_calibration_staleness(
                comp.layer("calibration"),
                pd.calibration_validity_s,
                now,
                f"{source}:components[{comp.id}]",
                diags,
            )
    return pd
