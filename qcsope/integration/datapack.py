"""資料包：把「替代資料」一次換成「真實資料」的開關（spec §12.6）。

Data packs: the single switch from stand-in data to real data (spec §12.6).

一個資料包是一個資料夾，放一台機器的全部外部資料：零件檔、PDK、機械外型、量測資料與數位孿生、安全限制、
驗證用參考資料。切換資料包不需要改任何程式或 QHDL 檔：``qcsope data use <名稱>``、環境變數
``QCSOPE_DATAPACK``，或儀表板右上角的選單。之後 :func:`qcsope.load_device` 載入的每個裝置都使用它。
A data pack is one folder with all external data of a machine: part files, PDK, mechanical shapes,
measurements and digital twins, safety limits and validation references. Switching needs no change to code
or QHDL files: ``qcsope data use <name>``, the ``QCSOPE_DATAPACK`` environment variable, or the menu at the
top of the dashboard. Every device :func:`qcsope.load_device` loads afterwards uses it.

``datapack.yaml``::

    datapack_schema: "1.0"
    name: my_lab
    origin: real                       # real | stand_in（替代資料 / placeholder）
    description: "…"
    fallback: stand_in                 # 沒有資料的元件沿用替代或文獻值；error = 直接報錯 / or: error
    devices:
      "*":                             # QHDL device.id 的樣式 / glob on the QHDL device.id
        bindings:
          "type:snspd": {part: "Vendor:PN@Rev", spec_point: typ}
          "det_q0_*":   {part: "Vendor:PN2@Rev"}           # 元件 id 樣式優先於型別 / id globs beat types
        pdk: {file: pdk/foundry.pdk.yaml, corner: statistical}
        twin: twins/chip_0042          # TwinBuilder 寫出的資料夾 / a folder written by TwinBuilder
    shapes: {snspd: "Vendor:PN@Rev"}   # 3D 外型的型別預設 / default 3D shape per component type
    safety: safety.yaml
    drivers: drivers.yaml
    reference: {chen2024_chip_unitary: reference/unitary.csv}

規則 / rules:

* 內建的 ``standin`` 資料包永遠標為替代資料，不會使數位孿生等級升到 V2 / the built-in ``standin`` pack is
  always labelled as placeholder data and never raises the twin level to V2.
* 真實資料包的綁定會取代 QHDL 檔中指向替代零件的綁定，但不會覆蓋指向真實零件的綁定 / a real pack replaces
  bindings that point at stand-in parts, never ones that point at real parts.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml

from qcsope.errors import HardwareError
from qcsope.hardware.binding import DATA_PACK_KEY, ORIGIN_REAL, ORIGIN_STAND_IN, unshare
from qcsope.hardware.yamlio import safe_load
from qcsope.integration.catalog import PartBinding, PartCatalog, PartDefinition, part_ref
from qcsope.integration.pdk import PDKAdapter, demo_pdk, load_pdk, pdk_fields

__all__ = [
    "ENV_ACTIVE",
    "ENV_PATHS",
    "ENV_STRICT",
    "STANDIN",
    "DataPack",
    "activate",
    "active_name",
    "active_pack",
    "device_entry",
    "device_pdk",
    "discover",
    "load_pack",
    "open_pack",
    "reference_file",
    "resolve_document",
    "search_paths",
]

STANDIN = "standin"
ENV_ACTIVE = "QCSOPE_DATAPACK"
ENV_PATHS = "QCSOPE_DATAPACKS"
ENV_STRICT = "QCSOPE_DATAPACK_STRICT"
PACK_FILE = "datapack.yaml"
_KEYS = frozenset(
    {
        "datapack_schema", "name", "origin", "description", "fallback", "devices", "shapes", "safety",
        "drivers", "reference", "assembly",
    }
)  # fmt: skip
_DEVICE_KEYS = frozenset({"bindings", "pdk", "twin", "assembly"})


def _error(source: str, zh: str, en: str, hint_zh: str = "", hint_en: str = "") -> HardwareError:
    return HardwareError("HW-E010", f"{source}：{zh}", f"{source}: {en}", hint_zh, hint_en)


@dataclass(frozen=True)
class DeviceEntry:
    """某個裝置適用的設定 / the settings that apply to one device."""

    bindings: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    pdk: Mapping[str, Any] | None = None
    twin: str | None = None
    assembly: str | None = None

    def binding_for(self, cid: str, ctype: str) -> Mapping[str, Any] | None:
        """元件的綁定：完整 id ≻ id 樣式 ≻ ``type:<型別>`` / exact id ≻ id glob ≻ ``type:<type>``."""
        if cid in self.bindings:
            return self.bindings[cid]
        for pat, b in self.bindings.items():
            if not pat.startswith("type:") and fnmatch.fnmatchcase(cid, pat):
                return b
        return self.bindings.get(f"type:{ctype}")


@dataclass(frozen=True)
class DataPack:
    """一個已載入的資料包 / one loaded data pack."""

    name: str
    origin: str
    root: Path
    doc: Mapping[str, Any]
    catalog: PartCatalog
    sha256: str
    description: str = ""

    @property
    def is_real(self) -> bool:
        return self.origin == ORIGIN_REAL

    @property
    def strict(self) -> bool:
        """缺少真實資料時是否直接報錯 / whether missing real data is an error."""
        flag = os.environ.get(ENV_STRICT, "").strip().lower() in ("1", "true", "yes", "on")
        return self.is_real and (flag or self.doc.get("fallback") == "error")

    def path(self, rel: str) -> Path:
        """資料包內的檔案；不可離開資料夾 / a file of the pack; it may not leave the folder.

        Raises:
            HardwareError: HW-E010 檔案不存在或在資料包外 / missing, or outside the pack.
        """
        p = (self.root / rel).resolve()
        if not p.is_relative_to(self.root.resolve()) or not p.exists():
            raise _error(
                f"{self.name}/{PACK_FILE}",
                f"找不到 '{rel}'（路徑須在資料包內）",
                f"'{rel}' not found (paths must stay inside the pack)",
            )
        return p

    def device_entry(self, device_id: str) -> DeviceEntry:
        """合併所有符合的樣式；越具體（非萬用字元越多）的樣式優先 / merge matching globs; more specific
        patterns (more literal characters) win."""
        hits = [
            (len(pat.replace("*", "").replace("?", "")), pat, d or {})
            for pat, d in (self.doc.get("devices") or {}).items()
            if fnmatch.fnmatchcase(device_id, str(pat))
        ]
        merged: dict[str, Any] = {}
        bindings: dict[str, Any] = {}
        for _, _, d in sorted(hits, key=lambda h: (h[0], h[1])):
            bindings = {**bindings, **(d.get("bindings") or {})}
            merged.update({k: v for k, v in d.items() if k != "bindings"})
        return DeviceEntry(bindings, merged.get("pdk"), merged.get("twin"), merged.get("assembly"))

    def pdk_for(self, entry: DeviceEntry) -> tuple[PDKAdapter, str] | None:
        """裝置使用的 PDK 與製程角 / the device's PDK and process corner."""
        if not entry.pdk:
            return None
        ref = entry.pdk
        corner = str(ref.get("corner", "statistical"))
        if "file" in ref:
            return load_pdk(self.path(str(ref["file"])), origin=self.origin), corner
        return load_pdk(str(ref.get("name", ""))), corner

    def shape_part(self, ctype: str) -> PartDefinition | None:
        """某型別的預設 3D 外型零件 / the default 3D-shape part of a component type."""
        ref = (self.doc.get("shapes") or {}).get(ctype)
        return self.catalog.get(str(ref)) if ref else None


# ---------------------------------------------------------------------------- locating packs
def _repo_root() -> Path | None:
    here = Path(__file__).resolve().parents[2]
    return here if (here / "pyproject.toml").is_file() else None


def _home() -> Path:
    return Path(os.environ.get("QCSOPE_HOME") or Path.home() / ".qcsope")


def search_paths() -> tuple[Path, ...]:
    """尋找資料包的資料夾（前者優先）/ folders searched for packs, first match wins.

    ``QCSOPE_DATAPACKS``（以系統路徑分隔字元分開）、``./datapacks``、原始碼目錄的 ``datapacks/``、
    ``~/.qcsope/datapacks``，最後是內建資料包 / then the built-in packs.
    """
    out = [Path(p).expanduser() for p in os.environ.get(ENV_PATHS, "").split(os.pathsep) if p]
    out.append(Path.cwd() / "datapacks")
    repo = _repo_root()
    if repo is not None:
        out.append(repo / "datapacks")
    out.append(_home() / "datapacks")
    out.append(Path(str(files("qcsope.integration") / "datapacks")))
    seen: dict[Path, None] = {}
    for p in out:
        seen.setdefault(p.resolve(), None)
    return tuple(seen)


def discover() -> dict[str, Path]:
    """名稱 → 資料夾；以資料夾名稱為資料包名稱 / name → folder, keyed by the folder name."""
    out: dict[str, Path] = {}
    for base in search_paths():
        if base.is_dir():
            for f in sorted(base.glob(f"*/{PACK_FILE}")):
                out.setdefault(f.parent.name, f.parent)
    return out


def _fingerprint(root: Path) -> tuple[tuple[str, int, int], ...]:
    return tuple(
        (str(f.relative_to(root)), s.st_mtime_ns, s.st_size)
        for f in sorted(root.rglob("*"))
        if f.is_file() and (s := f.stat())
    )


_CACHE: dict[Path, tuple[tuple[tuple[str, int, int], ...], DataPack]] = {}


def load_pack(root: str | Path) -> DataPack:
    """載入資料包（檔案沒變時使用快取）/ load a pack (cached while its files are unchanged).

    Raises:
        HardwareError: HW-E010 資料包格式錯誤；HW-E005／E006 其中的零件檔有錯。
    """
    path = Path(root).resolve()
    if not (path / PACK_FILE).is_file():
        raise _error(str(path), f"沒有 {PACK_FILE}", f"has no {PACK_FILE}", *_INIT_HINT)
    fp = _fingerprint(path)
    hit = _CACHE.get(path)
    if hit is not None and hit[0] == fp:
        return hit[1]
    pack = _load(path)
    _CACHE[path] = (fp, pack)
    return pack


_INIT_HINT = ("以 qcsope data init <名稱> 建立範本", "create a template with qcsope data init <name>")


def _load(path: Path) -> DataPack:
    src = f"{path.name}/{PACK_FILE}"
    try:
        doc = safe_load((path / PACK_FILE).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise _error(src, f"無法讀取：{exc}", f"cannot read: {exc}") from exc
    if not isinstance(doc, Mapping):
        raise _error(src, "必須是對應表", "must be a mapping")
    extra = sorted(set(doc) - _KEYS)
    if extra:
        raise _error(src, f"含未知鍵 {extra}", f"unknown keys {extra}")
    if str(doc.get("datapack_schema", "")).split(".")[0] != "1":
        raise _error(src, "datapack_schema 必須是 1.x", "datapack_schema must be 1.x")
    if doc.get("name") != path.name:
        raise _error(
            src, f"name 必須與資料夾名稱 '{path.name}' 相同", f"name must equal the folder name '{path.name}'"
        )
    origin = doc.get("origin")
    if origin not in (ORIGIN_REAL, ORIGIN_STAND_IN):
        raise _error(src, "origin 必須是 real 或 stand_in", "origin must be real or stand_in")
    if doc.get("fallback", ORIGIN_STAND_IN) not in (ORIGIN_STAND_IN, "error"):
        raise _error(src, "fallback 必須是 stand_in 或 error", "fallback must be stand_in or error")
    for pat, d in (doc.get("devices") or {}).items():
        if not isinstance(d, Mapping) or set(d) - _DEVICE_KEYS:
            raise _error(
                src,
                f"devices['{pat}'] 只能有 {sorted(_DEVICE_KEYS)}",
                f"devices['{pat}'] may only hold {sorted(_DEVICE_KEYS)}",
            )
    catalog = PartCatalog()
    standin = Path(str(files("qcsope.integration") / "datapacks" / STANDIN))
    if (path / "profiles").is_dir():
        catalog.profiles.load(path / "profiles")
    # 內建替代零件永遠可用，讓真實資料包只需提供它有的部分 / the built-in stand-ins stay available, so a
    # real pack only supplies what it has
    catalog.load(standin / "parts", origin=ORIGIN_STAND_IN)
    if path != standin.resolve() and (path / "parts").is_dir():
        catalog.load(path / "parts", origin=origin)
    digest = hashlib.sha256()
    for f in sorted(path.rglob("*")):
        if f.is_file():
            digest.update(f.relative_to(path).as_posix().encode("utf-8") + b"\0")
            digest.update(hashlib.sha256(f.read_bytes().replace(b"\r\n", b"\n")).digest())
    return DataPack(
        path.name, origin, path, doc, catalog, digest.hexdigest(), str(doc.get("description") or "")
    )


def open_pack(name: str) -> DataPack:
    """以名稱或路徑載入 / load by name or path. Raises: HardwareError (HW-E010)."""
    found = discover()
    if name in found:
        return load_pack(found[name])
    if any(ch in name for ch in "/\\") and Path(name).expanduser().is_dir():
        return load_pack(Path(name).expanduser())
    raise _error(
        name, "找不到資料包", "data pack not found", f"可用：{sorted(found)}", f"available: {sorted(found)}"
    )


# ---------------------------------------------------------------------------- the active pack
def _state_file() -> Path:
    return _home() / "active_datapack"


def active_name() -> tuple[str, str]:
    """(名稱, 由誰決定) / (name, decided by): ``env``、``file`` 或 ``default``。"""
    env = os.environ.get(ENV_ACTIVE, "").strip()
    if env:
        return env, "env"
    try:
        saved = _state_file().read_text(encoding="utf-8").strip()
    except OSError:
        saved = ""
    return (saved, "file") if saved else (STANDIN, "default")


def active_pack() -> DataPack:
    """目前作用中的資料包（預設為內建的替代資料）/ the active pack (the built-in stand-ins by default)."""
    return open_pack(active_name()[0])


def activate(name: str, *, persist: bool = True) -> DataPack:
    """切換資料包：立即對本行程（與之後的子行程）生效，並記住選擇。
    Switch packs: takes effect at once in this process (and its later child processes) and is remembered.

    先完整載入新資料包；有錯誤就拋出例外並維持原來的選擇。
    The new pack is loaded in full first; on any error the previous choice stays in force.
    """
    pack = open_pack(name)
    for entry in (pack.doc.get("devices") or {}).values():
        pack.pdk_for(DeviceEntry(pdk=(entry or {}).get("pdk")))
    os.environ[ENV_ACTIVE] = name
    if persist:
        f = _state_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(name + "\n", encoding="utf-8")
    return pack


def reference_file(key: str) -> tuple[Path, DataPack] | None:
    """作用中資料包提供的驗證參考資料；沒有時為 None / validation reference data of the active pack."""
    pack = active_pack()
    rel = (pack.doc.get("reference") or {}).get(key)
    return (pack.path(str(rel)), pack) if rel else None


# ---------------------------------------------------------------------------- resolving a document
def _explicit(comp: Mapping[str, Any]) -> Mapping[str, Any] | None:
    b = comp.get("binding")
    return b if isinstance(b, Mapping) and "part" in b else None


def _components(doc: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    for c in doc.get("components") or []:
        if isinstance(c, dict) and isinstance(c.get("id"), str) and isinstance(c.get("type"), str):
            yield c


def resolve_document(
    doc: Mapping[str, Any], use_pack: bool, pack: DataPack | None = None
) -> dict[str, Any] | None:
    """把綁定與資料包轉成 ``data_pack`` 區塊（:mod:`qcsope.hardware.binding` 的解析函式）。
    Turn bindings and the active pack into a ``data_pack`` block (the resolver of
    :mod:`qcsope.hardware.binding`).

    Returns:
        新文件；裝置沒有任何綁定、資料包也沒有適用內容時為 None / the new document, or None when neither
        the device nor the pack has anything to apply.
    Raises:
        HardwareError: HW-E004／E005／E007／E010。
    """
    explicit = any(_explicit(c) for c in _components(doc))
    if pack is None:
        if not explicit and not use_pack:
            return None
        pack = active_pack()
    device_id = str((doc.get("device") or {}).get("id", ""))
    entry = device_entry(pack, device_id) if use_pack else DeviceEntry()
    if not explicit and not (entry.bindings or entry.pdk or entry.twin):
        return None
    new: dict[str, Any] = unshare(doc)
    parts: dict[str, dict[str, Any]] = {}
    fields: list[dict[str, Any]] = []
    warnings: list[str] = []
    without: list[str] = []
    for comp in _components(new):
        cid, ctype = comp["id"], comp["type"]
        binding, part = _choose(pack, entry, comp)
        if binding is None or part is None:
            without.append(cid)
            continue
        if part.origin != ORIGIN_REAL:
            without.append(cid)
        comp["binding"] = {"part": part.ref, "spec_point": binding.spec_point}
        if binding.operating_point is not None:
            comp["binding"]["operating_point"] = binding.operating_point
        parts[cid] = part.record(binding.spec_point)
        ref = part_ref(part)
        for bv in pack.catalog.values(
            PartBinding(part.ref, binding.spec_point, binding.operating_point), ctype
        ):
            if bv.note:
                warnings.append(f"{cid}.{bv.field}: {bv.note}")
            fields.append(
                {
                    "target": cid,
                    "kind": "component",
                    "layer": bv.layer,
                    "field": bv.field,
                    "value": bv.value,
                    "ref": ref,
                    "origin": part.origin,
                }
            )
        if part.lifecycle != "active":
            word = "已停產 / obsolete" if part.lifecycle == "obsolete" else "不建議用於新設計 / NRND"
            warnings.append(f"{cid}: {part.ref} {word}")
    pdk_info: dict[str, Any] | None = None
    adapter = _pdk(pack, entry, device_id) if use_pack else None
    if adapter is not None:
        pdk, corner = adapter
        taken = {(f["target"], f["layer"], f["field"]) for f in fields}
        covered = [
            f for f in pdk_fields(pdk, corner, new) if (f["target"], f["layer"], f["field"]) not in taken
        ]
        fields.extend(covered)
        real_ids = {f["target"] for f in covered if f["origin"] == ORIGIN_REAL}
        without = [c for c in without if c not in real_ids]
        pdk_info = {"name": pdk.name, "version": pdk.version, "origin": pdk.origin, "corner": corner}
    if entry.twin:
        _add_twin(pack, entry.twin, new)
    if pack.strict and without:
        raise _error(
            f"{pack.name} → {device_id}",
            f"{len(without)} 個元件沒有真實資料：{', '.join(without[:8])}{'…' if len(without) > 8 else ''}",
            f"{len(without)} components have no real data: {', '.join(without[:8])}",
            "補上綁定，或把 fallback 設為 stand_in 以沿用替代值",
            "add bindings, or set fallback: stand_in to keep placeholder values",
        )
    new[DATA_PACK_KEY] = {
        "name": pack.name,
        "origin": pack.origin,
        "sha256": pack.sha256,
        "pdk": pdk_info,
        "twin": entry.twin,
        "parts": parts,
        "fields": fields,
        "warnings": warnings,
    }
    return new


def _standin_pack() -> DataPack:
    return load_pack(Path(str(files("qcsope.integration") / "datapacks" / STANDIN)))


def device_entry(pack: DataPack, device_id: str) -> DeviceEntry:
    """裝置的設定；真實資料包沒有涵蓋的型別沿用替代資料包的綁定（除非 strict）/ the device's settings;
    types a real pack does not cover keep the stand-in pack's bindings (unless strict)."""
    own = pack.device_entry(device_id)
    if pack.name == STANDIN or pack.strict:
        return own
    base = _standin_pack().device_entry(device_id)
    return DeviceEntry(
        # 樣式依序比對，資料包自己的在前 / patterns match in order, the pack's own first
        {**own.bindings, **{k: v for k, v in base.bindings.items() if k not in own.bindings}},
        own.pdk or base.pdk,
        own.twin,
        own.assembly or base.assembly,
    )


def device_pdk(pack: DataPack, device_id: str) -> PDKAdapter:
    """裝置的 PDK；資料包沒有指定時為內建的示範製程 / the device's PDK, or the built-in demonstration
    process when no pack names one."""
    found = _pdk(pack, device_entry(pack, device_id), device_id)
    return found[0] if found is not None else demo_pdk()


def _pdk(pack: DataPack, entry: DeviceEntry, device_id: str) -> tuple[PDKAdapter, str] | None:
    """PDK 檔案相對於宣告它的資料包 / PDK files are relative to the pack that declares them."""
    own = pack.device_entry(device_id).pdk
    return (pack if own else _standin_pack()).pdk_for(entry)


def _choose(
    pack: DataPack, entry: DeviceEntry, comp: Mapping[str, Any]
) -> tuple[PartBinding | None, PartDefinition | None]:
    """QHDL 與資料包都有綁定時取哪一個 / which binding applies when both exist."""
    cid = str(comp["id"])
    raw = _explicit(comp)
    own = PartBinding.parse(raw, f"components[{cid}]") if raw is not None else None
    own_part = pack.catalog.get(own.part) if own is not None else None
    given = entry.binding_for(cid, str(comp["type"]))
    if given is None:
        return own, own_part
    theirs = PartBinding.parse(given, f"{pack.name}/{PACK_FILE} [{cid}]")
    part = pack.catalog.get(theirs.part)
    if own_part is not None and own_part.origin == ORIGIN_REAL:
        return own, own_part
    return theirs, part


def _add_twin(pack: DataPack, rel: str, doc: dict[str, Any]) -> None:
    folder = pack.path(rel)
    overlays = doc.setdefault("overlays", {})
    names = {"instance": "instance.yaml", "calibration": "calibration.yaml"}
    present = {k: folder / n for k, n in names.items() if (folder / n).is_file()}
    if not present:
        raise _error(
            f"{pack.name}/{rel}",
            "沒有 instance.yaml 或 calibration.yaml",
            "has neither instance.yaml nor calibration.yaml",
            "以 qcsope twin fit 產生",
            "create it with qcsope twin fit",
        )
    if "instance" in present:  # 第一個 instance overlay 生效 / the first instance overlay is used
        overlays["instance"] = [str(present["instance"]), *(overlays.get("instance") or [])]
    if "calibration" in present:
        overlays["calibration"] = [*(overlays.get("calibration") or []), str(present["calibration"])]
