"""熱光相移器與熱串擾網路（spec §7.4）/ thermo-optic phase shifter and thermal network (spec §7.4).

::

    ΔT_i = Σ_j R_th[i, j] · P_j                (thermal crosstalk matrix, diag = R_th)
    Δφ_i = (2π/λ) · (dn/dT) · ΔT_i · L_ps
    ΔT(t) = ΔT_∞ (1 − e^{−t/τ_th})            (first-order response)

精度層級 / fidelity levels:

* L0：φ = 指令相位 ``target_phase``（未給時由功率以名義 P_π 換算）/ phase = command.
* L1：φ = offset + π P / P_π；校正值存在時用校正的 offset 與 P_π，否則以物理式求 P_π =
  λ / (2 (dn/dT) R_th L)。/ calibrated offset and P_π if present, else P_π from physics.
* L2：L1 + 晶片溫度漂移（共模相位）+ 熱串擾溫升（環境樣本鍵 ``<id>.crosstalk_delta_T``）。
  L1 plus chip-temperature drift (common-mode phase) and crosstalk temperature rise.

熱光相移器只能用於靜態設定（τ_th ≫ 時槽）；feed-forward 必須使用 EO 元件（COMP-E021，CP10）。
Thermo-optic shifters are for static settings only; feed-forward must use EO components.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import ClassVar

import numpy as np
from numpy.typing import NDArray

from qcsope.errors import PhysicsError
from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import T_REF_K, ModeTransfer, ParamMap, PhysicalComponent
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.materials import get_material

__all__ = [
    "HeaterModel",
    "ThermalNetwork",
    "ThermoOpticPhaseShifter",
    "drive_power",
    "first_order_response",
]

_DEFAULT_MATERIAL = "Si3N4"


@dataclass(frozen=True, slots=True)
class HeaterModel:
    """一個熱光相移器的物理量 / physical quantities of one thermo-optic shifter.

    Attributes:
        length_m: 加熱段長度 / heated length.
        thermal_resistance: R_th（K/W）。
        dn_dT: 熱光係數（1/K）/ thermo-optic coefficient.
        time_constant_s: τ_th。
    """

    length_m: float
    thermal_resistance: float
    dn_dT: float
    time_constant_s: float = 10e-6

    def phase_per_kelvin(self, wavelength_m: float) -> float:
        """dφ/dT = 2π (dn/dT) L / λ（rad/K）."""
        return 2.0 * math.pi * self.dn_dT * self.length_m / wavelength_m

    def power_per_pi(self, wavelength_m: float) -> float:
        """P_π = λ / (2 (dn/dT) R_th L)."""
        denom = 2.0 * self.dn_dT * self.thermal_resistance * self.length_m
        if denom == 0.0:
            raise PhysicsError(
                "PHYS-E004",
                "dn/dT·R_th·L = 0，無法調相",
                "dn/dT·R_th·L = 0; cannot tune phase",
                f"三者都要不為 0：dn/dT = {self.dn_dT:g} 1/K、R_th = {self.thermal_resistance:g} K/W、L = "
                f"{self.length_m:g} m",
                f"make all three non-zero: dn/dT = {self.dn_dT:g} 1/K, R_th = {self.thermal_resistance:g} "
                f"K/W, L = {self.length_m:g} m",
            )
        return abs(wavelength_m / denom)

    def phase(self, power_w: float, wavelength_m: float, extra_delta_t: float = 0.0) -> float:
        """Δφ(P) 含額外溫升 / phase shift including an extra temperature rise."""
        return self.phase_per_kelvin(wavelength_m) * (self.thermal_resistance * power_w + extra_delta_t)


def heater_from_params(params: ParamMap, prefix: str, settings: Mapping[str, str]) -> HeaterModel:
    """由參數（可含 template 前綴）建立 ``HeaterModel`` / build a ``HeaterModel`` from parameters."""

    def get(name: str) -> float | None:
        key = f"{prefix}{name}"
        return params[key].value_si if key in params else None

    length = get("length")
    r_th = get("thermal_resistance")
    if length is None or r_th is None:
        raise PhysicsError(
            "PHYS-E001",
            f"熱光相移器需要 {prefix}length 與 {prefix}thermal_resistance",
            f"a thermo-optic shifter needs {prefix}length and {prefix}thermal_resistance",
            "在相移器的 template 加上缺少的一項，例如 thermal_resistance: {value: 3.2e3, unit: K/W}",
            "add the missing one to the shifter template, e.g. thermal_resistance: {value: 3.2e3, unit: K/W}",
        )
    dndt = get("dn_dT")
    if dndt is None:
        dndt = get_material(settings.get(f"{prefix}material") or _DEFAULT_MATERIAL).dn_dT()
    tau = get("time_constant")
    return HeaterModel(length, r_th, dndt, tau if tau is not None else 10e-6)


def first_order_response(t_s: float | NDArray[np.float64], tau_s: float) -> float | NDArray[np.float64]:
    """1 − e^{−t/τ}（t < 0 時為 0）/ first-order step response (0 for t < 0)."""
    t = np.asarray(t_s, dtype=float)
    out = np.where(t > 0, -np.expm1(-np.maximum(t, 0.0) / tau_s), 0.0)
    return float(out) if out.ndim == 0 else out


class ThermalNetwork:
    """同一晶片上相移器的熱串擾矩陣 R_th（spec §7.4、§7.16）。
    Thermal crosstalk matrix R_th between the shifters of one chip.

    Args:
        ids: 相移器 id（例如 ``"mzi_q0.internal_phase"``）/ shifter ids.
        r_th: n×n 矩陣（K/W），對角為自身 R_th / matrix in K/W, diagonal = self R_th.
    """

    def __init__(self, ids: Sequence[str], r_th: NDArray[np.float64]) -> None:
        mat = np.asarray(r_th, dtype=float)
        if mat.shape != (len(ids), len(ids)):
            raise PhysicsError(
                "PHYS-E004",
                "R_th 形狀與相移器數不符",
                "R_th shape does not match shifter count",
                f"{len(ids)} 個相移器需要 {len(ids)}×{len(ids)} 的矩陣，得到 {mat.shape}；列為被加熱者、欄為"
                "加熱者",
                f"{len(ids)} shifter(s) need a {len(ids)}×{len(ids)} matrix, got {mat.shape}; rows are the "
                "heated shifters, columns the heaters",
            )
        if (mat < 0).any():
            raise PhysicsError(
                "PHYS-E004",
                "R_th 元素必須非負",
                "R_th entries must be non-negative",
                f"最小值為 {float(mat.min()):g} K/W；把雜訊造成的負串擾設為 0",
                f"the smallest entry is {float(mat.min()):g} K/W; set crosstalk that noise made negative "
                "to 0",
            )
        self.ids = tuple(ids)
        self.r_th = mat

    @classmethod
    def from_pitch(
        cls, ids: Sequence[str], self_r_th: float, pitch_m: float, decay_length_m: float
    ) -> ThermalNetwork:
        """等間距排列：R_th[i, j] = R_self · exp(−|i − j| pitch / L_decay) / equally spaced shifters."""
        n = len(ids)
        idx = np.arange(n)
        dist = np.abs(idx[:, None] - idx[None, :]) * pitch_m
        return cls(ids, self_r_th * np.exp(-dist / decay_length_m))

    def delta_t(self, powers_w: Mapping[str, float]) -> dict[str, float]:
        """穩態溫升 ΔT = R_th P / steady-state temperature rise."""
        p = np.array([float(powers_w.get(i, 0.0)) for i in self.ids])
        dt = self.r_th @ p
        return {i: float(v) for i, v in zip(self.ids, dt, strict=True)}

    def crosstalk_environment(self, powers_w: Mapping[str, float]) -> dict[str, float]:
        """只含「別人造成」的溫升，鍵為 ``<id>.crosstalk_delta_T``（供 EnvironmentSample）。
        Temperature rise caused by the *other* heaters, keyed ``<id>.crosstalk_delta_T``."""
        p = np.array([float(powers_w.get(i, 0.0)) for i in self.ids])
        off = self.r_th - np.diag(np.diag(self.r_th))
        dt = off @ p
        return {f"{i}.crosstalk_delta_T": float(v) for i, v in zip(self.ids, dt, strict=True)}


def _positive_phase(target: float) -> float:
    """加熱器只能增加相位：負的目標改用等價的 target mod 2π（捨入造成的極小負值視為 0）/ a heater only adds
    phase: a negative target is replaced by the equivalent target mod 2π (round-off negatives become 0)."""
    return target if target >= 0.0 else target % (2.0 * math.pi) if target < -1e-9 else 0.0


def drive_power(
    heater: HeaterModel | None,
    power_w: float | None,
    target: float | None,
    cal_power_per_pi: float | None,
    wavelength_m: float,
) -> float:
    """加熱器的驅動功率（W）：直接給的功率，否則由相位指令以（校正或名義）P_π 換算。相位與熱串擾都用它。
    The heater's drive power (W): the power given, else the phase command converted with the (calibrated or
    nominal) P_π. Both the phase and the thermal crosstalk use it."""
    if power_w is not None:
        return power_w  # 直接驅動：不需要 P_π / direct drive needs no P_π
    p_pi = cal_power_per_pi
    if p_pi is None:
        if heater is None:  # 沒有加熱器模型就沒有熱 / no heater model, no heat
            return 0.0
        p_pi = heater.power_per_pi(wavelength_m)
    return _positive_phase(target or 0.0) / math.pi * p_pi


def heater_phase(
    fidelity: str,
    heater: HeaterModel | None,
    *,
    power_w: float | None,
    target: float | None,
    cal_offset: float | None,
    cal_power_per_pi: float | None,
    wavelength_m: float,
    chip_delta_t: float = 0.0,
    crosstalk_delta_t: float = 0.0,
) -> float:
    """相移器相位（MZI 與獨立相移器共用）/ shifter phase (shared by MZI and standalone shifter).

    驅動功率優先於相位指令 ``target``。唯一的例外是 L0 的 0 W：理想相移器沒有「未加熱」的誤差，0 W
    （裝置檔的初始值）視為沒有驅動，採用相位指令。/ A drive power takes precedence over the phase
    command ``target``. The one exception is 0 W at L0 (the initial value in device files): it counts as
    undriven and the ideal shifter follows the phase command.

    沒有驅動功率時，由 ``target`` 以（校正或名義）P_π 換算為驅動功率——代表控制器以其校正值驅動。
    Without a drive power, the drive power is derived from ``target`` using the (calibrated or nominal)
    P_π, i.e. the controller drives with its own calibration; negative targets wrap modulo 2π.
    """
    if fidelity == "L0":
        if power_w and heater is not None:
            return math.pi * power_w / heater.power_per_pi(wavelength_m)
        return target if target is not None else 0.0
    if heater is None and cal_power_per_pi is None:
        raise PhysicsError(
            "PHYS-E001",
            "相移器需要 heater 模型或校正的 P_π",
            "a shifter needs a heater model or calibrated P_π",
            "在 design 給 length 與 thermal_resistance，或在 calibration 給 power_per_pi；沒有加熱器的干涉儀用型別 "
            "photonic_subcircuit",
            "give length and thermal_resistance in design, or power_per_pi in calibration; an interferometer "
            "without heaters is of type photonic_subcircuit",
        )
    power = drive_power(heater, power_w, target, cal_power_per_pi, wavelength_m)
    if cal_power_per_pi is not None:
        phi = (cal_offset or 0.0) + math.pi * power / cal_power_per_pi
    else:
        assert heater is not None
        phi = (cal_offset or 0.0) + heater.phase(power, wavelength_m)
    if fidelity in ("L2", "L3") and heater is not None:
        phi += heater.phase_per_kelvin(wavelength_m) * (chip_delta_t + crosstalk_delta_t)
    return phi


class ThermoOpticPhaseShifter(PhysicalComponent):
    """獨立的熱光相移器 / standalone thermo-optic phase shifter."""

    type_name: ClassVar[str] = "thermo_optic_phase_shifter"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1", "L2")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("fab_variation",),
        "L2": ("fab_variation", "temperature_drift", "thermal_crosstalk"),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_zh=("相位 = 指令",), assumptions_en=("phase = command",)),
        "L1": ValidityDomain(
            ranges={"power": (0.0, 0.2)},
            assumptions_zh=("線性熱光響應", "穩態"),
            assumptions_en=("linear thermo-optic response", "steady state"),
            neglected_effects=("thermal_crosstalk", "temperature_drift"),
            references=("Arbabi2013",),
        ),
        "L2": ValidityDomain(
            ranges={"power": (0.0, 0.2), "temperature": (200.0, 400.0)},
            assumptions_zh=("線性熱光響應", "R_th 矩陣描述串擾"),
            assumptions_en=("linear thermo-optic response", "crosstalk described by the R_th matrix"),
            references=("Arbabi2013",),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ("phase_drift",)

    def phase(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> float:
        """相位 / phase."""
        heater = heater_from_params(params, "", self.settings) if "thermal_resistance" in params else None
        cal_off = params.get("offset")
        cal_ppp = params.get("power_per_pi")
        return heater_phase(
            self.fidelity,
            heater,
            power_w=self._opt(params, "power"),
            target=self._opt(params, "target_phase"),
            cal_offset=cal_off.value_si if cal_off is not None else None,
            cal_power_per_pi=cal_ppp.value_si if cal_ppp is not None else None,
            wavelength_m=wavelength_m,
            chip_delta_t=self.temperature(params, env) - T_REF_K,
            crosstalk_delta_t=env.scalar(f"{self.id}.crosstalk_delta_T", 0.0),
        )

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> ModeTransfer:
        phi = self.phase(params, env, wavelength_m)
        return self._transfer(np.array([[np.exp(1j * phi)]]), ("in",), ("out",), wavelength_m)
