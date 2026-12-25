"""光纖延遲線與光纖耦合（spec §7.7）/ fiber delay line and fiber coupling (spec §7.7).

::

    τ = n_g L / c ;  η = exp(−α L)  (α = power attenuation in 1/m, i.e. 10^{−α_dB L/10})
    φ = 2π n L / λ + (2π/λ)(dn/dT + n α_L) L ΔT + φ_vib

纖芯以熔融石英近似（Sellmeier），n_g 預設由色散求得，可用 ``group_index`` 覆蓋。
The core is approximated by fused silica (Sellmeier); n_g follows from dispersion unless
``group_index`` is given.
"""

from __future__ import annotations

import math
from typing import ClassVar

import numpy as np

from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import C_LIGHT, T_REF_K, ModeTransfer, ParamMap, PhysicalComponent
from qcsope.physics.em.geometry import dispersion_numeric
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.materials import get_material

__all__ = ["FIBER_THERMAL_EXPANSION", "FiberCoupler", "FiberDelayLine"]

FIBER_THERMAL_EXPANSION = 5.5e-7  # 熔融石英線膨脹係數（1/K）/ fused-silica expansion coefficient


class FiberDelayLine(PhysicalComponent):
    """單模光纖延遲 / single-mode fiber delay."""

    type_name: ClassVar[str] = "fiber_delay_line"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1", "L2")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("delay_line_loss", "material_absorption"),
        "L2": (
            "delay_line_loss",
            "material_absorption",
            "material_dispersion",
            "temperature_drift",
            "vibration_phase_noise",
        ),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_zh=("無損延遲",), assumptions_en=("lossless delay",)),
        "L1": ValidityDomain(
            ranges={"wavelength": (210e-9, 3.7e-6)},
            assumptions_zh=("單模、偏振保持",),
            assumptions_en=("single mode, polarization maintained",),
            references=("Prevedel2007",),
        ),
        "L2": ValidityDomain(
            ranges={"wavelength": (210e-9, 3.7e-6), "temperature": (200.0, 400.0)},
            assumptions_zh=("纖芯以熔融石英近似",),
            assumptions_en=("core approximated by fused silica",),
            references=("Malitson1965", "Prevedel2007"),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ("absorption", "delay_line_loss")

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> ModeTransfer:
        length = self._get(params, "length")
        silica = get_material("SiO2")
        ng = self._opt(params, "group_index") or silica.group_index(wavelength_m)
        cal_delay = self._opt(params, "delay")
        delay = cal_delay if cal_delay is not None else ng * length / C_LIGHT
        if self.fidelity == "L0":
            return self._transfer(np.array([[1.0 + 0j]]), ("in",), ("out",), wavelength_m, delay)
        n = silica.n(wavelength_m)
        phase = 2.0 * math.pi * n * length / wavelength_m
        if self.fidelity == "L2":
            given = self._opt(params, "dn_dT")
            dndt = silica.dn_dT() if given is None else given
            dT = self.temperature(params, env) - T_REF_K
            phase += 2.0 * math.pi / wavelength_m * (dndt + n * FIBER_THERMAL_EXPANSION) * length * dT
            phase += env.scalar(f"{self.id}.vibration_phase", 0.0)
            phase += 2.0 * math.pi * n * env.scalar(f"{self.id}.vibration_displacement", 0.0) / wavelength_m
        alpha = (self._opt(params, "loss") or 0.0) + (self._opt(params, "absorption") or 0.0)
        eta = math.exp(-alpha * length)
        # GVD of the silica core: GDD = β₂ L / 熔融石英的群速色散
        _, beta2 = dispersion_numeric(silica.n, wavelength_m)
        return self._transfer(
            np.array([[math.sqrt(eta) * np.exp(1j * phase)]]),
            ("in",),
            ("out",),
            wavelength_m,
            delay,
            beta2 * length,
        )


class FiberCoupler(PhysicalComponent):
    """自由空間／晶片到光纖的模場耦合 / mode-overlap coupling into fiber."""

    type_name: ClassVar[str] = "fiber_coupler"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1", "L2")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("waveguide_loss",),
        "L2": ("waveguide_loss",),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_zh=("完美耦合",), assumptions_en=("perfect coupling",)),
        "L1": ValidityDomain(
            # 只計效率：模場重疊 ≥ 0.3 時反射與高階模可忽略（SnyderLove1983 的高斯重疊區）/
            # efficiency only: reflections and higher-order modes are negligible for overlap ≥ 0.3
            ranges={"mode_overlap_efficiency": (0.3, 1.0)},
            assumptions_zh=("只有效率",),
            assumptions_en=("efficiency only",),
            references=("SnyderLove1983",),
        ),
        "L2": ValidityDomain(
            ranges={"mode_overlap_efficiency": (0.3, 1.0)},
            assumptions_zh=("只有效率；模場相位未建模",),
            assumptions_en=("efficiency only; mode-mismatch phase not modelled",),
            references=("SnyderLove1983",),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ()

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> ModeTransfer:
        eta = 1.0 if self.fidelity == "L0" else self._get(params, "mode_overlap_efficiency")
        return self._transfer(np.array([[math.sqrt(eta) + 0j]]), ("in",), ("out",), wavelength_m)
