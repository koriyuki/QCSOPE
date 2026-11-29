"""SNSPD（spec §7.12、§7.13）：門檻式 / PNR POVM，L2 加入 reset 恢復曲線。

SNSPD: threshold / PNR POVM; L2 adds the reset recovery curve::

    η(t) = η0 (1 − e^{−(t − t0)/τ_reset})

低溫旋鈕（預設關閉）/ cryo knob (off by default)::

    R_dc(ε) = R_dc0 · exp((ε − ε0) / T_s)    需 ``dark_count_temperature_scale``（T_s）[verify]
"""

from __future__ import annotations

import math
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

__all__ = ["SNSPD"]


class SNSPD(PhysicalComponent):
    """超導奈米線單光子探測器 / superconducting nanowire single-photon detector."""

    type_name: ClassVar[str] = "snspd"
    memory_kind: ClassVar[str] = "recovery"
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
        r0 = self._opt(params, "dark_count_rate") or 0.0
        t_s = self._opt(params, "dark_count_temperature_scale")
        if not t_s:
            return r0
        eps0 = self._opt(params, "dark_count_reference_temperature") or 0.0
        eps = self._opt(params, "temperature")
        if eps is None:
            eps = env.scalar(f"{self.id}.temperature", env.scalar("cryo_temperature", eps0))
        return r0 * math.exp((eps - eps0) / t_s)

    def memory_parameters(self, params: ParamMap) -> dict[str, float | str]:
        tau = self._opt(params, "reset_time") or 0.0
        return {"memory": "recovery" if tau > 0 else "none", "recovery_time_s": tau}
