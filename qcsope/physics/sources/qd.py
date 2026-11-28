"""量子點單光子源 L0/L1（spec §7.10）/ quantum-dot single-photon source, L0/L1.

::

    η_total = p_exc · β · η_out · η_fiber · η_filter          p_exc = sin²(A/2)（共振脈衝面積 A）
    g2(0)   ≈ c_re · t_pulse / τ_rad                           （再激發模型 / re-excitation model）
    p(1) = η_total (1 − p2),  p(2) ≈ g2 η_total² / 2,  p(0) = 1 − p(1) − p(2)

L1 尚未包含聲子邊帶（B²）、純去相位與頻譜擴散對光子內部態的影響；它們只影響多光子干涉
（CP5），對單光子計數統計沒有作用。
L1 does not yet include the phonon sideband (B²), pure dephasing or spectral diffusion; they only
matter for multi-photon interference (CP5), not for single-photon counting statistics.
"""

from __future__ import annotations

import math
from typing import ClassVar

from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import ParamMap, PhysicalComponent, SourceEmission
from qcsope.physics.environment import EnvironmentSample

__all__ = ["DEFAULT_PULSE_FWHM_S", "DEFAULT_REEXCITATION", "QuantumDotSource"]

DEFAULT_PULSE_FWHM_S = 5e-12  # spec §5.2 泵浦脈寬 / pump pulse width
# c_re：使 5 ps / 0.15 ns 時 g2 ≈ 0.021（spec §5.2 預設值，Tomm 2021）[verify]
DEFAULT_REEXCITATION = 0.63


class QuantumDotSource(PhysicalComponent):
    """量子點單光子源 / quantum-dot single-photon source."""

    type_name: ClassVar[str] = "qd_single_photon_source"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("source_inefficiency", "multiphoton_emission"),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_zh=("完美單光子",), assumptions_en=("perfect single photon",)),
        "L1": ValidityDomain(
            ranges={"radiative_lifetime": (30e-12, 2e-9), "excitation.pulse_fwhm": (0.1e-12, 50e-12)},
            assumptions_zh=("效率鏈相乘", "再激發造成的雙光子 p(2) ≈ g2 η²/2", "多光子視為同一內部模式"),
            assumptions_en=(
                "efficiency chain multiplies",
                "re-excitation two-photon term p(2) ≈ g2 η²/2",
                "multi-photon components share one internal mode",
            ),
            neglected_effects=("phonon_dephasing", "spectral_diffusion", "blinking"),
            references=("Tomm2021", "Somaschi2016"),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ("no_emission", "wavelength_drift")

    def efficiency(self, params: ParamMap) -> float:
        """η_total（L0 = 1）/ total efficiency into the fiber."""
        if self.fidelity == "L0":
            return 1.0
        area = self._opt(params, "excitation.pulse_area")
        p_exc = 1.0 if area is None else math.sin(area / 2.0) ** 2
        eta = p_exc
        for name in (
            "beta_factor",
            "cavity_outcoupling_efficiency",
            "fiber_coupling_efficiency",
            "filter_efficiency",
        ):
            v = self._opt(params, name)
            eta *= 1.0 if v is None else v
        return eta

    def g2(self, params: ParamMap) -> float:
        """g2(0) 再激發模型 / re-excitation model."""
        if self.fidelity == "L0":
            return 0.0
        c_re = self._opt(params, "reexcitation_coefficient")
        c_re = DEFAULT_REEXCITATION if c_re is None else c_re
        t_p = self._opt(params, "excitation.pulse_fwhm") or DEFAULT_PULSE_FWHM_S
        return min(c_re * t_p / self._get(params, "radiative_lifetime"), 1.0)

    def derive_dynamics(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> SourceEmission:
        lam = self._opt(params, "wavelength") or wavelength_m
        if self.fidelity == "L0":
            dist: dict[tuple[int, ...], float] = {(1,): 1.0}
            delay = 0.0
        else:
            eta = self.efficiency(params)
            p2 = self.g2(params) * eta * eta / 2.0
            p1 = eta * (1.0 - p2)
            dist = {(0,): max(1.0 - p1 - p2, 0.0), (1,): p1, (2,): p2}
            delay = self._get(params, "radiative_lifetime")
        return SourceEmission(
            ("out",), dist, {"out": ""}, lam, delay, self.id, self.fidelity, self.effects_included()
        )
