"""Provenance 受控詞彙（spec §27.H）。

Provenance controlled vocabulary (spec §27.H).

``effects_included``、``effects_excluded`` 與 ``ApproximationStep.discarded`` 只能使用這裡的詞彙；
新增詞彙時必須同時更新 spec §27.H 的表格。跨架構 plugin 的物理效應使用帶命名空間的詞彙
``<namespace>:<term>``（spec §5.5），由 :func:`register_effects` 登錄；namespace 不得重複，plugin 不得加入
無 namespace 的詞彙，未登錄的詞彙一律報錯。
``effects_included``, ``effects_excluded`` and ``ApproximationStep.discarded`` may only use these
terms; a new term requires updating the spec §27.H table as well. Plug-in effects use namespaced terms
``<namespace>:<term>`` (spec §5.5) registered with :func:`register_effects`; namespaces are unique, plug-ins
cannot add un-namespaced terms, and unregistered terms always raise.
"""

from __future__ import annotations

from collections.abc import Iterable

__all__ = [
    "DISCARDED_INFORMATION",
    "PHYSICAL_EFFECTS",
    "check_discarded",
    "check_effects",
    "is_effect",
    "register_effects",
    "registered_namespaces",
]

_BUILTIN_EFFECTS: frozenset[str] = frozenset(
    {
        "material_dispersion",
        "waveguide_loss",
        "material_absorption",
        "surface_scattering",
        "coupler_imbalance",
        "thermal_crosstalk",
        "temperature_drift",
        "vibration_phase_noise",
        "fab_variation",
        "source_inefficiency",
        "multiphoton_emission",
        "phonon_dephasing",
        "spectral_diffusion",
        "blinking",
        "remote_source_mismatch",
        "detector_inefficiency",
        "dark_counts",
        "dead_time_memory",
        "timing_jitter",
        "switch_loss",
        "switch_crosstalk",
        "delay_line_loss",
        "feedforward_latency",
        "decoder_latency",
        # 量子點自旋 cluster 源（spec v0.2.1）/ QD spin-cluster source (spec v0.2.1)
        "spin_dephasing",
        "spin_rotation_jitter",
        "selection_rule_error",
        # 馬達旋轉台（spec v0.2.3 §6.5 規則 3）/ motorized rotation stage (spec v0.2.3)
        "stage_positioning_error",
    }
)

#: §27.H 的核心物理效應詞彙（不可變）/ the §27.H core physical-effect terms (immutable)
PHYSICAL_EFFECTS: frozenset[str] = _BUILTIN_EFFECTS

#: namespace → 已登錄的完整詞彙（plugin 探索時填入）/ namespace → registered full terms
_NAMESPACED: dict[str, frozenset[str]] = {}

DISCARDED_INFORMATION: frozenset[str] = frozenset(
    {
        "spatial_field_profile",
        "internal_thermal_field",
        "internal_spectral_modes",
        "fine_grained_timing_correlations",
        "inter_primitive_mode_entanglement",
        "coherent_error_components",
        "non_clifford_detail",
        "syndrome_history",
        "logical_error_temporal_correlation",
        "environment_fast_fluctuations_averaged",
        "none",
    }
)


def _check(terms: Iterable[str], allowed: frozenset[str] | set[str], kind: str) -> tuple[str, ...]:
    out = tuple(terms)
    bad = sorted(set(out) - allowed)
    if bad:
        raise ValueError(
            f"{kind} 含未定義的詞彙 {bad}（spec §27.H）/ {kind} uses undefined terms {bad} (spec §27.H)"
        )
    return out


def _snake(t: str) -> bool:
    return bool(t) and t.replace("_", "").isalnum() and t.lower() == t and not t[0].isdigit()


def register_effects(namespace: str, terms: Iterable[str]) -> tuple[str, ...]:
    """plugin 以命名空間登錄自己的物理效應詞彙（spec §5.5），例如 ``superconducting:leakage``。
    A plug-in registers its own namespaced effect terms (spec §5.5), e.g. ``superconducting:leakage``.

    同一 namespace 再次登錄相同的詞彙集合不會報錯（plugin 重新探索）。
    Registering the same set again for the same namespace is a no-op (plug-in rediscovery).

    Raises:
        ValueError: namespace 或詞彙不是 snake_case、詞彙沒有本 namespace 前綴、namespace 已被另一組
            詞彙佔用 / bad namespace or term, a term without this namespace, or a namespace taken by a
            different set of terms.
    """
    if not _snake(namespace):
        raise ValueError(f"namespace {namespace!r} must be snake_case / namespace 須為 snake_case")
    new = tuple(terms)
    for t in new:
        ns, sep, local = t.partition(":")
        if not sep or ns != namespace or not _snake(local):
            raise ValueError(
                f"plug-in effect term {t!r} must be '{namespace}:<snake_case>' (spec §5.5) / "
                f"plugin 效應詞彙須為 '{namespace}:<snake_case>'"
            )
    got = frozenset(new)
    prev = _NAMESPACED.get(namespace)
    if prev is not None and prev != got:
        raise ValueError(
            f"effect namespace {namespace!r} is already registered with other terms (spec §5.5) / "
            f"namespace {namespace!r} 已被另一組詞彙登錄"
        )
    _NAMESPACED[namespace] = got
    return new


def registered_namespaces() -> dict[str, frozenset[str]]:
    """已登錄的 plugin namespace 與詞彙 / registered plug-in namespaces and their terms."""
    return dict(_NAMESPACED)


def is_effect(term: str) -> bool:
    """核心詞彙或已登錄的命名空間詞彙 / a core term or a registered namespaced term."""
    if term in PHYSICAL_EFFECTS:
        return True
    ns, sep, _ = term.partition(":")
    return bool(sep) and term in _NAMESPACED.get(ns, frozenset())


def check_effects(terms: Iterable[str]) -> tuple[str, ...]:
    """確認物理效應詞彙皆已定義（核心或已登錄的命名空間詞彙），回傳 tuple。
    Validate physical-effect terms (core or registered namespaced), return a tuple."""
    out = tuple(terms)
    bad = sorted(t for t in set(out) if not is_effect(t))
    if bad:
        raise ValueError(
            f"effects 含未定義的詞彙 {bad}（spec §27.H、§5.5）/ effects uses undefined terms {bad} "
            "(spec §27.H, §5.5)"
        )
    return out


def check_discarded(terms: Iterable[str]) -> tuple[str, ...]:
    """確認丟棄資訊詞彙皆已定義 / validate discarded-information terms."""
    return _check(terms, DISCARDED_INFORMATION, "discarded")
