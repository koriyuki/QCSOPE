"""馬赫–曾德干涉儀（spec §7.5）/ Mach–Zehnder interferometer (spec §7.5).

::

    S_mzi = P(φ_ext) · S_dc_b · P_arm(φ_int, Δ_arm) · S_dc_a
    P(φ) = diag(e^{iφ}, 1)
    P_arm = t_arm e^{i 2π n_eff L / λ} · diag(e^{i(φ_int + 2π n_eff Δ_arm / λ)}, 1)

* L0：理想 50:50 耦合器、無損、φ = 指令（``internal_phase.target`` / ``external_phase.target``）。
  ideal 50:50 couplers, lossless, phase = command.
* L1：耦合模理論耦合器（κ 擬合）、熱光相移器、臂長差、傳播損耗 / CMT couplers, heaters,
  arm mismatch, propagation loss.
* L2：Sellmeier + EIM 超模耦合器、溫度漂移、熱串擾 / Sellmeier + EIM supermodes, drift, crosstalk.
* L3：同 L2，波導 n_eff 以 2D 有限差分求得 / as L2 with 2D finite-difference n_eff.

校正值（``internal_phase.offset``、``internal_phase.power_per_pi``、``coupler_a.coupling_angle``、
``coupler_b.coupling_angle``）存在時取代對應的物理推導（calibration ≻ design，spec §6.3）。耦合器誤差限制消光比：ER = 1/tan²(2δθ)（AC-02.6）。
Calibrated offset / P_π / coupling angles replace the corresponding physics derivation. Coupler errors limit the
extinction ratio to ER = 1/tan²(2δθ).
"""

from __future__ import annotations

import math
from typing import ClassVar

import numpy as np
from numpy.typing import NDArray

from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import C_LIGHT, T_REF_K, ModeTransfer, ParamMap, PhysicalComponent
from qcsope.physics.components.phase_shifter import HeaterModel, heater_from_params, heater_phase
from qcsope.physics.em.coupler import coupler_matrix, coupler_theta, fit_from_params
from qcsope.physics.em.geometry import ChannelGeometry, fd_padding, group_index_numeric
from qcsope.physics.em.waveguide import waveguide_neff
from qcsope.physics.environment import EnvironmentSample

__all__ = ["MZI", "extinction_ratio_from_theta", "mzi_matrix"]


def mzi_matrix(
    theta_a: float,
    theta_b: float,
    phi_int: float,
    phi_ext: float,
    arm_amplitude: complex = 1.0,
    coupler_amplitude: tuple[float, float] = (1.0, 1.0),
) -> NDArray[np.complex128]:
    """組合 S_mzi（純函式，kernel 候選）/ assemble S_mzi (pure function, kernel candidate)."""
    s_a = coupler_matrix(theta_a, coupler_amplitude[0])
    s_b = coupler_matrix(theta_b, coupler_amplitude[1])
    p_arm = arm_amplitude * np.diag([np.exp(1j * phi_int), 1.0])
    p_ext = np.diag([np.exp(1j * phi_ext), 1.0])
    out: NDArray[np.complex128] = p_ext @ s_b @ p_arm @ s_a
    return out


def extinction_ratio_from_theta(delta_theta: float) -> float:
    """解析消光比 ER = 1/tan²(2δθ)（兩個耦合器同為 π/4 + δθ）/ analytic extinction ratio."""
    t = math.tan(2.0 * delta_theta)
    return math.inf if t == 0.0 else 1.0 / (t * t)


class MZI(PhysicalComponent):
    """MZI 模型 / MZI model."""

    type_name: ClassVar[str] = "mzi"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1", "L2", "L3")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("coupler_imbalance", "waveguide_loss", "material_absorption", "fab_variation"),
        "L2": (
            "coupler_imbalance",
            "waveguide_loss",
            "material_absorption",
            "fab_variation",
            "material_dispersion",
            "temperature_drift",
            "thermal_crosstalk",
        ),
        "L3": (
            "coupler_imbalance",
            "waveguide_loss",
            "material_absorption",
            "fab_variation",
            "material_dispersion",
            "temperature_drift",
            "thermal_crosstalk",
        ),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(
            assumptions_zh=("理想 50:50 耦合器", "相位 = 指令"),
            assumptions_en=("ideal 50:50 couplers", "phase = command"),
        ),
        "L1": ValidityDomain(
            ranges={"internal_phase.power": (0.0, 0.2), "external_phase.power": (0.0, 0.2)},
            assumptions_zh=("耦合模理論", "線性熱光", "兩臂為相同單模波導"),
            assumptions_en=("coupled-mode theory", "linear thermo-optic", "identical single-mode arms"),
            neglected_effects=("thermal_crosstalk", "temperature_drift", "material_dispersion"),
            references=("Yariv1973", "Arbabi2013"),
        ),
        "L2": ValidityDomain(
            ranges={
                "internal_phase.power": (0.0, 0.2),
                "external_phase.power": (0.0, 0.2),
                "wavelength": (400e-9, 2.0e-6),
                "temperature": (200.0, 400.0),
            },
            assumptions_zh=("有效折射率法超模", "R_th 矩陣串擾"),
            assumptions_en=("effective-index supermodes", "R_th-matrix crosstalk"),
            neglected_effects=("surface_scattering",),
            references=("Yariv1973", "Arbabi2013", "Luke2015"),
        ),
        "L3": ValidityDomain(
            ranges={
                "internal_phase.power": (0.0, 0.2),
                "external_phase.power": (0.0, 0.2),
                "wavelength": (400e-9, 2.0e-6),
                "temperature": (200.0, 400.0),
            },
            assumptions_zh=("半向量 2D 模式",),
            assumptions_en=("semi-vectorial 2D modes",),
            neglected_effects=("surface_scattering",),
            references=("Yariv1973", "Luke2015"),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = (
        "phase_drift",
        "coupler_split_error",
        "waveguide_loss",
        "absorption",
    )

    # -- pieces ----------------------------------------------------------------------------------
    def _geometry(self, params: ParamMap, prefix: str) -> ChannelGeometry | None:
        keys = (f"{prefix}width", f"{prefix}height")
        core, clad = self.settings.get(f"{prefix}core"), self.settings.get(f"{prefix}cladding")
        if all(k in params for k in keys) and core and clad:
            return ChannelGeometry(params[keys[0]].value_si, params[keys[1]].value_si, core, clad)
        return None

    def coupler_thetas(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> tuple[float, float]:
        """兩個耦合器的 θ / coupling angles of both couplers."""
        if self.fidelity == "L0":
            return (math.pi / 4.0, math.pi / 4.0)
        dgap = self._opt(params, "coupler_gap_deviation") or 0.0
        out = []
        for c in ("coupler_a", "coupler_b"):
            cal = params.get(f"{c}.coupling_angle")
            if cal is not None:
                out.append(cal.value_si)  # 校正 ≻ 物理推導 / calibration beats physics
                continue
            geom = self._geometry(params, f"{c}.waveguide.") or self._geometry(params, "waveguide.")
            out.append(
                coupler_theta(
                    self.fidelity,
                    gap_m=self._get(params, f"{c}.gap") + dgap,
                    length_m=self._get(params, f"{c}.length"),
                    wavelength_m=wavelength_m,
                    temperature_k=self.temperature(params, env),
                    geometry=geom,
                    fit=fit_from_params(params, f"{c}."),
                    nominal_gap_m=self._get(params, f"{c}.gap"),
                    bend_angle=self._opt(params, f"{c}.bend_angle") or 0.0,
                )
            )
        return (out[0], out[1])

    def _heater(self, params: ParamMap, which: str) -> HeaterModel | None:
        prefix = f"control.{which}."
        if f"{prefix}thermal_resistance" not in params:
            return None
        return heater_from_params(params, prefix, self.settings)

    def phases(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> tuple[float, float]:
        """(φ_int, φ_ext)，φ_int 含臂長差 / internal phase incl. arm mismatch, external phase."""
        out = []
        for which in ("internal_phase", "external_phase"):
            cal_off = params.get(f"{which}.offset")
            cal_ppp = params.get(f"{which}.power_per_pi")
            power = self._opt(params, f"{which}.power")
            # L0 只有直接給驅動功率時才需要加熱器 / L0 needs the heater only for an explicit drive power
            heater = self._heater(params, which) if self.fidelity != "L0" or power else None
            out.append(
                heater_phase(
                    self.fidelity,
                    heater,
                    power_w=power,
                    target=self._opt(params, f"{which}.target"),
                    cal_offset=cal_off.value_si if cal_off is not None else None,
                    cal_power_per_pi=cal_ppp.value_si if cal_ppp is not None else None,
                    wavelength_m=wavelength_m,
                    chip_delta_t=self.temperature(params, env) - T_REF_K,
                    crosstalk_delta_t=env.scalar(f"{self.id}.{which}.crosstalk_delta_T", 0.0),
                )
            )
        phi_int, phi_ext = out
        if self.fidelity != "L0" and "internal_phase.offset" not in params:
            delta = self._opt(params, "arm_length_mismatch") or 0.0
            if delta != 0.0:
                phi_int += 2.0 * math.pi * self._arm_neff(params, env, wavelength_m) * delta / wavelength_m
        return phi_int, phi_ext

    def _arm_neff(
        self,
        params: ParamMap,
        env: EnvironmentSample,
        wavelength_m: float,
        padding_m: float | None = None,
    ) -> float:
        return waveguide_neff(
            self.fidelity,
            params,
            dict(self.settings),
            wavelength_m,
            self.temperature(params, env),
            prefix="waveguide",
            padding_m=padding_m,
        )

    def arm(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> tuple[complex, float]:
        """干涉臂的共同振幅與群延遲 / the common amplitude and the group delay of the arms."""
        length = self._get(params, "arm_length")
        # α = 傳播損耗 + 材料吸收，同 em/waveguide.py / propagation loss plus material absorption
        alpha = (self._opt(params, "waveguide.loss") or 0.0) + (
            self._opt(params, "waveguide.absorption") or 0.0
        )
        neff = self._arm_neff(params, env, wavelength_m)
        arm = complex(math.exp(-alpha * length / 2.0) * np.exp(2j * math.pi * neff * length / wavelength_m))
        pad = fd_padding(wavelength_m)
        ng = group_index_numeric(lambda lam: self._arm_neff(params, env, lam, pad), wavelength_m)
        return arm, ng * length / C_LIGHT

    def coupler_amplitude(self, params: ParamMap, which: str) -> float:
        """耦合器的振幅，含額外損耗 / the amplitude of a coupler with its excess loss."""
        return float(10.0 ** (-(self._opt(params, f"{which}.excess_loss") or 0.0) / 20.0))

    # -- interface -------------------------------------------------------------------------------
    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> ModeTransfer:
        th_a, th_b = self.coupler_thetas(params, env, wavelength_m)
        phi_int, phi_ext = self.phases(params, env, wavelength_m)
        if self.fidelity == "L0":
            return self._transfer(
                mzi_matrix(th_a, th_b, phi_int, phi_ext), ("in0", "in1"), ("out0", "out1"), wavelength_m
            )
        arm, delay = self.arm(params, env, wavelength_m)
        amps = (self.coupler_amplitude(params, "coupler_a"), self.coupler_amplitude(params, "coupler_b"))
        s = mzi_matrix(th_a, th_b, phi_int, phi_ext, arm, amps)
        return self._transfer(s, ("in0", "in1"), ("out0", "out1"), wavelength_m, delay)
