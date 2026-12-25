"""離子阱元件型別規格（spec §5.5 ``qcsope.components``）。

Trapped-ion component-type specs (spec §5.5 ``qcsope.components``).

標記 [verify] 的典型範圍為文獻量級 / [verify] typical ranges are literature orders of magnitude.
"""

from __future__ import annotations

import math

from qcsope.hardware.registry import ComponentSpec, FieldSpec, PortSpec, ValidityDomain
from qcsope.hardware.registry.plugins import ComponentPlugin

__all__ = [
    "EFFECTS",
    "NAMESPACE",
    "NOISE_EXCLUSIONS",
    "NOISE_GROUPS",
    "REFERENCES",
    "SPECS",
    "component_plugin",
]

INF = math.inf

#: 效應詞彙的命名空間（spec §5.5）/ effect namespace (spec §5.5)
NAMESPACE = "trapped_ion"

#: 此 plugin 的物理效應詞彙，皆帶命名空間 / physical-effect terms of this plug-in, all namespaced
EFFECTS: tuple[str, ...] = (
    "trapped_ion:spin_dephasing",
    "trapped_ion:motional_heating",
    "trapped_ion:thermal_motion",
    "trapped_ion:debye_waller",
    "trapped_ion:spontaneous_raman_scattering",
    "trapped_ion:detection_error",
    "trapped_ion:temperature_scaled_heating",
    "trapped_ion:ac_stark_shift",
    "trapped_ion:depumping",
)


def _q(
    dim: str,
    *,
    req: bool = False,
    phys: tuple[float, float] | None = None,
    typ: tuple[float, float] | None = None,
) -> FieldSpec:
    return FieldSpec("quantity", dim, req, None, None, phys, typ)


def _num(
    *, req: bool = False, phys: tuple[float, float] | None = None, typ: tuple[float, float] | None = None
) -> FieldSpec:
    return FieldSpec("dimensionless", "dimensionless", req, None, None, phys, typ)


def _int(*, req: bool = False, phys: tuple[float, float] | None = None) -> FieldSpec:
    return FieldSpec("int", "dimensionless", req, None, None, phys)


def _dev(dim: str, target: str) -> FieldSpec:
    return FieldSpec("distribution", dim, False, target, "deviation")


_POS = (1e-300, INF)


def _spec(
    name: str,
    ports: tuple[tuple[str, str], ...],
    design: dict[str, FieldSpec],
    principle_zh: str,
    principle_en: str,
    references: tuple[str, ...],
    limitations: tuple[str, ...],
    model: str,
    *,
    fabrication: dict[str, FieldSpec] | None = None,
    calibration: dict[str, FieldSpec] | None = None,
    validity: ValidityDomain | None = None,
    levels: tuple[str, ...] = ("L0", "L1"),
) -> ComponentSpec:
    return ComponentSpec(
        type_name=name,
        architecture="trapped_ion",
        ports=tuple(PortSpec(n, k) for n, k in ports),  # type: ignore[arg-type]
        fidelity_levels=levels,
        design_fields=design,
        fabrication_fields=fabrication or {},
        instance_fields={},
        calibration_fields=calibration or {},
        runtime_fields={},
        validity=validity or ValidityDomain(),
        principle_zh=principle_zh,
        principle_en=principle_en,
        references=references,
        limitations=limitations,
        model_factory=model,
    )


SPECS: tuple[ComponentSpec, ...] = (
    _spec(
        "trapped_ion",
        (("beam", "optical_in"), ("fluorescence", "optical_out")),
        {
            "species": FieldSpec("enum", choices=("171Yb+", "40Ca+"), required=True),
            "t2": _q("time", phys=_POS, typ=(1e-3, 100.0)),
            "scattering_rate": _q("rate", phys=_POS, typ=(1e6, 1e8)),
        },
        "離子 qubit：超精細（¹⁷¹Yb⁺）或塞曼／光學能階的兩個長壽命態，以雷射操控；明態在偵測雷射下散射螢光。",
        "Ion qubit: two long-lived hyperfine (¹⁷¹Yb⁺) or optical levels, driven by lasers; the bright "
        "state scatters fluorescence under the detection beam.",
        ("Leibfried2003", "Olmschenk2007"),
        ("Two-level qubit; no leakage out of the qubit manifold.",),
        "qcsope_trapped_ion.models:TrappedIon",
        calibration={"t2": _q("time", phys=_POS)},
    ),
    _spec(
        "ion_trap",
        (("rf", "electrical_in"), ("dc", "electrical_in")),
        {
            "axial_frequency": _q("frequency", req=True, phys=_POS, typ=(0.1e6, 5e6)),
            "heating_rate": _q("rate", phys=(0.0, INF), typ=(0.0, 1e4)),
            "mean_phonons": _num(phys=(0.0, 1e3), typ=(0.0, 1.0)),
            "phonon_cutoff": _int(phys=(3, 60)),
            "heating_reference_temperature": _q("temperature", phys=_POS, typ=(4.0, 400.0)),
            "heating_temperature_exponent": _num(phys=(0.0, 10.0), typ=(1.0, 4.0)),
        },
        "線性 Paul 阱：射頻與直流電極形成諧振位能，離子鏈的質心模頻率 ω_z 由直流電壓決定；"
        "表面電場雜訊造成加熱 ṅ；L2 中 ṅ 隨電極溫度 T 以 (T/T_ref)^β 縮放。",
        "Linear Paul trap: RF and DC electrodes form a harmonic well; the chain's centre-of-mass mode at "
        "ω_z is set by the DC voltages; electric-field noise heats it at ṅ, which L2 scales with the "
        "electrode temperature as (T/T_ref)^β.",
        ("Leibfried2003", "Brownnutt2015"),
        ("Only the axial centre-of-mass mode is kept.",),
        "qcsope_trapped_ion.models:IonTrap",
        fabrication={"axial_frequency": _dev("frequency", "axial_frequency")},
        calibration={"axial_frequency": _q("frequency", phys=_POS)},
        levels=("L0", "L1", "L2"),
        validity=ValidityDomain(
            assumptions_zh=("只保留質心模", "解析邊帶（旋轉波近似）"),
            assumptions_en=("centre-of-mass mode only", "resolved sidebands (RWA)"),
            references=("Leibfried2003",),
        ),
    ),
    _spec(
        "raman_laser",
        (("out", "optical_out"),),
        {
            "wavelength": _q("length", req=True, phys=_POS, typ=(200e-9, 2000e-9)),
            "max_rabi_frequency": _q("frequency", req=True, phys=_POS, typ=(1e3, 10e6)),
            "beam_angle": _q("angle", phys=(0.0, math.pi)),
            "scattering_per_rabi_cycle": _num(phys=(0.0, 1.0), typ=(0.0, 1e-3)),
            "light_shift_per_rabi": _num(phys=(-1.0, 1.0), typ=(-0.1, 0.1)),
        },
        "受激 Raman 躍遷：兩道失諧光束的拍頻驅動 qubit；動量轉移 Δk = 2k sin(θ/2) 透過 Lamb–Dicke 參數 "
        "η = Δk √(ħ/(2Nmω)) 耦合到運動；遠失諧仍有自發 Raman 散射。L2 加入光束開啟時的差分 AC Stark "
        "位移 δ_AC = κ Ω。",
        "Stimulated Raman transitions: the beat note of two detuned beams drives the qubit; the momentum "
        "kick Δk = 2k sin(θ/2) couples to motion through η = Δk √(ħ/(2Nmω)); residual spontaneous Raman "
        "scattering remains. L2 adds the differential AC Stark shift δ_AC = κ Ω while a beam is on.",
        ("Wineland1998", "Ozeri2007"),
        ("Copropagating beams for single-qubit gates (no motional coupling).",),
        "qcsope_trapped_ion.models:RamanLaser",
        levels=("L0", "L1", "L2"),
    ),
    _spec(
        "fluorescence_detector",
        (("in", "optical_in"), ("out", "electrical_out")),
        {
            "collection_efficiency": _num(req=True, phys=(0.0, 1.0), typ=(1e-3, 0.5)),
            "detection_time": _q("time", req=True, phys=_POS, typ=(10e-6, 5e-3)),
            "dark_count_rate": _q("rate", phys=(0.0, INF), typ=(0.0, 1e4)),
            "threshold": _int(phys=(1, 1000)),
            "depumping_rate": _q("rate", phys=(0.0, INF), typ=(0.0, 1e4)),
        },
        "螢光偵測（PMT／相機）：明態每次偵測平均 μ_b = η_c R t 個光子，暗態只有暗計數；以閾值判別。"
        "L2 加入偵測期間明態以速率 γ_dp 被泵到暗態（之後只剩暗計數）。",
        "Fluorescence detection (PMT/camera): the bright state yields μ_b = η_c R t counts, the dark state "
        "only dark counts; a threshold discriminates. L2 adds off-resonant depumping of the bright state "
        "at γ_dp during detection, after which only dark counts remain.",
        ("Olmschenk2007",),
        ("Poisson counts; L1 has no bright-state depumping during detection (L2 adds it).",),
        "qcsope_trapped_ion.models:FluorescenceDetector",
        levels=("L0", "L1", "L2"),
    ),
)

REFERENCES: dict[str, str] = {
    "Leibfried2003": "D. Leibfried et al., Rev. Mod. Phys. 75, 281 (2003)",
    "Olmschenk2007": "S. Olmschenk et al., Phys. Rev. A 76, 052314 (2007)",
    "Brownnutt2015": "M. Brownnutt et al., Rev. Mod. Phys. 87, 1419 (2015)",
    "Wineland1998": "D. J. Wineland et al., J. Res. NIST 103, 259 (1998)",
    "Ozeri2007": "R. Ozeri et al., Phys. Rev. A 75, 042329 (2007)",
    "Sorensen1999": "A. Sørensen and K. Mølmer, Phys. Rev. Lett. 82, 1971 (1999)",
}


#: noise budget 誤差群組（spec §5.5、§17）：群組 → (元件型別, 參數, 理想值)；None = 控制系統所知的值 /
#: noise-budget error groups; None is the value the control system knows
#:
#: * ``motional_heating`` 含冷卻後的熱運動 / includes the thermal motion left after cooling
#: * ``photon_collection``：收集所有螢光光子 / every fluorescence photon is collected
#: * ``uncalibrated_mode_frequency``：抽樣的模頻率偏差 / the sampled offset of the mode frequency
NOISE_GROUPS: dict[str, tuple[tuple[str, str, float | None], ...]] = {
    "trapped_ion:dephasing": (("trapped_ion", "t2", INF),),
    "trapped_ion:raman_scattering": (("raman_laser", "scattering_per_rabi_cycle", 0.0),),
    "trapped_ion:motional_heating": (("ion_trap", "heating_rate", 0.0), ("ion_trap", "mean_phonons", 0.0)),
    "trapped_ion:detection_background": (
        ("fluorescence_detector", "dark_count_rate", 0.0),
        ("fluorescence_detector", "depumping_rate", 0.0),
    ),
    "trapped_ion:photon_collection": (("fluorescence_detector", "collection_efficiency", 1.0),),
    "trapped_ion:uncalibrated_mode_frequency": (("ion_trap", "axial_frequency", None),),
}

#: 無法單獨理想化的誤差來源（列在 ``excluded``）/ error sources that cannot be idealized alone
NOISE_EXCLUSIONS: dict[str, tuple[str, str, str]] = {
    "trapped_ion:light_shift": (
        "raman_laser",
        "light_shift_per_rabi",
        "脈衝已抵銷已知的光頻移，只在模擬中關掉它會補償錯誤 / the pulses cancel the known light shift, so turning "
        "it off in the simulation only would mis-compensate it",
    ),
}


def component_plugin() -> ComponentPlugin:
    """``qcsope.components`` entry point."""
    from qcsope_trapped_ion.models import MODELS

    return ComponentPlugin(SPECS, MODELS, EFFECTS, NAMESPACE, NOISE_GROUPS, NOISE_EXCLUSIONS)
