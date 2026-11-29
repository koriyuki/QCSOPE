"""元件型別註冊表（spec §6.4）。以明確字典實作；plugin 於邊界登錄（spec §5.5、§23.5）。

Component-type registry (spec §6.4). An explicit dictionary; plug-ins register at the boundary
(spec §5.5, §23.5).
"""

from __future__ import annotations

from collections.abc import Mapping

from qcsope.hardware.registry.fields import (
    LAYERS,
    ComponentSpec,
    FieldKind,
    FieldSpec,
    Layer,
    ParameterUncertainty,
    PortKind,
    PortSpec,
    ValidityDomain,
)
from qcsope.hardware.registry.photonic import PHOTONIC_SPECS
from qcsope.hardware.registry.references import BIBLIOGRAPHY, Reference

__all__ = [
    "BIBLIOGRAPHY",
    "LAYERS",
    "REGISTRY",
    "ComponentSpec",
    "FieldKind",
    "FieldSpec",
    "Layer",
    "ParameterUncertainty",
    "PortKind",
    "PortSpec",
    "Reference",
    "ValidityDomain",
    "get_spec",
    "load_plugins",
    "register_spec",
]

REGISTRY: dict[str, ComponentSpec] = dict(PHOTONIC_SPECS)
"""type 名稱 → ComponentSpec / type name → ComponentSpec."""


_PLUGINS_LOADED = False


def load_plugins() -> tuple[str, ...]:
    """載入 ``qcsope.components`` entry points 的元件規格（只做一次）；回傳新加入的型別。
    Load the component specs of the ``qcsope.components`` entry points (once); returns the new types."""
    global _PLUGINS_LOADED
    from qcsope.hardware.registry.plugins import load_component_specs

    added = load_component_specs(REGISTRY)
    _PLUGINS_LOADED = True
    return added


def get_spec(type_name: str) -> ComponentSpec | None:
    """依 type 名稱取得規格；未知時先載入 plugin，仍未知則回傳 None。
    Spec by type name; on a miss the plug-ins are loaded once, then None if still unknown."""
    if type_name not in REGISTRY and not _PLUGINS_LOADED:
        load_plugins()
    return REGISTRY.get(type_name)


def register_spec(spec: ComponentSpec, registry: Mapping[str, ComponentSpec] | None = None) -> None:
    """登錄新型別（plugin 用）。必須有中英原理、文獻與限制（spec §6.4）。
    Register a new type (for plug-ins). Requires bilingual principle, references and limitations.

    Raises:
        ValueError: 名稱重複或文件欄位為空 / duplicate name or empty documentation fields.
    """
    target = REGISTRY if registry is None else registry
    if not isinstance(target, dict):
        raise TypeError("registry must be a dict / registry 必須是 dict")
    if spec.type_name in target:
        raise ValueError(f"component type {spec.type_name!r} already registered / 型別已登錄")
    if not (spec.principle_zh and spec.principle_en and spec.references and spec.limitations):
        raise ValueError("principle_zh/en, references and limitations must be non-empty / 文件欄位不得為空")
    target[spec.type_name] = spec
