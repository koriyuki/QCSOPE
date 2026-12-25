"""波片與旋轉台（spec §7.8）/ wave plates and rotation stages (spec §7.8).

::

    Γ(λ, T) = 2π |n_e(λ, T) − n_o(λ, T)| d / λ                  (retardance)
    J(θ, Γ) = R(−θ) · diag(e^{−iΓ/2}, e^{iΓ/2}) · R(θ),  R(θ) = [[cos θ, sin θ], [−sin θ, cos θ]]
    θ_actual = θ_command + offset_cal + ε_stage,  ε_stage ~ N(0, σ_repeat²)

* L0：Γ = π（HWP）或 π/2（QWP），θ = 指令 / ideal retardance, θ = command.
* L1：Sellmeier 色散於參考溫度、校正角度偏移 / Sellmeier at the reference temperature, calibrated
  angle offset.
* L2：L1 + 溫度相依 dn/dT + 旋轉台重複性誤差（環境樣本 ``<id>.angle_error``）/ plus temperature
  and stage repeatability error.

Γ 對 ω 的相依使寬頻光子的偏振相干 ρ_HV ∝ ∫|f(ω)|² e^{iΔφ(ω)} dω（AC-02.7）；本模組只提供
單一波長的 Jones 矩陣，頻譜平均由引擎（T0）對內部模式進行。
Γ(ω) makes the polarization coherence of a broadband photon ρ_HV ∝ ∫|f(ω)|² e^{iΔφ(ω)} dω; this
module gives the single-wavelength Jones matrix and the engine (T0) averages over internal modes.
"""

from __future__ import annotations

import math
from typing import ClassVar

import numpy as np
from numpy.typing import NDArray

from qcsope.errors import PhysicsError
from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import ModeTransfer, ParamMap, PhysicalComponent, overrides_model
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.materials import get_material

__all__ = [
    "HalfWavePlate",
    "QuarterWavePlate",
    "jones_waveplate",
    "rotation",
]

_POL_IN = ("in.H", "in.V")
_POL_OUT = ("out.H", "out.V")


def rotation(theta: float) -> NDArray[np.complex128]:
    """R(θ) = [[cos θ, sin θ], [−sin θ, cos θ]]."""
    c, s = math.cos(theta), math.sin(theta)
    out: NDArray[np.complex128] = np.array([[c, s], [-s, c]], dtype=complex)
    return out


def jones_waveplate(theta: float, retardance: float) -> NDArray[np.complex128]:
    """J(θ, Γ) = R(−θ) diag(e^{−iΓ/2}, e^{iΓ/2}) R(θ)（快軸在 θ / fast axis at θ）."""
    d = np.diag([np.exp(-0.5j * retardance), np.exp(0.5j * retardance)])
    out: NDArray[np.complex128] = rotation(-theta) @ d @ rotation(theta)
    return out


#: 半波片與四分之一波片共用的類別常數（各自直接繼承 PhysicalComponent，spec §23.5 規則 3）
#: class constants shared by both plates (each subclasses PhysicalComponent directly)
_FIDELITY_LEVELS: tuple[str, ...] = ("L0", "L1", "L2")
_EFFECTS_BY_LEVEL: dict[str, tuple[str, ...]] = {
    "L0": (),
    "L1": ("material_dispersion", "fab_variation"),
    "L2": ("material_dispersion", "fab_variation", "temperature_drift"),
}
_VALIDITY_DOMAINS: dict[str, ValidityDomain] = {
    "L0": ValidityDomain(assumptions_zh=("理想相位差",), assumptions_en=("ideal retardance",)),
    "L1": ValidityDomain(
        ranges={"wavelength": (198e-9, 2.05e-6)},
        assumptions_zh=("正入射", "忽略多次反射與旋光性"),
        assumptions_en=("normal incidence", "multiple reflections and optical activity neglected"),
        references=("Ghosh1999", "BornWolf1999"),
    ),
    "L2": ValidityDomain(
        ranges={"wavelength": (198e-9, 2.05e-6), "temperature": (200.0, 400.0)},
        assumptions_zh=("正入射", "線性 dn/dT"),
        assumptions_en=("normal incidence", "linear dn/dT"),
        references=("Ghosh1999", "BornWolf1999"),
    ),
}
_FAILURE_MODES: tuple[str, ...] = ("angular_misalignment",)


def plate_birefringence(
    c: PhysicalComponent, params: ParamMap, env: EnvironmentSample, wavelength_m: float
) -> float:
    """|n_e − n_o|（L1 於參考溫度，L2 含溫度）/ birefringence (L2 includes temperature)."""
    if "birefringence" in params:
        return abs(params["birefringence"].value_si)
    material = c._setting("material", "alpha_quartz")
    if material == "polymer":
        raise PhysicsError(
            "PHYS-E001",
            f"{c.id}：polymer 波片需要 design.birefringence",
            f"{c.id}: a polymer plate needs design.birefringence",
            "加上 birefringence: {value: 0.01, unit: '1'} 這類量測值，或改用 alpha_quartz",
            "add a measured value such as birefringence: 0.01, or use alpha_quartz",
        )
    mat = get_material(material)
    t = c.temperature(params, env) if c.fidelity == "L2" else None
    return abs(mat.n(wavelength_m, t, "e") - mat.n(wavelength_m, t, "o"))


def plate_retardance(
    c: PhysicalComponent, nominal: float, params: ParamMap, env: EnvironmentSample, wavelength_m: float
) -> float:
    """Γ(λ, T)；校正值視為設計波長下的量測並依色散縮放 / calibrated Γ is scaled by dispersion."""
    if c.fidelity == "L0":
        return nominal
    gamma = (
        2.0
        * math.pi
        * plate_birefringence(c, params, env, wavelength_m)
        * c._get(params, "thickness")
        / wavelength_m
    )
    cal = params.get("retardance")
    if cal is not None and overrides_model(cal):
        lam_d = c._opt(params, "design_wavelength") or wavelength_m
        gamma_d = (
            2.0 * math.pi * plate_birefringence(c, params, env, lam_d) * c._get(params, "thickness") / lam_d
        )
        gamma = cal.value_si * gamma / gamma_d
    return gamma


def plate_angle(c: PhysicalComponent, params: ParamMap, env: EnvironmentSample) -> float:
    """θ_actual = 指令 + 校正偏移 + 旋轉台誤差 / command + calibrated offset + stage error."""
    theta = c._opt(params, "fast_axis_angle") or 0.0
    if c.fidelity == "L0":
        return theta
    theta += c._opt(params, "angle_offset") or 0.0
    # 旋轉台自 L1 起輸出 ``<plate>.angle_error``（spec §6.5 規則 3；SPEC-ENV-007）：L1 起都要讀 /
    # the rotation stage emits ``<plate>.angle_error`` from L1 (spec §6.5 rule 3): read from L1 on
    theta += env.scalar(f"{c.id}.angle_error", 0.0)
    return theta


class HalfWavePlate(PhysicalComponent):
    """半波片 / half-wave plate."""

    type_name: ClassVar[str] = "half_wave_plate"
    nominal_retardance: ClassVar[float] = math.pi
    fidelity_levels: ClassVar[tuple[str, ...]] = _FIDELITY_LEVELS
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = _EFFECTS_BY_LEVEL
    validity_domains: ClassVar[dict[str, ValidityDomain]] = _VALIDITY_DOMAINS
    failure_modes_: ClassVar[tuple[str, ...]] = _FAILURE_MODES

    def birefringence(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> float:
        return plate_birefringence(self, params, env, wavelength_m)

    def retardance(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> float:
        return plate_retardance(self, self.nominal_retardance, params, env, wavelength_m)

    def angle(self, params: ParamMap, env: EnvironmentSample) -> float:
        return plate_angle(self, params, env)

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> ModeTransfer:
        j = jones_waveplate(self.angle(params, env), self.retardance(params, env, wavelength_m))
        return self._transfer(j, _POL_IN, _POL_OUT, wavelength_m)


class QuarterWavePlate(PhysicalComponent):
    """四分之一波片 / quarter-wave plate."""

    type_name: ClassVar[str] = "quarter_wave_plate"
    nominal_retardance: ClassVar[float] = math.pi / 2.0
    fidelity_levels: ClassVar[tuple[str, ...]] = _FIDELITY_LEVELS
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = _EFFECTS_BY_LEVEL
    validity_domains: ClassVar[dict[str, ValidityDomain]] = _VALIDITY_DOMAINS
    failure_modes_: ClassVar[tuple[str, ...]] = _FAILURE_MODES

    def birefringence(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> float:
        return plate_birefringence(self, params, env, wavelength_m)

    def retardance(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> float:
        return plate_retardance(self, self.nominal_retardance, params, env, wavelength_m)

    def angle(self, params: ParamMap, env: EnvironmentSample) -> float:
        return plate_angle(self, params, env)

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> ModeTransfer:
        j = jones_waveplate(self.angle(params, env), self.retardance(params, env, wavelength_m))
        return self._transfer(j, _POL_IN, _POL_OUT, wavelength_m)
