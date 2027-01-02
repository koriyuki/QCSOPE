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
    reference: {chen2024_chip_unitary: reference/chen2024.yaml}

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
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml

from qcsope.errors import HardwareError
from qcsope.hardware.binding import DATA_PACK_KEY, ORIGIN_REAL, ORIGIN_STAND_IN, unshare
from qcsope.hardware.s_parameters import S_PARAMETERS
from qcsope.hardware.yamlio import load_file
from qcsope.integration.catalog import PartBinding, PartCatalog, PartDefinition, part_ref
from qcsope.integration.pdk import PDKAdapter, demo_pdk, load_pdk, pdk_fields
from qcsope.integration.profiles import as_mapping

__all__ = [
    "ENV_ACTIVE",
    "ENV_PATHS",
    "ENV_STRICT",
    "STANDIN",
    "DataPack",
    "activate",
    "active_name",
    "active_pack",
    "builtin_packs",
    "device_entry",
    "device_pdk",
    "discover",
    "load_pack",
    "open_pack",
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
    """某個裝置適用的設定 / the settings that apply to one device.

    Attributes:
        bindings: 所有綁定 / every binding.
        levels: 依優先順序排列的綁定：先是最具體的裝置樣式，最後是替代資料包；空的表示只有 ``bindings``
            一層 / the bindings in order of precedence, the most specific device pattern first and the
            stand-in pack last; empty means ``bindings`` is the only level.
    """

    bindings: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    pdk: Mapping[str, Any] | None = None
    twin: str | None = None
    assembly: str | None = None
    levels: tuple[Mapping[str, Mapping[str, Any]], ...] = ()

    def binding_for(self, cid: str, ctype: str) -> Mapping[str, Any] | None:
        """元件的綁定：先找較具體的裝置樣式，每一層內為完整 id ≻ id 樣式 ≻ ``type:<型別>``
        The binding of a component: more specific device patterns first, and within each of them exact
        id ≻ id glob ≻ ``type:<type>``."""
        for level in self.levels or (self.bindings,):
            if cid in level:
                return level[cid]
            for pat, b in level.items():
                if not pat.startswith("type:") and fnmatch.fnmatchcase(cid, pat):
                    return b
            if f"type:{ctype}" in level:
                return level[f"type:{ctype}"]
        return None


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
                f"把檔案放到 {self.root} 之下，並以相對路徑引用",
                f"put the file under {self.root} and refer to it by a relative path",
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
        levels: list[Mapping[str, Any]] = []
        for _, _, d in sorted(hits, key=lambda h: (h[0], h[1])):
            levels.insert(0, d.get("bindings") or {})
            merged.update({k: v for k, v in d.items() if k != "bindings"})
        return DeviceEntry(
            _flat(levels), merged.get("pdk"), merged.get("twin"), merged.get("assembly"), tuple(levels)
        )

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


def _flat(levels: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """同一個樣式以較前面的一層為準 / a pattern given in several levels counts in the first one."""
    out: dict[str, Any] = {}
    for level in levels:
        out.update({k: v for k, v in level.items() if k not in out})
    return out


# ---------------------------------------------------------------------------- locating packs
def _repo_root() -> Path | None:
    here = Path(__file__).resolve().parents[2]
    return here if (here / "pyproject.toml").is_file() else None


def _home() -> Path:
    return Path(os.environ.get("QCSOPE_HOME") or Path.home() / ".qcsope")


def _builtin_root() -> Path:
    return Path(str(files("qcsope.integration") / "datapacks"))


def builtin_packs() -> tuple[str, ...]:
    """內建資料包的名稱；這些名稱保留，使用者的資料包不能同名 / names of the built-in packs. They are
    reserved: a pack of the user cannot take one."""
    return tuple(sorted(f.parent.name for f in _builtin_root().glob(f"*/{PACK_FILE}")))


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
    out.append(_builtin_root())
    seen: dict[Path, None] = {}
    for p in out:
        seen.setdefault(p.resolve(), None)
    return tuple(seen)


def discover() -> dict[str, Path]:
    """名稱 → 資料夾；以資料夾名稱為資料包名稱。內建名稱一定指內建資料包，其次是以路徑選用的資料包。
    Name → folder, keyed by the folder name. A built-in name always means the built-in pack; a pack
    chosen by its path comes next."""
    out: dict[str, Path] = {n: _builtin_root() / n for n in builtin_packs()}
    chosen = Path(_choice()[0])
    if chosen.is_absolute() and (chosen / PACK_FILE).is_file():
        out.setdefault(chosen.name, chosen)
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
        doc = load_file(path / PACK_FILE)
    except (OSError, yaml.YAMLError) as exc:
        raise _error(
            src,
            f"無法讀取：{exc}",
            f"cannot read: {exc}",
            "確認讀取權限與 YAML 語法（以空格縮排）",
            "check the read permission and the YAML syntax (indented with spaces)",
        ) from exc
    if not isinstance(doc, Mapping):
        raise _error(
            src,
            "必須是對應表",
            "must be a mapping",
            "第一層要是 datapack_schema:、name:、origin: 這類「鍵: 值」",
            "the outermost level holds keys such as datapack_schema:, name: and origin:",
        )
    extra = sorted(set(doc) - _KEYS)
    if extra:
        raise _error(
            src,
            f"含未知鍵 {extra}",
            f"unknown keys {extra}",
            f"可用的鍵：{', '.join(sorted(_KEYS))}",
            f"available keys: {', '.join(sorted(_KEYS))}",
        )
    if str(doc.get("datapack_schema", "")).split(".")[0] != "1":
        raise _error(
            src,
            "datapack_schema 必須是 1.x",
            "datapack_schema must be 1.x",
            f"目前為 {doc.get('datapack_schema')!r}；依 1.0 的格式寫檔並設 datapack_schema: '1.0'",
            f"got {doc.get('datapack_schema')!r}; write the file in the 1.0 format and set "
            "datapack_schema: '1.0'",
        )
    if doc.get("name") != path.name:
        raise _error(
            src,
            f"name 必須與資料夾名稱 '{path.name}' 相同",
            f"name must equal the folder name '{path.name}'",
            f"目前為 {doc.get('name')!r}；改成 name: {path.name}，或把資料夾改名",
            f"got {doc.get('name')!r}; set name: {path.name}, or rename the folder",
        )
    origin = doc.get("origin")
    if origin not in (ORIGIN_REAL, ORIGIN_STAND_IN):
        raise _error(
            src,
            "origin 必須是 real 或 stand_in",
            "origin must be real or stand_in",
            f"目前為 {origin!r}；有資料表或量測為憑的資料包寫 real，示意的值寫 stand_in",
            f"got {origin!r}; write real for a pack backed by datasheets or measurements, and stand_in for "
            "illustrative values",
        )
    if doc.get("fallback", ORIGIN_STAND_IN) not in (ORIGIN_STAND_IN, "error"):
        raise _error(
            src,
            "fallback 必須是 stand_in 或 error",
            "fallback must be stand_in or error",
            f"目前為 {doc['fallback']!r}；stand_in 以內建替代零件補上缺少的部分，error 則拒絕",
            f"got {doc['fallback']!r}; stand_in fills gaps with the built-in parts, error refuses them",
        )
    for pat, raw in _block(doc, "devices", src).items():
        d = as_mapping(raw, f"{src}: devices['{pat}']", "HW-E010")
        if set(d) - _DEVICE_KEYS:
            raise _error(
                src,
                f"devices['{pat}'] 只能有 {sorted(_DEVICE_KEYS)}",
                f"devices['{pat}'] may only hold {sorted(_DEVICE_KEYS)}",
                f"移除 {sorted(set(d) - _DEVICE_KEYS)}；零件的設定寫在 bindings: 之下",
                f"remove {sorted(set(d) - _DEVICE_KEYS)}; part settings belong under bindings:",
            )
        _block(d, "pdk", f"{src}: devices['{pat}']")
        for sel, b in _block(d, "bindings", f"{src}: devices['{pat}']").items():
            PartBinding.parse(b, f"{src}: devices['{pat}'].bindings['{sel}']")
        for key in ("twin", "assembly"):
            _relative(d, key, f"{src}: devices['{pat}']")
    for key in ("shapes", "reference"):
        inner = _block(doc, key, src)
        for name in inner:
            _relative(inner, name, f"{src}: {key}")
    for key in ("safety", "drivers", "assembly"):
        _relative(doc, key, src)
    catalog = PartCatalog()
    standin = _builtin_root() / STANDIN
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


def _block(doc: Mapping[str, Any], key: str, where: str) -> dict[str, Any]:
    return as_mapping(doc.get(key), f"{where}: {key}", "HW-E010")


def _relative(doc: Mapping[str, Any], key: str, where: str) -> None:
    """這個值必須是文字（檔案路徑或零件參照）/ the value has to be text (a file path or a part reference)."""
    v = doc.get(key)
    if v is not None and not isinstance(v, str):
        raise _error(
            f"{where}: {key}",
            f"必須是文字，得到 {v!r}",
            f"must be text, got {v!r}",
            "寫成資料包內的路徑（例如 lab.yaml）或零件參照（廠商:型號@版本）",
            "write a path inside the pack (e.g. lab.yaml) or a part reference (vendor:model@revision)",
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


def _choice() -> tuple[str, str]:
    """(名稱或絕對路徑, 由誰決定) / (name or absolute path, decided by)."""
    env = os.environ.get(ENV_ACTIVE, "").strip()
    if env:
        return env, "env"
    try:
        saved = _state_file().read_text(encoding="utf-8").strip()
    except OSError:
        saved = ""
    return (saved, "file") if saved else (STANDIN, "default")


def active_name() -> tuple[str, str]:
    """(名稱, 由誰決定) / (name, decided by): ``env``、``file`` 或 ``default``。"""
    name, by = _choice()
    return (Path(name).name if any(ch in name for ch in "/\\") else name), by


def active_pack() -> DataPack:
    """目前作用中的資料包（預設為內建的替代資料）/ the active pack (the built-in stand-ins by default)."""
    return open_pack(_choice()[0])


_SET_HERE: list[str] = []  # activate() 在本行程寫入環境變數的值 / what activate() put into the environment


def env_choice() -> str | None:
    """使用者自己設的 ``QCSOPE_DATAPACK``，它優先於 ``data use`` 的選擇；沒設時為 None / the user's own
    ``QCSOPE_DATAPACK``, which wins over the choice ``data use`` stores; None when it is not set."""
    env = os.environ.get(ENV_ACTIVE, "").strip()
    return env if env and env not in _SET_HERE else None


def activate(name: str, *, persist: bool = True) -> DataPack:
    """切換資料包：立即對本行程（與之後的子行程）生效，並記住選擇。
    Switch packs: takes effect at once in this process (and its later child processes) and is remembered.

    先完整載入新資料包；有錯誤就拋出例外並維持原來的選擇。內建資料包之外記住的是完整路徑，因此換到別的
    資料夾仍然有效。
    The new pack is loaded in full first; on any error the previous choice stays in force. For packs that
    are not built in the full path is remembered, so the choice holds in every folder.
    """
    pack = open_pack(name)
    for entry in (pack.doc.get("devices") or {}).values():
        pack.pdk_for(DeviceEntry(pdk=(entry or {}).get("pdk")))
    choice = pack.name if pack.root.parent == _builtin_root().resolve() else str(pack.root)
    os.environ[ENV_ACTIVE] = choice
    _SET_HERE.append(choice)
    if persist:
        f = _state_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(choice + "\n", encoding="utf-8")
    return pack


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
        # 使用者自己的 S 參數檔就是這個元件的資料 / a user's own S-parameter file is the data of its component
        if (part is None or part.origin != ORIGIN_REAL) and S_PARAMETERS not in (comp.get("design") or {}):
            without.append(cid)
        if binding is None or part is None:
            continue
        comp["binding"] = {"part": part.ref, "spec_point": binding.spec_point}
        if binding.operating_point is not None:
            comp["binding"]["operating_point"] = binding.operating_point
        parts[cid] = part.record(binding.spec_point, binding.operating_point)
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
    return load_pack(_builtin_root() / STANDIN)


def device_entry(pack: DataPack, device_id: str) -> DeviceEntry:
    """裝置的設定；真實資料包沒有涵蓋的型別沿用替代資料包的綁定（除非 strict）/ the device's settings;
    types a real pack does not cover keep the stand-in pack's bindings (unless strict)."""
    own = pack.device_entry(device_id)
    if pack.name == STANDIN or pack.strict:
        return own
    base = _standin_pack().device_entry(device_id)
    levels = (*own.levels, *base.levels)  # 資料包自己的在前 / the pack's own first
    return DeviceEntry(_flat(levels), own.pdk or base.pdk, own.twin, own.assembly or base.assembly, levels)


def device_pdk(pack: DataPack, device_id: str) -> PDKAdapter:
    """裝置的 PDK；資料包沒有指定時為內建的示範製程 / the device's PDK, or the built-in demonstration
    process when no pack names one.

    Raises:
        HardwareError: HW-E010，不許退回替代資料（strict）而沒有真實的 PDK / no real PDK although stand-in
            data are not allowed (strict).
    """
    found = _pdk(pack, device_entry(pack, device_id), device_id)
    if pack.strict and (found is None or found[0].origin != ORIGIN_REAL):
        raise _error(
            f"{pack.name} → {device_id}",
            "沒有真實的 PDK",
            "there is no real PDK",
            "在 datapack.yaml 的 devices[…].pdk 指定晶圓廠的 PDK，或把 fallback 設為 stand_in",
            "name the foundry's PDK under devices[…].pdk in datapack.yaml, or set fallback: stand_in",
        )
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
