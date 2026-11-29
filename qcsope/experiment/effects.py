"""§18 的效果表：每個效果對應到哪些元件型別的哪個物理參數（spec §18）。

The §18 effect table: which physical parameter of which component types each effect changes.

效果值以「效果空間」表示（例如 ``photon_bandwidth`` 是頻寬 Hz），再編碼成元件參數（量子點的
輻射壽命 τ = 1/(2π Δν)）。``mode`` 的 set / add / scale 都在效果空間進行。
Effect values live in "effect space" (``photon_bandwidth`` is a bandwidth in Hz) and are encoded into
the component parameter (the QD radiative lifetime τ = 1/(2π Δν)); set / add / scale act in effect
space.

注入只修改 :class:`~qcsope.hardware.RealizedDevice` 的參數（``experiment`` 狀態層），絕不改動結果。
Injections only change parameters of the realized device (the ``experiment`` state layer), never
results.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from qcsope.errors import QCSOPEError
from qcsope.hardware import RealizedDevice
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.sources.qd import DEFAULT_PULSE_FWHM_S, DEFAULT_REEXCITATION

__all__ = [
    "EFFECTS",
    "ENVIRONMENT",
    "TEMPERATURE_KEYS",
    "Effect",
    "ExperimentError",
    "Target",
    "effect_names",
]

C_LIGHT = 299_792_458.0
#: 環境「元件」的名稱（``inject("environment", "vibration_amplitude", …)``）/ the environment pseudo-component.
ENVIRONMENT = "environment"
#: ``set_temperature(where=…)`` → 環境鍵 / environment key.
TEMPERATURE_KEYS: Mapping[str, str] = {
    "room": "air_temperature",
    "chip": "chip_temperature",
    "cryo_epsilon": "cryo_temperature",
}

Encoding = Literal[
    "identity", "temperature_offset", "bandwidth_to_lifetime", "time_to_length", "g2_to_reexcitation"
]


class ExperimentError(QCSOPEError):
    """EXP-E001…：實驗設定錯誤 / experiment configuration error."""


@dataclass(frozen=True, slots=True)
class Target:
    """一個效果在一種元件型別上的目標參數 / the target parameter of an effect on one component type.

    Attributes:
        component_type: 元件型別 / component type.
        param: 參數路徑（可穿透 template，例如 ``waveguide.loss``）/ parameter path.
        encoding: 效果值 → 參數值的轉換 / effect value → parameter value.
        default: 參數不存在時的效果值（例如未校正的角度偏移 = 0）/ effect value when the parameter is
            absent.
    """

    component_type: str
    param: str
    encoding: Encoding = "identity"
    default: float | None = None


@dataclass(frozen=True, slots=True)
class Effect:
    """一個 §18 效果 / one §18 effect.

    Attributes:
        name: 效果名稱 / effect name.
        dimension: 效果值的維度（``inject`` 的 ``unit`` 以此解析）/ dimension of the effect value.
        targets: 可作用的元件型別與參數 / component types and parameters.
        description_zh / description_en: 對應的物理參數 / the physical parameter affected.
        environment_key: 環境效果的鍵（作用在 ``"environment"``）/ key of an environment effect.
    """

    name: str
    dimension: str
    targets: tuple[Target, ...]
    description_zh: str
    description_en: str
    environment_key: str | None = None

    def target_for(self, component_type: str) -> Target | None:
        return next((t for t in self.targets if t.component_type == component_type), None)

    # -- effect space ↔ parameter space --------------------------------------------------------------
    def current(self, rd: RealizedDevice, base: RealizedDevice, cid: str) -> float:
        """目標目前的效果值 / the target's current effect value.

        Raises:
            ExperimentError: EXP-E002，參數不存在且沒有預設值 / parameter absent without a default.
        """
        t = self._target(rd, cid)
        p = _value(rd, f"{cid}.{t.param}")
        if t.encoding == "temperature_offset":
            chip = _chip_temperature(rd)
            return (p if p is not None else chip) - chip
        if t.encoding == "time_to_length":
            p0 = _value(base, f"{cid}.{t.param}")
            return 0.0 if p is None or p0 is None else (p - p0) / C_LIGHT
        if t.encoding == "g2_to_reexcitation":
            c_re = DEFAULT_REEXCITATION if p is None else p
            return c_re * _pulse_over_lifetime(rd, cid)
        if p is None:
            if t.default is None:
                raise ExperimentError(
                    "EXP-E002",
                    f"{cid} 沒有參數 {t.param}，效果 {self.name} 無法求得目前值",
                    f"{cid} has no parameter {t.param}; cannot read the current value of {self.name}",
                    "以 mode='set' 指定絕對值，或在 QHDL 中提供此參數",
                    "use mode='set' or give the parameter in the QHDL file",
                )
            return t.default
        if t.encoding == "bandwidth_to_lifetime":
            return 1.0 / (2.0 * math.pi * p)
        return p

    def encode(self, rd: RealizedDevice, base: RealizedDevice, cid: str, x: float) -> float:
        """效果值 → 參數 SI 值 / effect value → SI parameter value.

        Raises:
            ExperimentError: EXP-E003，值不合物理（例如頻寬 ≤ 0）/ unphysical value.
        """
        t = self._target(rd, cid)
        if t.encoding == "temperature_offset":
            return _chip_temperature(rd) + x
        if t.encoding == "bandwidth_to_lifetime":
            if x <= 0.0:
                raise ExperimentError(
                    "EXP-E003",
                    f"{self.name} 的頻寬必須為正（得到 {x}）",
                    f"the bandwidth of {self.name} must be positive (got {x})",
                )
            return 1.0 / (2.0 * math.pi * x)
        if t.encoding == "time_to_length":
            p0 = _value(base, f"{cid}.{t.param}")
            if p0 is None:
                raise ExperimentError("EXP-E002", f"{cid} 沒有 {t.param}", f"{cid} has no {t.param}")
            return p0 + C_LIGHT * x
        if t.encoding == "g2_to_reexcitation":
            if x < 0.0:
                raise ExperimentError("EXP-E003", "g2 不得為負", "g2 must be non-negative")
            return x / _pulse_over_lifetime(rd, cid)
        return x

    def _target(self, rd: RealizedDevice, cid: str) -> Target:
        ctype = rd.device.components[cid].type
        t = self.target_for(ctype)
        if t is None:
            raise ExperimentError(
                "EXP-E001",
                f"效果 {self.name} 不作用在 {ctype}（{cid}）",
                f"effect {self.name} does not apply to {ctype} ({cid})",
                f"可用型別：{', '.join(x.component_type for x in self.targets)}",
                f"types: {', '.join(x.component_type for x in self.targets)}",
            )
        return t


def _value(rd: RealizedDevice, path: str) -> float | None:
    try:
        return float(rd.resolve(path).value_si)
    except Exception:
        return None


def _pulse_over_lifetime(rd: RealizedDevice, cid: str) -> float:
    """L1 量子點 g2 = c_re · t_p / τ 中的 t_p / τ / the t_p / τ of the L1 QD g2."""
    t_p = _value(rd, f"{cid}.excitation.pulse_fwhm") or DEFAULT_PULSE_FWHM_S
    tau = _value(rd, f"{cid}.radiative_lifetime")
    if not tau:
        raise ExperimentError("EXP-E002", f"{cid} 沒有輻射壽命", f"{cid} has no radiative lifetime")
    return t_p / tau


def _chip_temperature(rd: RealizedDevice) -> float:
    return float(EnvironmentModel.from_device(rd).nominal().scalar("chip_temperature", 293.15))


def _e(name: str, dim: str, zh: str, en: str, *targets: Target, env: str | None = None) -> Effect:
    return Effect(name, dim, tuple(targets), zh, en, env)


_DET = ("snspd", "spad")
EFFECTS: Mapping[str, Effect] = {
    e.name: e
    for e in (
        _e(
            "angular_misalignment",
            "angle",
            "波片快軸角度偏移 θ_offset",
            "waveplate fast-axis offset θ_offset",
            Target("half_wave_plate", "angle_offset", default=0.0),
            Target("quarter_wave_plate", "angle_offset", default=0.0),
        ),
        _e(
            "phase_drift",
            "temperature",
            "熱光相移器的局部溫升 ΔT（Δφ = dφ/dT · ΔT）",
            "local temperature rise ΔT of a thermo-optic shifter (Δφ = dφ/dT · ΔT)",
            Target("thermo_optic_phase_shifter", "temperature", "temperature_offset"),
            Target("mzi", "temperature", "temperature_offset"),
        ),
        _e(
            "coupler_split_error",
            "length",
            "定向耦合器 gap（MZI：耦合器 gap 偏差）",
            "directional-coupler gap (MZI: coupler gap deviation)",
            Target("directional_coupler", "gap"),
            Target("mzi", "coupler_gap_deviation", default=0.0),
        ),
        _e(
            "waveguide_loss",
            "attenuation",
            "晶片波導傳播損耗 α",
            "on-chip waveguide propagation loss α",
            Target("waveguide", "loss", default=0.0),
            Target("mzi", "waveguide.loss", default=0.0),
        ),
        _e(
            "absorption",
            "attenuation",
            "材料吸收係數（加入波導／光纖的衰減 α）",
            "material absorption coefficient (added to the waveguide / fiber attenuation α)",
            Target("waveguide", "loss", default=0.0),
            Target("fiber_delay_line", "loss", default=0.0),
        ),
        _e(
            "source_efficiency",
            "dimensionless",
            "量子點光纖耦合效率 η_fiber",
            "QD fiber-coupling efficiency η_fiber",
            Target("qd_single_photon_source", "fiber_coupling_efficiency", default=1.0),
        ),
        _e(
            "source_g2",
            "dimensionless",
            "g2(0)：L1 的再激發係數 c_re（g2 = c_re · t_p / τ；脈寬是 runtime 控制量，不注入）",
            "g2(0) via the L1 re-excitation coefficient c_re (g2 = c_re · t_p / τ; the pulse width is a "
            "runtime control and is not injected)",
            Target("qd_single_photon_source", "reexcitation_coefficient", "g2_to_reexcitation"),
        ),
        _e(
            "source_dephasing",
            "rate",
            "純去相位率 γ*",
            "pure dephasing rate γ*",
            Target("qd_single_photon_source", "pure_dephasing_rate_0K", default=0.0),
        ),
        _e(
            "spectral_mismatch",
            "frequency",
            "量子點中心頻率偏移",
            "QD centre-frequency offset",
            Target("qd_single_photon_source", "center_frequency_offset", default=0.0),
        ),
        _e(
            "photon_bandwidth",
            "frequency",
            "波包頻寬（量子點：τ = 1/(2πΔν)；SPDC：濾波頻寬）",
            "wavepacket bandwidth (QD: τ = 1/(2πΔν); SPDC: filter bandwidth)",
            Target("qd_single_photon_source", "radiative_lifetime", "bandwidth_to_lifetime"),
            Target("spdc_source", "filter_bandwidth"),
        ),
        _e(
            "timing_offset",
            "time",
            "光子到達時間差（自由空間光程 L + c·Δt）",
            "photon arrival-time offset (free-space path L + c·Δt)",
            Target("free_space_path", "length", "time_to_length"),
        ),
        _e(
            "detector_efficiency",
            "dimensionless",
            "探測器系統效率 η",
            "detector system efficiency η",
            *(Target(t, "system_efficiency") for t in _DET),
        ),
        _e(
            "dark_count",
            "rate",
            "暗計數率",
            "dark-count rate",
            *(Target(t, "dark_count_rate", default=0.0) for t in _DET),
        ),
        _e(
            "dead_time",
            "time",
            "死時間（SNSPD：reset time）",
            "dead time (SNSPD: reset time)",
            Target("snspd", "reset_time", default=0.0),
            Target("spad", "dead_time", default=0.0),
        ),
        _e(
            "jitter",
            "time",
            "時間抖動 FWHM",
            "timing-jitter FWHM",
            *(Target(t, "timing_jitter_fwhm", default=0.0) for t in _DET),
        ),
        _e(
            "switch_extinction",
            "decibel",
            "EO 開關消光比（耦合器失衡）",
            "EO-switch extinction ratio (coupler imbalance)",
            Target("eo_switch", "extinction_ratio"),
        ),
        _e(
            "delay_line_loss",
            "attenuation",
            "光纖延遲線衰減 α",
            "fiber delay-line attenuation α",
            Target("fiber_delay_line", "loss", default=0.0),
        ),
        _e(
            "decoder_latency",
            "time",
            "解碼器固定延遲（I/O + 管線）",
            "decoder fixed latency (I/O + pipeline)",
            Target("fpga_controller", "io_latency", default=30e-9),
        ),
        _e(
            "vibration_amplitude",
            "length",
            "環境振動 rms 光程位移",
            "environment vibration rms path displacement",
            env="vibration_amplitude",
        ),
    )
}


def effect_names() -> tuple[str, ...]:
    """§18 的全部效果 / all §18 effects."""
    return tuple(EFFECTS)
