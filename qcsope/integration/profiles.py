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

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

from qcsope.errors import HardwareError, QHDLUnitError
from qcsope.hardware.registry import get_spec
from qcsope.hardware.yamlio import safe_load
from qcsope.units import parse_quantity

__all__ = [
    "CapabilityProfile",
    "ProfileField",
    "ProfileRegistry",
    "builtin_profiles",
    "register_migration",
]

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
        def bad(zh: str, en: str) -> HardwareError:
            return HardwareError("HW-E005", f"{source} 的 '{name}' {zh}", f"'{name}' in {source} {en}")

        if not f.numeric:
            v = raw.get("typ") if isinstance(raw, Mapping) else raw
            if f.dimension == "bool" and not isinstance(v, bool):
                raise bad("必須是 true/false", "must be true/false")
            if f.dimension == "enum" and v not in f.choices:
                raise bad(
                    f"的值 {v!r} 不在 {list(f.choices)}", f"value {v!r} is not one of {list(f.choices)}"
                )
            return
        pts = spec_points(raw)
        if not pts:
            raise bad("沒有 typ、min 或 max", "has no typ, min or max")
        unit = raw.get("unit") if isinstance(raw, Mapping) else None
        try:
            vals = {k: f.parse(v, unit) for k, v in pts.items()}
        except QHDLUnitError as exc:
            raise bad(f"單位錯誤：{exc.message_zh}", f"has a unit error: {exc.message_en}") from exc
        order = [vals[k] for k in ("min", "typ", "max") if k in vals]
        if order != sorted(order):
            raise bad("必須滿足 min ≤ typ ≤ max", "must satisfy min ≤ typ ≤ max")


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

    def bad(zh: str, en: str) -> HardwareError:
        return HardwareError("HW-E005", f"{source}：{zh}", f"{source}: {en}")

    if not isinstance(doc, Mapping) or not isinstance(doc.get("profile"), str):
        raise bad("profile 檔需要 profile 欄位", "a profile file needs a profile key")
    ctype, major, minor = split_profile_name(doc["profile"])
    if doc.get("component_type") != ctype:
        raise bad("component_type 與 profile 名稱不符", "component_type does not match the profile name")
    spec = get_spec(ctype)
    if spec is None:
        raise bad(f"未知的元件型別 '{ctype}'", f"unknown component type '{ctype}'")
    maps = doc.get("maps_to") or {}
    fields: dict[str, ProfileField] = {}
    for block, required in (("required", True), ("optional", False)):
        for name, f in (doc.get(block) or {}).items():
            target = maps.get(name)
            scale = 1.0
            if isinstance(target, Mapping):  # {field: design.x, scale: 0.5}
                scale, target = float(target.get("scale", 1.0)), target.get("field")
            fields[str(name)] = ProfileField(
                str(f.get("dimension", "dimensionless")),
                required,
                tuple(f.get("conditions") or ()),
                tuple(f.get("choices") or ()),
                target,
                scale,
            )
    for name, f in fields.items():
        if f.maps_to is None:
            continue
        layer, _, qfield = f.maps_to.partition(".")
        if layer != "design" or qfield not in spec.design_fields:
            raise bad(
                f"'{name}' 映射到不存在的欄位 '{f.maps_to}'", f"'{name}' maps to unknown field '{f.maps_to}'"
            )
    stray = sorted(set(maps) - set(fields))
    if stray:
        raise bad(f"maps_to 含未宣告的欄位 {stray}", f"maps_to names undeclared fields {stray}")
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
            self.add(parse_profile(safe_load(f.read_text(encoding="utf-8")), f.name))

    def latest(self, component_type: str) -> CapabilityProfile:
        """Raises: HardwareError (HW-E005) 該型別沒有 profile / no profile for the type."""
        found = [v for k, v in self.profiles.items() if k[0] == component_type]
        if not found:
            raise HardwareError(
                "HW-E005",
                f"型別 '{component_type}' 沒有 capability profile",
                f"no capability profile for type '{component_type}'",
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
