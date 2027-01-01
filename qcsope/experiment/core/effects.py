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
from dataclasses import dataclass, field
from typing import Literal

from qcsope.errors import QCSOPEError
from qcsope.hardware import RealizedDevice
from qcsope.hardware.s_parameters import replaced_by_file
from qcsope.physics.base import ClassicalTiming, ModeTransfer, overrides_model
from qcsope.physics.components.phase_shifter import heater_from_params
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.models import build_component, component_params, present_value
from qcsope.physics.sources.qd import DEFAULT_PULSE_FWHM_S, DEFAULT_REEXCITATION, QuantumDotSource
from qcsope.qec.latency import DecoderLatencyModel

__all__ = [
    "EFFECTS",
    "ENVIRONMENT",
    "TEMPERATURE_KEYS",
    "Effect",
    "ExperimentError",
    "Target",
    "effect_names",
]

#: 環境「元件」的名稱（``inject("environment", "vibration_amplitude", …)``）/ the environment pseudo-component.
ENVIRONMENT = "environment"
#: ``set_temperature(where=…)`` → 環境鍵 / environment key.
TEMPERATURE_KEYS: Mapping[str, str] = {
    "room": "air_temperature",
    "chip": "chip_temperature",
    "cryo_epsilon": "cryo_temperature",
}

Encoding = Literal[
    "identity",
    "temperature_offset",
    "phase_to_temperature",
    "bandwidth_to_lifetime",
    "time_to_length",
    "g2_to_reexcitation",
    "g2_to_pulse_width",
    "latency_to_clock",
]
#: L2 量子點脈寬反解的搜尋範圍 = L2 適用範圍（spec §7.10）/ pulse-width search range = L2 validity domain.
PULSE_FWHM_RANGE_S = (0.1e-12, 50e-12)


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
        levels: 模型含此效果的精度層級（必填）；在其他層級注入會拋出 EXP-E001 而非靜默無效 / fidelity
            levels whose model contains the effect (required). Injecting at another level raises EXP-E001
            instead of silently doing nothing.
        shadowed_by: 這些參數全部已校正（或由 runtime 給定）時，模型不讀 ``param``，注入會拋出 EXP-E004 /
            when all of these are calibrated (or given by the runtime layer) the model does not read
            ``param`` any more, and injecting raises EXP-E004.
    """

    component_type: str
    param: str
    encoding: Encoding = "identity"
    default: float | None = None
    levels: tuple[str, ...] = field(kw_only=True)
    shadowed_by: tuple[str, ...] = ()

    def applies_at(self, fidelity: str) -> bool:
        return fidelity in self.levels


@dataclass(frozen=True, slots=True)
class Effect:
    """一個 §18 效果 / one §18 effect.

    Attributes:
        name: 效果名稱 / effect name.
        dimension: 效果值的維度（``inject`` 的 ``unit`` 以此解析）/ dimension of the effect value.
        targets: 可作用的元件型別與參數 / component types and parameters.
        description_zh / description_en: 對應的物理參數 / the physical parameter affected.
        environment_key: 環境效果的鍵（作用在 ``"environment"``）/ key of an environment effect.
        limits: 效果值的範圍（含端點）；元件參數自己的範圍由 QHDL schema 檢查 / inclusive range of the
            effect value; the component parameter's own range is checked against the QHDL schema.
    """

    name: str
    dimension: str
    targets: tuple[Target, ...]
    description_zh: str
    description_en: str
    environment_key: str | None = None
    limits: tuple[float, float] = (-math.inf, math.inf)

    def target_for(self, component_type: str, fidelity: str | None = None) -> Target | None:
        """型別（與精度層級）對應的目標 / the target for a type (and fidelity level)."""
        return next(
            (
                t
                for t in self.targets
                if t.component_type == component_type and (fidelity is None or t.applies_at(fidelity))
            ),
            None,
        )

    def check(self, cid: str, x: float) -> None:
        """效果值本身的物理範圍（``limits``；不得為 NaN 或無限大，∞ dB 的理想消光除外）/ the physical range of
        the effect value itself (``limits``; never NaN, nor infinite except ∞ dB, perfect extinction).

        Raises:
            ExperimentError: EXP-E003，值不合物理 / unphysical value.
        """
        lo, hi = self.limits
        if lo <= x <= hi and (math.isfinite(x) or self.dimension == "decibel"):
            return
        zh, en = (
            ("是有限值", "finite") if math.isinf(lo) else (f"是 ≥ {lo:g} 的有限值", f"finite and ≥ {lo:g}")
        )
        if math.isfinite(hi):
            zh, en = f"在 [{lo:g}, {hi:g}] 內", f"in [{lo:g}, {hi:g}]"
        raise ExperimentError(
            "EXP-E003",
            f"{cid} 的 {self.name} 必須{zh}（得到 {x:g}）",
            f"{self.name} of {cid} must be {en} (got {x:g})",
            f"使全部注入合成後的 {self.name} 落在此範圍：mode='add' 與 'scale' 由目前值算起，mode='set' 直接"
            "給定結果",
            f"keep {self.name} in this range after all injections: mode='add' and 'scale' start from the "
            "present value, mode='set' gives the result itself",
        )

    def check_measured(self, rd: RealizedDevice, cid: str) -> None:
        """量測值取代了效果的參數時拒絕，不靜默無效 / refuse when a measured value replaces the effect's
        parameter instead of silently doing nothing.

        Raises:
            ExperimentError: EXP-E004.
        """
        t = self._target(rd, cid)
        comp = rd.device.components[cid]
        if replaced_by_file(comp, rd.device.templates, t.param):
            raise ExperimentError(
                "EXP-E004",
                f"{cid} 由 S 參數檔描述，檔案取代了 {t.param}；注入 {self.name} 不會有任何物理作用",
                f"{cid} is described by an S-parameter file, which replaces {t.param}; injecting {self.name} would "
                "have no physical effect",
                "改在由參數描述的元件上注入；要改變檔案的損耗，覆寫 s_parameter_loss_scale，波導也可以注入 "
                "waveguide_loss",
                "inject on a part described by its parameters; to change the loss of the file, override "
                "s_parameter_loss_scale, and a waveguide also accepts waveguide_loss",
            )
        params = component_params(rd, cid) if t.shadowed_by else {}
        if not t.shadowed_by or not all(p in params and overrides_model(params[p]) for p in t.shadowed_by):
            return
        measured = ", ".join(t.shadowed_by)
        raise ExperimentError(
            "EXP-E004",
            f"{cid} 使用量測到的 {measured}，模型不再讀 {t.param}；注入 {self.name} 不會有任何物理作用",
            f"{cid} uses the measured {measured} and its model no longer reads {t.param}; injecting "
            f"{self.name} would have no physical effect",
            "在沒有這些校正值的裝置上注入",
            "inject on a device without these calibrated values",
        )

    # -- effect space ↔ parameter space --------------------------------------------------------------
    def current(self, rd: RealizedDevice, base: RealizedDevice, cid: str) -> float:
        """目標目前的效果值 / the target's current effect value.

        Raises:
            ExperimentError: EXP-E002，參數不存在且沒有預設值 / parameter absent without a default.
        """
        t = self._target(rd, cid)
        p = present_value(rd, cid, t.param)
        if t.encoding == "temperature_offset":
            chip = _chip_temperature(rd)
            return (p if p is not None else chip) - chip
        if t.encoding == "phase_to_temperature":
            chip = _chip_temperature(rd)
            return ((p if p is not None else chip) - chip) * _phase_per_kelvin(rd, cid)
        if t.encoding == "time_to_length":
            return _group_delay(rd, cid) - _group_delay(base, cid)
        if t.encoding == "g2_to_reexcitation":
            c_re = DEFAULT_REEXCITATION if p is None else p
            return c_re * _pulse_over_lifetime(rd, cid)
        if t.encoding == "g2_to_pulse_width":
            return _qd_g2(rd, cid, None)
        if t.encoding == "latency_to_clock":
            return _decoder_reference_latency(rd, cid)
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
                    "給大於 0 的頻寬，例如 value=0.5, unit='GHz'；零頻寬相當於無限長的壽命",
                    "give a bandwidth above 0, e.g. value=0.5, unit='GHz'; zero bandwidth would mean an "
                    "infinite lifetime",
                )
            return 1.0 / (2.0 * math.pi * x)
        if t.encoding == "phase_to_temperature":
            return _chip_temperature(rd) + x / _phase_per_kelvin(rd, cid)
        if t.encoding == "time_to_length":
            return _length_for_delay(rd, base, cid, t.param, x)
        if t.encoding == "g2_to_reexcitation":
            return x / _pulse_over_lifetime(rd, cid)
        if t.encoding == "g2_to_pulse_width":
            return _pulse_width_for_g2(rd, cid, x)
        if t.encoding == "latency_to_clock":
            return _clock_for_latency(rd, cid, x)
        return x

    def _target(self, rd: RealizedDevice, cid: str) -> Target:
        comp = rd.device.components[cid]
        ctype, level = comp.type, comp.fidelity
        t = self.target_for(ctype, level)
        if t is not None:
            return t
        typed = [x for x in self.targets if x.component_type == ctype]
        if typed:
            levels = sorted({lv for x in typed for lv in x.levels})
            raise ExperimentError(
                "EXP-E001",
                f"{cid}（{ctype}）的 {level} 模型不含效果 {self.name}；注入不會有任何物理作用",
                f"the {level} model of {cid} ({ctype}) does not contain {self.name}; the injection "
                "would have no physical effect",
                f"把 {cid} 的精度層級設為 {', '.join(levels)}",
                f"set the fidelity of {cid} to one of {', '.join(levels)}",
            )
        raise ExperimentError(
            "EXP-E001",
            f"效果 {self.name} 不作用在 {ctype}（{cid}）",
            f"effect {self.name} does not apply to {ctype} ({cid})",
            f"可用型別：{', '.join(x.component_type for x in self.targets)}",
            f"types: {', '.join(x.component_type for x in self.targets)}",
        )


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
        raise ExperimentError(
            "EXP-E002",
            f"{cid} 沒有輻射壽命",
            f"{cid} has no radiative lifetime",
            f"在 QHDL 的 {cid}.design 加上 radiative_lifetime，例如 {{value: 200, unit: ps}}",
            f"add radiative_lifetime to {cid}.design in the QHDL, e.g. {{value: 200, unit: ps}}",
        )
    return t_p / tau


_SOURCES = ("qd_single_photon_source", "spdc_source")
#: decoder_latency 的參考層：一個成長步、一個 cluster（MWPM：一個循序運算）/ reference decoding layer.
REFERENCE_LAYER = (1.0, 1.0, 1.0)


def _wavelength(rd: RealizedDevice) -> float:
    """裝置的工作波長：第一個光源的中心波長 / operating wavelength: the first source's centre."""
    from qcsope.compiler.compile import source_wavelength

    srcs = sorted(cid for cid, c in rd.device.components.items() if c.type in _SOURCES)
    if not srcs:
        raise ExperimentError(
            "EXP-E002",
            "裝置沒有光源，無法決定波長",
            "the device has no source to fix the wavelength",
            "在 QHDL 加入 qd_single_photon_source 或 spdc_source，或改用不需要波長的效果",
            "add a qd_single_photon_source or spdc_source to the QHDL, or inject an effect that needs no "
            "wavelength",
        )
    return float(source_wavelength(rd, srcs[0]))


def _phase_per_kelvin(rd: RealizedDevice, cid: str) -> float:
    """熱光相移器（MZI：內部相位）的 dφ/dT = 2π (dn/dT) L / λ / dφ/dT of the shifter (MZI: internal)."""
    model = build_component(rd, cid)
    params = component_params(rd, cid)
    prefix = "control.internal_phase." if rd.device.components[cid].type == "mzi" else ""
    if f"{prefix}thermal_resistance" not in params or f"{prefix}length" not in params:
        raise ExperimentError(
            "EXP-E002",
            f"{cid} 沒有熱光相移器模型（{prefix}length、{prefix}thermal_resistance），無法把 Δφ 換成 ΔT",
            f"{cid} has no heater model ({prefix}length, {prefix}thermal_resistance); cannot map Δφ to ΔT",
            f"在 {cid} 的相移器 template 加上缺少的參數，或改用 set_temperature(…, where='chip') 注入溫度變"
            "化",
            f"add the missing parameter to the shifter template of {cid}, or change the temperature with "
            "set_temperature(…, where='chip') instead",
        )
    k = heater_from_params(params, prefix, model.settings).phase_per_kelvin(_wavelength(rd))
    if k == 0.0:
        raise ExperimentError(
            "EXP-E003",
            f"{cid} 的 dφ/dT = 0",
            f"dφ/dT of {cid} is zero",
            f"把 {cid} 相移器 template 的 dn_dT 或 length 設為非零值；此時加熱不會改變相位",
            f"set dn_dT or length in the shifter template of {cid} to a value other than zero; heating "
            "changes no phase now",
        )
    return k


def _group_delay(rd: RealizedDevice, cid: str) -> float:
    """元件的群延遲（最長的輸出模式）/ the component's group delay (longest output mode)."""
    env = EnvironmentModel.from_device(rd).nominal()
    act = build_component(rd, cid).derive_dynamics(component_params(rd, cid), env, _wavelength(rd))
    assert isinstance(act, ModeTransfer)
    return max(act.group_delay_s, default=0.0)


def _length_for_delay(rd: RealizedDevice, base: RealizedDevice, cid: str, param: str, x: float) -> float:
    """群延遲 ∝ 長度：L' = L · (τ_base + Δt) / τ（n_g 不隨長度變）/ delay is proportional to length."""
    tau, length = _group_delay(rd, cid), _value(rd, f"{cid}.{param}")
    if length is None or tau <= 0.0:
        raise ExperimentError(
            "EXP-E002",
            f"{cid} 沒有群延遲或 {param}",
            f"{cid} has no group delay or {param}",
            f"在 QHDL 的 {cid}.design 加上大於 0 的 {param}，或把效果注入到有長度的 waveguide 或 "
            "free_space_path",
            f"add {param} above 0 to {cid}.design in the QHDL, or inject the effect into a waveguide or "
            "free_space_path that has a length",
        )
    target = _group_delay(base, cid) + x
    if target < 0.0:
        raise ExperimentError(
            "EXP-E003",
            f"{cid} 的延遲不得為負（{target:.3e} s）",
            f"the delay of {cid} cannot be negative ({target:.3e} s)",
            f"給不小於 {-_group_delay(base, cid):.3g} s 的延遲變化；元件的群延遲只有這麼長",
            f"give a delay change of at least {-_group_delay(base, cid):.3g} s; the part has no more group "
            "delay than that",
        )
    return length * target / tau


def _qd_g2(rd: RealizedDevice, cid: str, pulse_fwhm_s: float | None) -> float:
    model = build_component(rd, cid)
    assert isinstance(model, QuantumDotSource)
    env = EnvironmentModel.from_device(rd).nominal()
    return model.intrinsic_g2(component_params(rd, cid), env, pulse_fwhm_s=pulse_fwhm_s)


def _pulse_width_for_g2(rd: RealizedDevice, cid: str, g2: float) -> float:
    """L2：反解主方程式 g2(t_p) = g2 得到脈寬（g2 隨 t_p 單調上升）/ invert the master-equation g2."""
    from scipy.optimize import brentq

    lo, hi = PULSE_FWHM_RANGE_S
    g_lo, g_hi = _qd_g2(rd, cid, lo), _qd_g2(rd, cid, hi)
    if not g_lo <= g2 <= g_hi:
        raise ExperimentError(
            "EXP-E003",
            f"{cid} 的 L2 模型在脈寬 {lo * 1e12:g}–{hi * 1e12:g} ps 內只能得到 g2 ∈ [{g_lo:.3g}, {g_hi:.3g}]"
            f"（要求 {g2:.3g}）",
            f"the L2 model of {cid} reaches only g2 ∈ [{g_lo:.3g}, {g_hi:.3g}] for pulse widths "
            f"{lo * 1e12:g}–{hi * 1e12:g} ps (asked {g2:.3g})",
            f"給 {g_lo:.3g} 與 {g_hi:.3g} 之間的 g2，或把 {cid} 的 fidelity 改為 L1（由 "
            "reexcitation_coefficient 直接設定 g2）",
            f"give a g2 between {g_lo:.3g} and {g_hi:.3g}, or set the fidelity of {cid} to L1, where "
            "reexcitation_coefficient sets g2 directly",
        )
    if g2 == g_lo:
        return lo
    if g2 == g_hi:
        return hi
    ln_t = brentq(lambda u: _qd_g2(rd, cid, math.exp(u)) - g2, math.log(lo), math.log(hi), xtol=1e-9)
    return math.exp(float(ln_t))


def _decoder_model(rd: RealizedDevice, cid: str) -> DecoderLatencyModel:
    act = build_component(rd, cid).derive_dynamics(component_params(rd, cid), EnvironmentSample(), 0.0)
    assert isinstance(act, ClassicalTiming)
    dflt = DecoderLatencyModel()
    c0, c1, c2 = (
        d if math.isnan(v) else v for v, d in zip(act.cycles, (dflt.c0, dflt.c1, dflt.c2), strict=True)
    )
    return DecoderLatencyModel(act.latency_s, act.clock_hz, c0, c1, c2, act.algorithm)


def _decoder_reference_latency(rd: RealizedDevice, cid: str) -> float:
    """t_ref = t_fixed + n_cycles(參考層) / f_clk / decoder latency of the reference layer."""
    return _decoder_model(rd, cid).t_decode(*REFERENCE_LAYER)


def _clock_for_latency(rd: RealizedDevice, cid: str, x: float) -> float:
    """保留固定延遲，以 f_clk = n_cycles / (t − t_fixed) 達成參考層延遲 t / solve f_clk for latency t."""
    m = _decoder_model(rd, cid)
    if x <= m.t_fixed_s:
        raise ExperimentError(
            "EXP-E003",
            f"{cid} 的解碼延遲 {x:.3e} s 不大於固定延遲 {m.t_fixed_s:.3e} s，時脈無法達成",
            f"decoder latency {x:.3e} s of {cid} does not exceed its fixed latency {m.t_fixed_s:.3e} s",
            f"給大於 {m.t_fixed_s:.3g} s 的延遲，或先降低 {cid} 的 latency（固定延遲）",
            f"give a latency above {m.t_fixed_s:.3g} s, or lower latency (the fixed part) of {cid} first",
        )
    return m.cycles(*REFERENCE_LAYER) / (x - m.t_fixed_s)


def _chip_temperature(rd: RealizedDevice) -> float:
    return float(EnvironmentModel.from_device(rd).nominal().scalar("chip_temperature", 293.15))


def _e(
    name: str,
    dim: str,
    zh: str,
    en: str,
    *targets: Target,
    env: str | None = None,
    limits: tuple[float, float] = (-math.inf, math.inf),
) -> Effect:
    return Effect(name, dim, tuple(targets), zh, en, env, limits)


_DET = ("snspd", "spad")
#: 每個目標都列出含此效果的層級；L0 元件是理想規格，通常什麼都不含（測試逐一比對元件模型）/ every target
#: lists the levels that contain the effect; an L0 part is the ideal specification and mostly contains none
#: (a test compares every entry with the component models)
_L12 = ("L1", "L2")
_L123 = ("L1", "L2", "L3")
EFFECTS: Mapping[str, Effect] = {
    e.name: e
    for e in (
        _e(
            "angular_misalignment",
            "angle",
            "波片快軸角度偏移 θ_offset",
            "waveplate fast-axis offset θ_offset",
            Target("half_wave_plate", "angle_offset", default=0.0, levels=_L12),
            Target("quarter_wave_plate", "angle_offset", default=0.0, levels=_L12),
        ),
        _e(
            "phase_drift",
            "angle",
            "熱光相移器的相位漂移 Δφ，以等效局部溫升 ΔT = Δφ / (dφ/dT) 注入（dφ/dT = 2π (dn/dT) L / λ；"
            "MZI 為內部相移器，溫升同時作用於兩個相移器）；只有含 temperature_drift 的 L2/L3 模型",
            "thermo-optic phase drift Δφ, injected as the equivalent local temperature rise "
            "ΔT = Δφ / (dφ/dT) (dφ/dT = 2π (dn/dT) L / λ; for an MZI, of the internal shifter, the rise "
            "acting on both shifters); only the L2/L3 models that contain temperature_drift",
            Target("thermo_optic_phase_shifter", "temperature", "phase_to_temperature", levels=("L2",)),
            Target("mzi", "temperature", "phase_to_temperature", levels=("L2", "L3")),
        ),
        _e(
            "coupler_split_error",
            "length",
            "定向耦合器 gap（MZI：耦合器 gap 偏差）",
            "directional-coupler gap (MZI: coupler gap deviation)",
            Target("directional_coupler", "gap", levels=_L123, shadowed_by=("coupling_angle",)),
            Target(
                "mzi",
                "coupler_gap_deviation",
                default=0.0,
                levels=_L123,
                shadowed_by=("coupler_a.coupling_angle", "coupler_b.coupling_angle"),
            ),
        ),
        _e(
            "waveguide_loss",
            "attenuation",
            "晶片波導傳播損耗 α",
            "on-chip waveguide propagation loss α",
            Target("waveguide", "loss", default=0.0, levels=_L123),
            Target("mzi", "waveguide.loss", default=0.0, levels=_L123),
        ),
        _e(
            "absorption",
            "attenuation",
            "材料吸收係數 α_abs（獨立參數 ``absorption``；總衰減 α = loss + absorption）",
            "material absorption coefficient α_abs (its own ``absorption`` parameter; total "
            "attenuation α = loss + absorption)",
            Target("waveguide", "absorption", default=0.0, levels=_L123),
            Target("mzi", "waveguide.absorption", default=0.0, levels=_L123),
            Target("fiber_delay_line", "absorption", default=0.0, levels=_L12),
        ),
        _e(
            "source_efficiency",
            "dimensionless",
            "量子點光纖耦合效率 η_fiber",
            "QD fiber-coupling efficiency η_fiber",
            Target("qd_single_photon_source", "fiber_coupling_efficiency", default=1.0, levels=_L12),
        ),
        _e(
            "source_g2",
            "dimensionless",
            "量子點本身的 g2(0)（不含雷射洩漏）：L1 經再激發係數 c_re（g2 = c_re · t_p / τ）；"
            "L2 經脈寬 t_p（反解脈衝主方程式的 g2(t_p)）",
            "the QD's own g2(0) (without laser leakage): at L1 through the re-excitation coefficient "
            "c_re (g2 = c_re · t_p / τ); at L2 through the pulse width t_p (inverting the pulsed "
            "master-equation g2(t_p))",
            Target(
                "qd_single_photon_source", "reexcitation_coefficient", "g2_to_reexcitation", levels=("L1",)
            ),
            Target("qd_single_photon_source", "excitation.pulse_fwhm", "g2_to_pulse_width", levels=("L2",)),
            limits=(0.0, 1.0),  # 模型把 g2 截在 1：更大的值會靜默無效 / the model caps g2 at 1
        ),
        _e(
            "source_dephasing",
            "rate",
            "純去相位率 γ*",
            "pure dephasing rate γ*",
            Target("qd_single_photon_source", "pure_dephasing_rate_0K", default=0.0, levels=_L12),
        ),
        _e(
            "spectral_mismatch",
            "frequency",
            "量子點中心頻率偏移",
            "QD centre-frequency offset",
            Target("qd_single_photon_source", "center_frequency_offset", default=0.0, levels=_L12),
        ),
        _e(
            "photon_bandwidth",
            "frequency",
            "波包頻寬（量子點：τ = 1/(2πΔν)；SPDC：濾波頻寬）",
            "wavepacket bandwidth (QD: τ = 1/(2πΔν); SPDC: filter bandwidth)",
            Target("qd_single_photon_source", "radiative_lifetime", "bandwidth_to_lifetime", levels=_L12),
            Target("spdc_source", "filter_bandwidth", levels=("L0", "L1", "L2")),
        ),
        _e(
            "timing_offset",
            "time",
            "光子到達時間差：改變光程長度使群延遲 τ_g = n_g L / c 增加 Δt（自由空間或晶片波導）",
            "photon arrival-time offset: the path length changes so that the group delay "
            "τ_g = n_g L / c grows by Δt (free space or on-chip waveguide)",
            Target("free_space_path", "length", "time_to_length", levels=("L0", "L1", "L2")),
            Target("waveguide", "length", "time_to_length", levels=_L123),
        ),
        _e(
            "detector_efficiency",
            "dimensionless",
            "探測器系統效率 η",
            "detector system efficiency η",
            *(Target(t, "system_efficiency", levels=_L12) for t in _DET),
        ),
        _e(
            "dark_count",
            "rate",
            "暗計數率",
            "dark-count rate",
            *(Target(t, "dark_count_rate", default=0.0, levels=_L12) for t in _DET),
        ),
        _e(
            "dead_time",
            "time",
            "死時間（SNSPD：reset time）；只有含探測器記憶的 L2 模型",
            "dead time (SNSPD: reset time); only the L2 models, which contain detector memory",
            Target("snspd", "reset_time", default=0.0, levels=("L2",)),
            Target("spad", "dead_time", default=0.0, levels=("L2",)),
        ),
        _e(
            "jitter",
            "time",
            "時間抖動 FWHM",
            "timing-jitter FWHM",
            *(Target(t, "timing_jitter_fwhm", default=0.0, levels=_L12) for t in _DET),
        ),
        _e(
            "switch_extinction",
            "decibel",
            "EO 開關消光比（耦合器失衡）",
            "EO-switch extinction ratio (coupler imbalance)",
            Target("eo_switch", "extinction_ratio", levels=_L12),
        ),
        _e(
            "delay_line_loss",
            "attenuation",
            "光纖延遲線衰減 α",
            "fiber delay-line attenuation α",
            Target("fiber_delay_line", "loss", default=0.0, levels=_L12),
        ),
        _e(
            "decoder_latency",
            "time",
            "解碼延遲：專用解碼器以時脈 f_clk 達成參考層延遲 t_fixed + n_cycles(1 成長步, 1 cluster) / "
            "f_clk（週期係數 c0–c2 取自 QHDL）；在 FPGA 上解碼時為 I/O 固定延遲",
            "decoder latency: a dedicated decoder reaches the reference-layer latency t_fixed + "
            "n_cycles(1 growth step, 1 cluster) / f_clk through its clock f_clk (cycle coefficients "
            "c0–c2 from the QHDL); when decoding runs on the FPGA, its fixed I/O latency",
            Target("realtime_decoder", "clock_frequency", "latency_to_clock", levels=("L1",)),
            Target("fpga_controller", "io_latency", default=30e-9, levels=("L1",)),
        ),
        _e(
            "vibration_amplitude",
            "length",
            "環境振動 rms 光程位移",
            "environment vibration rms path displacement",
            env="vibration_amplitude",
            limits=(0.0, math.inf),
        ),
    )
}


def effect_names() -> tuple[str, ...]:
    """§18 的全部效果 / all §18 effects."""
    return tuple(EFFECTS)
