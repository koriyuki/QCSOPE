"""超導元件型別規格（spec §5.5 ``qcsope.components``）。

Superconducting component-type specs (spec §5.5 ``qcsope.components``).

標記 [verify] 的典型範圍為文獻量級 / [verify] typical ranges are literature orders of magnitude.
"""

from __future__ import annotations

import math

from qcsope.hardware.registry import ComponentSpec, FieldSpec, PortSpec, ValidityDomain
from qcsope.hardware.registry.plugins import ComponentPlugin

__all__ = ["EFFECTS", "NAMESPACE", "NOISE_EXCLUSIONS", "NOISE_GROUPS", "SPECS", "component_plugin"]

INF = math.inf

#: 效應詞彙的命名空間（spec §5.5）/ effect namespace (spec §5.5)
NAMESPACE = "superconducting"

#: 此 plugin 的物理效應詞彙，皆帶命名空間 / physical-effect terms of this plug-in, all namespaced
EFFECTS: tuple[str, ...] = (
    "superconducting:energy_relaxation",
    "superconducting:pure_dephasing",
    "superconducting:leakage",
    "superconducting:readout_assignment_error",
    "superconducting:readout_relaxation",
    "superconducting:flux_detuning",
    "superconducting:thermal_excitation",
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
_RT_TEMP = {"temperature": _q("temperature", phys=(0.0, INF), typ=(0.005, 0.1))}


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
    runtime: dict[str, FieldSpec] | None = None,
    validity: ValidityDomain | None = None,
    levels: tuple[str, ...] = ("L0", "L1"),
) -> ComponentSpec:
    return ComponentSpec(
        type_name=name,
        architecture="superconducting",
        ports=tuple(PortSpec(n, k) for n, k in ports),  # type: ignore[arg-type]
        fidelity_levels=levels,
        design_fields=design,
        fabrication_fields=fabrication or {},
        instance_fields={},
        calibration_fields=calibration or {},
        runtime_fields=runtime or {},
        validity=validity or ValidityDomain(),
        principle_zh=principle_zh,
        principle_en=principle_en,
        references=references,
        limitations=limitations,
        model_factory=model,
    )


SPECS: tuple[ComponentSpec, ...] = (
    _spec(
        "transmon",
        (
            ("drive", "microwave_in"),
            ("flux", "electrical_in"),
            ("bus", "microwave_out"),
            ("readout", "microwave_out"),
        ),
        {
            "max_frequency": _q("frequency", req=True, phys=_POS, typ=(3e9, 9e9)),
            "anharmonicity": _q("frequency", req=True, phys=(-5e9, 0.0), typ=(-400e6, -100e6)),
            "idle_flux": _num(phys=(-0.5, 0.5)),
            "t1": _q("time", phys=_POS, typ=(1e-6, 1e-3)),
            "t2": _q("time", phys=_POS, typ=(1e-6, 1e-3)),
            "levels": _int(phys=(3, 6)),
            "effective_temperature": _q("temperature", phys=(0.0, INF), typ=(0.01, 0.1)),
        },
        "Transmon：分流電容的約瑟夫森接面，非簡諧（Duffing）振子 H = ω n + (α/2) n(n−1)；SQUID 磁通調頻 "
        "ω(Φ) = (ω_max − α)√|cos πΦ/Φ0| + α。L2 與溫度 T 的熱浴交換能量（n_th = 1/(e^{hf/kT} − 1)）。",
        "Transmon: a capacitively shunted Josephson junction, an anharmonic (Duffing) oscillator "
        "H = ω n + (α/2) n(n−1); SQUID flux tuning ω(Φ) = (ω_max − α)√|cos πΦ/Φ0| + α. L2 exchanges "
        "energy with a thermal bath at T (n_th = 1/(e^{hf/kT} − 1)).",
        ("Koch2007", "Krantz2019"),
        ("No charge dispersion; only the lowest `levels` levels; RWA drive.",),
        "qcsope_superconducting.models:Transmon",
        fabrication={"max_frequency": _dev("frequency", "max_frequency")},
        levels=("L0", "L1", "L2"),
        calibration={
            "max_frequency": _q("frequency", phys=_POS),
            "anharmonicity": _q("frequency", phys=(-5e9, 0.0)),
            "t1": _q("time", phys=_POS),
            "t2": _q("time", phys=_POS),
        },
        runtime=dict(_RT_TEMP),
        validity=ValidityDomain(
            ranges={"temperature": (0.0, 0.1)},
            assumptions_zh=("E_J/E_C ≫ 1（電荷色散可忽略）", "旋轉波近似"),
            assumptions_en=("E_J/E_C ≫ 1 (negligible charge dispersion)", "rotating-wave approximation"),
            references=("Koch2007",),
        ),
    ),
    _spec(
        "tunable_coupler",
        (("a", "microwave_in"), ("b", "microwave_in"), ("flux", "electrical_in")),
        {
            "qubit_a": FieldSpec("component_ref", required=True),
            "qubit_b": FieldSpec("component_ref", required=True),
            "max_coupling": _q("frequency", req=True, phys=(0.0, 1e9), typ=(1e6, 100e6)),
            "residual_coupling": _q("frequency", phys=(0.0, 1e9), typ=(0.0, 1e6)),
        },
        "可調耦合器：以磁通調整兩個 transmon 間的有效交換耦合 g(Φ_c)(a†b + ab†)；關閉時 g 為殘餘值。",
        "Tunable coupler: flux sets the effective exchange coupling g(Φ_c)(a†b + ab†) between two "
        "transmons; off, g drops to its residual value.",
        ("Yan2018",),
        (
            "Coupler mode adiabatically eliminated; g set linearly by the control amplitude.",
            "The ZZ phase of a residual coupling is compensated inside the CZ only, not while idle.",
        ),
        "qcsope_superconducting.models:TunableCoupler",
    ),
    _spec(
        "readout_resonator",
        (("in", "microwave_in"), ("out", "microwave_out")),
        {
            "dispersive_shift": _q("frequency", req=True, phys=_POS, typ=(0.1e6, 5e6)),
            "linewidth": _q("frequency", req=True, phys=_POS, typ=(0.5e6, 20e6)),
            "readout_photons": _num(phys=(0.0, INF), typ=(1.0, 50.0)),
            "integration_time": _q("time", phys=_POS, typ=(50e-9, 5e-6)),
            "measurement_efficiency": _num(phys=(0.0, 1.0)),
        },
        "色散讀出：共振腔頻率依 qubit 態偏移 ±χ，透射的同調態在 IQ 平面分開；分離度 SNR 決定判別錯誤。",
        "Dispersive readout: the resonator frequency shifts by ±χ with the qubit state; the transmitted "
        "coherent states separate in the IQ plane and their SNR sets the assignment error.",
        ("Blais2004", "Krantz2019"),
        ("Gaussian IQ blobs; relaxation during integration as a linear-in-time error.",),
        "qcsope_superconducting.models:ReadoutResonator",
    ),
    _spec(
        "control_line",
        (("out", "microwave_out"),),
        {"max_rabi_frequency": _q("frequency", req=True, phys=_POS, typ=(1e6, 500e6))},
        "微波控制線：AWG 與 IQ 混頻產生的驅動，在 qubit 上給出 Rabi 頻率 Ω(t)。",
        "Microwave control line: AWG and IQ mixing give a drive with Rabi frequency Ω(t) at the qubit.",
        ("Krantz2019",),
        ("No line dispersion or crosstalk.",),
        "qcsope_superconducting.models:ControlLine",
    ),
    _spec(
        "flux_line",
        (("out", "electrical_out"),),
        {"max_flux": _num(req=True, phys=(0.0, 1.0))},
        "磁通偏壓線：電流在 SQUID 迴路產生磁通 Φ/Φ0。",
        "Flux bias line: a current threads flux Φ/Φ0 through the SQUID loop.",
        ("Krantz2019",),
        ("Ideal step response (no pulse distortion).",),
        "qcsope_superconducting.models:FluxLine",
    ),
)

REFERENCES: dict[str, str] = {
    "Koch2007": "J. Koch et al., Phys. Rev. A 76, 042319 (2007)",
    "Krantz2019": "P. Krantz et al., Appl. Phys. Rev. 6, 021318 (2019)",
    "Yan2018": "F. Yan et al., Phys. Rev. Applied 10, 054062 (2018)",
    "Blais2004": "A. Blais et al., Phys. Rev. A 69, 062320 (2004)",
    "Motzoi2009": "F. Motzoi et al., Phys. Rev. Lett. 103, 110501 (2009)",
    "DiCarlo2009": "L. DiCarlo et al., Nature 460, 240 (2009)",
}


#: noise budget 誤差群組（spec §5.5、§17）：群組 → (元件型別, 參數, 理想值)；None = 控制系統所知的值 /
#: noise-budget error groups; None is the value the control system knows
#:
#: * ``energy_relaxation`` 也包含讀出期間的弛豫（由 T1 決定）/ includes the relaxation during readout (set by T1)
#: * ``readout_assignment``：探測光子數 → ∞，IQ 分布完全分開 / infinitely many probe photons: the IQ blobs
#:   separate completely
#: * ``uncalibrated_frequency``：抽樣的製程頻率偏差 / the sampled fabrication offset of the frequency
NOISE_GROUPS: dict[str, tuple[tuple[str, str, float | None], ...]] = {
    "superconducting:energy_relaxation": (("transmon", "t1", INF),),
    "superconducting:pure_dephasing": (("transmon", "t2", INF),),
    "superconducting:thermal_excitation": (("transmon", "effective_temperature", 0.0),),
    "superconducting:readout_assignment": (("readout_resonator", "readout_photons", INF),),
    "superconducting:uncalibrated_frequency": (("transmon", "max_frequency", None),),
}

#: 無法單獨理想化的誤差來源（列在 ``excluded``）/ error sources that cannot be idealized alone
NOISE_EXCLUSIONS: dict[str, tuple[str, str, str]] = {
    "superconducting:residual_coupling": (
        "tunable_coupler",
        "residual_coupling",
        "CZ 以已知的殘餘耦合校正，只在模擬中關掉它會使 CZ 失準；沒有補償的部分見 PIR 的 "
        "known_model_circuit_infidelity（COMP-W070），全部群組理想時仍在 / the CZ is calibrated with the known "
        "residual coupling, so turning it off in the simulation only would spoil the CZ; the uncompensated part "
        "is known_model_circuit_infidelity in the PIR (COMP-W070) and remains with all groups ideal",
    ),
}


def component_plugin() -> ComponentPlugin:
    """``qcsope.components`` entry point."""
    from qcsope_superconducting.models import MODELS

    return ComponentPlugin(SPECS, MODELS, EFFECTS, NAMESPACE, NOISE_GROUPS, NOISE_EXCLUSIONS)
