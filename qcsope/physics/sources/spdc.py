"""SPDC 光子對源 L0/L1（spec §7.11）/ SPDC pair source, L0/L1.

L1：單一 Schmidt 模式的雙模壓縮真空，對數為熱分布 / single-Schmidt-mode two-mode squeezed vacuum,
thermal pair statistics::

    μ = κ · P_pump              （κ = pair_generation_efficiency，每瓦每脈衝平均對數 / pairs per pulse per W）
    p(n) = μ^n / (1 + μ)^{n+1}   n ≤ n_max（截斷權重另計 / truncated weight reported）

L0：每個脈衝恰好一對 / exactly one pair per pulse. 多 Schmidt 模式、JSA 與純度於 CP4 加入。
Multi-Schmidt-mode JSA and purity arrive in CP4.
"""

from __future__ import annotations

from typing import ClassVar

from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import ParamMap, PhysicalComponent, SourceEmission
from qcsope.physics.environment import EnvironmentSample

__all__ = ["DEFAULT_PAIR_EFFICIENCY", "SPDCSource", "thermal_distribution"]

DEFAULT_PAIR_EFFICIENCY = 1.0  # 每瓦每脈衝 1 對（10 mW → μ = 0.01）[verify]


def thermal_distribution(mu: float, n_max: int) -> tuple[list[float], float]:
    """熱分布 p(0..n_max) 與截斷權重 / thermal distribution and truncated weight."""
    probs = [mu**n / (1.0 + mu) ** (n + 1) for n in range(n_max + 1)]
    return probs, max(1.0 - sum(probs), 0.0)


class SPDCSource(PhysicalComponent):
    """SPDC 光子對源 / SPDC pair source."""

    type_name: ClassVar[str] = "spdc_source"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("source_inefficiency", "multiphoton_emission"),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_zh=("每脈衝一對",), assumptions_en=("one pair per pulse",)),
        "L1": ValidityDomain(
            ranges={"pump_power": (0.0, 0.5)},
            assumptions_zh=("泵浦不耗盡", "單一 Schmidt 模式熱統計"),
            assumptions_en=("undepleted pump", "single-Schmidt-mode thermal statistics"),
            neglected_effects=("spectral_diffusion",),
            references=("Graffitti2018",),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ("pump_off",)
    n_max: ClassVar[int] = 3

    def mean_pairs(self, params: ParamMap) -> float:
        """每脈衝平均對數 μ / mean pairs per pulse."""
        kappa = self._opt(params, "pair_generation_efficiency")
        kappa = DEFAULT_PAIR_EFFICIENCY if kappa is None else kappa
        return kappa * (self._opt(params, "pump_power") or 0.0)

    def derive_dynamics(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> SourceEmission:
        lam_p = self._get(params, "pump_wavelength")
        lam = 2.0 * lam_p
        pol_s = self.settings.get("signal_polarization", "H")
        pol_i = "V" if pol_s == "H" else "H"
        pols = {"signal": pol_s, "idler": pol_i}
        if self.fidelity == "L0":
            return SourceEmission(
                ("signal", "idler"), {(1, 1): 1.0}, pols, lam, 0.0, self.id, self.fidelity, ()
            )
        probs, trunc = thermal_distribution(self.mean_pairs(params), self.n_max)
        dist: dict[tuple[int, ...], float] = {(n, n): p for n, p in enumerate(probs)}
        return SourceEmission(
            ("signal", "idler"), dist, pols, lam, 0.0, self.id, self.fidelity, self.effects_included(), trunc
        )
