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

FBQC 序列（PIR ``metadata["route"] == "fbqc"``）以 T1 軌跡引擎在這台機器上執行：PIR 的 ``layout``
是設定所隱含的光路（模組副本與 fusion 網路）；量測的 EO 角度只在載入對應的 feed-forward 規則時隨
signal 調整，否則停在規則的基底角。每個量測在其時間於 ``_d0``/``_d1`` 點擊，fusion 分類器的位元以
``fusion:<signal>`` 通道輸出；中止的 shot 沒有點擊。量測的 MZI/EO 設定由實驗室已知的模型合成（同控制
系統），尚不讀取驅動寫入的值。
FBQC sequences (PIR ``metadata["route"] == "fbqc"``) run on this machine with the T1 trajectory
engine: the PIR's ``layout`` is the network its settings imply (module copies and the fusion network);
a measurement's EO angle follows the signals only when its feed-forward rule is loaded, otherwise it
stays at the rule's base angle. Each measurement clicks ``_d0``/``_d1`` at its time, fusion
classifiers report bits on ``fusion:<signal>`` channels, and aborted shots have no clicks. Measurement
MZI/EO settings are synthesized from the lab's known model (as the control system does); values
written through the drivers are not read yet.

``MockLab``（:mod:`qcsope.backends.mocklab`）在此之上加入隱藏的製程抽樣、校正偏移與漂移。
``MockLab`` (:mod:`qcsope.backends.mocklab`) adds hidden fabrication draws, offsets and drift.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any

import numpy as np
from numpy.typing import NDArray

from qcsope.backends.base import checked_count, checked_seed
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
from qcsope.errors import BackendError, choices
from qcsope.hardware import RealizedDevice
from qcsope.physics.base import DetectorPOVM
from qcsope.physics.components.phase_shifter import first_order_response
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.models import source_wavelength
from qcsope.results.decode import FUSION_CHANNEL
from qcsope.results.events import CAUSE_UNKNOWN, EventBatch
from qcsope.rng import make_generator

__all__ = ["SimulatedLab"]

Overrides = Mapping[str, Mapping[str, float]]

#: 沒有 time_constant 參數時的 τ_th（與 HeaterModel 相同）/ τ_th when no parameter is given
_DEFAULT_TAU_S = 10e-6
_HEATER_SETTLE_TAUS = 5.0  # 加熱器改變後等待 5 τ_th / wait 5 τ_th after a heater change
#: 有加熱器的元件型別 / the component types that have a heater
_HEATED = ("mzi", "thermo_optic_phase_shifter")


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
        self._seed = checked_seed(seed)
        self._identity = dict(identity or {"lab": "SimulatedLab", "twin_level": realized.twin_level})
        self._overrides_at = overrides_at
        self._env_batches = checked_count("env_batches", env_batches)
        self._clock_s = 0.0
        self._n_triggers = 0
        self._controls: dict[str, float] = {}
        #: 加熱器功率的一階響應：路徑 → (起始功率, 目標功率, 設定時刻, τ) / first-order heater steps
        self._heater_steps: dict[str, tuple[float, float, float, float]] = {}
        self._switch: dict[str, tuple[NDArray[np.int64], NDArray[np.float64]]] = {}
        self._pir: PhysicalIR | None = None
        self._ff_rules: dict[str, Mapping[str, Any]] = {}
        self._ready_at = 0.0
        self._recording = False
        self._t_start = 0.0
        self._active_s = 0.0
        self._events: list[EventBatch] = []
        self._free_counts: dict[str, int] = {}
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
    def _ids(self, near: str, types: Sequence[str] | None = None) -> str:
        """此裝置中這些型別的元件（修正建議用）/ the components of these types on this device, for fix hints."""
        found = self._rd.device.components.items()
        return choices((c for c, x in found if types is None or x.type in types), near)

    def _component(self, cid: str, types: Sequence[str] | None = None) -> str:
        comp = self._rd.device.components.get(cid)
        if comp is None or (types is not None and comp.type not in types):
            raise BackendError(
                "BACK-E004",
                f"實驗室沒有通道 '{cid}'" + (f"（需要 {', '.join(types)}）" if types else ""),
                f"the lab has no channel '{cid}'" + (f" (needs {', '.join(types)})" if types else ""),
                f"改用此裝置的元件：{self._ids(cid, types)}",
                f"use a component of this device: {self._ids(cid, types)}",
            )
        return cid

    def _heater_time_constant(self, path: str | None = None) -> float:
        """加熱器的熱時間常數 τ_th；``path`` 為 None 時取第一個 MZI 的 / thermal time constant.

        ``path`` 是控制路徑（``mzi.internal_phase.power`` 或 ``ps.power``）/ the control path.
        """
        if path is None:
            for cid, comp in self._rd.device.components.items():
                if comp.type == "mzi":
                    return self._heater_time_constant(f"{cid}.internal_phase.power")
            return _DEFAULT_TAU_S
        cid, _, rest = path.partition(".")
        shifter = rest.removesuffix(".power").removesuffix("power").rstrip(".")
        key = f"{cid}.control.{shifter}.time_constant" if shifter else f"{cid}.time_constant"
        try:
            return self._rd.resolve(key).value_si
        except Exception:
            return _DEFAULT_TAU_S

    def _effective_control(self, path: str, value: float) -> float:
        """加熱器功率依一階響應 1 − e^{−t/τ} 趨近目標（spec §7.4）/ heaters follow the first-order step."""
        step = self._heater_steps.get(path)
        if step is None:
            return value
        p_from, p_to, t_set, tau = step
        frac = float(first_order_response(self._clock_s - t_set, tau))
        return p_from + (p_to - p_from) * frac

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
            StaticSetting(
                path.split(".", 1)[0], path.split(".", 1)[1], self._effective_control(path, value), ""
            )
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
            raise BackendError(
                "BACK-E003",
                "shot 數必須為正",
                "the shot count must be positive",
                f"以 trigger(n_shots=1000) 之類的正整數觸發（得到 {n_shots}）",
                f"trigger with a positive integer such as trigger(n_shots=1000) (got {n_shots})",
            )
        if self._clock_s < self._ready_at:
            self._clock_s = self._ready_at  # 序列器等待致動器穩定 / sequencer waits for actuators
        pir = self._effective_pir()
        overrides = self._overrides_at(self._clock_s) if self._overrides_at is not None else {}
        opts = ExecutionSettings(overrides=overrides, env_batches=self._env_batches)
        seed = int(make_generator(self._seed, (7, self._n_triggers)).integers(0, 2**62))
        self._n_triggers += 1
        if pir.metadata.get("route") == "fbqc":
            events = self._fbqc_events(pir, n_shots, seed, overrides)
        else:
            events, _, _, _ = simulate_events(self._rd, pir, n_shots, seed, opts)
        duration = n_shots * shot_period(pir)
        if self._recording:
            self._events.append(events)
            self._active_s += duration
        self._advance(duration)

    def _fbqc_events(self, pir: PhysicalIR, n_shots: int, seed: int, overrides: Overrides) -> EventBatch:
        from qcsope.backends.fbqc import ERASURE_ABORTS, executable_pattern
        from qcsope.compiler.mbqc import MBQCProgram
        from qcsope.compiler.modules import ModuleInstruments
        from qcsope.compiler.pir import ASSEMBLY_HERALD
        from qcsope.engines.t1.engine import MeasStep, T1Engine

        prog = pir.layout
        if not isinstance(prog, MBQCProgram):
            raise BackendError(
                "BACK-E004",
                "這個 FBQC 序列沒有光路佈線（PIR.layout），實驗室無法執行",
                "this FBQC sequence carries no wiring (PIR.layout), so the lab cannot run it",
                "以 RealBackend.run(MBQCProgram) 載入",
                "load it with RealBackend.run(MBQCProgram)",
            )
        # 控制量由控制系統的模型反解（編譯時的模型），絕不用實驗室的真值——MockLab 的隱藏校正只存在於
        # 真值裡，未校正的控制系統不得看到它（spec §12.4）。Controls are inverted with the control
        # system's model (the one the program was compiled against), never the lab truth: MockLab's
        # hidden calibration lives only in the truth and an uncalibrated controller must not see it.
        known = prog.model if prog.model is not None else self._rd.device.realize(0).known()
        mi = ModuleInstruments(self._rd, known=known, overrides=overrides)
        exe, _ = executable_pattern(prog, self._rd, mi)
        # 量測 signal → 其 feed-forward 規則 / measurement signal → its feed-forward rule
        signal_of = {ms.id: ms.signal for ms in prog.network.measurements}
        rule_of = {signal_of[r.measurement]: r for r in prog.schedule.ff_rules}
        steps = []
        for s in exe.steps:
            r = rule_of.get(s.signal) if isinstance(s, MeasStep) else None
            if isinstance(s, MeasStep) and r is not None:
                logic = self._ff_rules.get(r.id)
                if logic is None:  # 未載入：EO 停在基底角 / not loaded: the EO stays at the base angle
                    s = replace(s, angle=r.base_angle, x_signals=(), c_terms=())
                else:
                    terms = tuple((int(c), float(th)) for c, th in logic.get("classical_terms") or ())
                    xs = tuple(str(x) for x in logic.get("x_signals") or ())
                    s = replace(s, angle=float(logic["base_angle"]), x_signals=xs, c_terms=terms)
            steps.append(s)
        exe = replace(exe, steps=tuple(steps))
        res = T1Engine(max_live=24, rng=make_generator(seed)).run_pattern(exe, int(n_shots), record=True)
        meas = json.loads(str(pir.metadata.get("measurements") or "[]"))
        msig = {str(m["signal"]) for m in meas}
        period = shot_period(pir)
        table: list[str] = []
        col: dict[str, int] = {}

        def chan(name: str) -> int:
            if name not in col:
                col[name] = len(table)
                table.append(name)
            return col[name]

        shots, dets, ts = [], [], []
        for i, rec in enumerate(res.records):
            if rec.frame is None:  # record=True 時一定有 / always present with record=True
                raise AssertionError("trajectory record without a frame / 軌跡紀錄缺少 frame")
            raw = rec.frame.raw
            for m in meas:
                d = str(m["detectors"][int(raw[str(m["signal"])])])
                shots.append(i)
                dets.append(chan(d))
                ts.append(i * period + float(m["t_s"]) + 0.5 * float(m.get("window_s") or 1e-9))
            for sig, v in sorted(raw.items()):
                if sig not in msig and v:
                    shots.append(i)
                    dets.append(chan(FUSION_CHANNEL + sig))
                    ts.append(i * period)
        # 組裝預告：存活的 shot 與 erasure 類中止（光子遺失，生成器確實預告了）有一次點擊；預告中止
        # （生成器或多工失敗）沒有點擊。中止的 shot 排在存活者之後，erasure 類在前。
        # Assembly herald: survivors and erasure-type aborts (photon loss after a successful herald)
        # click once; heralded aborts (generator or multiplexing failure) do not. Aborted shots come
        # after the survivors, erasure-type ones first.
        n_erased = sum(n for r, n in res.aborts.items() if r in ERASURE_ABORTS)
        h = chan(ASSEMBLY_HERALD)
        for i in range(len(res.records) + n_erased):
            shots.append(i)
            dets.append(h)
            ts.append(i * period)
        order = np.argsort(np.asarray(shots, dtype=np.int64), kind="stable")
        return EventBatch(
            np.asarray(shots, dtype=np.int64)[order],
            np.asarray(dets, dtype=np.int32)[order],
            np.asarray(ts, dtype=float)[order],
            np.full(len(shots), CAUSE_UNKNOWN, dtype=np.int8),
            tuple(table),
            int(n_shots),
            period,
        )

    def _dark_rates(self) -> dict[str, float]:
        # 與觸發的 shots 相同：實驗室時間的隱藏漂移 / as for the triggered shots: the hidden drift at lab time
        drift = self._overrides_at(self._clock_s) if self._overrides_at is not None else {}
        rd = self._rd.with_run_overrides(drift)
        env = EnvironmentModel.from_device(rd).nominal()
        nb = NetworkBuilder(rd, rd.device.runtime_state(), env, source_wavelength(rd))
        out = {}
        for cid in nb.detectors():
            resp = nb.action(cid)
            assert isinstance(resp, DetectorPOVM)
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
        # 驅動不得透露模擬的真值（spec §12.4、§13.1）/ the drivers must not reveal the simulation's truth
        return EventBatch.concatenate(self._events).measured()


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
        """載入 feed-forward 規則：``action`` 是規則 id，``condition`` 是 PIR 規則的 ``logic``（JSON）。
        Load feed-forward rules: ``action`` is the rule id, ``condition`` the PIR rule's ``logic`` (JSON).

        Raises:
            BackendError: BACK-E004，邏輯不是 ``parity_angle`` / the logic is not ``parity_angle``.
        """
        loaded: dict[str, Mapping[str, Any]] = {}
        for r in rules:
            logic = json.loads(r.condition)
            if not isinstance(logic, dict) or logic.get("kind") != "parity_angle":
                raise BackendError(
                    "BACK-E004",
                    f"feed-forward 規則 {r.action} 的邏輯不受支援（需要 parity_angle）",
                    f"feed-forward rule {r.action} has unsupported logic (parity_angle needed)",
                    "以 RealBackend 執行編譯好的 MBQC 程式，讓它載入 PIR 自己的規則；手寫的 condition 必須"
                    "是 JSON 物件，且 kind 為 parity_angle",
                    "run the compiled MBQC program with RealBackend, which loads the rules of the PIR; a "
                    "condition written by hand must be a JSON object whose kind is parity_angle",
                )
            loaded[r.action] = logic
        self._lab._ff_rules = loaded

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
            raise BackendError(
                "BACK-E004",
                f"沒有加熱器通道 '{channel}'",
                f"no heater channel '{channel}'",
                "通道寫成 <相移器 id>，MZI 則寫成 <id>.internal_phase 或 <id>.external_phase；此裝置的加熱"
                "元件："
                f"{self._lab._ids(cid, _HEATED)}",
                "write the channel as <shifter id>, or <id>.internal_phase or <id>.external_phase for an "
                "MZI; heated components of this device: "
                f"{self._lab._ids(cid, _HEATED)}",
            )
        if comp.type not in _HEATED:
            raise BackendError(
                "BACK-E004",
                f"'{cid}' 沒有加熱器",
                f"'{cid}' has no heater",
                f"只有 mzi 與 thermo_optic_phase_shifter 有加熱器；此裝置有：{self._lab._ids(cid, _HEATED)}",
                "only mzi and thermo_optic_phase_shifter have heaters; this device has: "
                f"{self._lab._ids(cid, _HEATED)}",
            )
        return f"{channel}.power" if shifter else f"{cid}.power"

    def set_power(self, channel: str, watts: float) -> None:
        if watts < 0 or not math.isfinite(watts):
            raise BackendError(
                "BACK-E003",
                f"加熱功率必須 ≥ 0（{watts}）",
                f"heater power must be ≥ 0 ({watts})",
                "給 0 以上的有限功率，單位 W（例如 0.01 = 10 mW）；熱光相移只能加熱，負的相位請加上 2π",
                "give a finite power ≥ 0 in W (e.g. 0.01 = 10 mW); a heater only heats, so add 2π to a "
                "negative phase",
            )
        path = self._path(channel)
        lab = self._lab
        old = lab._get(path)
        # L0 元件是理想規格（相位 = 指令），沒有熱暫態 / L0 is the ideal spec: no thermal transient
        ideal = lab._rd.device.components[path.split(".", 1)[0]].fidelity == "L0"
        if old != watts:
            tau = lab._heater_time_constant(path)
            if not ideal:
                start = lab._effective_control(path, old)
                lab._heater_steps[path] = (start, float(watts), lab._clock_s, tau)
            lab._ready_at = max(lab._ready_at, lab._clock_s + _HEATER_SETTLE_TAUS * tau)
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
            raise BackendError(
                "BACK-E006",
                "旋轉台逾時",
                "rotation mount timed out",
                f"把 timeout_s（目前 {timeout_s:g}）提高到 {dt:.3g} 以上，或分幾次以較小的角度移動",
                f"raise timeout_s (now {timeout_s:g}) above {dt:.3g}, or move in smaller steps",
            )
        lab._advance(dt)
        lab._set(f"{self._plate}.fast_axis_angle", self._target)
        self._target = None
