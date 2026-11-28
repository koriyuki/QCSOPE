"""以模擬裝置實作驅動介面的實驗室（spec §12.4）/ a lab that implements the driver interfaces on a simulated device.

``SimulatedLab`` 把一個 ``RealizedDevice`` 當成「真實的機器」：驅動呼叫寫入控制量，
``TimingController.trigger`` 以 T0 引擎（與 ``VirtualBackend`` 相同的執行器）產生偵測事件。
實驗室有自己的時鐘：shot、加熱器穩定、旋轉台移動、``wait`` 都讓時間前進。
``SimulatedLab`` treats one ``RealizedDevice`` as "the real machine": driver calls write control
values and ``TimingController.trigger`` produces detection events with the T0 executor (the same one
``VirtualBackend`` uses). The lab keeps its own clock: shots, heater settling, mount moves and
``wait`` all advance it.

只有 PIR 的「時序」部分（觸發光源、偵測視窗）由序列器執行；靜態控制量只來自驅動呼叫，
因此 ``RealBackend`` 把 PIR 轉成驅動呼叫的那一層也被測到。
Only the timing part of a PIR (source triggers, detection windows) is executed by the sequencer;
static controls come exclusively from driver calls, so ``RealBackend``'s PIR-to-driver translation is
exercised too.

``MockLab``（:mod:`qcsope.backends.mocklab`）在此之上加入隱藏的製程抽樣、校正偏移與漂移。
``MockLab`` (:mod:`qcsope.backends.mocklab`) adds hidden fabrication draws, offsets and drift.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace

import numpy as np
from numpy.typing import NDArray

from qcsope.backends.drivers import (
    DelayStageDriver,
    DriverSet,
    EODriver,
    FFRule,
    HeaterDriver,
    PhotonDetectorDriver,
    SourceTuningDriver,
    SwitchDriver,
    TimeTagStream,
    TimingController,
    WaveplateDriver,
)
from qcsope.backends.executor import ExecutionSettings, shot_period, simulate_events
from qcsope.compiler.pir import Instruction, PhysicalIR, StaticSetting
from qcsope.engines.t0.network import NetworkBuilder
from qcsope.errors import BackendError
from qcsope.hardware import RealizedDevice
from qcsope.physics.base import DetectorResponse
from qcsope.physics.env_model import EnvironmentModel
from qcsope.results.events import EventBatch
from qcsope.rng import make_generator

__all__ = ["SimulatedLab"]

Overrides = Mapping[str, Mapping[str, float]]

_HEATER_SETTLE_TAUS = 5.0  # 加熱器改變後等待 5 τ_th / wait 5 τ_th after a heater change


class SimulatedLab:
    """模擬的實驗室 / a simulated lab.

    Args:
        realized: 被當作真實機器的裝置實體 / the device instance acting as the real machine.
        seed: 實驗室亂數的根 seed / root seed of the lab's randomness.
        identity: ``identify()`` 回報的欄位 / fields reported by ``identify()``.
        overrides_at: 實驗室時間 → 參數覆蓋（隱藏漂移）/ lab time → parameter overrides (hidden drift).
        env_batches: 每次觸發的環境抽樣批數上限 / environment draws per trigger.
    """

    def __init__(
        self,
        realized: RealizedDevice,
        seed: int = 0,
        identity: Mapping[str, str] | None = None,
        overrides_at: Callable[[float], Overrides] | None = None,
        env_batches: int = 4,
    ) -> None:
        self._rd = realized
        self._seed = int(seed)
        self._identity = dict(identity or {"lab": "SimulatedLab", "twin_level": realized.twin_level})
        self._overrides_at = overrides_at
        self._env_batches = int(env_batches)
        self._clock_s = 0.0
        self._n_triggers = 0
        self._controls: dict[str, float] = {}
        self._switch: dict[str, tuple[NDArray[np.int64], NDArray[np.float64]]] = {}
        self._pir: PhysicalIR | None = None
        self._ready_at = 0.0
        self._recording = False
        self._t_start = 0.0
        self._active_s = 0.0
        self._events: list[EventBatch] = []
        self._free_counts: dict[str, int] = {}
        self._tau_heater = self._heater_time_constant()
        self._drivers = DriverSet(
            timing=_Timing(self),
            detectors=_Detectors(self),
            heater=_Heater(self),
            switch=_Switch(self),
            eo=_Voltage(self, "voltage", "eo_phase_modulator"),
            tuning=_Voltage(self, "stark_voltage", "qd_single_photon_source"),
            delay=_Delay(self),
            waveplates={
                cid: _Mount(self, cid)
                for cid, c in realized.device.components.items()
                if c.type in ("half_wave_plate", "quarter_wave_plate")
            },
        )

    # -- public ------------------------------------------------------------------------------------
    @property
    def drivers(self) -> DriverSet:
        """這個實驗室的驅動 / the lab's drivers."""
        return self._drivers

    @property
    def clock_s(self) -> float:
        """實驗室時鐘（s）/ lab clock."""
        return self._clock_s

    # -- internals used by the driver facades --------------------------------------------------------
    def _component(self, cid: str, types: Sequence[str] | None = None) -> str:
        comp = self._rd.device.components.get(cid)
        if comp is None or (types is not None and comp.type not in types):
            raise BackendError(
                "BACK-E004",
                f"實驗室沒有通道 '{cid}'" + (f"（需要 {', '.join(types)}）" if types else ""),
                f"the lab has no channel '{cid}'" + (f" (needs {', '.join(types)})" if types else ""),
            )
        return cid

    def _heater_time_constant(self) -> float:
        for cid, comp in self._rd.device.components.items():
            if comp.type == "mzi":
                try:
                    return self._rd.resolve(f"{cid}.control.internal_phase.time_constant").value_si
                except Exception:
                    continue
        return 10e-6

    def _set(self, path: str, value: float) -> None:
        self._controls[path] = float(value)

    def _get(self, path: str) -> float:
        if path in self._controls:
            return self._controls[path]
        rt = self._rd.device.runtime_state()
        return rt.get(path) if rt.has(path) else 0.0

    def _advance(self, seconds: float) -> None:
        self._clock_s += max(float(seconds), 0.0)

    def _effective_pir(self) -> PhysicalIR:
        if self._pir is None:
            raise BackendError(
                "BACK-E005",
                "序列器尚未設定序列",
                "the sequencer has no sequence",
                "先呼叫 configure_sequence(pir)",
                "call configure_sequence(pir) first",
            )
        settings = tuple(
            StaticSetting(path.split(".", 1)[0], path.split(".", 1)[1], value, "")
            for path, value in sorted(self._controls.items())
        )
        instr = [i for i in self._pir.instructions if i.op != "set_switch"]
        for ch, (slots, states) in sorted(self._switch.items()):
            instr.extend(
                Instruction(int(s), 0.0, "set_switch", ch, float(v))
                for s, v in zip(slots, states, strict=True)
            )
        return replace(self._pir, static_settings=settings, instructions=tuple(instr))

    def _trigger(self, n_shots: int) -> None:
        if n_shots <= 0:
            raise BackendError("BACK-E003", "shot 數必須為正", "the shot count must be positive")
        if self._clock_s < self._ready_at:
            self._clock_s = self._ready_at  # 序列器等待致動器穩定 / sequencer waits for actuators
        pir = self._effective_pir()
        overrides = self._overrides_at(self._clock_s) if self._overrides_at is not None else {}
        opts = ExecutionSettings(overrides=overrides, env_batches=self._env_batches)
        seed = int(make_generator(self._seed, (7, self._n_triggers)).integers(0, 2**62))
        self._n_triggers += 1
        events, _, _, _ = simulate_events(self._rd, pir, n_shots, seed, opts)
        duration = n_shots * shot_period(pir)
        if self._recording:
            self._events.append(events)
            self._active_s += duration
        self._advance(duration)

    def _dark_rates(self) -> dict[str, float]:
        env = EnvironmentModel.from_device(self._rd).nominal()
        nb = NetworkBuilder(self._rd, self._rd.device.runtime_state(), env, 925e-9)
        out = {}
        for cid in nb.detectors():
            resp = nb.action(cid)
            assert isinstance(resp, DetectorResponse)
            out[cid] = resp.dark_count_rate_hz
        return out

    def _stop(self) -> None:
        if not self._recording:
            return
        idle = max(self._clock_s - self._t_start - self._active_s, 0.0)
        if idle > 0:
            rng = make_generator(self._seed, (8, self._n_triggers, int(self._clock_s * 1e3)))
            for d, rate in self._dark_rates().items():
                k = int(rng.poisson(rate * idle))
                if k:
                    self._free_counts[d] = self._free_counts.get(d, 0) + k
        self._recording = False

    def _counts(self) -> dict[str, int]:
        out = dict(self._free_counts)
        for ev in self._events:
            for j, d in enumerate(ev.detector_table):
                out[d] = out.get(d, 0) + int(np.count_nonzero(ev.detector == j))
        return dict(sorted(out.items()))

    def _stream(self) -> TimeTagStream:
        if not self._events:
            return EventBatch(
                np.zeros(0, np.int64),
                np.zeros(0, np.int32),
                np.zeros(0),
                np.zeros(0, np.int8),
                (),
                0,
                self._pir.slot_s if self._pir is not None else 12.5e-9,
            )
        return EventBatch.concatenate(self._events)


# ------------------------------------------------------------------------------------- facades
class _Facade:
    __slots__ = ("_lab",)

    def __init__(self, lab: SimulatedLab) -> None:
        self._lab = lab


class _Timing(_Facade, TimingController):
    __slots__ = ()

    def configure_sequence(self, pir: PhysicalIR) -> None:
        self._lab._pir = pir

    def load_feedforward(self, rules: Sequence[FFRule]) -> None:
        if rules:
            raise BackendError(
                "BACK-E004",
                "MockLab 尚不支援 feed-forward（CP10）",
                "feed-forward is not supported yet (CP10)",
            )

    def trigger(self, n_shots: int = 1) -> None:
        self._lab._trigger(int(n_shots))

    def synchronize(self) -> None:
        self._lab._clock_s = max(self._lab._clock_s, self._lab._ready_at)

    def wait(self, seconds: float) -> None:
        self._lab._advance(seconds)

    def identify(self) -> Mapping[str, str]:
        return dict(self._lab._identity)


class _Detectors(_Facade, PhotonDetectorDriver):
    __slots__ = ()

    def start(self) -> None:
        lab = self._lab
        lab._recording = True
        lab._t_start = lab._clock_s
        lab._active_s = 0.0
        lab._events = []
        lab._free_counts = {}

    def stop(self) -> None:
        self._lab._stop()

    def get_counts(self) -> Mapping[str, int]:
        return self._lab._counts()

    def get_timestamps(self) -> TimeTagStream:
        return self._lab._stream()


class _Heater(_Facade, HeaterDriver):
    __slots__ = ()

    def connect(self, address: str) -> None:
        del address

    def _path(self, channel: str) -> str:
        cid, _, shifter = channel.partition(".")
        comp = self._lab._rd.device.components.get(cid)
        if comp is None or (comp.type == "mzi" and shifter not in ("internal_phase", "external_phase")):
            raise BackendError("BACK-E004", f"沒有加熱器通道 '{channel}'", f"no heater channel '{channel}'")
        if comp.type not in ("mzi", "thermo_optic_phase_shifter"):
            raise BackendError("BACK-E004", f"'{cid}' 沒有加熱器", f"'{cid}' has no heater")
        return f"{channel}.power" if shifter else f"{cid}.power"

    def set_power(self, channel: str, watts: float) -> None:
        if watts < 0 or not math.isfinite(watts):
            raise BackendError(
                "BACK-E003", f"加熱功率必須 ≥ 0（{watts}）", f"heater power must be ≥ 0 ({watts})"
            )
        path = self._path(channel)
        lab = self._lab
        if lab._get(path) != watts:
            lab._ready_at = max(lab._ready_at, lab._clock_s + _HEATER_SETTLE_TAUS * lab._tau_heater)
        lab._set(path, watts)

    def get_power(self, channel: str) -> float:
        return self._lab._get(self._path(channel))


class _Switch(_Facade, SwitchDriver):
    __slots__ = ()

    def load_sequence(self, channel: str, slots: NDArray[np.int64], states: NDArray[np.float64]) -> None:
        self._lab._component(channel, ("active_demux", "eo_switch"))
        self._lab._switch[channel] = (np.asarray(slots, dtype=np.int64), np.asarray(states, dtype=float))


class _Voltage(_Facade, EODriver, SourceTuningDriver):
    __slots__ = ("_field", "_type")

    def __init__(self, lab: SimulatedLab, field_: str, type_: str) -> None:
        super().__init__(lab)
        self._field = field_
        self._type = type_

    def set_voltage(self, channel: str, volts: float) -> None:
        self._lab._component(channel, (self._type,))
        self._lab._set(f"{channel}.{self._field}", volts)

    def get_voltage(self, channel: str) -> float:
        self._lab._component(channel, (self._type,))
        return self._lab._get(f"{channel}.{self._field}")


class _Delay(_Facade, DelayStageDriver):
    __slots__ = ()

    def set_position(self, channel: str, meters: float) -> None:
        self._lab._component(channel, ("free_space_path",))
        self._lab._set(f"{channel}.delay_stage", meters)

    def get_position(self, channel: str) -> float:
        self._lab._component(channel, ("free_space_path",))
        return self._lab._get(f"{channel}.delay_stage")


class _Mount(_Facade, WaveplateDriver):
    __slots__ = ("_plate", "_target")

    def __init__(self, lab: SimulatedLab, plate: str) -> None:
        super().__init__(lab)
        self._plate = plate
        self._target: float | None = None

    def connect(self, port: str) -> None:
        del port

    def _speed(self) -> float:
        comp = self._lab._rd.device.components[self._plate]
        mount = comp.layer("design").get("mount")
        if mount is not None and mount.text:
            try:
                return self._lab._rd.resolve(f"{mount.text}.speed").value_si
            except Exception:
                return math.inf
        return math.inf

    def set_angle(self, rad: float) -> None:
        self.move_to(rad)
        self.wait_until_ready(math.inf)

    def get_angle(self) -> float:
        return self._lab._get(f"{self._plate}.fast_axis_angle")

    def move_to(self, rad: float) -> None:
        self._target = float(rad)

    def wait_until_ready(self, timeout_s: float) -> None:
        if self._target is None:
            return
        lab = self._lab
        dt = abs(self._target - self.get_angle()) / self._speed()
        if dt > timeout_s:
            raise BackendError("BACK-E006", "旋轉台逾時", "rotation mount timed out")
        lab._advance(dt)
        lab._set(f"{self._plate}.fast_axis_angle", self._target)
        self._target = None
