"""裝置環境模型（spec §7.14、§7.16 的 CP3 子集）：由 QHDL ``environment`` 區塊產生環境樣本。

Device environment model (CP3 subset of spec §7.14, §7.16): environment samples from the QHDL
``environment`` block.

CP3 把環境視為「準靜態」：每一批 shot 共用一次抽樣（溫度殘差、旋轉台重複性誤差），批與批之間獨立。
隨時間相關的隨機過程（OU、1/f）於 CP8 加入。
CP3 treats the environment as quasi-static: each batch of shots shares one draw (temperature
residual, rotation-stage repeatability error), independent between batches. Time-correlated
processes (OU, 1/f) arrive in CP8.

產生的鍵 / keys produced:

* ``chip_temperature``：晶片溫度 N(設定值, residual_std)；桌上型（B1）取室溫 / chip temperature;
  tabletop (B1) uses the room temperature.
* ``air_temperature``、``air_pressure``、``co2_ppm``：自由空間 / free space.
* ``<波片>.angle_error``：``mount`` 旋轉台的量化 + 重複性誤差 / mount quantization + repeatability.
* ``cryo_temperature``：T = 0 K + ε，取自 ``cryostat_stage`` 元件或 ``environment.cryostat.epsilon``
  （spec §7.13）/ from the cryostat stage.

CP4 加入共享隨機過程（spec §7.16）：每個 batch 在其起始時間 t_b 取同一條軌跡的值，
所以批與批之間依過程的相關時間而相關，且同一過程同時作用在所有受影響元件上。
CP4 adds shared stochastic processes: each batch takes the value of one shared trajectory at its
start time t_b, so batches are correlated through the process correlation time.

* ``<qd>.frequency_offset``：頻譜擴散 OU（``spectral_diffusion_std`` + ``spectral_diffusion_correlation_time``）
* ``<qd>.blink_state``：閃爍 telegraph（``blinking.on_rate`` / ``blinking.off_rate``）
* ``<qd>.pump_power_factor``：``environment.pump_drift {std, correlation_time}``，所有量子點共用一條 /
  one trajectory shared by every QD on the pump.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from qcsope.hardware import RealizedDevice, RuntimeState
from qcsope.physics.base import T_REF_K
from qcsope.physics.components.waveplate import RotationStage
from qcsope.physics.environment import (
    CryostatStage,
    EnvironmentProcess,
    EnvironmentSample,
    OUProcess,
    TelegraphProcess,
)
from qcsope.units import parse_quantity

__all__ = ["EnvironmentModel"]


def _q(node: Any, dim: str) -> float | None:
    if node is None:
        return None
    try:
        return parse_quantity(node, dim)
    except Exception:
        return None


@dataclass(frozen=True, slots=True)
class EnvironmentModel:
    """準靜態環境模型 / quasi-static environment model.

    Attributes:
        means: 鍵 → 平均值 / key → mean.
        stds: 鍵 → 標準差（高斯）/ key → Gaussian standard deviation.
        stages: 波片 id → (旋轉台模型, runtime 角度路徑) / plate id → (stage, runtime angle path).
        aliases: 與另一個鍵相同的鍵（桌上型的晶片溫度 = 室溫）/ keys equal to another key.
        processes: 共享隨機過程；鍵 = 過程名稱，``affects`` 為元件 / shared stochastic processes.
    """

    means: Mapping[str, float]
    stds: Mapping[str, float] = field(default_factory=dict)
    stages: Mapping[str, tuple[RotationStage, str]] = field(default_factory=dict)
    aliases: Mapping[str, str] = field(default_factory=dict)
    processes: tuple[EnvironmentProcess, ...] = ()

    @classmethod
    def from_device(cls, rd: RealizedDevice) -> EnvironmentModel:
        """由裝置建立 / build from a device."""
        env = rd.device.raw.get("environment") or {}
        means: dict[str, float] = {}
        stds: dict[str, float] = {}
        aliases: dict[str, str] = {}
        chip = env.get("chip_temperature")
        room = env.get("room_temperature")
        if isinstance(chip, Mapping):
            t = _q(chip, "temperature")
            if t is not None:
                means["chip_temperature"] = t
                sd = _q(chip.get("residual_std"), "temperature")
                if sd:
                    stds["chip_temperature"] = sd
        if isinstance(room, Mapping):
            t = _q(room, "temperature")
            if t is not None:
                means["air_temperature"] = t
                sd = _q(room.get("fluctuation_std"), "temperature")
                if sd:
                    stds["air_temperature"] = sd
                if "chip_temperature" not in means:  # 桌上型：元件在室溫 / tabletop: parts at room T
                    aliases["chip_temperature"] = "air_temperature"
        air = env.get("air")
        if isinstance(air, Mapping):
            p = _q(air.get("pressure"), "pressure")
            if p is not None:
                means["air_pressure"] = p
            if isinstance(air.get("co2_ppm"), int | float):
                means["co2_ppm"] = float(air["co2_ppm"])
        if "chip_temperature" not in aliases:
            means.setdefault("chip_temperature", T_REF_K)
        stages: dict[str, tuple[RotationStage, str]] = {}
        for cid, comp in rd.device.components.items():
            fv = comp.layer("design").get("mount")
            if fv is None or fv.text is None or fv.text not in rd.device.components:
                continue
            sigma = _param(rd, f"{fv.text}.repeatability_sigma")
            res = _param(rd, f"{fv.text}.resolution")
            stages[cid] = (RotationStage(sigma or 0.0, res or 0.0), f"{cid}.fast_axis_angle")
        cryo = _cryostat(rd, env)
        if cryo is not None:
            means["cryo_temperature"] = cryo.temperature_k
        _vibration(rd, env, means, stds)
        _apply_injections(rd, means, aliases)
        return cls(means, stds, stages, aliases, _processes(rd, env))

    @property
    def stochastic(self) -> bool:
        """是否有任何隨機成分 / whether anything is random."""
        return bool(self.stds) or bool(self.stages) or bool(self.processes)

    def sample_processes(self, t_s: np.ndarray, rng: np.random.Generator) -> dict[str, np.ndarray]:
        """所有共享過程在時間點上的軌跡 / trajectories of every shared process on the times."""
        out: dict[str, np.ndarray] = {}
        for k, proc in enumerate(self.processes):
            out[proc.name] = proc.sample_path(t_s, np.random.default_rng(int(rng.integers(0, 2**62)) + k))
        return out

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
        vals.update(dict(processes or {}))
        for k in sorted(self.stds):
            vals[k] = vals[k] + float(rng.normal(0.0, self.stds[k]))
        for k, src in self.aliases.items():
            vals[k] = vals[src]
        _fan_out(vals, self.processes)
        for plate in sorted(self.stages):
            stage, path = self.stages[plate]
            target = runtime.get(path) if runtime is not None and runtime.has(path) else 0.0
            vals[f"{plate}.angle_error"] = stage.sample_error(rng, target)
        seed_key = tuple(int(x) for x in np.atleast_1d(rng.integers(0, 2**31, 1)))
        return EnvironmentSample.of(vals, seed_key)


def _vibration(
    rd: RealizedDevice, env: Mapping[str, Any], means: dict[str, float], stds: dict[str, float]
) -> None:
    """環境振動：每個自由空間／光纖元件一個光程位移 N(0, A_rms²)（準靜態，每批一次）。
    Environment vibration: one path-length displacement N(0, A_rms²) per free-space / fiber part."""
    node = env.get("vibration")
    amp: float | None = None
    if isinstance(node, Mapping) and node.get("enabled", True):
        amp = _q(node.get("amplitude_rms"), "length")
    if "vibration_amplitude" in rd.environment_injections:
        amp = rd.environment_injections["vibration_amplitude"]
    if not amp:
        return
    for cid, comp in rd.device.components.items():
        if comp.type in ("free_space_path", "fiber_delay_line"):
            means[f"{cid}.vibration_displacement"] = 0.0
            stds[f"{cid}.vibration_displacement"] = float(amp)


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


def _cryostat(rd: RealizedDevice, env: Mapping[str, Any]) -> CryostatStage | None:
    for cid, comp in rd.device.components.items():
        if comp.type == "cryostat_stage":
            eps = _param(rd, f"{cid}.epsilon")
            if eps is not None:
                return CryostatStage(eps)
    node = env.get("cryostat")
    if isinstance(node, Mapping):
        eps = _q(node.get("epsilon"), "temperature")
        if eps is not None:
            return CryostatStage(eps)
    return None


def _processes(rd: RealizedDevice, env: Mapping[str, Any]) -> tuple[EnvironmentProcess, ...]:
    procs: list[EnvironmentProcess] = []
    qds = sorted(cid for cid, c in rd.device.components.items() if c.type == "qd_single_photon_source")
    for cid in qds:
        sd = _param(rd, f"{cid}.spectral_diffusion_std")
        tau = _param(rd, f"{cid}.spectral_diffusion_correlation_time")
        if sd and tau:
            procs.append(OUProcess(f"{cid}.frequency_offset", (cid,), 0.0, sd, tau))
        k_on = _param(rd, f"{cid}.blinking.on_rate")
        k_off = _param(rd, f"{cid}.blinking.off_rate")
        if k_off and k_on:
            procs.append(TelegraphProcess(f"{cid}.blink_state", (cid,), k_on, k_off))
    drift = env.get("pump_drift")
    if isinstance(drift, Mapping) and qds:
        sd = float(drift.get("std", 0.0))
        tau = _q(drift.get("correlation_time"), "time")
        if sd > 0 and tau:
            # 一條軌跡、多個鍵：以第一個量子點的鍵為名，其餘為別名 / one trajectory, aliased keys
            procs.append(OUProcess("pump_power_factor", tuple(qds), 1.0, sd, tau))
    return tuple(procs)


def _param(rd: RealizedDevice, path: str) -> float | None:
    try:
        return rd.resolve(path).value_si
    except Exception:
        return None


def _fan_out(vals: dict[str, float], processes: tuple[EnvironmentProcess, ...]) -> None:
    """共享過程的值寫到每個受影響元件的鍵 / write a shared process value to each affected key."""
    for proc in processes:
        if proc.name == "pump_power_factor" and proc.name in vals:
            for cid in proc.affects:
                vals[f"{cid}.pump_power_factor"] = vals[proc.name]
