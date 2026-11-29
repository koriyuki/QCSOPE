"""SPAD（spec §7.12）：門檻式 POVM；L2 加入 dead time（非癱瘓或癱瘓）與 afterpulse。

SPAD: threshold POVM; L2 adds dead time (non-paralyzable or paralyzable) and afterpulsing::

    η(t) = 0 for t − t0 < t_dead, then η0;   afterpulse density p_ap e^{−(t−t0)/τ_ap} / τ_ap
"""

from __future__ import annotations

from typing import ClassVar

from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import DetectorResponse, ParamMap, PhysicalComponent
from qcsope.physics.detectors.threshold import (
    EFFECTS_BY_LEVEL,
    FAILURE_MODES,
    FIDELITY_LEVELS,
    VALIDITY_DOMAINS,
    threshold_response,
)
from qcsope.physics.environment import EnvironmentSample

__all__ = ["SPAD"]


class SPAD(PhysicalComponent):
    """矽單光子雪崩二極體 / silicon single-photon avalanche diode."""

    type_name: ClassVar[str] = "spad"
    memory_kind: ClassVar[str] = "non_paralyzable"
    fidelity_levels: ClassVar[tuple[str, ...]] = FIDELITY_LEVELS
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = EFFECTS_BY_LEVEL
    validity_domains: ClassVar[dict[str, ValidityDomain]] = VALIDITY_DOMAINS
    failure_modes_: ClassVar[tuple[str, ...]] = FAILURE_MODES

    def derive_dynamics(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> DetectorResponse:
        del wavelength_m
        mem = self.memory_parameters(params) if self.fidelity == "L2" else {}
        return threshold_response(self, params, self.dark_count_rate(params, env), mem)

    def dark_count_rate(self, params: ParamMap, env: EnvironmentSample) -> float:
        """暗計數率 / dark-count rate."""
        del env
        return self._opt(params, "dark_count_rate") or 0.0

    def memory_parameters(self, params: ParamMap) -> dict[str, float | str]:
        t_dead = self._opt(params, "dead_time") or 0.0
        model = self.settings.get("dead_time_model", "non_paralyzable")
        return {
            "memory": model if t_dead > 0 else "none",
            "recovery_time_s": t_dead,
            "afterpulse_probability": self._opt(params, "afterpulse_probability") or 0.0,
            "afterpulse_time_s": self._opt(params, "afterpulse_time_constant") or 0.0,
        }
