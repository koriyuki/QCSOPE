"""零件目錄（spec §12.6.2）：讀取 ``*.part.yaml``、依條件搜尋、把 ``binding`` 解析成 QHDL 欄位值。

The part catalog (spec §12.6.2): read ``*.part.yaml``, search by constraints, and resolve a ``binding``
into QHDL field values.

新增一個真實零件只需要新增一個 ``.part.yaml`` 檔。檔名慣例為 ``<廠商>/<型號>@<版本>.part.yaml``。
Adding a real part takes one new ``.part.yaml`` file, by convention
``<vendor>/<part number>@<revision>.part.yaml``.
"""

from __future__ import annotations

import fnmatch
import hashlib
import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any, Literal

import yaml

from qcsope.errors import HardwareError, QHDLUnitError, choices
from qcsope.hardware import ResolvedParam
from qcsope.hardware.binding import ORIGIN_REAL, ORIGIN_STAND_IN
from qcsope.hardware.registry import ComponentSpec, get_spec
from qcsope.hardware.yamlio import safe_load
from qcsope.integration.profiles import (
    CapabilityProfile,
    ProfileField,
    ProfileRegistry,
    as_mapping,
    builtin_profiles,
    spec_points,
    split_profile_name,
)

__all__ = [
    "SPEC_POINTS",
    "BoundValue",
    "PartBinding",
    "PartCatalog",
    "PartDefinition",
    "PartImporter",
    "Provenance",
    "parse_part",
]

PART_SCHEMA_MAJOR = 1
SpecPoint = Literal["typ", "min", "max", "distribution"]
SPEC_POINTS: tuple[SpecPoint, ...] = ("typ", "min", "max", "distribution")
Lifecycle = Literal["active", "nrnd", "obsolete"]
_LIFECYCLES = ("active", "nrnd", "obsolete")
_PART_KEYS = frozenset(
    {
        "part_schema", "manufacturer", "part_number", "datasheet", "lifecycle", "profile", "specs",
        "interfaces", "origin", "description", "alias", "extra", "operating_points", "mechanical",
    }
)  # fmt: skip

#: ``qcsope.part_importers`` 外掛：路徑 → 零件檔內容的清單 / plug-in: a path → part-file documents
PartImporter = Callable[[Path], Iterable[Mapping[str, Any]]]


@dataclass(frozen=True)
class Provenance:
    """零件資料的來源 / where a part's data came from."""

    revision: str
    date: str = ""
    url: str = ""
    datasheet_sha256: str = ""


@dataclass(frozen=True)
class PartBinding:
    """QHDL 的 ``binding``：``{part: "Vendor:PN@Rev", spec_point: typ}``。

    ``part`` 可省略 ``@Rev``，此時取目錄中日期最新的版本 / without ``@Rev`` the most recently dated
    revision in the catalog is used.
    """

    part: str
    spec_point: SpecPoint = "typ"
    operating_point: str | None = None

    @staticmethod
    def parse(raw: Any, where: str) -> PartBinding:
        """Raises: HardwareError (HW-E004) 格式錯誤 / malformed."""
        part = raw.get("part") if isinstance(raw, Mapping) else None
        point = raw.get("spec_point", "typ") if isinstance(raw, Mapping) else None
        if not isinstance(part, str) or ":" not in part or point not in SPEC_POINTS:
            raise HardwareError(
                "HW-E004",
                f"{where} 的 binding 格式錯誤：{raw!r}",
                f"malformed binding at {where}: {raw!r}",
                '寫成 {part: "廠商:型號@版本", spec_point: typ|min|max|distribution}',
                'write {part: "Vendor:PN@Rev", spec_point: typ|min|max|distribution}',
            )
        op = raw.get("operating_point")
        return PartBinding(part, point, str(op) if op is not None else None)


@dataclass(frozen=True)
class BoundValue:
    """綁定產生的一個欄位值（原始 QHDL 寫法）/ one field value produced by a binding (raw QHDL form)."""

    layer: Literal["design", "fabrication"]
    field: str
    value: Any
    note: str = ""


@dataclass(frozen=True)
class PartDefinition:
    """一個零件檔 / one part file.

    Attributes:
        origin: ``real``（資料表）或 ``stand_in``（替代資料，不得當成真實規格）/ ``real`` (a datasheet)
            or ``stand_in`` (placeholder values that must never pass for real specs).
        sha256: 零件檔內容的雜湊，記入 provenance / hash of the part file, recorded in provenance.
        derived: 不是資料表直接寫的規格 → 如何推算（規格的 ``derived:`` 鍵）/ specs the datasheet does not
            state → how they were computed (the ``derived:`` key of a spec).
        unknown_specs: profile 不認得的規格（保留，不影響模擬）/ specs the profile does not know (kept,
            no effect on the simulation).
    """

    manufacturer: str
    part_number: str
    provenance: Provenance
    lifecycle: Lifecycle
    profile: CapabilityProfile
    specs: Mapping[str, Any]
    origin: str
    sha256: str
    source: str
    description: str = ""
    interfaces: Mapping[str, Any] = field(default_factory=dict)
    operating_points: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    mechanical: Mapping[str, Any] = field(default_factory=dict)
    alias: Mapping[str, str] = field(default_factory=dict)
    derived: Mapping[str, str] = field(default_factory=dict)
    unknown_specs: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def ref(self) -> str:
        """``Vendor:PN@Rev``"""
        return f"{self.manufacturer}:{self.part_number}@{self.provenance.revision}"

    @property
    def component_type(self) -> str:
        return self.profile.component_type

    def value_si(self, spec: str, point: str = "typ") -> float | None:
        """某規格的 SI 值；沒有該點時退回 typ，再退回唯一給出的值 / SI value of a spec; falls back to
        typ, then to the only value given."""
        f, raw = self.profile.fields.get(spec), self.specs.get(spec)
        if f is None or raw is None or not f.numeric:
            return None
        pts = spec_points(raw)
        v = pts.get(point, pts.get("typ"))
        if v is None:
            v = next(iter(pts.values()), None)
        return None if v is None else f.parse(v, raw.get("unit") if isinstance(raw, Mapping) else None)

    def record(self, spec_point: str = "typ", operating_point: str | None = None) -> dict[str, Any]:
        """寫入 provenance 的紀錄（spec §12.6.2 規則 2）；有操作點時一併記錄 / the provenance record
        (rule 2), with the operating point when one is used."""
        point = {} if operating_point is None else {"operating_point": operating_point}
        return {
            "part": self.ref,
            "manufacturer": self.manufacturer,
            "part_number": self.part_number,
            "revision": self.provenance.revision,
            "sha256": self.sha256,
            "datasheet_sha256": self.provenance.datasheet_sha256,
            "origin": self.origin,
            "lifecycle": self.lifecycle,
            "profile": self.profile.name,
            "spec_point": spec_point,
            **point,
        }


def parse_part(
    doc: Any, source: str, profiles: ProfileRegistry, *, sha256: str = "", origin: str = ORIGIN_REAL
) -> PartDefinition:
    """檢查並建立零件；舊 major 的 profile 會先遷移 / validate and build a part, migrating older majors.

    Raises:
        HardwareError: HW-E006 檔案格式錯誤；HW-E005 不符 profile / malformed file; profile mismatch.
    """

    def bad(
        zh: str,
        en: str,
        hint_zh: str = "範例見 qcsope/integration/datapacks/standin/parts",
        hint_en: str = "see qcsope/integration/datapacks/standin/parts for examples",
    ) -> HardwareError:
        return HardwareError("HW-E006", f"{source}：{zh}", f"{source}: {en}", hint_zh, hint_en)

    if not isinstance(doc, Mapping):
        raise bad("零件檔必須是對應表", "a part file must be a mapping")
    extra = sorted(set(doc) - _PART_KEYS)
    if extra:
        raise bad(
            f"含未知鍵 {extra}（其他資料請放在 extra:）", f"unknown keys {extra} (put other data in extra:)"
        )
    if str(doc.get("part_schema", "")).split(".")[0] != str(PART_SCHEMA_MAJOR):
        raise bad(
            "part_schema 必須是 1.x",
            "part_schema must be 1.x",
            f"目前為 {doc.get('part_schema')!r}；依 1.0 的格式寫檔並設 part_schema: '1.0'",
            f"got {doc.get('part_schema')!r}; write the file in the 1.0 format and set part_schema: '1.0'",
        )
    ds = doc.get("datasheet")
    for key in ("manufacturer", "part_number", "profile"):
        if not isinstance(doc.get(key), str) or not doc[key]:
            raise bad(f"缺少 {key}", f"missing {key}")
    if ":" in doc["manufacturer"] or "@" in doc["part_number"]:
        raise bad("廠商名不可含 ':'，型號不可含 '@'", "no ':' in the vendor name or '@' in the part number")
    if not isinstance(ds, Mapping) or ds.get("revision") in (None, ""):
        raise bad(
            "datasheet 需要 revision",
            "datasheet needs a revision",
            "寫出資料表的版本或日期，例如 datasheet: {revision: 2026-03}；它是零件參照 @ 之後的部分",
            "give the version or date of the datasheet, e.g. datasheet: {revision: 2026-03}; it follows the @ in "
            "a part reference",
        )
    lifecycle = doc.get("lifecycle", "active")
    if lifecycle not in _LIFECYCLES:
        raise bad(
            f"lifecycle 必須是 {_LIFECYCLES}",
            f"lifecycle must be one of {_LIFECYCLES}",
            f"目前為 {lifecycle!r}；仍在販售的零件可省略 lifecycle",
            f"got {lifecycle!r}; omit lifecycle for a part that is still on sale",
        )
    stated = doc.get("origin", origin)
    if stated not in (ORIGIN_REAL, ORIGIN_STAND_IN):
        raise bad(
            "origin 必須是 real 或 stand_in",
            "origin must be real or stand_in",
            f"目前為 {stated!r}；依資料表填寫的零件寫 real，示意的寫 stand_in",
            f"got {stated!r}; write real for a part filled in from a datasheet, stand_in for an illustration",
        )
    specs = doc.get("specs")
    if not isinstance(specs, Mapping):
        raise bad("缺少 specs", "missing specs")
    ctype, major, _minor = split_profile_name(doc["profile"])
    profile = profiles.latest(ctype)

    def block(key: str) -> dict[str, Any]:
        return as_mapping(doc.get(key), f"{source}: {key}", "HW-E006")

    alias = {k: str(v) for k, v in block("alias").items()}
    renamed = {alias.get(str(k), str(k)): v for k, v in specs.items()}
    migrated = profile.migrate(renamed, major)
    unknown, warnings = profile.check_specs(migrated, source)
    if unknown:
        warnings.append(f"未使用的規格 / unused specs: {', '.join(unknown)}")
    derived = {k: str(v["derived"]) for k, v in migrated.items() if isinstance(v, Mapping) and "derived" in v}
    warnings.extend(f"{k}: 推算值，非資料表原文 / derived, not stated: {how}" for k, how in derived.items())
    ops = {
        name: as_mapping(over, f"{source}: operating_points[{name}]", "HW-E006")
        for name, over in block("operating_points").items()
    }
    for name, over in ops.items():
        profile.check_specs({**migrated, **over}, f"{source}:operating_points[{name}]")
    return PartDefinition(
        manufacturer=doc["manufacturer"],
        part_number=doc["part_number"],
        provenance=Provenance(
            str(ds["revision"]),
            str(ds.get("date") or ""),
            str(ds.get("url") or ""),
            str(ds.get("sha256") or ""),
        ),
        lifecycle=lifecycle,
        profile=profile,
        specs=dict(migrated),
        # 替代資料包內的零件永遠是替代資料 / parts of a stand-in pack are always stand-ins
        origin=ORIGIN_STAND_IN if origin == ORIGIN_STAND_IN else str(stated),
        sha256=sha256,
        source=source,
        description=str(doc.get("description") or ""),
        interfaces=block("interfaces"),
        operating_points=ops,
        mechanical=block("mechanical"),
        alias=alias,
        derived=derived,
        unknown_specs=tuple(unknown),
        warnings=tuple(warnings),
    )


def _fab_field(spec: ComponentSpec, design_field: str) -> tuple[str, str] | None:
    """能表示 design 欄位分布的 fabrication 欄位與其模式 / the fabrication field (and mode) that can
    hold a design field's distribution."""
    param = spec.design_fields[design_field].param or design_field
    found = [
        (name, f.mode or "absolute")
        for name, f in spec.fabrication_fields.items()
        if (f.param or name) == param and f.kind == "distribution"
    ]
    return found[0] if found else None


def bound_values(part: PartDefinition, binding: PartBinding) -> list[BoundValue]:
    """把零件規格轉為 design／fabrication 欄位值（spec §12.6.2 規則 1）。
    Turn part specs into design / fabrication field values (spec §12.6.2 rule 1).

    * ``typ``／``min``／``max``：寫入 design；資料表沒有該點時用 typ，並註明。
    * ``distribution``：design 用 typ；另以截斷常態寫入 fabrication，min／max 視為 ±3σ 的界限。只給一側時，
      另一側取對稱值並夾在物理範圍內。
    * ``typ`` / ``min`` / ``max`` go to the design layer; a point the datasheet omits falls back to typ,
      and the note says so.
    * ``distribution`` puts typ in the design layer and a truncated normal in the fabrication layer, with
      min / max taken as the ±3σ limits; a one-sided limit is mirrored and clipped to the physical range.
    """
    specs = dict(part.specs)
    if binding.operating_point is not None:
        if binding.operating_point not in part.operating_points:
            raise HardwareError(
                "HW-E004",
                f"零件 {part.ref} 沒有操作點 '{binding.operating_point}'",
                f"part {part.ref} has no operating point '{binding.operating_point}'",
                f"可用：{sorted(part.operating_points)}",
                f"available: {sorted(part.operating_points)}",
            )
        specs.update(part.operating_points[binding.operating_point])
    cspec = get_spec(part.component_type)
    assert cspec is not None
    out: list[BoundValue] = []
    for name, f in part.profile.fields.items():
        if f.maps_to is None or name not in specs:
            continue
        target = f.maps_to.partition(".")[2]
        raw = specs[name]
        if not f.numeric:
            out.append(BoundValue("design", target, raw.get("typ") if isinstance(raw, Mapping) else raw))
            continue
        out.extend(_numeric(cspec, f, target, raw, binding.spec_point))
    return out


def _numeric(
    cspec: ComponentSpec, f: ProfileField, target: str, raw: Any, point: SpecPoint
) -> list[BoundValue]:
    pts = {k: v * f.scale for k, v in spec_points(raw).items()}
    unit = raw.get("unit") if isinstance(raw, Mapping) else None
    want = "typ" if point == "distribution" else point
    note = ""
    if want in pts:
        v = pts[want]
    else:
        alt = "typ" if "typ" in pts else next(iter(pts))
        v, note = pts[alt], f"資料表沒有 {want}，使用 {alt} / no {want} in the datasheet, {alt} used"

    def quantity(x: float) -> Any:
        return x if unit is None else {"value": x, "unit": unit}

    if f.dimension == "integer":
        return [BoundValue("design", target, int(v), note)]
    out = [BoundValue("design", target, quantity(v), note)]
    if point != "distribution" or not ({"min", "max"} & set(pts)):
        return out
    fab = _fab_field(cspec, target)
    if fab is None:
        return out
    lo = pts.get("min", 2 * v - pts["max"] if "max" in pts else v)
    hi = pts.get("max", 2 * v - pts["min"] if "min" in pts else v)
    phys = cspec.design_fields[target].physical
    if phys is not None:
        factor = f.parse(1.0, unit)
        lo, hi = max(lo, phys[0] / factor), min(hi, phys[1] / factor)
    if hi <= lo:
        return out
    mean, low, high = (0.0, lo - v, hi - v) if fab[1] == "deviation" else (v, lo, hi)
    dist: dict[str, Any] = {
        "distribution": "truncated_normal",
        "mean": mean,
        "sigma": max(hi - v, v - lo) / 3.0,
        "min": low,
        "max": high,
    }
    if unit is not None:
        dist["unit"] = unit
    out.append(BoundValue("fabrication", fab[0], dist))
    return out


class PartCatalog:
    """已載入的零件（spec §12.6.2）/ loaded parts (spec §12.6.2)."""

    def __init__(self, profiles: ProfileRegistry | None = None) -> None:
        self.profiles = profiles if profiles is not None else builtin_profiles()
        self.parts: dict[str, PartDefinition] = {}

    def add(self, part: PartDefinition) -> None:
        """加入零件；同一個 ``Vendor:PN@Rev`` 以後載入者為準，但真實零件不會被替代資料取代。
        Add a part; a later one with the same reference wins, except that a stand-in never replaces a
        real part."""
        old = self.parts.get(part.ref)
        if old is not None and old.origin == ORIGIN_REAL and part.origin == ORIGIN_STAND_IN:
            return
        self.parts[part.ref] = part

    def load(self, *paths: str | Path, origin: str = ORIGIN_REAL) -> None:
        """載入零件檔，或資料夾內（遞迴）所有的零件檔 / load part files, or every part file under a folder.

        ``*.part.yaml`` 之外的副檔名交給 ``qcsope.part_importers`` 外掛（內建 ``csv`` 與 ``json``），資料夾中
        有匯入器的檔案也會載入 / suffixes other than ``*.part.yaml`` go to ``qcsope.part_importers``
        plug-ins named after the suffix (``csv`` and ``json`` are built in), also inside a folder.

        Raises:
            HardwareError: HW-E005／HW-E006；資料夾內同一個零件寫在兩個檔案時也是 HW-E006 / also when two
                files of a folder define the same part.
        """
        for p in map(Path, paths):
            if p.is_dir():
                self._load_folder(p, origin)
                continue
            try:
                data = p.read_bytes()
                docs: Iterable[Any]
                if p.name.endswith((".part.yaml", ".yaml", ".yml")):
                    docs = [safe_load(data.decode("utf-8"))]
                else:
                    docs = _importer(p)(p)
            except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
                raise HardwareError(
                    "HW-E006",
                    f"無法讀取 {p}：{exc}",
                    f"cannot read {p}: {exc}",
                    "確認檔案存在，並以 UTF-8 存成合法的 YAML（以空格縮排）",
                    "make sure the file exists and is saved as valid UTF-8 YAML indented with spaces",
                ) from exc
            sha = hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()
            for doc in docs:
                self.add(parse_part(doc, str(p), self.profiles, sha256=sha, origin=origin))

    def _load_folder(self, folder: Path, origin: str) -> None:
        others = {f".{ep.name}" for ep in entry_points(group="qcsope.part_importers")}
        first: dict[str, str] = {}
        for f in sorted(folder.rglob("*")):
            if not f.is_file() or not (f.name.endswith(".part.yaml") or f.suffix.lower() in others):
                continue
            one = PartCatalog(self.profiles)
            one.load(f, origin=origin)
            for ref, part in one.parts.items():
                if ref in first:
                    raise HardwareError(
                        "HW-E006",
                        f"{f}：零件 {ref} 已經定義在 {first[ref]}",
                        f"{f}: part {ref} is already defined in {first[ref]}",
                        "每個零件版本只寫在一個檔案",
                        "define each part revision in one file only",
                    )
                first[ref] = str(f)
                self.add(part)

    def get(self, ref: str) -> PartDefinition:
        """以 ``Vendor:PN[@Rev]`` 取得零件 / a part by reference. Raises: HardwareError (HW-E004)."""
        if ref in self.parts:
            return self.parts[ref]
        if "@" not in ref:
            revs = [p for r, p in self.parts.items() if r.rpartition("@")[0] == ref]
            if revs:
                return max(revs, key=lambda p: (p.provenance.date, p.provenance.revision))
        near = sorted(r for r in self.parts if r.split("@")[0] == ref.split("@")[0])
        raise HardwareError(
            "HW-E004",
            f"零件目錄中沒有 '{ref}'",
            f"no part '{ref}' in the catalog",
            f"相近：{near}" if near else "把零件檔放進資料包的 parts/ 資料夾",
            f"similar: {near}" if near else "put its part file in the data pack's parts/ folder",
        )

    def find(self, component_type: str, constraints: Mapping[str, Any] | None = None) -> list[PartDefinition]:
        """依條件搜尋 / search by constraints.

        Args:
            constraints: 規格名 → ``{min: …, max: …, unit: …}``（與零件的 typ 比較，單位自動換算）、
                純值（須相等），或 ``manufacturer``／``part_number``／``lifecycle``／``origin`` 的樣式 /
                spec name → ``{min, max, unit}`` compared with the part's typ value, a plain value (must be
                equal), or a glob for ``manufacturer`` / ``part_number`` / ``lifecycle`` / ``origin``.

        Raises:
            HardwareError: HW-E005，不認得的型別、該型別沒有這個規格，或比較方式、單位不合 / an unknown
                type, a spec the type does not have, or a comparison or unit that does not fit it.
        """
        self.profiles.latest(component_type)
        for key, want in (constraints or {}).items():
            self._check_constraint(component_type, key, want)
        out = []
        for part in self.parts.values():
            if part.component_type == component_type and all(
                _satisfies(part, k, c) for k, c in (constraints or {}).items()
            ):
                out.append(part)
        return sorted(out, key=lambda p: p.ref)

    def _check_constraint(self, component_type: str, key: str, want: Any) -> None:
        if key in _TEXT_KEYS:
            if isinstance(want, Mapping):
                raise HardwareError(
                    "HW-E005",
                    f"'{key}' 是文字，只能用 =",
                    f"'{key}' is text; only = can be used with it",
                    f"寫成 {key}=<文字>，不要用 >= 或 <=",
                    f"write {key}=<text> instead of >= or <=",
                )
            return
        profile = self.profiles.latest(component_type)
        f = profile.fields.get(key)
        if f is None:
            raise HardwareError(
                "HW-E005",
                f"{component_type} 沒有規格 '{key}'",
                f"{component_type} has no spec '{key}'",
                f"可用：{', '.join([*profile.fields, *_TEXT_KEYS])}",
                f"available: {', '.join([*profile.fields, *_TEXT_KEYS])}",
            )
        if not f.numeric:
            allowed = (True, False) if f.dimension == "bool" else f.choices
            if isinstance(want, Mapping) or (allowed and want not in allowed):
                raise HardwareError(
                    "HW-E005",
                    f"'{key}' 只能等於 {list(allowed)} 之一",
                    f"'{key}' can only be compared with = to one of {list(allowed)}",
                    f"{f'寫成例如 {key}={allowed[0]}' if allowed else f'寫成 {key}=<文字>'}，不要用 >= 或 <=",
                    f"write {f'e.g. {key}={allowed[0]}' if allowed else f'{key}=<text>'} instead of >= or <=",
                )
            return
        given = want if isinstance(want, Mapping) else {"min": want}
        try:
            for bound in ("min", "max"):
                if bound in given:
                    f.parse(given[bound], given.get("unit"))
        except QHDLUnitError as exc:
            raise HardwareError(
                "HW-E005",
                f"'{key}' 的條件：{exc.message_zh}",
                f"condition on '{key}': {exc.message_en}",
                exc.hint_zh,
                exc.hint_en,
            ) from exc

    def values(self, binding: PartBinding, component_type: str | None = None) -> list[BoundValue]:
        """綁定的原始 QHDL 欄位值 / raw QHDL field values of a binding.

        Raises:
            HardwareError: HW-E004 找不到零件；HW-E005 型別不符 / unknown part; wrong component type.
        """
        part = self.get(binding.part)
        if component_type is not None and part.component_type != component_type:
            raise HardwareError(
                "HW-E005",
                f"零件 {part.ref} 是 {part.component_type}，不能綁定到 {component_type}",
                f"part {part.ref} is a {part.component_type}; it cannot be bound to a {component_type}",
                f"可用的 {component_type} 零件："
                f"{choices(p.ref for p in self.parts.values() if p.component_type == component_type)}",
                f"available {component_type} parts: "
                f"{choices(p.ref for p in self.parts.values() if p.component_type == component_type)}",
            )
        return bound_values(part, binding)

    def resolve_binding(self, binding: PartBinding) -> Mapping[str, ResolvedParam]:
        """綁定的 design 數值（SI），``source_layer="design"``、``source_ref`` 為零件（spec §12.6.2）。
        The design values (SI) of a binding, with ``source_layer="design"`` and the part as source."""
        part = self.get(binding.part)
        out: dict[str, ResolvedParam] = {}
        by_target = {f.maps_to: f for f in part.profile.fields.values() if f.maps_to is not None}
        for bv in self.values(binding):
            f = by_target[f"design.{bv.field}"] if bv.layer == "design" else None
            if f is None or not f.numeric:
                continue
            v = bv.value
            si = f.parse(v["value"], v["unit"]) if isinstance(v, Mapping) else f.parse(v, None)
            out[bv.field] = ResolvedParam(bv.field, si, None, "design", part_ref(part))
        return out


def part_ref(part: PartDefinition) -> str:
    """provenance 用的來源字串 / the source string used in provenance."""
    tag = " [stand-in]" if part.origin == ORIGIN_STAND_IN else ""
    return f"part:{part.ref}#sha256:{part.sha256[:12]}{tag}"


_TEXT_KEYS = ("manufacturer", "part_number", "lifecycle", "origin")


def _satisfies(part: PartDefinition, key: str, want: Any) -> bool:
    if key in _TEXT_KEYS:
        have = {
            "manufacturer": part.manufacturer,
            "lifecycle": part.lifecycle,
            "origin": part.origin,
            "part_number": part.part_number,
        }[key]
        return fnmatch.fnmatchcase(have, str(want))
    f = part.profile.fields.get(key)
    if f is None or key not in part.specs:
        return False
    if not f.numeric:
        raw = part.specs[key]
        return bool((raw.get("typ") if isinstance(raw, Mapping) else raw) == want)
    have_si = part.value_si(key)
    if have_si is None:
        return False
    if isinstance(want, Mapping):
        unit = want.get("unit")
        lo = f.parse(want["min"], unit) if "min" in want else float("-inf")
        hi = f.parse(want["max"], unit) if "max" in want else float("inf")
        if math.isclose(have_si, lo, rel_tol=1e-9) or math.isclose(have_si, hi, rel_tol=1e-9):
            return True  # 單位換算的捨入 / rounding of the unit conversion
        return lo <= have_si <= hi
    return math.isclose(have_si, f.parse(want, None), rel_tol=1e-9)


def _importer(path: Path) -> PartImporter:
    suffix = path.suffix.lstrip(".").lower()
    for ep in entry_points(group="qcsope.part_importers"):
        if ep.name == suffix:
            fn: PartImporter = ep.load()
            return fn
    raise HardwareError(
        "HW-E006",
        f"沒有 .{suffix} 的零件匯入器（{path.name}）",
        f"no part importer for .{suffix} ({path.name})",
        "安裝提供 entry point qcsope.part_importers 的外掛，或改寫成 .part.yaml",
        "install a plug-in with a qcsope.part_importers entry point, or write a .part.yaml",
    )
