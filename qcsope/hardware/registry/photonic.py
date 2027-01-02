"""光量子架構的元件型別（spec §5.2、§5.3）。

Component types of the photonic architecture (spec §5.2, §5.3).

每個型別都附物理原理（中英）、文獻 key、已知限制（spec §3 P2）。``model_factory`` 指向
物理模型類別（路徑字串；實際對應見 ``qcsope.physics.models.MODEL_REGISTRY``）。
Each type carries a bilingual principle, bibliography keys and known limitations (spec §3 P2).
``model_factory`` names the physics-model class (a path string; the actual mapping is
``qcsope.physics.models.MODEL_REGISTRY``).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import replace
from typing import Literal

from qcsope.hardware.registry.fields import (
    ComponentSpec,
    FieldSpec,
    PortKind,
    PortSpec,
    ValidityDomain,
)

__all__ = ["PHOTONIC_SPECS"]

INF = math.inf
DEG = math.pi / 180.0
_LEVELS_L0_L2 = ("L0", "L1", "L2")
_LEVELS_L0_L3 = ("L0", "L1", "L2", "L3")
_LEVELS_L0_L1 = ("L0", "L1")


# ---- 欄位建構輔助 / field helpers -------------------------------------------------------------
def q(
    dim: str,
    *,
    req: bool = False,
    phys: tuple[float, float] | None = None,
    typ: tuple[float, float] | None = None,
    param: str | None = None,
) -> FieldSpec:
    """quantity 欄位 / quantity field."""
    return FieldSpec("quantity", dim, req, param, None, phys, typ)


def frac(*, req: bool = False, typ: tuple[float, float] | None = None, param: str | None = None) -> FieldSpec:
    """[0, 1] 之間的無因次量（效率等）/ dimensionless fraction in [0, 1]."""
    return FieldSpec("dimensionless", "dimensionless", req, param, None, (0.0, 1.0), typ)


def num(
    *, req: bool = False, phys: tuple[float, float] | None = None, typ: tuple[float, float] | None = None
) -> FieldSpec:
    """無因次量 / dimensionless number."""
    return FieldSpec("dimensionless", "dimensionless", req, None, None, phys, typ)


def dev(dim: str, target: str | None = None) -> FieldSpec:
    """fabrication 偏差分布；target 為 design 參數，None 表示獨立的偏差參數（名義值 0）。
    Fabrication deviation; target is the design param, None means a standalone offset (nominal 0)."""
    return FieldSpec("distribution", dim, False, target, "deviation")


def absd(dim: str, param: str | None = None, phys: tuple[float, float] | None = None) -> FieldSpec:
    """fabrication 絕對值分布 / fabrication absolute-value distribution."""
    return FieldSpec("distribution", dim, False, param, "absolute", phys)


def enum(*choices: str, req: bool = False) -> FieldSpec:
    """enum 欄位 / enum field."""
    return FieldSpec("enum", "dimensionless", req, None, None, None, None, tuple(choices))


def ref(ref_type: str, *, req: bool = False) -> FieldSpec:
    """template 參照 / template reference."""
    return FieldSpec("ref", "dimensionless", req, None, None, None, None, (), ref_type)


def integer(*, req: bool = False, phys: tuple[float, float] | None = None) -> FieldSpec:
    """整數欄位 / integer field."""
    return FieldSpec("int", "dimensionless", req, None, None, phys)


def boolean() -> FieldSpec:
    """布林欄位 / boolean field."""
    return FieldSpec("bool")


def string() -> FieldSpec:
    """字串欄位 / string field."""
    return FieldSpec("string")


def control() -> FieldSpec:
    """致動器宣告；``range`` 限制的是 runtime 的 ``<相位>.power`` / actuator declaration; its ``range`` bounds
    the runtime field ``<phase>.power``."""
    return FieldSpec("control", "power", physical=NON_NEG)


def needs(spec: FieldSpec, *params: str) -> FieldSpec:
    """``spec`` 只有和 ``params`` 一起給時才有作用 / ``spec`` takes effect only together with ``params``."""
    return replace(spec, needs=params)


def comp_ref() -> FieldSpec:
    """元件參照 / component reference."""
    return FieldSpec("component_ref")


def ports(*items: tuple[str, PortKind]) -> tuple[PortSpec, ...]:
    """埠表 / port table."""
    return tuple(PortSpec(n, k) for n, k in items)


NON_NEG = (0.0, INF)
POS = (1e-300, INF)
_OPT_IO: tuple[tuple[str, PortKind], ...] = (("in", "optical_in"), ("out", "optical_out"))
_OPT_2X2: tuple[tuple[str, PortKind], ...] = (
    ("in0", "optical_in"),
    ("in1", "optical_in"),
    ("out0", "optical_out"),
    ("out1", "optical_out"),
)
#: 直接使用 S 參數檔：取代解析模型；``s_parameter_loss_scale`` 為檔案損耗（dB）的倍率，0 為最接近的無損元件 / use an
#: S-parameter file instead of the analytic model; ``s_parameter_loss_scale`` multiplies its loss in dB, 0
#: gives the nearest lossless part
_S_FILE = {
    "s_parameters": FieldSpec("s_parameters"),
    "s_parameter_loss_scale": needs(num(phys=NON_NEG), "s_parameters"),
}
_MATERIALS = ("Si3N4", "SiO2", "alpha_quartz", "LiNbO3", "KTP", "air", "GaAs", "InAs")

# 常用 runtime 欄位 / common runtime fields
_RT_TEMP = {"temperature": q("temperature", phys=NON_NEG, typ=(0.01, 400.0))}


def _spec(
    type_name: str,
    *,
    ports_: tuple[PortSpec, ...],
    levels: tuple[str, ...],
    design: Mapping[str, FieldSpec],
    principle_zh: str,
    principle_en: str,
    references: tuple[str, ...],
    limitations: tuple[str, ...],
    model_factory: str,
    fabrication: Mapping[str, FieldSpec] | None = None,
    instance: Mapping[str, FieldSpec] | None = None,
    calibration: Mapping[str, FieldSpec] | None = None,
    runtime: Mapping[str, FieldSpec] | None = None,
    validity: ValidityDomain | None = None,
    architecture: str = "photonic",
    extra_port_kinds: tuple[PortKind, ...] = (),
) -> ComponentSpec:
    arch: Literal["photonic", "classical"] = "classical" if architecture == "classical" else "photonic"
    return ComponentSpec(
        type_name=type_name,
        architecture=arch,
        ports=ports_,
        fidelity_levels=levels,
        design_fields=dict(design),
        fabrication_fields=dict(fabrication or {}),
        instance_fields=dict(instance or {}),
        calibration_fields=dict(calibration or {}),
        runtime_fields=dict(runtime or {}),
        validity=validity or ValidityDomain(),
        principle_zh=principle_zh,
        principle_en=principle_en,
        references=references,
        limitations=limitations,
        model_factory=model_factory,
        extra_port_kinds=extra_port_kinds,
    )


_SPECS: list[ComponentSpec] = [
    _spec(
        "pulsed_laser",
        ports_=ports(("out", "optical_out")),
        levels=_LEVELS_L0_L1,
        design={
            "wavelength": q("length", req=True, phys=POS, typ=(300e-9, 2000e-9)),
            "repetition_rate": q("frequency", phys=POS, typ=(1e6, 10e9)),
            "pulse_fwhm": q("time", phys=POS, typ=(10e-15, 1e-9)),
            "average_power": q("power", phys=NON_NEG, typ=(0.0, 10.0)),
            "power_rms_fraction": frac(typ=(0.0, 0.05)),
        },
        calibration={"average_power": q("power", phys=NON_NEG)},
        runtime={"average_power": q("power", phys=NON_NEG)},
        principle_zh="鎖模雷射：腔內縱模鎖相產生週期性超短脈衝，作為系統時脈與量子點的激發源。",
        principle_en=(
            "Mode-locked laser: phase-locked longitudinal cavity modes emit a periodic ultrashort pulse "
            "train that defines the system clock and excites the quantum dots."
        ),
        references=("Keller2003",),
        limitations=(
            "Pulse shape modelled as transform-limited; timing jitter of the oscillator not modelled.",
            "power_rms_fraction is recorded only; environment.pump_drift gives the power fluctuation.",
        ),
        model_factory="qcsope.physics.sources.laser:PulsedLaser",
        validity=ValidityDomain(
            ranges={"wavelength": (300e-9, 2000e-9)},
            assumptions_zh=("轉換極限脈衝",),
            assumptions_en=("transform-limited pulses",),
        ),
    ),
    _spec(
        "qd_single_photon_source",
        ports_=ports(("out", "optical_out")),
        levels=_LEVELS_L0_L2,
        design={
            "wavelength": q("length", req=True, phys=POS, typ=(700e-9, 1600e-9)),
            "radiative_lifetime": q("time", req=True, phys=POS, typ=(30e-12, 2e-9)),
            "beta_factor": frac(typ=(0.5, 1.0)),
            "pure_dephasing_rate_0K": q("rate", phys=NON_NEG, typ=(0.0, 1e10)),
            # γ*(T) = γ*_0 + a_ph · T^q_ph（spec §7.10，有效擬合 / effective fit）[verify]
            "pure_dephasing_temperature_coefficient": q("Hz/K", phys=NON_NEG, typ=(0.0, 1e9)),
            "pure_dephasing_temperature_exponent": num(phys=(0.0, 10.0)),
            "phonon.model": enum("super_ohmic", "none"),
            "phonon.alpha": needs(q("s^2", phys=NON_NEG, typ=(0.0, 1e-25)), "phonon.omega_c"),
            "phonon.omega_c": needs(q("rate", phys=POS, typ=(1e11, 1e13)), "phonon.alpha"),
            "spectral_diffusion_std": q("frequency", phys=NON_NEG, typ=(0.0, 10e9)),
            "spectral_diffusion_correlation_time": q("time", phys=POS),
            # 暗 → 亮與亮 → 暗的速率；0 是合法值（on_rate = 0：永遠暗）/ the off → on and on → off rates; 0 is a
            # legal value (on_rate = 0: always dark)
            "blinking.on_rate": needs(q("rate", phys=NON_NEG), "blinking.off_rate"),
            "blinking.off_rate": needs(q("rate", phys=NON_NEG), "blinking.on_rate"),
            # 濾掉聲子邊帶（η × B²）/ filter out the phonon sideband
            "psb_filter": boolean(),
            # 漏進偵測路徑的雷射光比例（g2 += 2 f）/ laser light leaking into detection
            "laser_leakage_fraction": frac(typ=(0.0, 0.05)),
            "cavity_outcoupling_efficiency": frac(typ=(0.3, 1.0)),
            "fiber_coupling_efficiency": frac(typ=(0.3, 1.0)),
            "filter_efficiency": frac(),
            # L1 g2(0) ≈ c_re · t_pulse / τ_rad（spec §7.10）[verify]
            "reexcitation_coefficient": num(phys=(0.0, 10.0)),
            # 量子侷限 Stark 效應的線性化係數（Δν = k V）[verify] / linearised QCSE coefficient
            "stark_tuning_coefficient": q("Hz/V"),
            # Stark 調諧後的中心頻率殘差 σ_tune（每個量子點獨立的 N(0, σ²)，spec §7.10）/ residual
            # centre-frequency error after Stark tuning, independent N(0, σ²) per dot
            "stark_tuning_residual": q("frequency", phys=NON_NEG, typ=(0.0, 5e9)),
            # 雙激子（雙光子激發，spec §7.10 L2）：結合能 E_b/h 與 XX 壽命 / biexciton binding energy E_b/h
            # and the XX lifetime (two-photon excitation)
            "biexciton_binding_energy": q("frequency", phys=POS, typ=(0.1e12, 1.5e12)),
            "biexciton_lifetime": q("time", phys=POS, typ=(20e-12, 1e-9)),
            # L2 腔–量子點 Jaynes–Cummings 參數（cavity_filtered_detuned；皆為 /2π 的頻率）/
            # L2 cavity–QD parameters for cavity_filtered_detuned (all as frequencies, i.e. /2π)
            "cavity.coupling_g": q("frequency", phys=NON_NEG, typ=(0.0, 50e9)),
            "cavity.linewidth": q("frequency", phys=POS, typ=(1e9, 500e9)),
            "cavity.nonresonant_linewidth": q("frequency", phys=NON_NEG, typ=(0.0, 5e9)),
            # 激發誘導去相位 γ_EID = A T Ω(t)²（Tomm 2021 Suppl. VIII）/ excitation-induced dephasing
            "eid_coefficient": q("s/K", phys=NON_NEG, typ=(0.0, 1e-12)),
            # 中性激子精細結構分裂 δ/h 與偶極軸相對腔軸的角度（cross_polarized_resonant）/
            # neutral-exciton fine-structure splitting δ/h and the dipole-axis angle to the cavity axes
            "fine_structure_splitting": q("frequency", phys=NON_NEG, typ=(0.0, 50e9)),
            "dipole_angle": q("angle"),
            # 偵測（未被驅動）偏振的輻射壽命；radiative_lifetime 為被驅動偏振 /
            # radiative lifetime of the detected (undriven) polarization; radiative_lifetime is the driven one
            "orthogonal_polarization_lifetime": q("time", phys=POS, typ=(30e-12, 2e-9)),
        },
        fabrication={
            "wavelength_deviation": dev("length", "wavelength"),
            "radiative_lifetime_deviation": dev("time", "radiative_lifetime"),
        },
        instance={
            "measured_wavelength": q("length", phys=POS, param="wavelength"),
            "measured_radiative_lifetime": q("time", phys=POS, param="radiative_lifetime"),
        },
        calibration={
            "fiber_coupling_efficiency": frac(),
            "center_frequency_offset": q("frequency"),
            "stark_tuning_coefficient": q("Hz/V"),
        },
        runtime={
            "excitation.scheme": enum(
                "resonant_pi_pulse",
                "phonon_assisted",
                "two_photon",
                "above_band",
                "cross_polarized_resonant",
                "cavity_filtered_detuned",
            ),
            "excitation.pulse_area": q("angle", phys=NON_NEG),
            "excitation.pulse_fwhm": q("time", phys=POS),
            # cavity_filtered_detuned：雷射與濾波腔模相對量子點的失諧、濾波腔模線寬（/2π）/
            # laser and filtering-mode detunings from the QD and the filtering-mode linewidth (/2π)
            "excitation.laser_detuning": q("frequency"),
            "excitation.filter_detuning": q("frequency"),
            "excitation.filter_linewidth": q("frequency", phys=POS),
            "stark_tuning": q("frequency"),
            # 調諧電壓（Δν = k V，k 取校正或設計值）/ tuning voltage (Δν = k V)
            "stark_voltage": q("voltage"),
            **_RT_TEMP,
        },
        principle_zh="微腔中的 InAs/GaAs 量子點：共振 π 脈衝激發單一激子，Purcell 增強的自發輻射產生單光子。",
        principle_en=(
            "InAs/GaAs quantum dot in a micro-cavity: a resonant π pulse excites a single exciton whose "
            "Purcell-enhanced spontaneous emission yields one photon."
        ),
        references=("Tomm2021", "Somaschi2016", "Kiraz2004"),
        limitations=(
            "Charge noise and nuclear-spin effects enter only through an effective spectral-diffusion std.",
            "Biexciton cascade optional at L2 only.",
        ),
        model_factory="qcsope.physics.sources.qd:QuantumDotSource",
        validity=ValidityDomain(
            ranges={"radiative_lifetime": (30e-12, 2e-9), "temperature": (0.0, 30.0)},
            assumptions_zh=("弱聲子耦合", "單一激子二能階（L1）"),
            assumptions_en=("weak phonon coupling", "single-exciton two-level system (L1)"),
            references=("Kiraz2004",),
        ),
    ),
    _spec(
        "spdc_source",
        ports_=ports(("signal", "optical_out"), ("idler", "optical_out")),
        levels=_LEVELS_L0_L2,
        design={
            "pump_wavelength": q("length", req=True, phys=POS, typ=(300e-9, 1600e-9)),
            "pump_power": q("power", phys=NON_NEG, typ=(0.0, 1.0)),
            "pump_bandwidth": q("frequency", phys=POS),
            "crystal": enum("ppktp", "ppln", "bbo"),
            "crystal_length": q("length", phys=POS, typ=(1e-4, 0.1)),
            "poling_period": q("length", phys=POS),
            "phase_matching": enum("type_0", "type_i", "type_ii"),
            # 相位匹配溫度（準相位匹配的極化週期設計點；缺省為操作溫度）/ phase-matching temperature
            "phase_matching_temperature": q("temperature", phys=NON_NEG, typ=(0.01, 500.0)),
            # 雙折射晶體（BBO）的切角；缺省時解出完美相位匹配角 / birefringent cut angle (default: solved)
            "cut_angle": q("angle"),
            "apodization": enum("none", "gaussian"),
            "filter_bandwidth": q("frequency", phys=POS),
            # L1：每脈衝平均對數 μ = κ · P_pump（單一 Schmidt 模式）[verify]
            "pair_generation_efficiency": q("1/W", phys=NON_NEG),
            "signal_polarization": enum("H", "V"),
        },
        runtime={"pump_power": q("power", phys=NON_NEG), **_RT_TEMP},
        principle_zh="非線性晶體中的自發參量下轉換：一個泵浦光子分裂為信號與閒置光子對，以閒置光子預告信號光子。",
        principle_en=(
            "Spontaneous parametric down-conversion in a nonlinear crystal: a pump photon splits into a "
            "signal-idler pair; detecting the idler heralds the signal."
        ),
        references=("Graffitti2018",),
        limitations=("Multi-pair emission grows with pump power; undepleted-pump approximation.",),
        model_factory="qcsope.physics.sources.spdc:SPDCSource",
        validity=ValidityDomain(
            assumptions_zh=("泵浦不耗盡",),
            assumptions_en=("undepleted pump",),
            neglected_effects=("multiphoton_emission",),
        ),
    ),
    _spec(
        "active_demux",
        ports_=ports(("in", "optical_in")),
        levels=_LEVELS_L0_L1,
        design={
            "n_outputs": integer(req=True, phys=(1, 4096)),
            "stage_loss": q("decibel", phys=NON_NEG, typ=(0.0, 3.0)),
            "switching_time": q("time", phys=POS, typ=(1e-11, 1e-6)),
        },
        runtime={"route": integer(phys=(0, 4095))},
        principle_zh="主動解多工器：電光開關樹加光纖延遲，把同一光源的時間序列光子轉為空間平行的光子。",
        principle_en=(
            "Active demultiplexer: an electro-optic switch tree with fiber delays turns a time sequence "
            "of photons from one source into spatially parallel photons."
        ),
        references=("WangH2017",),
        limitations=("Per-stage loss and switching time only; switch crosstalk folded into stage loss.",),
        model_factory="qcsope.physics.components.demux:ActiveDemux",
        extra_port_kinds=("optical_out",),
    ),
    _spec(
        "waveguide",
        ports_=ports(*_OPT_IO),
        levels=_LEVELS_L0_L3,
        design={
            "length": q("length", req=True, phys=NON_NEG, typ=(0.0, 1.0)),
            "width": q("length", phys=POS, typ=(100e-9, 10e-6)),
            "height": q("length", phys=POS, typ=(50e-9, 5e-6)),
            "cross_section": ref("waveguide"),
            "core": enum(*_MATERIALS),
            "cladding": enum(*_MATERIALS),
            "loss": q("attenuation", phys=NON_NEG, typ=(0.0, 1000.0)),
            # 材料吸收（與散射損耗 loss 分開；總衰減 α = loss + absorption）/ material absorption, kept
            # apart from the scattering loss; total attenuation α = loss + absorption
            "absorption": q("attenuation", phys=NON_NEG, typ=(0.0, 1000.0)),
            # L1 n_eff(λ) = n_eff + slope (λ − λ0) + curvature (λ − λ0)²
            "n_eff": num(phys=(1.0, 5.0)),
            "n_eff_slope": needs(q("1/m"), "n_eff", "reference_wavelength"),
            "n_eff_curvature": needs(q("1/m^2"), "n_eff", "reference_wavelength"),
            "reference_wavelength": q("length", phys=POS),
            **_S_FILE,
        },
        fabrication={
            "length_deviation": dev("length", "length"),
            "width_deviation": dev("length", "width"),
            "height_deviation": dev("length", "height"),
            "loss": absd("attenuation", phys=NON_NEG),
        },
        instance={
            "measured_length": q("length", phys=NON_NEG, param="length"),
            "measured_width": q("length", phys=POS, param="width"),
            "measured_loss": q("attenuation", phys=NON_NEG, param="loss"),
        },
        calibration={"loss": q("attenuation", phys=NON_NEG)},
        runtime=dict(_RT_TEMP),
        principle_zh="介電波導：高折射率核心以全內反射導引模態；傳播相位 2π n_eff L/λ，損耗來自散射與吸收。",
        principle_en=(
            "Dielectric waveguide: a high-index core guides modes by total internal reflection; "
            "propagation phase 2π n_eff L/λ, loss from scattering and absorption."
        ),
        references=("Luke2015", "Arbabi2013", "SnyderLove1983"),
        limitations=("Single guided mode assumed; bend loss and back-reflection not modelled below L3.",),
        model_factory="qcsope.physics.em.waveguide:Waveguide",
        validity=ValidityDomain(
            ranges={"width": (300e-9, 3e-6), "temperature": (200.0, 400.0)},
            assumptions_zh=("單模波導",),
            assumptions_en=("single-mode waveguide",),
            neglected_effects=("surface_scattering",),
        ),
    ),
    _spec(
        "directional_coupler",
        ports_=ports(*_OPT_2X2),
        levels=_LEVELS_L0_L3,
        design={
            "gap": q("length", req=True, phys=POS, typ=(50e-9, 2e-6)),
            "length": q("length", req=True, phys=NON_NEG, typ=(0.0, 1e-3)),
            "waveguide": ref("waveguide"),
            "excess_loss": q("decibel", phys=NON_NEG, typ=(0.0, 1.0)),
            # L1 κ = kappa0 exp(−(gap − kappa_gap0)/decay_length) (λ/kappa_wavelength0)^wavelength_exponent
            "kappa0": needs(q("1/m", phys=NON_NEG), "kappa_gap0", "decay_length"),
            "kappa_gap0": needs(q("length", phys=POS), "kappa0"),
            "decay_length": needs(q("length", phys=POS), "kappa0"),
            "kappa_wavelength0": q("length", phys=POS),
            "wavelength_exponent": needs(num(), "kappa0", "kappa_wavelength0"),
            "bend_angle": q("angle"),
            **_S_FILE,
        },
        fabrication={"gap_deviation": dev("length", "gap"), "length_deviation": dev("length", "length")},
        instance={"measured_gap": q("length", phys=POS, param="gap")},
        calibration={"coupling_angle": q("angle")},
        runtime=dict(_RT_TEMP),
        principle_zh="定向耦合器：兩條平行波導的倏逝場耦合，耦合角 θ = κ L 決定分光比（耦合模理論）。",
        principle_en=(
            "Directional coupler: evanescent coupling between two parallel waveguides; the coupling "
            "angle θ = κ L sets the splitting ratio (coupled-mode theory)."
        ),
        references=("Yariv1973", "Politi2008"),
        limitations=("Weak-coupling CMT; wavelength dependence of κ by fitted power law at L1.",),
        model_factory="qcsope.physics.em.coupler:DirectionalCoupler",
        validity=ValidityDomain(
            ranges={"gap": (100e-9, 1.5e-6)},
            assumptions_zh=("弱耦合耦合模理論",),
            assumptions_en=("weak-coupling coupled-mode theory",),
        ),
    ),
    _spec(
        "thermo_optic_phase_shifter",
        ports_=ports(*_OPT_IO, ("heater", "electrical_in")),
        levels=_LEVELS_L0_L2,
        design={
            "length": q("length", req=True, phys=POS, typ=(1e-6, 5e-3)),
            "thermal_resistance": q("K/W", phys=POS, typ=(1e2, 1e6)),
            "time_constant": q("time", phys=POS, typ=(1e-7, 1e-2)),
            "dn_dT": q("1/K", typ=(-1e-3, 1e-3)),
            "material": enum(*_MATERIALS),
        },
        fabrication={"thermal_resistance_deviation": dev("K/W", "thermal_resistance")},
        calibration={"offset": q("angle"), "power_per_pi": q("power", phys=POS)},
        runtime={"power": q("power", phys=NON_NEG), "target_phase": q("angle"), **_RT_TEMP},
        principle_zh="熱光相移器：加熱器升高波導溫度 ΔT = R_th P，經熱光係數 dn/dT 改變相位。只能用於靜態設定。",
        principle_en=(
            "Thermo-optic phase shifter: a heater raises the waveguide temperature ΔT = R_th P, changing "
            "the phase through dn/dT. Static settings only (τ_th ≫ slot)."
        ),
        references=("Arbabi2013", "Yong2022"),
        limitations=("First-order thermal response; MUST NOT be used for feed-forward (COMP-E021).",),
        model_factory="qcsope.physics.components.phase_shifter:ThermoOpticPhaseShifter",
        validity=ValidityDomain(
            ranges={"power": (0.0, 0.2)},
            assumptions_zh=("線性熱光響應",),
            assumptions_en=("linear thermo-optic response",),
            neglected_effects=("thermal_crosstalk",),
        ),
    ),
    _spec(
        "mzi",
        ports_=ports(*_OPT_2X2),
        levels=_LEVELS_L0_L3,
        design={
            "platform": enum("sin_on_insulator", "soi", "tfln", "silica"),
            "coupler_a": ref("directional_coupler", req=True),
            "coupler_b": ref("directional_coupler", req=True),
            "arm_length": q("length", req=True, phys=NON_NEG, typ=(0.0, 0.05)),
            "waveguide": ref("waveguide"),
            "control.internal_phase": control(),
            "control.external_phase": control(),
            **_S_FILE,
        },
        fabrication={
            "coupler_gap_deviation": dev("length"),
            "arm_length_mismatch": dev("length"),
        },
        instance={"measured_arm_length_mismatch": q("length", param="arm_length_mismatch")},
        calibration={
            "internal_phase.offset": q("angle"),
            "internal_phase.power_per_pi": q("power", phys=POS),
            "external_phase.offset": q("angle"),
            "external_phase.power_per_pi": q("power", phys=POS),
            "visibility": frac(),  # 只記錄 / recorded only
            # 條紋擬合得到的耦合角（取代 CMT 推導）/ coupling angles from a fringe fit (replace CMT)
            "coupler_a.coupling_angle": q("angle"),
            "coupler_b.coupling_angle": q("angle"),
        },
        runtime={
            "internal_phase.power": q("power", phys=NON_NEG),
            "external_phase.power": q("power", phys=NON_NEG),
            "internal_phase.target": q("angle"),
            "external_phase.target": q("angle"),
            **_RT_TEMP,
        },
        principle_zh="馬赫–曾德干涉儀：兩個定向耦合器夾一對相位可調的干涉臂，實現任意 SU(2) 模式轉換。",
        principle_en=(
            "Mach-Zehnder interferometer: two directional couplers around a pair of phase-tunable arms, "
            "realizing an arbitrary SU(2) mode transformation."
        ),
        references=("Yariv1973", "Arbabi2013"),
        limitations=(
            "Extinction ratio limited by coupler imbalance; heater crosstalk via R_th only.",
            "A calibrated visibility is recorded only; the coupling angles set the simulated extinction.",
        ),
        model_factory="qcsope.physics.components.mzi:MZI",
        validity=ValidityDomain(
            assumptions_zh=("兩臂為相同單模波導",),
            assumptions_en=("both arms are identical single-mode waveguides",),
        ),
    ),
    _spec(
        "photonic_subcircuit",
        ports_=(),
        extra_port_kinds=("optical_in", "optical_out"),
        levels=_LEVELS_L0_L3,
        design={**_S_FILE, "s_parameters": FieldSpec("s_parameters", required=True)},
        principle_zh=(
            "被動光子子電路：一塊線性光路（分光器、交叉、干涉網路…）由 S 矩陣 S(λ) 完整描述，矩陣來自電磁模擬或"
            "網路分析儀量測。"
        ),
        principle_en=(
            "Passive photonic subcircuit: a block of linear optics (splitters, crossings, interferometer meshes, "
            "...) fully described by its scattering matrix S(λ), from an electromagnetic simulation or a network "
            "analyser."
        ),
        references=("Politi2008", "Arsenovic2022"),
        limitations=(
            "One fixed matrix per wavelength: no heaters, temperature dependence or fabrication spread.",
            "Light reflected into an input or sent to an unused port counts as loss.",
        ),
        model_factory="qcsope.physics.components.file_parts:PhotonicSubcircuit",
        validity=ValidityDomain(
            assumptions_zh=("線性、被動、非時變",),
            assumptions_en=("linear, passive and time-invariant",),
        ),
    ),
    _spec(
        "eo_phase_modulator",
        ports_=ports(*_OPT_IO, ("drive", "electrical_in")),
        levels=_LEVELS_L0_L2,
        design={
            "v_pi": q("voltage", req=True, phys=POS, typ=(0.5, 20.0)),
            "bandwidth": q("frequency", phys=POS, typ=(1e8, 2e11)),
            "insertion_loss": q("decibel", phys=NON_NEG, typ=(0.0, 6.0)),
            "length": q("length", phys=POS),
            "rise_time": q("time", phys=POS, typ=(1e-12, 1e-8)),
        },
        calibration={"v_pi": q("voltage", phys=POS), "offset": q("angle")},
        runtime={
            "voltage": q("voltage"),
            # L2 切換邊緣：上一個電壓與驅動步階後到光子通過的時間 / L2 edge: previous voltage and the
            # time from the drive step to the photon
            "voltage_previous": q("voltage"),
            "switch_elapsed": q("time"),
        },
        principle_zh="電光相位調變器：薄膜鈮酸鋰的 Pockels 效應，Δφ = π V / V_π，奈秒級可用於 feed-forward。",
        principle_en=(
            "Electro-optic phase modulator: Pockels effect in thin-film LiNbO3, Δφ = π V / V_π; "
            "nanosecond response suitable for feed-forward."
        ),
        references=("WangC2018",),
        limitations=(
            "Linear Pockels response; photorefractive drift not modelled; L2 phase follows an erf edge of "
            "the drive voltage (10–90 % = rise_time).",
        ),
        model_factory="qcsope.physics.components.eo:EOPhaseModulator",
    ),
    _spec(
        "eo_switch",
        ports_=ports(*_OPT_2X2, ("drive", "electrical_in")),
        levels=_LEVELS_L0_L2,
        design={
            "extinction_ratio": q("decibel", phys=NON_NEG, typ=(10.0, 60.0)),
            "insertion_loss": q("decibel", phys=NON_NEG, typ=(0.0, 6.0)),
            "switching_time": q("time", phys=POS, typ=(1e-12, 1e-6)),
            "v_pi": q("voltage", phys=POS, typ=(0.5, 20.0)),
        },
        calibration={"v_pi": q("voltage", phys=POS), "offset": q("angle")},
        runtime={
            "voltage": q("voltage"),
            "state": integer(phys=(0, 1)),
            "voltage_previous": q("voltage"),
            "switch_elapsed": q("time"),
        },
        principle_zh="電光開關：電光臂的 MZI，切換兩輸出埠；消光比受耦合器失衡限制。",
        principle_en=(
            "Electro-optic switch: an MZI with electro-optic arms routing between two outputs; extinction "
            "limited by coupler imbalance."
        ),
        references=("WangC2018",),
        limitations=(
            "Finite extinction folded into a static crosstalk; L2 switching follows an erf edge of the "
            "drive voltage (10–90 % = switching_time).",
        ),
        model_factory="qcsope.physics.components.eo:EOSwitch",
    ),
    _spec(
        "fiber_delay_line",
        ports_=ports(*_OPT_IO),
        levels=_LEVELS_L0_L2,
        design={
            "length": q("length", req=True, phys=NON_NEG, typ=(0.0, 1e5)),
            "loss": q("attenuation", phys=NON_NEG, typ=(0.0, 0.01)),
            "absorption": q("attenuation", phys=NON_NEG, typ=(0.0, 0.01)),  # 材料吸收 / material
            "group_index": num(phys=(1.0, 5.0), typ=(1.4, 1.6)),
            "dn_dT": q("1/K"),
        },
        fabrication={"length_deviation": dev("length", "length")},
        instance={"measured_length": q("length", phys=NON_NEG, param="length")},
        calibration={"loss": q("attenuation", phys=NON_NEG), "delay": q("time", phys=NON_NEG)},
        runtime=dict(_RT_TEMP),
        principle_zh="單模光纖延遲線：群延遲 τ = n_g L / c，損耗 10^(−α L/10)，溫度與振動造成相位漂移。",
        principle_en=(
            "Single-mode fiber delay: group delay τ = n_g L / c, loss 10^(−α L/10), phase drift from "
            "temperature and vibration."
        ),
        references=("Prevedel2007", "SnyderLove1983"),
        limitations=("Polarization drift in fiber not modelled at L1.",),
        model_factory="qcsope.physics.components.fiber:FiberDelayLine",
    ),
    _spec(
        "half_wave_plate",
        ports_=ports(*_OPT_IO),
        levels=_LEVELS_L0_L2,
        design={
            "material": enum("alpha_quartz", "calcite", "polymer"),
            "thickness": q("length", req=True, phys=POS, typ=(1e-6, 5e-3)),
            "design_wavelength": q("length", phys=POS),
            "mount": comp_ref(),
            "birefringence": num(phys=(0.0, 1.0)),
        },
        fabrication={"thickness_deviation": dev("length", "thickness")},
        instance={"measured_thickness": q("length", phys=POS, param="thickness")},
        calibration={"angle_offset": q("angle"), "retardance": q("angle")},
        runtime={"fast_axis_angle": q("angle"), **_RT_TEMP},
        principle_zh="半波片：雙折射晶體使快慢軸累積相位差 Γ = 2π(n_e − n_o)d/λ ≈ π，旋轉偏振。",
        principle_en=(
            "Half-wave plate: birefringent crystal accumulating retardance Γ = 2π(n_e − n_o)d/λ ≈ π "
            "between fast and slow axes, rotating polarization."
        ),
        references=("Ghosh1999", "BornWolf1999"),
        limitations=("Normal incidence; multiple reflections and optical activity neglected.",),
        model_factory="qcsope.physics.components.waveplate:HalfWavePlate",
    ),
    _spec(
        "quarter_wave_plate",
        ports_=ports(*_OPT_IO),
        levels=_LEVELS_L0_L2,
        design={
            "material": enum("alpha_quartz", "calcite", "polymer"),
            "thickness": q("length", req=True, phys=POS, typ=(1e-6, 5e-3)),
            "design_wavelength": q("length", phys=POS),
            "mount": comp_ref(),
            "birefringence": num(phys=(0.0, 1.0)),
        },
        fabrication={"thickness_deviation": dev("length", "thickness")},
        instance={"measured_thickness": q("length", phys=POS, param="thickness")},
        calibration={"angle_offset": q("angle"), "retardance": q("angle")},
        runtime={"fast_axis_angle": q("angle"), **_RT_TEMP},
        principle_zh="四分之一波片：雙折射相位差 Γ ≈ π/2，在線偏振與圓偏振之間轉換。",
        principle_en=(
            "Quarter-wave plate: birefringent retardance Γ ≈ π/2, converting between linear and circular "
            "polarization."
        ),
        references=("Ghosh1999", "BornWolf1999"),
        limitations=("Normal incidence; multiple reflections and optical activity neglected.",),
        model_factory="qcsope.physics.components.waveplate:QuarterWavePlate",
    ),
    _spec(
        "polarizing_beam_splitter",
        ports_=ports(("in", "optical_in"), ("out_t", "optical_out"), ("out_r", "optical_out")),
        levels=_LEVELS_L0_L1,
        design={
            "extinction_ratio_t": q("decibel", phys=NON_NEG, typ=(10.0, 60.0)),
            "extinction_ratio_r": q("decibel", phys=NON_NEG, typ=(10.0, 60.0)),
            "insertion_loss": q("decibel", phys=NON_NEG, typ=(0.0, 3.0)),
        },
        principle_zh="偏振分光器：多層介電膜在布儒斯特條件下透射 p、反射 s 偏振；消光比有限。",
        principle_en=(
            "Polarizing beam splitter: a dielectric multilayer transmits p and reflects s polarization "
            "near Brewster's condition; finite extinction."
        ),
        references=("BornWolf1999", "Prevedel2007"),
        limitations=("Wavelength-independent extinction at L1.",),
        model_factory="qcsope.physics.components.pbs:PolarizingBeamSplitter",
    ),
    _spec(
        "snspd",
        ports_=ports(("in", "optical_in"), ("out", "electrical_out")),
        levels=_LEVELS_L0_L2,
        design={
            "system_efficiency": frac(req=True, typ=(0.5, 1.0)),
            "dark_count_rate": q("rate", phys=NON_NEG, typ=(0.0, 1e4)),
            "reset_time": q("time", phys=NON_NEG, typ=(1e-10, 1e-6)),
            "timing_jitter_fwhm": q("time", phys=NON_NEG, typ=(1e-12, 1e-9)),
            "jitter_tail_weight": needs(frac(), "jitter_tail_time"),
            "jitter_tail_time": needs(q("time", phys=NON_NEG), "jitter_tail_weight"),
            "pnr": boolean(),
            "pnr_levels": integer(phys=(1, 64)),
            # 低溫暗計數旋鈕 R_dc = R_dc0 exp((ε − ε0)/T_s)（預設關閉）[verify] / cryo dark-count knob
            # §5.4 讀出放大延遲（預設 5 ns）/ readout amplifier latency (default 5 ns)
            "readout_latency": q("time", phys=NON_NEG, typ=(0.0, 1e-6)),
            "dark_count_temperature_scale": q("temperature", phys=POS),
            "dark_count_reference_temperature": q("temperature", phys=NON_NEG),
            # 低溫效率旋鈕 η(ε) = η0 L(ε)/L(ε0)（預設關閉）[verify] / cryo efficiency knob
            "efficiency_half_temperature": needs(q("temperature", phys=POS), "efficiency_temperature_width"),
            "efficiency_temperature_width": needs(q("temperature", phys=POS), "efficiency_half_temperature"),
        },
        calibration={"system_efficiency": frac(), "dark_count_rate": q("rate", phys=NON_NEG)},
        runtime={"bias_fraction": frac(), **_RT_TEMP},  # bias_fraction 只記錄 / recorded only
        principle_zh="超導奈米線單光子探測器：吸收光子形成熱點使奈米線轉為電阻態，產生電壓脈衝。",
        principle_en=(
            "Superconducting nanowire single-photon detector: an absorbed photon creates a hotspot that "
            "drives the biased nanowire resistive, producing a voltage pulse."
        ),
        references=("Reddy2020", "Korzh2020", "Hadfield2009"),
        limitations=(
            "Threshold (non-PNR) by default; latching not modelled.",
            "bias_fraction is recorded only; efficiency and dark counts hold at their calibration bias.",
        ),
        model_factory="qcsope.physics.detectors.snspd:SNSPD",
        validity=ValidityDomain(
            ranges={"temperature": (0.0, 4.0)},
            assumptions_zh=("偏壓低於臨界電流",),
            assumptions_en=("bias below switching current",),
        ),
    ),
    _spec(
        "spad",
        ports_=ports(("in", "optical_in"), ("out", "electrical_out")),
        levels=_LEVELS_L0_L2,
        design={
            "system_efficiency": frac(req=True, typ=(0.1, 0.9)),
            "dark_count_rate": q("rate", phys=NON_NEG, typ=(0.0, 1e5)),
            "dead_time": q("time", phys=NON_NEG, typ=(1e-9, 1e-6)),
            "readout_latency": q("time", phys=NON_NEG, typ=(0.0, 1e-6)),
            "timing_jitter_fwhm": q("time", phys=NON_NEG, typ=(1e-12, 2e-9)),
            "afterpulse_probability": frac(typ=(0.0, 0.1)),
            "afterpulse_time_constant": q("time", phys=POS),
            "dead_time_model": enum("non_paralyzable", "paralyzable"),
            "jitter_tail_weight": needs(frac(), "jitter_tail_time"),
            "jitter_tail_time": needs(q("time", phys=NON_NEG), "jitter_tail_weight"),
        },
        calibration={"system_efficiency": frac(), "dark_count_rate": q("rate", phys=NON_NEG)},
        runtime=dict(_RT_TEMP),
        principle_zh="矽單光子雪崩二極體：蓋革模式偏壓下，光生載子觸發自持雪崩，經淬滅電路復位。",
        principle_en=(
            "Silicon single-photon avalanche diode: in Geiger mode a photo-generated carrier triggers a "
            "self-sustaining avalanche, reset by a quenching circuit."
        ),
        references=("Cova1996", "Hadfield2009"),
        limitations=("Fixed dead time (non-paralyzable) and single-exponential afterpulsing.",),
        model_factory="qcsope.physics.detectors.spad:SPAD",
    ),
    _spec(
        "time_tagger",
        ports_=ports(("out", "electrical_out")),
        levels=_LEVELS_L0_L1,
        design={
            "resolution": q("time", phys=POS, typ=(1e-13, 1e-9)),
            "jitter_rms": q("time", phys=NON_NEG, typ=(0.0, 1e-9)),
            "latency": q("time", phys=NON_NEG, typ=(0.0, 1e-6)),
            "n_channels": integer(phys=(1, 4096)),
        },
        principle_zh="時間數位轉換器：以延遲線內插量測電脈衝抵達時間。",
        principle_en="Time-to-digital converter: measures pulse arrival times by delay-line interpolation.",
        references=("Prevedel2007",),
        limitations=("Gaussian jitter; dead time per channel not modelled.",),
        model_factory="qcsope.physics.electronics:TimeTagger",
        architecture="classical",
        extra_port_kinds=("electrical_in",),
    ),
    _spec(
        "fpga_controller",
        ports_=(),
        levels=_LEVELS_L0_L1,
        design={
            "clock_frequency": q("frequency", req=True, phys=POS, typ=(1e7, 2e9)),
            "io_latency": q("time", phys=NON_NEG, typ=(0.0, 1e-6)),
            # §5.4 DAC 與驅動延遲（預設 10 ns）/ DAC and driver latency (default 10 ns)
            "dac_latency": q("time", phys=NON_NEG, typ=(0.0, 1e-6)),
        },
        principle_zh="FPGA 同步邏輯：以固定時脈執行 herald、Pauli frame 與 feed-forward 規則。",
        principle_en="FPGA synchronous logic executing heralding, Pauli-frame and feed-forward rules.",
        references=("Prevedel2007",),
        limitations=("Latency = fixed pipeline + cycles / f_clk; no routing congestion model.",),
        model_factory="qcsope.physics.electronics:FPGAController",
        architecture="classical",
        extra_port_kinds=("electrical_in", "electrical_out"),
    ),
    _spec(
        "realtime_decoder",
        ports_=(),
        levels=_LEVELS_L0_L1,
        design={
            "algorithm": enum("union_find", "mwpm", "lookup", req=True),
            "clock_frequency": q("frequency", req=True, phys=POS, typ=(1e7, 2e9)),
            "fixed_latency": q("time", phys=NON_NEG),
            "cycles_c0": num(phys=NON_NEG),
            "cycles_c1": num(phys=NON_NEG),
            "cycles_c2": num(phys=NON_NEG),
        },
        principle_zh="FPGA 上的 union-find 解碼器：以週期數模型 n = c0 + c1·成長步數 + c2·群集數估計延遲。",
        principle_en=(
            "Union-find decoder on an FPGA: latency from a cycle model n = c0 + c1·growth steps + "
            "c2·clusters."
        ),
        references=("Delfosse2021", "Liyanage2023"),
        limitations=("Cycle coefficients are model parameters to be verified against Liyanage 2023.",),
        model_factory="qcsope.physics.electronics:RealtimeDecoder",
        architecture="classical",
        extra_port_kinds=("electrical_in", "electrical_out"),
    ),
    _spec(
        "cryostat_stage",
        ports_=(),
        levels=_LEVELS_L0_L1,
        design={"epsilon": q("temperature", req=True, phys=NON_NEG, typ=(0.01, 20.0))},
        runtime={"epsilon": q("temperature", phys=NON_NEG)},
        principle_zh="低溫平台：只以 T = 0 K + ε 表示（spec §7.13），不模擬冷卻功率與熱負載。",
        principle_en="Cryostat stage: represented only as T = 0 K + ε (spec §7.13); no cooling-power model.",
        references=("Tomm2021",),
        limitations=("Cooling power, heat load and cryo vibration are not modelled (spec NG2).",),
        model_factory="qcsope.physics.stages:CryostatStage",
        architecture="classical",
    ),
    _spec(
        "rotation_stage",
        ports_=(),
        levels=_LEVELS_L0_L1,
        design={
            "resolution": q("angle", phys=NON_NEG, typ=(1e-6, 1.0 * DEG)),
            "repeatability_sigma": q("angle", phys=NON_NEG, typ=(0.0, 1.0 * DEG)),
            "speed": q("angular_rate", phys=POS),
        },
        calibration={"offset": q("angle")},
        runtime={"position": q("angle")},
        principle_zh="步進或伺服馬達旋轉台：轉動波片；實際角度 = 指令 + 校正偏移 + 重複性誤差。",
        principle_en=(
            "Stepper/servo rotation stage turning a waveplate; actual angle = command + calibration "
            "offset + repeatability error."
        ),
        references=("BornWolf1999", "Raghuram2023"),
        limitations=("Gaussian repeatability; backlash not modelled.",),
        model_factory="qcsope.physics.stages:RotationStage",
        architecture="classical",
    ),
    _spec(
        "free_space_path",
        ports_=ports(*_OPT_IO),
        levels=_LEVELS_L0_L2,
        design={
            "length": q("length", req=True, phys=NON_NEG, typ=(0.0, 100.0)),
            "air_index_model": enum("ciddor", "vacuum"),
        },
        fabrication={"length_deviation": dev("length", "length")},
        # HOM 校正量得的實際長度 / the actual length measured by HOM calibration
        calibration={"length": q("length", phys=NON_NEG)},
        # 電動平移台增加的光程（掃描 HOM 延遲）/ extra path length from a motorised stage (HOM delay scan)
        runtime={"delay_stage": q("length"), **_RT_TEMP},
        principle_zh="自由空間傳播：相位 2π n_air L/λ，n_air 依 Ciddor 公式；振動造成相位雜訊。",
        principle_en=(
            "Free-space propagation: phase 2π n_air L/λ with n_air from Ciddor; vibration adds phase noise."
        ),
        references=("Ciddor1996", "Somaschi2016"),
        limitations=("Paraxial; beam divergence and clipping not modelled.",),
        model_factory="qcsope.physics.components.free_space:FreeSpacePath",
    ),
    _spec(
        "fiber_coupler",
        ports_=ports(*_OPT_IO),
        levels=_LEVELS_L0_L2,
        design={"mode_overlap_efficiency": frac(req=True, typ=(0.3, 1.0))},
        calibration={"mode_overlap_efficiency": frac()},
        principle_zh="光纖耦合：自由空間或晶片模場與光纖模場的重疊積分決定耦合效率。",
        principle_en="Fiber coupling: overlap integral of the incoming and fiber mode fields sets efficiency.",
        references=("SnyderLove1983", "Tomm2021"),
        limitations=("Efficiency only; mode mismatch phase not modelled at L1.",),
        model_factory="qcsope.physics.components.fiber:FiberCoupler",
    ),
]


def _with_spread(spec: ComponentSpec) -> ComponentSpec:
    """為每個沒有製程欄位的數值 design 欄位補上同名的絕對值分布，讓零件資料表的 min／typ／max 可以寫成
    fabrication 分布（spec §12.6.2 規則 1）。
    Give every numeric design field without a fabrication field an absolute distribution of the same
    name, so a datasheet's min / typ / max can become a fabrication distribution (spec §12.6.2 rule 1)."""
    covered = {f.param or name for name, f in spec.fabrication_fields.items()}
    extra = {
        name: absd(f.dimension, f.param, f.physical)
        for name, f in spec.design_fields.items()
        if f.kind in ("quantity", "dimensionless") and (f.param or name) not in covered
    }
    return replace(spec, fabrication_fields={**spec.fabrication_fields, **extra})


PHOTONIC_SPECS: Mapping[str, ComponentSpec] = {s.type_name: _with_spread(s) for s in _SPECS}
