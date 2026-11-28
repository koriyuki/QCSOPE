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

from typing import ClassVar

from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import DetectorResponse, ParamMap, PhysicalComponent
from qcsope.physics.environment import EnvironmentSample

__all__ = ["FWHM_TO_SIGMA", "ThresholdDetector"]

FWHM_TO_SIGMA = 1.0 / 2.354820045


class ThresholdDetector(PhysicalComponent):
    """門檻式探測器基底 / threshold-detector base."""

    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1", "L2")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("detector_inefficiency", "dark_counts", "timing_jitter"),
        "L2": ("detector_inefficiency", "dark_counts", "timing_jitter", "dead_time_memory"),
    }
    memory_kind: ClassVar[str] = "none"
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_zh=("完美探測",), assumptions_en=("perfect detection",)),
        "L1": ValidityDomain(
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
            assumptions_zh=("門檻式或 PNR POVM", "泊松暗計數", "點擊後記憶以稀疏化實作（多光子事件為近似）"),
            assumptions_en=(
                "threshold or PNR POVM",
                "Poisson dark counts",
                "post-click memory by thinning (approximate for multi-photon events)",
            ),
            references=("Hadfield2009", "Cova1996"),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ("dark_count", "blind")

    def derive_dynamics(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> DetectorResponse:
        pnr = self.settings.get("pnr", "false") == "true"
        levels = int(self._opt(params, "pnr_levels") or (8 if pnr else 1))
        if self.fidelity == "L0":
            # 理想：η = 1、無暗計數；PNR 設定保留（決定讀數空間）/ ideal, PNR setting kept
            return DetectorResponse(1.0, 0.0, 0.0, self.id, self.fidelity, (), pnr, levels)
        eta = self._get(params, "system_efficiency")
        r_dc = self.dark_count_rate(params, env)
        jitter = (self._opt(params, "timing_jitter_fwhm") or 0.0) * FWHM_TO_SIGMA
        mem = self.memory_parameters(params) if self.fidelity == "L2" else {}
        return DetectorResponse(
            eta,
            r_dc,
            jitter,
            self.id,
            self.fidelity,
            self.effects_included(),
            pnr,
            levels,
            memory=str(mem.get("memory", "none")),
            recovery_time_s=float(mem.get("recovery_time_s", 0.0)),
            afterpulse_probability=float(mem.get("afterpulse_probability", 0.0)),
            afterpulse_time_s=float(mem.get("afterpulse_time_s", 0.0)),
            jitter_tail_weight=self._opt(params, "jitter_tail_weight") or 0.0,
            jitter_tail_time_s=self._opt(params, "jitter_tail_time") or 0.0,
        )

    def dark_count_rate(self, params: ParamMap, env: EnvironmentSample) -> float:
        """暗計數率 / dark-count rate."""
        return self._opt(params, "dark_count_rate") or 0.0

    def memory_parameters(self, params: ParamMap) -> dict[str, float | str]:
        """L2 記憶參數 / L2 memory parameters."""
        return {"memory": "none"}
