"""門檻式單光子探測器的共同模型（spec §7.12）/ common threshold single-photon detector model.

::

    Π_off = (1 − p_d) Σ_n (1 − η)^n |n⟩⟨n|,   Π_on = I − Π_off,   p_d = R_dc · t_window
    click time = t_arrival + Δ,  Δ ~ N(0, (FWHM / 2.355)²)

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

    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("detector_inefficiency", "dark_counts", "timing_jitter"),
    }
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
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ("dark_count", "blind")

    def derive_dynamics(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> DetectorResponse:
        if self.fidelity == "L0":
            return DetectorResponse(1.0, 0.0, 0.0, self.id, self.fidelity, ())
        eta = self._get(params, "system_efficiency")
        r_dc = self._opt(params, "dark_count_rate") or 0.0
        jitter = (self._opt(params, "timing_jitter_fwhm") or 0.0) * FWHM_TO_SIGMA
        return DetectorResponse(eta, r_dc, jitter, self.id, self.fidelity, self.effects_included())
