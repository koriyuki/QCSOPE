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
from qcsope.physics.base import ModeTransfer, ParamMap, PhysicalComponent
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.materials import get_material

__all__ = [
    "HalfWavePlate",
    "QuarterWavePlate",
    "RotationStage",
    "jones_waveplate",
    "polarization_density",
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
_FAILURE_MODES: tuple[str, ...] = ("angle_offset", "stage_stuck")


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
    if cal is not None and cal.source_layer == "calibration":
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
    if c.fidelity == "L2":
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


def polarization_density(
    plate: HalfWavePlate | QuarterWavePlate,
    params: ParamMap,
    env: EnvironmentSample,
    wavelengths_m: NDArray[np.float64],
    spectral_weights: NDArray[np.float64],
    jones_in: NDArray[np.complex128],
) -> NDArray[np.complex128]:
    """寬頻光子通過波片後的偏振密度矩陣（對頻率分量取 trace）。
    Polarization density matrix of a broadband photon after the plate (frequency traced out).

    ρ = Σ_k w_k J(λ_k) |ψ⟩⟨ψ| J(λ_k)† / Σ_k w_k，其中 w_k ∝ |f(ω_k)|² Δω_k。
    每個頻率分量使用該波長下由材料色散推導的 Jones 矩陣，因此 ρ_HV 自動等於
    ∫|f|² e^{iΔφ(ω)} dω 的離散形式（spec §7.8、AC-02.7）。
    Each frequency component uses the Jones matrix derived at its own wavelength, so ρ_HV is the
    discrete form of ∫|f|² e^{iΔφ(ω)} dω.
    """
    lam = np.asarray(wavelengths_m, dtype=float)
    w = np.asarray(spectral_weights, dtype=float)
    if lam.shape != w.shape or lam.ndim != 1 or (w < 0).any() or w.sum() <= 0.0:
        raise PhysicsError(
            "PHYS-E004",
            "波長與頻譜權重需為同長度的一維陣列，權重非負且總和為正",
            "wavelengths and spectral weights must be 1-D arrays of equal length, non-negative, positive sum",
        )
    psi = np.asarray(jones_in, dtype=np.complex128).reshape(2)
    rho = np.zeros((2, 2), dtype=np.complex128)
    for lam_k, w_k in zip(lam, w, strict=True):
        out = plate.derive_dynamics(params, env, float(lam_k)).matrix @ psi
        rho += w_k * np.outer(out, out.conj())
    result: NDArray[np.complex128] = rho / w.sum()
    return result


class RotationStage:
    """電動旋轉台（非光學元件）：重複性誤差與解析度量化 / motorised rotation stage (not optical).

    ``sample_error`` 是唯一使用亂數的地方，供環境模型產生 ``<波片>.angle_error``。
    ``sample_error`` is the only place drawing randomness, used by the environment model.
    """

    type_name: ClassVar[str] = "rotation_stage"

    def __init__(self, repeatability_sigma: float, resolution: float = 0.0) -> None:
        if repeatability_sigma < 0.0 or resolution < 0.0:
            raise PhysicsError(
                "PHYS-E004", "旋轉台參數必須非負", "rotation-stage parameters must be non-negative"
            )
        self.sigma = repeatability_sigma
        self.resolution = resolution

    def commanded_position(self, target: float) -> float:
        """解析度量化後的位置 / position after resolution quantization."""
        if self.resolution == 0.0:
            return target
        return round(target / self.resolution) * self.resolution

    def sample_error(self, rng: np.random.Generator, target: float) -> float:
        """實際角度 − 目標角度 / actual minus target angle."""
        return self.commanded_position(target) - target + float(rng.normal(0.0, self.sigma))
