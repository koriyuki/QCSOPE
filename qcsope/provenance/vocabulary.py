"""Provenance 受控詞彙（spec §27.H）。

Provenance controlled vocabulary (spec §27.H).

``effects_included``、``effects_excluded`` 與 ``ApproximationStep.discarded`` 只能使用這裡的詞彙；
新增詞彙時必須同時更新 spec §27.H 的表格。
``effects_included``, ``effects_excluded`` and ``ApproximationStep.discarded`` may only use these
terms; a new term requires updating the spec §27.H table as well.
"""

from __future__ import annotations

from collections.abc import Iterable

__all__ = [
    "DISCARDED_INFORMATION",
    "PHYSICAL_EFFECTS",
    "check_discarded",
    "check_effects",
    "register_effects",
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
    }
)

#: 物理效應詞彙（內建 + plugin 以 :func:`register_effects` 加入，spec §5.5）/ physical-effect terms
#: (built in plus those plug-ins add with :func:`register_effects`)
PHYSICAL_EFFECTS: set[str] = set(_BUILTIN_EFFECTS)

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
        # CP11（§14.2）：syndrome 圖錯誤模型 / syndrome-graph error model
        "failure_basis_choice",
        "inter_edge_correlations",
        "resource_state_assembly_detail",
        "boundary_conditions",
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


def register_effects(terms: Iterable[str]) -> None:
    """plugin 加入自己的物理效應詞彙（例如 transmon 的 ``leakage``）/ a plug-in adds its own effect terms.

    Raises:
        ValueError: 詞彙不是 snake_case / a term that is not snake_case.
    """
    new = tuple(terms)
    for t in new:
        if not t or not t.replace("_", "").isalnum() or t.lower() != t:
            raise ValueError(f"effect term {t!r} must be snake_case / 效應詞彙須為 snake_case")
    PHYSICAL_EFFECTS.update(new)  # 就地更新，已匯入的名稱也看得到 / in place, so imported names see it


def check_effects(terms: Iterable[str]) -> tuple[str, ...]:
    """確認物理效應詞彙皆已定義，回傳 tuple / validate physical-effect terms, return a tuple."""
    return _check(terms, PHYSICAL_EFFECTS, "effects")


def check_discarded(terms: Iterable[str]) -> tuple[str, ...]:
    """確認丟棄資訊詞彙皆已定義 / validate discarded-information terms."""
    return _check(terms, DISCARDED_INFORMATION, "discarded")
