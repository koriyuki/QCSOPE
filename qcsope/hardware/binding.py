"""零件綁定與資料包的掛鉤（spec §6.1 ``binding``、§12.6.2）。

The hook for part bindings and data packs (spec §6.1 ``binding``, §12.6.2).

硬體層不認識任何廠商，也不讀零件檔：整合層（``qcsope.integration``）登錄一個解析函式，把 QHDL 文件的
``binding`` 與目前作用中的資料包轉成一組要寫入的欄位值。結果記在文件的 ``data_pack`` 區塊，因此 run
bundle、續跑與子行程重新載入同一份文件時，不會因為後來切換了資料包而得到不同的數值。
The hardware layer knows no vendors and reads no part files: the integration layer registers a resolver
that turns a QHDL document's ``binding`` entries and the active data pack into field values. The outcome
is recorded in the document's ``data_pack`` block, so reloading the same document (run bundles, resumed
runs, worker processes) gives the same values even after another data pack has been selected.

``data_pack`` 區塊 / block::

    data_pack:
      name: standin
      origin: stand_in              # stand_in（替代資料 / placeholder）| real
      sha256: "…"
      parts:  {det_q0_r0: {part: "Vendor:PN@Rev", sha256: "…", origin: real, spec_point: typ, …}}
      fields:
        - {target: det_q0_r0, kind: component, layer: design, field: system_efficiency,
           value: 0.92, ref: "part:Vendor:PN@Rev", origin: real}

沒有東西要套用時，裝置沒有這個區塊；run bundle 的副本寫 ``name: null``（:data:`NOTHING_BOUND`），表示當時已經決定
不套用，之後選了別的資料包也不會改變它。
A device to which nothing applied has no such block; the copy in a run bundle says ``name: null``
(:data:`NOTHING_BOUND`): that was the outcome then, and selecting another pack later does not change it.

優先序 / precedence: 資料表欄位 ≻ preset ≻ QHDL 檔中的值；使用者的 overrides 最優先。
datasheet fields ≻ presets ≻ values in the QHDL file; explicit overrides win over everything.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping, MutableMapping
from types import MappingProxyType
from typing import Any

import numpy as np

from qcsope.errors import QCSOPEError
from qcsope.hardware.diagnostics import DiagnosticList
from qcsope.jsontypes import JSONObject, as_list, as_object, as_str

__all__ = [
    "DATA_PACK_KEY",
    "NOTHING_BOUND",
    "ORIGIN_REAL",
    "ORIGIN_STAND_IN",
    "BindingResolver",
    "bind_document",
    "bound_field_refs",
    "bound_parts",
    "data_pack_summary",
    "has_real_data",
    "impose_fields",
    "register_binding_resolver",
    "unshare",
]

DATA_PACK_KEY = "data_pack"
ORIGIN_REAL = "real"
ORIGIN_STAND_IN = "stand_in"
#: 已儲存的裝置沒有套用任何資料時的 ``data_pack`` 區塊 / the block of a saved device to which no data applied
NOTHING_BOUND: Mapping[str, Any] = MappingProxyType({"name": None, "origin": None})

#: (文件, 是否套用作用中的資料包) → 新文件；沒有事情要做時回傳 None
#: (document, apply the active pack?) → the new document, or None when there is nothing to do
BindingResolver = Callable[[Mapping[str, Any], bool], "dict[str, Any] | None"]

_RESOLVER: dict[str, BindingResolver] = {}


def register_binding_resolver(fn: BindingResolver) -> None:
    """登錄解析函式（``qcsope.integration`` 匯入時呼叫）/ register the resolver (called when
    ``qcsope.integration`` is imported)."""
    _RESOLVER["resolver"] = fn


def unshare(x: Any) -> Any:
    """深層複製並拆開 YAML anchor 共用的物件，讓修改一個元件不會影響引用同一個 anchor 的其他元件；NumPy 純量
    轉為 Python 的數字。
    Deep copy that also separates objects shared through YAML anchors, so that changing one component
    does not change the others written with the same anchor; NumPy scalars become Python numbers."""
    if isinstance(x, Mapping):
        return {k: unshare(v) for k, v in x.items()}
    if isinstance(x, list):
        return [unshare(v) for v in x]
    if isinstance(x, np.generic):
        return x.item()
    return copy.copy(x)


def bind_document(
    doc: dict[str, Any], diags: DiagnosticList, source: str, *, use_pack: bool
) -> dict[str, Any]:
    """解析綁定並把值寫入文件；已含 ``data_pack`` 區塊的文件原樣回傳。
    Resolve bindings and write their values into the document; a document that already has a
    ``data_pack`` block is returned unchanged.

    錯誤（找不到零件、profile 不符…）以 HW-E0xx 診斷回報 / errors (unknown part, profile mismatch…)
    are reported as HW-E0xx diagnostics.
    """
    fn = _RESOLVER.get("resolver")
    if fn is None or DATA_PACK_KEY in doc:
        return doc
    try:
        new = fn(doc, use_pack)
    except QCSOPEError as exc:
        diags.add(exc.code, exc.message_zh, exc.message_en, source, exc.hint_zh, exc.hint_en)
        return doc
    if new is None:
        return doc
    impose_fields(new)
    return new


def impose_fields(doc: dict[str, Any]) -> None:
    """把 ``data_pack.fields`` 寫入元件與 template（就地修改）/ write ``data_pack.fields`` into the
    components and templates (in place)."""
    from qcsope.hardware.qhdl_parser import set_dotted

    pack = doc.get(DATA_PACK_KEY)
    if not isinstance(pack, Mapping):
        return
    by_id = {str(c.get("id")): c for c in (doc.get("components") or []) if isinstance(c, MutableMapping)}
    templates = doc.get("templates") or {}
    for f in pack.get("fields") or ():
        target, value = str(f["target"]), unshare(f["value"])
        if f.get("kind") == "template":
            tmpl = templates.get(target)
            if isinstance(tmpl, MutableMapping):
                set_dotted(tmpl, str(f["field"]), value)
            continue
        comp = by_id.get(target)
        if comp is None:
            continue
        block = comp.get(f["layer"])
        if not isinstance(block, MutableMapping):
            block = {}
            comp[str(f["layer"])] = block
        set_dotted(block, str(f["field"]), value)


def bound_field_refs(doc: Mapping[str, Any]) -> dict[tuple[str, str, str], tuple[Any, str]]:
    """(目標, 層, 欄位) → (綁定的原始值, 來源參照)，供 provenance 標示 / (target, layer, field) →
    (bound raw value, source reference), used to label provenance."""
    pack = doc.get(DATA_PACK_KEY)
    if not isinstance(pack, Mapping):
        return {}
    return {
        (str(f["target"]), str(f.get("layer", "design")), str(f["field"])): (f["value"], str(f["ref"]))
        for f in pack.get("fields") or ()
    }


def drawing_hash(doc: Mapping[str, Any]) -> str | None:
    """套用資料包之前的 design hash（識別圖紙）；沒有資料包時為 None / the design hash from before the data
    pack was applied (it identifies the drawing), or None without a pack."""
    return as_str(as_object(doc.get(DATA_PACK_KEY)).get("drawing_hash")) or None


def bound_parts(doc: Mapping[str, Any]) -> Mapping[str, JSONObject]:
    """元件 id → 綁定的零件記錄（型號、版本、sha256、來源…）/ component id → bound part record."""
    pack = as_object(doc.get(DATA_PACK_KEY))
    return {str(k): as_object(v) for k, v in as_object(pack.get("parts")).items()}


def has_real_data(doc: Mapping[str, Any]) -> bool:
    """是否至少有一個值來自真實資料表或 PDK（替代資料不算）/ whether any value comes from a real
    datasheet or PDK (stand-in data does not count)."""
    pack = as_object(doc.get(DATA_PACK_KEY))
    return any(as_object(f).get("origin") == ORIGIN_REAL for f in as_list(pack.get("fields"))) or any(
        p.get("origin") == ORIGIN_REAL for p in bound_parts(doc).values()
    )


def data_pack_summary(doc: Mapping[str, Any]) -> dict[str, Any] | None:
    """寫入 run manifest 的摘要：資料包、每個零件的版本與 sha256，以及三種來源的元件數（real：真實資料；
    stand_in：替代資料；literature：QHDL 檔內的文獻值）。
    The run-manifest summary: the pack, every part's revision and sha256, and how many components use
    real data, stand-in data, or the literature values written in the QHDL file."""
    pack = as_object(doc.get(DATA_PACK_KEY))
    if pack.get("name") is None:  # 沒有區塊，或 NOTHING_BOUND / no block, or NOTHING_BOUND
        return None
    parts = bound_parts(doc)
    n = {ORIGIN_REAL: 0, ORIGIN_STAND_IN: 0}
    for p in parts.values():
        n[as_str(p.get("origin"), ORIGIN_STAND_IN)] = n.get(as_str(p.get("origin"), ORIGIN_STAND_IN), 0) + 1
    total = len(as_list(doc.get("components")))
    used = {
        as_str(p.get("part")): {
            k: p.get(k) for k in ("sha256", "revision", "origin", "lifecycle", "profile", "datasheet_sha256")
        }
        for p in parts.values()
    }
    return {
        "name": pack.get("name"),
        "origin": pack.get("origin"),
        "sha256": pack.get("sha256"),
        "pdk": pack.get("pdk"),
        "components": {**n, "literature": total - len(parts)},
        "parts": dict(sorted(used.items())),
        "warnings": list(as_list(pack.get("warnings"))),
    }
