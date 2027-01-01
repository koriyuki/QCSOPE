"""裝置環境模型（spec §7.14、§7.16）：由 QHDL ``environment`` 區塊產生環境樣本。

Device environment model (spec §7.14, §7.16): environment samples from the QHDL ``environment`` block.

所有隨時間變化的環境量都是共享隨機過程（P10：錯誤不得預設獨立）：同一條軌跡同時作用在所有受影響
元件上，並依相關時間在時間上相關。T0 每個 shot batch 取軌跡在 batch 起始時刻的值；T1 以
:meth:`EnvironmentModel.stream` 每條軌跡推進一個 shot 的時間（§7.16 規則 3）。
Every time-varying quantity is a shared stochastic process (P10): one trajectory acts on every
affected component and is correlated in time. T0 takes the trajectory at each batch start; T1 steps
one shot per trajectory through :meth:`EnvironmentModel.stream` (§7.16 rule 3).

過程 / processes:

* ``chip_temperature``：OU（平均 = 設定值，σ = ``residual_std``，τ = ``correlation_time``）；同一晶片
  所有相移器共用 → 共模相位誤差 / OU shared by every shifter on the chip → common-mode phase errors.
  桌上型（B1）取室溫 / tabletop devices use the room temperature.
* ``air_temperature``：OU（σ = ``fluctuation_std``，τ = ``correlation_time``）。
* ``vibration_displacement``：頻帶 ``band`` 內 1/f PSD（``psd_model: one_over_f``）或頻帶白雜訊
  （``white``，以轉角 f_max 的 OU 近似）、rms = ``amplitude_rms``；``table`` 為 ``psd_table`` 的內插 PSD
  （單邊，m²/Hz），另給 ``amplitude_rms`` 時縮放到該 rms / ``table`` interpolates the one-sided PSD of
  ``psd_table`` and rescales it to ``amplitude_rms`` when that is given；同一光學桌所有自由空間／光纖元件共用
  （寫到 ``<元件>.vibration_displacement``）/ shared by every free-space / fiber part on the table.
* ``<qd>.tuning_offset``：Stark 調諧殘差（準靜態高斯）/ Stark-tuning residual (quasi-static);
* ``<qd>.frequency_offset``：頻譜擴散 OU；``<qd>.blink_state``：閃爍 telegraph；
  ``pump_power_factor``：``environment.pump_drift`` OU，所有量子點共用。

靜態量 / static quantities: ``air_pressure``、``co2_ppm``、``relative_humidity``（Ciddor 空氣折射率）、
``cryo_temperature``（T = 0 K + ε）、``<波片>.angle_error``（旋轉台 ``EnvironmentAction`` 的確定值 + 每次抽樣的重複性誤差，spec §6.5 規則 3）。

溫度的 σ、τ 與預設值由 :func:`qcsope.hardware.environment.temperature_drifts` 決定（§7.14 規則
1–4）；使用到的預設值記錄在 :attr:`EnvironmentModel.assumptions` 與 RunManifest
``environment_assumptions`` / σ, τ and defaults come from the hardware layer; defaults used are recorded.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from qcsope.errors import PhysicsError
from qcsope.hardware import RealizedDevice, ResolvedParam, RuntimeState
from qcsope.hardware.environment import (
    DEFAULT_CORRELATION_TIME_S,
    VIBRATION_BAND_HZ,
    environment_quantity,
    psd_integral,
    temperature_drifts,
    vibration_psd_table,
)
from qcsope.hardware.thermal import crosstalk_environment
from qcsope.physics.base import T_REF_K, EnvironmentAction, ParamMap, PhysicalComponent
from qcsope.physics.components.phase_shifter import drive_power, heater_from_params
from qcsope.physics.environment import (
    NOMINAL_ENVIRONMENT,
    EnvironmentProcess,
    EnvironmentSample,
    OneOverFProcess,
    OUProcess,
    StaticGaussianProcess,
    TabulatedPSDProcess,
    TelegraphProcess,
)
from qcsope.physics.models import (
    build_component,
    component_params,
    component_settings,
    source_wavelength,
)

__all__ = ["DEFAULT_CORRELATION_TIME_S", "EnvironmentModel", "EnvironmentStream", "with_crosstalk"]


#: 環境鍵 → QHDL ``environment`` 欄位 / environment key → QHDL field
_AIR_KEYS = {
    "air_pressure": "air.pressure",
    "co2_ppm": "air.co2_ppm",
    "relative_humidity": "air.humidity",
}


@dataclass(frozen=True, slots=True)
class EnvironmentModel:
    """準靜態環境模型 / quasi-static environment model.

    Attributes:
        means: 鍵 → 平均值 / key → mean.
        stds: 鍵 → 每次抽樣獨立的高斯標準差（QHDL 不產生；保留給明確宣告的 i.i.d. 模型）/ key →
            per-draw independent Gaussian std (never produced from QHDL; for declared i.i.d. models).
        stages: 波片 id → (旋轉台模型, 旋轉台參數, 波片 runtime 角度路徑)（spec §6.5 規則 3）/
            plate id → (stage model, stage parameters, plate runtime angle path).
        aliases: 與另一個鍵相同的鍵（桌上型的晶片溫度 = 室溫）/ keys equal to another key.
        processes: 共享隨機過程；鍵 = 過程名稱，``affects`` 為元件 / shared stochastic processes.
        assumptions: 使用的預設值（例如缺少的相關時間）/ defaults that were assumed.
    """

    means: Mapping[str, float]
    stds: Mapping[str, float] = field(default_factory=dict)
    stages: Mapping[str, tuple[PhysicalComponent, ParamMap, str]] = field(default_factory=dict)
    aliases: Mapping[str, str] = field(default_factory=dict)
    processes: tuple[EnvironmentProcess, ...] = ()
    assumptions: tuple[str, ...] = ()

    @classmethod
    def from_device(cls, rd: RealizedDevice) -> EnvironmentModel:
        """由裝置建立 / build from a device."""
        env = rd.device.raw.get("environment") or {}
        means: dict[str, float] = {}
        aliases: dict[str, str] = {}
        chip = environment_quantity(env, "chip_temperature")
        room = environment_quantity(env, "room_temperature")
        if chip is not None:
            means["chip_temperature"] = chip
        if room is not None:
            means["air_temperature"] = room
            if chip is None:  # 桌上型：元件在室溫 / tabletop: parts at room temperature
                aliases["chip_temperature"] = "air_temperature"
        for key, path in _AIR_KEYS.items():
            value = environment_quantity(env, path)
            if value is not None:
                means[key] = value
        if "chip_temperature" not in aliases:
            means.setdefault("chip_temperature", T_REF_K)
        stages: dict[str, tuple[PhysicalComponent, ParamMap, str]] = {}
        for sid in sorted(c for c, x in rd.device.components.items() if x.type == "rotation_stage"):
            stage = build_component(rd, sid)
            for plate in stage.carried:
                stages[plate] = (stage, stage.parameters(), f"{plate}.fast_axis_angle")
        means.update(_cryostat(rd, env))
        _apply_injections(rd, means, aliases)
        procs: list[EnvironmentProcess] = []
        for key, d in temperature_drifts(env).items():
            procs.append(
                OUProcess(
                    key,
                    _shifters(rd) if key == "chip_temperature" else ("*",),
                    means[key],
                    d.std_k,
                    d.correlation_time_s,
                )
            )
        vib = _vibration(rd, env, means)
        if vib is not None:
            procs.append(vib)
        procs.extend(_processes(rd, env))
        # 常數，名義環境也看得到 / a constant, seen by the nominal environment too
        for cid in _always_dark(rd):
            means[f"{cid}.blink_state"] = 0.0
        return cls(means, {}, stages, aliases, tuple(procs), rd.environment_assumptions())

    @property
    def stochastic(self) -> bool:
        """是否有任何隨機成分 / whether anything is random."""
        return bool(self.stds) or bool(self.stages) or bool(self.processes)

    def sample_processes(self, t_s: np.ndarray, rng: np.random.Generator) -> dict[str, np.ndarray]:
        """所有共享過程在時間點上的軌跡；每個過程一條由 ``rng`` 的 SeedSequence 衍生的串流（P7）。
        Trajectories of every shared process; one stream per process spawned from ``rng``'s
        SeedSequence (P7)."""
        children = rng.spawn(len(self.processes)) if self.processes else []
        return {
            proc.name: proc.sample_path(t_s, child)
            for proc, child in zip(self.processes, children, strict=True)
        }

    def std(self, key: str) -> float:
        """鍵的平穩標準差（OU 的 σ、1/f 與表列 PSD 的 rms；沒有隨機性時為 0）/ stationary std of a key."""
        for p in self.processes:
            if p.name == key:
                if isinstance(p, OUProcess | StaticGaussianProcess):
                    return p.std
                if isinstance(p, OneOverFProcess | TabulatedPSDProcess):
                    return p.rms
        return float(self.stds.get(key, 0.0))

    def stream(self, period_s: float) -> EnvironmentStream:
        """每次呼叫推進 ``period_s`` 的環境樣本串流（T1：每條軌跡一個樣本）/ a stream that advances
        ``period_s`` per draw (T1: one sample per trajectory)."""
        return EnvironmentStream(self, float(period_s))

    def nominal(self) -> EnvironmentSample:
        """設定值（控制系統所知；過程取平均值）/ set-points; processes at their means."""
        vals = dict(self.means)
        for k, src in self.aliases.items():
            vals[k] = vals[src]
        return EnvironmentSample.of(vals)

    def sample(
        self,
        rng: np.random.Generator,
        runtime: RuntimeState | None = None,
        processes: Mapping[str, float] | None = None,
    ) -> EnvironmentSample:
        """一次聯合抽樣；``processes`` 為共享過程在此時刻的值 / one joint draw.

        Args:
            rng: 亂數 / generator.
            runtime: runtime 狀態（旋轉台目標角）/ runtime state.
            processes: 共享過程在此時刻的值（由 :meth:`sample_processes` 取得）/ process values now.
        """
        vals = dict(self.means)
        if processes is None:
            # 未給時刻值：各過程取平穩分布的一個樣本 / no time given: one stationary draw per process
            children = rng.spawn(len(self.processes)) if self.processes else []
            processes = {p.name: p.value(p.initial(c)) for p, c in zip(self.processes, children, strict=True)}
        vals.update(dict(processes))
        for k in sorted(self.stds):
            vals[k] = vals[k] + float(rng.normal(0.0, self.stds[k]))
        for k, src in self.aliases.items():
            vals[k] = vals[src]
        _fan_out(vals, self.processes)
        for plate in sorted(self.stages):
            stage, params, path = self.stages[plate]
            target = runtime.get(path) if runtime is not None and runtime.has(path) else 0.0
            cmd = ResolvedParam(f"{stage.id}.position", target, None, "runtime", path)
            act = _environment_action(stage, {**params, "position": cmd})
            key = f"{plate}.angle_error"
            vals[key] = act.values[key] + float(rng.normal(0.0, act.spreads[key]))
        seed_key = tuple(int(x) for x in np.atleast_1d(rng.integers(0, 2**31, 1)))
        return EnvironmentSample.of(vals, seed_key)


def _vibration(
    rd: RealizedDevice, env: Mapping[str, Any], means: dict[str, float]
) -> EnvironmentProcess | None:
    """環境振動：同一光學桌所有自由空間／光纖元件共用一條光程位移過程（spec §7.14、§7.16）。
    Vibration: one path-displacement process shared by every free-space / fiber part on the table.

    Raises:
        PhysicsError: PHYS-E001，頻帶無效 / invalid band.
    """
    node = env.get("vibration")
    amp: float | None = None
    model = "one_over_f"
    table: tuple[tuple[float, float], ...] = ()
    f_lo, f_hi = VIBRATION_BAND_HZ
    if isinstance(node, Mapping) and node.get("enabled", True):
        amp = environment_quantity(env, "vibration.amplitude_rms")
        model = str(node.get("psd_model", "one_over_f"))
        f_lo = environment_quantity(env, "vibration.band.min") or f_lo
        f_hi = environment_quantity(env, "vibration.band.max") or f_hi
        if model == "table":
            table = vibration_psd_table(env)
            if amp is None:
                amp = math.sqrt(sum(psd_integral(table)))
    if "vibration_amplitude" in rd.environment_injections:
        amp = rd.environment_injections["vibration_amplitude"]
    ids = tuple(
        sorted(
            cid
            for cid, c in rd.device.components.items()
            if c.type in ("free_space_path", "fiber_delay_line")
        )
    )
    if not amp or not ids:
        return None
    if not 0.0 < f_lo < f_hi:
        raise PhysicsError(
            "PHYS-E001",
            f"振動頻帶無效：[{f_lo}, {f_hi}] Hz",
            f"invalid vibration band [{f_lo}, {f_hi}] Hz",
            "給 0 < band.min < band.max（environment.vibration.band，Hz）",
            "give 0 < band.min < band.max (environment.vibration.band, in Hz)",
        )
    for cid in ids:
        means[f"{cid}.vibration_displacement"] = 0.0
    if model == "table":
        scale = amp * amp / sum(psd_integral(table))
        return TabulatedPSDProcess("vibration_displacement", ids, tuple((f, s * scale) for f, s in table))
    if model == "white":
        # 頻帶白雜訊：以轉角 f_max 的 OU 近似（f_max 以下平坦）/ band-limited white noise as an OU
        # process with corner f_max (flat below f_max)
        return OUProcess("vibration_displacement", ids, 0.0, float(amp), 1.0 / (2.0 * math.pi * f_hi))
    return OneOverFProcess("vibration_displacement", ids, float(amp), f_lo, f_hi)


def _shifters(rd: RealizedDevice) -> tuple[str, ...]:
    """受晶片溫度影響的元件（熱光相移器、MZI、波導）/ parts affected by the chip temperature."""
    kinds = ("thermo_optic_phase_shifter", "mzi", "waveguide", "directional_coupler")
    return tuple(sorted(cid for cid, c in rd.device.components.items() if c.type in kinds)) or ("*",)


def _apply_injections(rd: RealizedDevice, means: dict[str, float], aliases: dict[str, str]) -> None:
    """實驗注入的環境值（spec §18）取代 QHDL 的設定值 / injected environment values (spec §18)."""
    inj = rd.environment_injections
    if "air_temperature" in inj:
        means["air_temperature"] = inj["air_temperature"]
    if "chip_temperature" in inj:
        aliases.pop("chip_temperature", None)
        means["chip_temperature"] = inj["chip_temperature"]
    if "cryo_temperature" in inj:
        means["cryo_temperature"] = inj["cryo_temperature"]


def _environment_action(model: PhysicalComponent, params: ParamMap) -> EnvironmentAction:
    act = model.derive_dynamics(params, NOMINAL_ENVIRONMENT, 0.0)
    if not isinstance(act, EnvironmentAction):
        raise PhysicsError(
            "PHYS-E002",
            f"{model.type_name} '{model.id}' 沒有回傳 EnvironmentAction（spec §6.5）",
            f"{model.type_name} '{model.id}' did not return an EnvironmentAction (spec §6.5)",
            "只影響環境的型別要由 derive_dynamics 回傳 EnvironmentAction(values, spreads, targets, …)；得到"
            f" {type(act).__name__}",
            "a type that acts only through the environment returns EnvironmentAction(values, spreads, "
            f"targets, ...) from derive_dynamics; got {type(act).__name__}",
        )
    return act


def _cryostat(rd: RealizedDevice, env: Mapping[str, Any]) -> dict[str, float]:
    """低溫平台模型的 ``EnvironmentAction``（spec §6.5 規則 2）；沒有該元件時用 ``environment.cryostat``。
    The cryostat-stage model's ``EnvironmentAction``; without that component, ``environment.cryostat``."""
    for cid in sorted(c for c, x in rd.device.components.items() if x.type == "cryostat_stage"):
        model = build_component(rd, cid)
        return dict(_environment_action(model, model.parameters()).values)
    eps = environment_quantity(env, "cryostat.epsilon")
    return {} if eps is None else {"cryo_temperature": 0.0 + eps}  # T = 0 K + ε（§7.13）


def _processes(rd: RealizedDevice, env: Mapping[str, Any]) -> tuple[EnvironmentProcess, ...]:
    procs: list[EnvironmentProcess] = []
    qds = sorted(cid for cid, c in rd.device.components.items() if c.type == "qd_single_photon_source")
    for cid in qds:
        sd = _param(rd, f"{cid}.spectral_diffusion_std")
        tau = _param(rd, f"{cid}.spectral_diffusion_correlation_time")
        if sd and tau:
            procs.append(OUProcess(f"{cid}.frequency_offset", (cid,), 0.0, sd, tau))
        # Stark 調諧後的殘差 Δω ~ N(0, σ_tune²)，每個量子點獨立（spec §7.10）/ the residual after Stark
        # tuning, independent per dot
        tune = _param(rd, f"{cid}.stark_tuning_residual")
        if tune:
            procs.append(StaticGaussianProcess(f"{cid}.tuning_offset", (cid,), 0.0, tune))
        k_on = _param(rd, f"{cid}.blinking.on_rate")
        k_off = _param(rd, f"{cid}.blinking.off_rate")
        if k_off and k_on:
            procs.append(TelegraphProcess(f"{cid}.blink_state", (cid,), k_on, k_off))
    sd, tau = (environment_quantity(env, f"pump_drift.{k}") for k in ("std", "correlation_time"))
    if qds and sd and tau:
        # 一條軌跡、多個鍵：以第一個量子點的鍵為名，其餘為別名 / one trajectory, aliased keys
        procs.append(OUProcess("pump_power_factor", tuple(qds), 1.0, sd, tau))
    return tuple(procs)


def _always_dark(rd: RealizedDevice) -> tuple[str, ...]:
    """會變暗（off_rate > 0）但不會再亮（on_rate = 0）的量子點；off_rate = 0 則永遠亮，與沒有閃爍相同。
    Dots that turn dark (off_rate > 0) and never on again (on_rate = 0); with off_rate = 0 a dot is always
    on, the same as without blinking."""
    return tuple(
        cid
        for cid, c in sorted(rd.device.components.items())
        if c.type == "qd_single_photon_source"
        and _param(rd, f"{cid}.blinking.on_rate") == 0.0
        and _param(rd, f"{cid}.blinking.off_rate")
    )


def _param(rd: RealizedDevice, path: str) -> float | None:
    try:
        return rd.resolve(path).value_si
    except Exception:
        return None


def _fan_out(vals: dict[str, float], processes: tuple[EnvironmentProcess, ...]) -> None:
    """共享過程的值寫到每個受影響元件的鍵 / write a shared process value to each affected key."""
    for proc in processes:
        if proc.name in ("pump_power_factor", "vibration_displacement") and proc.name in vals:
            for cid in proc.affects:
                vals[f"{cid}.{proc.name}"] = vals[proc.name]


class EnvironmentStream:
    """T1 的環境串流：每次 :meth:`draw` 把所有共享過程推進一個週期（§7.16 規則 3）。
    T1 environment stream: each :meth:`draw` steps every shared process by one period.

    同一個串流的連續樣本依各過程的相關時間而相關（溫度漂移在 shot 之間幾乎不變）。
    Successive draws are correlated through each process's correlation time.
    """

    def __init__(self, model: EnvironmentModel, period_s: float) -> None:
        self.model = model
        self.period_s = period_s
        self._state: list[np.ndarray] | None = None

    def draw(self, rng: np.random.Generator, runtime: RuntimeState | None = None) -> EnvironmentSample:
        procs = self.model.processes
        if self._state is None:
            self._state = [p.initial(rng) for p in procs]
        else:
            self._state = [p.advance(x, self.period_s, rng) for p, x in zip(procs, self._state, strict=True)]
        now = {p.name: p.value(x) for p, x in zip(procs, self._state, strict=True)}
        return self.model.sample(rng, runtime, now)


def _heater_power(rd: RealizedDevice, shifter: str, runtime: RuntimeState, wavelength_m: float) -> float:
    """相移器 ``元件[.相移器]`` 的加熱功率；以相位指令驅動的相移器由 P_π 換算 / the heater power of a shifter;
    for a shifter driven by a phase command it follows from P_π."""
    cid, _, name = shifter.partition(".")
    head = f"{name}." if name else ""
    params = component_params(rd, cid, runtime)

    def get(field_: str) -> float | None:
        p = params.get(f"{head}{field_}")
        return None if p is None else p.value_si

    power, target = get("power"), get("target" if name else "target_phase")
    if target is not None and not power and rd.device.components[cid].fidelity == "L0":
        power = None  # L0 的 0 W 視為沒有驅動（heater_phase）/ 0 W at L0 counts as undriven
    build = (
        f"control.{head}" if name else ""
    )  # MZI 的加熱器在 control.<相移器>. 下 / where an MZI declares its heaters
    heater = (
        heater_from_params(params, build, component_settings(rd, cid))
        if power is None and target is not None and f"{build}thermal_resistance" in params
        else None
    )
    return drive_power(heater, power, target, get("power_per_pi"), wavelength_m)


def with_crosstalk(
    rd: RealizedDevice, runtime: RuntimeState, env: EnvironmentSample, wavelength_m: float | None = None
) -> EnvironmentSample:
    """把熱串擾溫升（``thermal`` 區塊 × 加熱功率）加入環境樣本（spec §7.4、§7.16）/ add the thermal-
    crosstalk temperature rises (``thermal`` block × heater powers) to an environment sample.

    已有的 ``crosstalk_delta_T`` 鍵（例如測試直接給定）會與計算值相加。
    Existing ``crosstalk_delta_T`` keys (e.g. given directly by a test) are added to.

    Args:
        wavelength_m: 換算相位指令為功率的波長（預設光源的）/ the wavelength at which phase commands become
            powers (default: the source's).
    """
    links = rd.crosstalk_links()
    if not links:
        return env
    lam = source_wavelength(rd) if wavelength_m is None else wavelength_m
    powers = {h: _heater_power(rd, h, runtime, lam) for h in {ln.heater for ln in links}}
    vals = dict(env.values)
    for key, dt in crosstalk_environment(links, powers).items():
        base = vals.get(key)
        vals[key] = (base + dt) if base is not None else np.array([dt])
    return EnvironmentSample(vals, env.seed_key)
