"""門檻式單光子探測器的共同模型（spec §7.12）/ common threshold single-photon detector model.

::

    Π_off = (1 − p_d) Σ_n (1 − η)^n |n⟩⟨n|,   Π_on = I − Π_off,   p_d = R_dc · t_window
    click time = t_arrival + Δ,  Δ ~ N(0, (FWHM / 2.355)²) ⊕ Exp(τ_tail)（權重 w_tail / weight）

L2 加入點擊後的記憶（dead time / reset，見 :mod:`qcsope.physics.detectors.dynamics`）與 afterpulse。
L2 adds post-click memory (dead time / reset) and afterpulsing.

探測器不解析內部模式（頻率、時間），因此 POVM 對內部自由度為單位算符。
Detectors do not resolve internal modes, so the POVM is the identity on internal degrees of freedom.
"""

from __future__ import annotations

from collections.abc import Mapping

from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import DetectorPOVM, ParamMap, PhysicalComponent

__all__ = [
    "EFFECTS_BY_LEVEL",
    "FAILURE_MODES",
    "FIDELITY_LEVELS",
    "FWHM_TO_SIGMA",
    "VALIDITY_DOMAINS",
    "threshold_response",
]

FWHM_TO_SIGMA = 1.0 / 2.354820045


#: SNSPD 與 SPAD 共用的類別常數（各自直接繼承 PhysicalComponent，繼承只有一層，spec §23.5 規則 3）
#: class constants shared by SNSPD and SPAD (each subclasses PhysicalComponent directly)
FIDELITY_LEVELS: tuple[str, ...] = ("L0", "L1", "L2")
EFFECTS_BY_LEVEL: dict[str, tuple[str, ...]] = {
    "L0": (),
    "L1": ("detector_inefficiency", "dark_counts", "timing_jitter"),
    "L2": ("detector_inefficiency", "dark_counts", "timing_jitter", "dead_time_memory"),
}
VALIDITY_DOMAINS: dict[str, ValidityDomain] = {
    "L0": ValidityDomain(assumptions_zh=("完美探測",), assumptions_en=("perfect detection",)),
    "L1": ValidityDomain(
        # 每個視窗至多一次點擊：10 ns 視窗內兩次暗計數的機率 (Rτ)²/2 ≤ 5e-5；抖動遠小於 ns 時槽 /
        # at most one click per window: two darks in a 10 ns window has (Rτ)²/2 ≤ 5e-5; jitter well
        # below the ns time slots
        ranges={"dark_count_rate": (0.0, 1e6), "timing_jitter_fwhm": (0.0, 2e-9)},
        assumptions_zh=("門檻式 POVM", "泊松暗計數", "高斯抖動", "每個視窗至多一次點擊"),
        assumptions_en=(
            "threshold POVM",
            "Poisson dark counts",
            "Gaussian jitter",
            "at most one click per window",
        ),
        neglected_effects=("dead_time_memory",),
        references=("Hadfield2009",),
    ),
    "L2": ValidityDomain(
        # 後脈衝只到一階（不串接）：二階機率 p² ≤ 1 % / afterpulsing to first order (no cascades):
        # the second-order probability p² ≤ 1 %
        ranges={
            "dark_count_rate": (0.0, 1e6),
            "timing_jitter_fwhm": (0.0, 2e-9),
            "afterpulse_probability": (0.0, 0.1),
        },
        assumptions_zh=("門檻式或 PNR POVM", "泊松暗計數", "點擊後記憶以稀疏化實作（多光子事件為近似）"),
        assumptions_en=(
            "threshold or PNR POVM",
            "Poisson dark counts",
            "post-click memory by thinning (approximate for multi-photon events)",
        ),
        references=("Hadfield2009", "Cova1996"),
    ),
}
FAILURE_MODES: tuple[str, ...] = ("detector_efficiency", "dark_count", "dead_time", "jitter")


def threshold_response(
    comp: PhysicalComponent,
    params: ParamMap,
    dark_count_rate: float,
    memory: Mapping[str, float | str],
    efficiency: float | None = None,
) -> DetectorPOVM:
    """門檻式／PNR 探測器的 ``DetectorPOVM``（SNSPD、SPAD 共用）/ the shared detector response.

    Args:
        comp: 探測器元件 / the detector component.
        params: 有效參數 / effective parameters.
        dark_count_rate: 暗計數率（1/s）/ dark-count rate.
        memory: L2 記憶參數（L0／L1 傳空字典）/ L2 memory parameters (empty below L2).
        efficiency: 依溫度修正後的效率；None 時用 ``system_efficiency`` / temperature-corrected
            efficiency; ``system_efficiency`` when None.
    """
    pnr = comp.settings.get("pnr", "false") == "true"
    levels = int(comp._opt(params, "pnr_levels") or (8 if pnr else 1))
    if comp.fidelity == "L0":
        # 理想：η = 1、無暗計數；PNR 設定保留（決定讀數空間）/ ideal, PNR setting kept
        return DetectorPOVM(1.0, 0.0, 0.0, comp.id, comp.fidelity, (), pnr, levels)
    eta = comp._get(params, "system_efficiency") if efficiency is None else efficiency
    jitter = (comp._opt(params, "timing_jitter_fwhm") or 0.0) * FWHM_TO_SIGMA
    mem = memory if comp.fidelity == "L2" else {}
    return DetectorPOVM(
        eta,
        dark_count_rate,
        jitter,
        comp.id,
        comp.fidelity,
        comp.effects_included(),
        pnr,
        levels,
        memory=str(mem.get("memory", "none")),
        recovery_time_s=float(mem.get("recovery_time_s", 0.0)),
        afterpulse_probability=float(mem.get("afterpulse_probability", 0.0)),
        afterpulse_time_s=float(mem.get("afterpulse_time_s", 0.0)),
        jitter_tail_weight=comp._opt(params, "jitter_tail_weight") or 0.0,
        jitter_tail_time_s=comp._opt(params, "jitter_tail_time") or 0.0,
    )
