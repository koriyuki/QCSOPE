"""自由空間傳播（spec §7.14 空氣折射率）/ free-space propagation (air index, spec §7.14).

φ = 2π n_air L / λ + φ_vib，n_air 由 Ciddor (1996) 與環境的氣壓、溫度、CO₂ 求得；τ = n_g L / c。
φ = 2π n_air L / λ + φ_vib with n_air from Ciddor (1996) and the environment; τ = n_g L / c.

L 含 runtime ``delay_stage``（電動平移台，HOM 延遲掃描）/ L includes the runtime ``delay_stage``
(motorised stage for HOM delay scans).
"""

from __future__ import annotations

import math
from typing import ClassVar

import numpy as np

from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import C_LIGHT, ModeTransfer, ParamMap, PhysicalComponent
from qcsope.physics.em.geometry import dispersion_numeric
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.materials import air_index

__all__ = ["FreeSpacePath"]


class FreeSpacePath(PhysicalComponent):
    """自由空間光程 / free-space optical path."""

    type_name: ClassVar[str] = "free_space_path"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1", "L2")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("material_dispersion",),
        "L2": ("material_dispersion", "temperature_drift", "vibration_phase_noise"),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_zh=("真空",), assumptions_en=("vacuum",)),
        "L1": ValidityDomain(
            ranges={"wavelength": (300e-9, 1.7e-6)},
            assumptions_zh=("標準乾空氣",),
            assumptions_en=("standard dry air",),
            references=("Ciddor1996",),
        ),
        "L2": ValidityDomain(
            ranges={"wavelength": (300e-9, 1.7e-6)},
            assumptions_zh=("理想氣體密度修正", "忽略水氣"),
            assumptions_en=("ideal-gas density correction", "water vapour neglected"),
            references=("Ciddor1996",),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ("timing_offset",)

    def n_air(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> float:
        """空氣折射率 / air index."""
        if self.fidelity == "L0" or self.settings.get("air_index_model") == "vacuum":
            return 1.0
        if self.fidelity == "L1":
            return air_index(wavelength_m)
        # 光路自己的溫度優先於室溫 / the path's own temperature wins over the room's
        temperature = self.temperature(params, env)
        if "temperature" not in params and not env.has(f"{self.id}.temperature"):
            temperature = env.scalar("air_temperature", temperature)
        return air_index(
            wavelength_m,
            env.scalar("air_pressure", 101325.0),
            temperature,
            env.scalar("co2_ppm", 450.0),
            env.scalar("relative_humidity", 0.0),
        )

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> ModeTransfer:
        # 電動平移台增加的光程 / extra path from a motorised delay stage
        length = self._get(params, "length") + (self._opt(params, "delay_stage") or 0.0)
        n = self.n_air(params, env, wavelength_m)
        ng, beta2 = dispersion_numeric(lambda lam: self.n_air(params, env, lam), wavelength_m)
        if self.fidelity == "L0":
            return self._transfer(np.array([[1.0 + 0j]]), ("in",), ("out",), wavelength_m, length / C_LIGHT)
        phase = 2.0 * math.pi * n * length / wavelength_m + env.scalar(f"{self.id}.vibration_phase", 0.0)
        if self.fidelity == "L2":  # 環境振動的光程位移 / vibration path displacement
            phase += 2.0 * math.pi * n * env.scalar(f"{self.id}.vibration_displacement", 0.0) / wavelength_m
        return self._transfer(
            np.array([[np.exp(1j * phase)]]),
            ("in",),
            ("out",),
            wavelength_m,
            ng * length / C_LIGHT,
            beta2 * length,
        )
