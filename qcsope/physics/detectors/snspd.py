"""SNSPD（spec §7.12、§7.13）：門檻式 / PNR POVM，L2 加入 reset 恢復曲線。

SNSPD: threshold / PNR POVM; L2 adds the reset recovery curve::

    η(t) = η0 (1 − e^{−(t − t0)/τ_reset})

低溫旋鈕（預設關閉）/ cryo knob (off by default)::

    R_dc(ε) = R_dc0 · exp((ε − ε0) / T_s)    需 ``dark_count_temperature_scale``（T_s）[verify]
    η(ε)    = η0 · L(ε) / L(ε0),  L(ε) = 1 / (1 + exp((ε − T_½) / w))
              需 ``efficiency_half_temperature``（T_½）與 ``efficiency_temperature_width``（w）[verify]

η(ε) 描述接近臨界溫度時切換電流下降、偵測平台變窄使效率下降（Marsili et al., Nat. Photon. 7, 210
(2013) 的定性行為；係數須由資料表或量測提供）/ η(ε) models the efficiency loss as the switching
current falls near T_c (qualitative behaviour; coefficients must come from a datasheet or data).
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
        eta = self.efficiency(params, env) if self.fidelity != "L0" else None
        return threshold_response(self, params, self.dark_count_rate(params, env), mem, eta)

    def _temperature(self, params: ParamMap, env: EnvironmentSample, eps0: float) -> float:
        eps = self._opt(params, "temperature")
        if eps is None:
            eps = env.scalar(f"{self.id}.temperature", env.scalar("cryo_temperature", eps0))
        return float(eps)

    def efficiency(self, params: ParamMap, env: EnvironmentSample) -> float:
        """η(ε)（旋鈕關閉時為 η0）/ temperature-dependent efficiency (η0 when the knob is off)."""
        eta0 = self._get(params, "system_efficiency")
        t_half = self._opt(params, "efficiency_half_temperature")
        width = self._opt(params, "efficiency_temperature_width")
        if not t_half or not width:
            return eta0
        eps0 = self._opt(params, "dark_count_reference_temperature") or 0.0
        eps = self._temperature(params, env, eps0)

        def logistic(x: float) -> float:
            return 1.0 / (1.0 + math.exp(min(700.0, (x - t_half) / width)))

        return float(min(1.0, eta0 * logistic(eps) / logistic(eps0)))

    def dark_count_rate(self, params: ParamMap, env: EnvironmentSample) -> float:
        r0 = self._opt(params, "dark_count_rate") or 0.0
        t_s = self._opt(params, "dark_count_temperature_scale")
        if not t_s:
            return r0
        eps0 = self._opt(params, "dark_count_reference_temperature") or 0.0
        eps = self._temperature(params, env, eps0)
        return r0 * math.exp((eps - eps0) / t_s)

    def memory_parameters(self, params: ParamMap) -> dict[str, float | str]:
        tau = self._opt(params, "reset_time") or 0.0
        return {"memory": "recovery" if tau > 0 else "none", "recovery_time_s": tau}
