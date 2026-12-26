"""能力描述（capability profile）的載入、檢查與版本遷移（spec §12.6.1）。

Loading, checking and version migration of capability profiles (spec §12.6.1).

一個 profile（例如 ``snspd/1.0``）定義該型別的真實零件必須提供哪些規格欄位、單位與量測條件，以及如何
映射到 QHDL 的 design 層。版本採語意化版本：同一個 major 內，較新的 minor 只新增選填欄位，因此舊零件檔可以
直接使用；major 不同時必須有遷移函式，否則報 HW-E005。
A profile (e.g. ``snspd/1.0``) says which specs, units and conditions a real part must provide and how
they map to the QHDL design layer. Versions are semantic: within one major version newer minors only add
optional fields, so older part files keep working; across majors a migration function is required,
otherwise HW-E005 is raised.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml

from qcsope.errors import HardwareError, QHDLUnitError, choices
from qcsope.hardware.diagnostics import DiagnosticList
from qcsope.hardware.fieldparse import parse_layer
from qcsope.hardware.qhdl_parser import set_dotted
from qcsope.hardware.registry import REGISTRY, Layer, get_spec
from qcsope.hardware.yamlio import load_file
from qcsope.units import parse_quantity

__all__ = [
    "CapabilityProfile",
    "ProfileField",
    "ProfileRegistry",
    "as_mapping",
    "builtin_profiles",
    "check_fields",
    "register_migration",
]


def as_mapping(raw: Any, where: str, code: str) -> dict[str, Any]:
    """``raw`` 必須是對應表；沒寫（None）視為空的 / ``raw`` has to be a mapping; None counts as empty.

    Raises:
        HardwareError: ``code``，訊息以 ``where``（檔案與欄位）開頭 / starting with ``where`` (file and field).
    """
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        text = repr(raw)
        got = text if len(text) <= 60 else text[:57] + "…"
        raise HardwareError(
            code,
            f"{where} 必須是對應表（鍵: 值），得到 {got}",
            f"{where} must be a mapping (key: value), got {got}",
            "改寫成 {鍵: 值}，或縮排的「鍵: 值」；沒有內容時移除這一項",
            "write {key: value} or indented key: value lines, or remove the entry when it is empty",
        )
    return {str(k): v for k, v in raw.items()}


def check_fields(ctype: str, layer: Layer, values: Mapping[str, Any], where: str, code: str) -> None:
    """以 QHDL 的規則檢查欄位值（單位、物理範圍、格式），與載入裝置時相同。
    Check field values (units, physical range, form) by the QHDL rules a device load applies.

    Raises:
        HardwareError: ``code``，第一個錯誤 / the first error.
    """
    spec = get_spec(ctype)
    if spec is None:
        raise HardwareError(
            code,
            f"{where}：未知的元件型別 '{ctype}'",
            f"{where}: unknown component type '{ctype}'",
            f"最接近的型別：{choices(REGISTRY, ctype, 4)}",
            f"closest types: {choices(REGISTRY, ctype, 4)}",
        )
    nested: dict[str, Any] = {}
    for name, value in values.items():
        set_dotted(nested, name, value)
    diags = DiagnosticList()
    parse_layer(spec, layer, nested, where, where, diags)
    for d in diags.errors:
        raise HardwareError(
            code, f"{d.location}：{d.message_zh}", f"{d.location}: {d.message_en}", d.hint_zh, d.hint_en
        )


_NAME = re.compile(r"^(?P<type>[a-z0-9_]+)/(?P<major>\d+)\.(?P<minor>\d+)$")
#: specs → specs（把舊 major 的規格欄位改成新 major 的）/ rewrites specs of one major into the next
Migration = Callable[[Mapping[str, Any]], Mapping[str, Any]]
_MIGRATIONS: dict[tuple[str, int, int], Migration] = {}


def register_migration(component_type: str, from_major: int, to_major: int, fn: Migration) -> None:
    """登錄一個 major 版遷移函式（spec §12.6.1：major 變更 MUST 附遷移函式）。
    Register a major-version migration (spec §12.6.1: a major change MUST ship one)."""
    if to_major != from_major + 1:
        raise ValueError("a migration goes from one major version to the next / 遷移須逐版進行")
    _MIGRATIONS[(component_type, from_major, to_major)] = fn


def split_profile_name(name: str) -> tuple[str, int, int]:
    """``snspd/1.0`` → (``snspd``, 1, 0)。Raises: HardwareError (HW-E005)."""
    m = _NAME.match(name)
    if m is None:
        raise HardwareError(
            "HW-E005",
            f"profile 名稱 {name!r} 格式錯誤",
            f"malformed profile name {name!r}",
            "寫成 <元件型別>/<major>.<minor>，例如 snspd/1.0",
            "write <component type>/<major>.<minor>, e.g. snspd/1.0",
        )
    return m["type"], int(m["major"]), int(m["minor"])


@dataclass(frozen=True)
class ProfileField:
    """一個規格欄位 / one spec field.

    Attributes:
        dimension: ``parse_quantity`` 的維度，或 ``dimensionless``／``integer``／``bool``／``enum``。
        conditions: 資料表須註明的量測條件 / measurement conditions a datasheet should state.
        choices: enum 可選值 / enum choices.
        maps_to: QHDL ``層.欄位``；None 表示只供比對 / QHDL ``layer.field``; None = informative only.
        scale: 換算到 QHDL 欄位時乘上的係數 / factor applied when mapping to the QHDL field.
    """

    dimension: str
    required: bool = False
    conditions: tuple[str, ...] = ()
    choices: tuple[str, ...] = ()
    maps_to: str | None = None
    scale: float = 1.0

    @property
    def numeric(self) -> bool:
        return self.dimension not in ("bool", "enum", "string")

    def parse(self, value: Any, unit: str | None) -> float:
        """數值規格轉為 SI / a numeric spec in SI. Raises: QHDLUnitError."""
        dim = "dimensionless" if self.dimension == "integer" else self.dimension
        return parse_quantity({"value": value, "unit": unit or "1"}, dim)


@dataclass(frozen=True)
class CapabilityProfile:
    """一個版本化的能力描述 / one versioned capability profile."""

    component_type: str
    major: int
    minor: int
    fields: Mapping[str, ProfileField]
    source: str = ""

    @property
    def name(self) -> str:
        return f"{self.component_type}/{self.major}.{self.minor}"

    def migrate(self, specs: Mapping[str, Any], from_major: int) -> Mapping[str, Any]:
        """把以 ``from_major`` 寫成的規格逐版遷移到本版 / migrate specs written for ``from_major``.

        Raises:
            HardwareError: HW-E005，缺少遷移函式，或零件比本版新 / missing migration, or a newer part.
        """
        out = specs
        if from_major > self.major:
            raise HardwareError(
                "HW-E005",
                f"零件使用 {self.component_type}/{from_major}.x，但只有 {self.name}",
                f"the part uses {self.component_type}/{from_major}.x but only {self.name} is available",
                "更新 QCSOPE 或 profile 檔",
                "update QCSOPE or the profile file",
            )
        for v in range(from_major, self.major):
            fn = _MIGRATIONS.get((self.component_type, v, v + 1))
            if fn is None:
                raise HardwareError(
                    "HW-E005",
                    f"沒有 {self.component_type} 由 {v}.x 到 {v + 1}.x 的遷移函式",
                    f"no migration for {self.component_type} from {v}.x to {v + 1}.x",
                    "以 register_migration 登錄，或把零件檔改寫為新版 profile",
                    "register one with register_migration, or rewrite the part for the new profile",
                )
            out = fn(out)
        return out

    def check_specs(self, specs: Mapping[str, Any], source: str) -> tuple[list[str], list[str]]:
        """檢查規格欄位、單位與條件 / check spec fields, units and conditions.

        Returns:
            (不認得的欄位, 警告) / (fields the profile does not know, warnings).
        Raises:
            HardwareError: HW-E005，缺少必填欄位、單位維度不符，或值不合法。
        """
        missing = [n for n, f in self.fields.items() if f.required and n not in specs]
        if missing:
            raise HardwareError(
                "HW-E005",
                f"{source} 缺少 {self.name} 的必填規格 {missing}",
                f"{source} lacks required {self.name} specs {missing}",
                "依廠商資料表補上這些欄位",
                "add them from the vendor datasheet",
            )
        unknown, warnings = [], []
        for name, raw in specs.items():
            f = self.fields.get(name)
            if f is None:
                unknown.append(name)
                continue
            self._check_one(name, f, raw, source)
            given = raw.get("conditions") or {} if isinstance(raw, Mapping) else {}
            absent = [c for c in f.conditions if c not in given]
            if absent:
                warnings.append(f"{name}: 未註明量測條件 / conditions not stated: {', '.join(absent)}")
        return unknown, warnings

    def _check_one(self, name: str, f: ProfileField, raw: Any, source: str) -> None:
        def bad(zh: str, en: str, hint_zh: str, hint_en: str) -> HardwareError:
            return HardwareError(
                "HW-E005", f"{source} 的 '{name}' {zh}", f"'{name}' in {source} {en}", hint_zh, hint_en
            )

        if not f.numeric:
            v = raw.get("typ") if isinstance(raw, Mapping) else raw
            if f.dimension == "bool" and not isinstance(v, bool):
                raise bad(
                    "必須是 true/false",
                    "must be true/false",
                    f"目前為 {v!r}；不加引號寫 true 或 false",
                    f"got {v!r}; write true or false without quotes",
                )
            if f.dimension == "enum" and v not in f.choices:
                raise bad(
                    f"的值 {v!r} 不在 {list(f.choices)}",
                    f"value {v!r} is not one of {list(f.choices)}",
                    f"改成 {', '.join(f.choices)} 其中之一；資料表的用語不同時選意義相同的",
                    f"use one of {', '.join(f.choices)}, the closest in meaning when the datasheet words "
                    "it differently",
                )
            return
        given = raw if isinstance(raw, Mapping) else {"typ": raw}
        for k in ("min", "typ", "max"):
            v = given.get(k)
            if v is not None and (isinstance(v, bool) or not isinstance(v, int | float)):
                raise HardwareError(
                    "HW-E005",
                    f"{source} 的 '{name}' 的 {k} 不是數字：{v!r}",
                    f"'{name}' in {source}: {k} is not a number: {v!r}",
                    "只寫數字，小數點用 '.'，不加引號；資料表寫「< 100」時填 max: 100",
                    "write a bare number with '.' as the decimal point; for a datasheet's '< 100' give max: 100",
                )
        pts = spec_points(raw)
        if not pts:
            raise bad(
                "沒有 typ、min 或 max",
                "has no typ, min or max",
                "至少給資料表寫出的一點，例如 {typ: 0.9} 或 {max: 100, unit: 1/s}",
                "give at least the point that the datasheet states, e.g. {typ: 0.9} or {max: 100, unit: 1/s}",
            )
        unit = given.get("unit")
        try:
            vals = {k: f.parse(v, unit) for k, v in pts.items()}
        except QHDLUnitError as exc:
            raise bad(
                f"單位錯誤：{exc.message_zh}",
                f"has a unit error: {exc.message_en}",
                exc.hint_zh,
                exc.hint_en,
            ) from exc
        self._check_physical(name, f, vals, bad)
        order = [vals[k] for k in ("min", "typ", "max") if k in vals]
        if order != sorted(order):
            raise bad(
                "必須滿足 min ≤ typ ≤ max",
                "must satisfy min ≤ typ ≤ max",
                f"目前為 {', '.join(f'{k} = {vals[k]:g}' for k in ('min', 'typ', 'max') if k in vals)}（"
                "SI）；確認數值沒有填錯欄",
                f"got {', '.join(f'{k} = {vals[k]:g}' for k in ('min', 'typ', 'max') if k in vals)} (SI); "
                "see whether a value is in the wrong column",
            )

    def _check_physical(
        self,
        name: str,
        f: ProfileField,
        vals: Mapping[str, float],
        bad: Callable[[str, str, str, str], HardwareError],
    ) -> None:
        """有限、整數規格為整數，且對應的 QHDL 欄位接受這個值 / finite, whole for integer specs, and
        accepted by the QHDL field it maps to."""
        for k, v in vals.items():
            if not math.isfinite(v):
                raise bad(
                    f"的 {k} 不是有限值",
                    f"has a {k} that is not finite",
                    f"資料表沒有寫上限或下限時，省略 {k}，不要填 inf 或 nan",
                    f"leave {k} out when the datasheet states no such limit, instead of inf or nan",
                )
            if f.dimension == "integer" and v != int(v):
                raise bad(
                    f"的 {k} 必須是整數，得到 {v:g}",
                    f"needs an integer {k}, got {v:g}",
                    f"這是個數，不是比例或平均；填 {round(v)} 或查資料表",
                    f"this is a count, not a ratio or an average: give {round(v)}, or look it up in the "
                    "datasheet",
                )
        spec = get_spec(self.component_type)
        target = (f.maps_to or "").partition(".")[2]
        physical = spec.design_fields[target].physical if spec is not None and target else None
        if physical is None:
            return
        for k, v in vals.items():
            if not physical[0] <= v * f.scale <= physical[1]:
                raise bad(
                    f"的 {k} = {v:g}（SI）不符物理範圍 {physical}",
                    f"has {k} = {v:g} (SI), outside the physical range {physical}",
                    "對照資料表的單位；百分比要寫成 0 到 1 的小數",
                    "compare the unit with the datasheet; write a percentage as a fraction from 0 to 1",
                )


def spec_points(raw: Any) -> dict[str, float]:
    """規格中寫出的 min／typ／max（純數字視為 typ）/ the min / typ / max given (a bare number is typ)."""
    if isinstance(raw, bool) or raw is None:
        return {}
    if isinstance(raw, int | float):
        return {"typ": float(raw)}
    if isinstance(raw, Mapping):
        return {
            k: float(raw[k])
            for k in ("min", "typ", "max")
            if isinstance(raw.get(k), int | float) and not isinstance(raw.get(k), bool)
        }
    return {}


def parse_profile(doc: Any, source: str) -> CapabilityProfile:
    """由 YAML 物件建立 profile / build a profile from a YAML object. Raises: HardwareError (HW-E005)."""

    def bad(zh: str, en: str, hint_zh: str, hint_en: str) -> HardwareError:
        return HardwareError("HW-E005", f"{source}：{zh}", f"{source}: {en}", hint_zh, hint_en)

    if not isinstance(doc, Mapping) or not isinstance(doc.get("profile"), str):
        raise bad(
            "profile 檔需要 profile 欄位",
            "a profile file needs a profile key",
            "加上例如 profile: snspd/1.0",
            "add e.g. profile: snspd/1.0",
        )

    def block(key: str) -> dict[str, Any]:
        return as_mapping(doc.get(key), f"{source}: {key}", "HW-E005")

    ctype, major, minor = split_profile_name(doc["profile"])
    if doc.get("component_type") != ctype:
        raise bad(
            "component_type 與 profile 名稱不符",
            "component_type does not match the profile name",
            f"目前為 {doc.get('component_type')!r}；改成 component_type: {ctype}",
            f"got {doc.get('component_type')!r}; write component_type: {ctype}",
        )
    spec = get_spec(ctype)
    if spec is None:
        raise bad(
            f"未知的元件型別 '{ctype}'",
            f"unknown component type '{ctype}'",
            f"最接近的型別：{choices(REGISTRY, ctype, 4)}",
            f"closest types: {choices(REGISTRY, ctype, 4)}",
        )
    maps = block("maps_to")
    fields: dict[str, ProfileField] = {}
    for part, required in (("required", True), ("optional", False)):
        for name, raw in block(part).items():
            decl = as_mapping(raw, f"{source}: {part}.{name}", "HW-E005")
            target = maps.get(name)
            scale = 1.0
            if isinstance(target, Mapping):  # {field: design.x, scale: 0.5}
                scale, target = float(target.get("scale", 1.0)), target.get("field")
            fields[str(name)] = ProfileField(
                str(decl.get("dimension", "dimensionless")),
                required,
                tuple(decl.get("conditions") or ()),
                tuple(decl.get("choices") or ()),
                target,
                scale,
            )
    for name, f in fields.items():
        if f.maps_to is None:
            continue
        layer, _, qfield = f.maps_to.partition(".")
        if layer != "design" or qfield not in spec.design_fields:
            raise bad(
                f"'{name}' 映射到不存在的欄位 '{f.maps_to}'",
                f"'{name}' maps to unknown field '{f.maps_to}'",
                f"寫成 design.<欄位>；可用的欄位：{choices(spec.design_fields, qfield)}",
                f"write design.<field>; available fields: {choices(spec.design_fields, qfield)}",
            )
    stray = sorted(set(maps) - set(fields))
    if stray:
        raise bad(
            f"maps_to 含未宣告的欄位 {stray}",
            f"maps_to names undeclared fields {stray}",
            f"在 required 或 optional 宣告它們，或從 maps_to 移除；已宣告：{choices(fields, stray[0])}",
            "declare them under required or optional, or remove them from maps_to; declared: "
            f"{choices(fields, stray[0])}",
        )
    return CapabilityProfile(ctype, major, minor, fields, source)


@dataclass
class ProfileRegistry:
    """已載入的 profile；每個型別取最新版 / loaded profiles; the newest version per type is used."""

    profiles: dict[tuple[str, int, int], CapabilityProfile] = field(default_factory=dict)

    def add(self, profile: CapabilityProfile) -> None:
        self.profiles[(profile.component_type, profile.major, profile.minor)] = profile

    def load(self, path: str | Path) -> None:
        """載入一個檔案或資料夾內的 ``*.yaml`` / load one file, or every ``*.yaml`` of a folder."""
        p = Path(path)
        for f in sorted(p.glob("*.yaml")) if p.is_dir() else [p]:
            try:
                doc = load_file(f)
            except (OSError, yaml.YAMLError) as exc:
                raise HardwareError(
                    "HW-E005",
                    f"{f.name}：無法讀取（{exc}）",
                    f"{f.name}: cannot be read ({exc})",
                    "確認讀取權限與 YAML 語法（以空格縮排）",
                    "check the read permission and the YAML syntax (indented with spaces)",
                ) from exc
            self.add(parse_profile(doc, f.name))

    def latest(self, component_type: str) -> CapabilityProfile:
        """Raises: HardwareError (HW-E005) 該型別沒有 profile / no profile for the type."""
        found = [v for k, v in self.profiles.items() if k[0] == component_type]
        if not found:
            raise HardwareError(
                "HW-E005",
                f"型別 '{component_type}' 沒有 capability profile",
                f"no capability profile for type '{component_type}'",
                f"可用：{', '.join(self.types())}",
                f"available: {', '.join(self.types())}",
            )
        return max(found, key=lambda p: (p.major, p.minor))

    def types(self) -> tuple[str, ...]:
        return tuple(sorted({k[0] for k in self.profiles}))


_BUILTIN: dict[str, ProfileRegistry] = {}


def builtin_profiles() -> ProfileRegistry:
    """內建 profile 的新複本 / a fresh copy of the built-in profiles."""
    if "registry" not in _BUILTIN:
        reg = ProfileRegistry()
        reg.load(Path(str(files("qcsope.integration") / "profiles")))
        _BUILTIN["registry"] = reg
    return ProfileRegistry(dict(_BUILTIN["registry"].profiles))
