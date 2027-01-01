"""受保護的驅動：每次寫入先檢查安全限制，再記錄儀器回報的狀態（spec §12.6.4 規則 3、4）。

Guarded drivers: every write passes the safety limits first, and the state the instrument reports back goes
into the ``RuntimeState`` (spec §12.6.4 rules 3 and 4).

``open_lab`` 交出的驅動全是 :class:`GuardedInstrument`：類比量與開關（雷射的 ``emission``）先檢查限制與人工確認
（HW-E009），再送出並讀回。有真實儀器的實驗室在有人確認之前（:meth:`~qcsope.integration.drivers.lab.LabConnection.approve`）
只能查詢，拒絕所有指令，包括開關時序、觸發、同步與開始記錄；模擬的實驗室不需要確認。
Every driver that ``open_lab`` hands out is a :class:`GuardedInstrument`: analogue values and switches (a laser's
``emission``) pass the limits and the human approval (HW-E009) first, then they are sent and read back. Until a
person has approved (:meth:`~qcsope.integration.drivers.lab.LabConnection.approve`), a lab with real instruments
only answers queries and refuses every command, including switch patterns, triggers, synchronising and the start of a
recording; simulated labs need no approval.

同一介面可由多台儀器分擔，依通道轉送 / several instruments may share one interface; calls are routed by
channel.

讀回值與要求值相差超過允差時是嚴重警告，工作不中止 / a read-back further from the request than the tolerance is
a critical warning, and the work goes on::

    |讀回 − 要求 / read-back − request| > readback_tolerance × (hi − lo)

``hi − lo`` 是這個控制量的安全範圍，所以要求 0 附近的值時允差不會變成 0，同一個比例也適用於一台儀器的所有通道
（功率、電壓）。角度差整圈是同一個位置，範圍以一圈為限。``RuntimeState`` 一律是讀回的值；校正掃描在超過允差時
也改用讀回的值（:meth:`~qcsope.calibration.session.LabSession.scan`）。
``hi − lo`` is the control's safe range: the tolerance does not vanish for requests near 0, and one fraction
serves every channel of an instrument, powers and voltages alike. Angles whole turns apart are the same
position, and their range counts as one turn at most. The ``RuntimeState`` always holds the value read back;
a calibration scan switches to it beyond the tolerance (:meth:`~qcsope.calibration.session.LabSession.scan`).
開關沒有允差：讀回的狀態與要求不同就是嚴重警告 / a switch has no tolerance: a state other than the requested one is a
critical warning.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from qcsope.backends.drivers import (
    DelayStageDriver,
    DriverSet,
    EODriver,
    FFRule,
    HeaterDriver,
    LaserDriver,
    MonitorDriver,
    PhotonDetectorDriver,
    SourceTuningDriver,
    SwitchDriver,
    TimeTagStream,
    TimingController,
    WaveplateDriver,
)
from qcsope.compiler.pir import PhysicalIR, eo_in_volts, eo_volts
from qcsope.errors import CRITICAL, BackendError, HardwareError
from qcsope.hardware import RuntimeState
from qcsope.integration.drivers.safety import SafetyLimits, is_control, with_unit

__all__ = [
    "READBACK_TOLERANCE",
    "Guard",
    "GuardedInstrument",
    "WriteRecord",
    "guard_drivers",
    "guard_of",
    "only",
]

#: 沒有另外指定時的讀回允差（安全範圍的比例）；高於一般儀器的解析度與讀回準確度 / the read-back tolerance unless
#: stated otherwise (a fraction of the safe range); above the usual resolution and read-back accuracy
READBACK_TOLERANCE = 0.01

#: 不設定類比控制量的指令；人工確認後一律放行 / the commands that set no analogue control; every approval covers them
_COMMANDS = frozenset({"sequence", "feedforward", "trigger", "synchronize", "wait", "recording"})

_LOG = logging.getLogger("qcsope.lab")


@dataclass(frozen=True, slots=True)
class WriteRecord:
    """一次寫入 / one write.

    Attributes:
        t_s: 開啟實驗室後的秒數 / seconds since the lab was opened.
        path: ``元件.欄位`` 或指令名稱 / ``component.field`` or the command name.
        value: 要求的值（SI）/ the requested value (SI).
        readback: 儀器回報的值；沒有時為 None / the value reported back, if any.
        deviates: 兩者相差超過允差 / whether the two differ by more than the tolerance.
    """

    t_s: float
    path: str
    value: float | None = None
    readback: float | None = None
    deviates: bool = False


@dataclass
class Guard:
    """安全限制、執行期狀態與寫入紀錄 / limits, runtime state and the write log."""

    limits: SafetyLimits
    runtime: RuntimeState = field(default_factory=RuntimeState)
    log: list[WriteRecord] = field(default_factory=list)
    #: 人工確認的範圍：擋下範圍以外的寫入，見 :func:`only` / what a person has approved: it refuses every other
    #: write, see :func:`only`
    gate: Callable[[str, float | None], None] | None = None
    #: 有真實儀器：沒有人工確認時拒絕所有寫入 / real instruments: without a person's approval every write is refused
    real: bool = False
    #: 接了儀器的元件通道 / the component channels that have an instrument
    wired: frozenset[str] = frozenset()
    #: 通道 → 讀回允差（安全範圍的比例），其餘用 ``READBACK_TOLERANCE`` / channel → read-back tolerance (a
    #: fraction of the safe range); ``READBACK_TOLERANCE`` for the others
    tolerance: Mapping[str, float] = field(default_factory=dict)
    _t0: float = field(default_factory=time.monotonic)
    #: 控制量 → 第一次不符的說明 / control → the text of its first deviation
    _deviations: dict[str, str] = field(default_factory=dict)

    def now(self) -> float:
        return time.monotonic() - self._t0

    def check(self, path: str, value: float) -> None:
        """一次寫入的全部檢查，什麼都不送出 / every check of a write; nothing is sent.

        Raises:
            HardwareError: HW-E001 超出安全限制；HW-E009 不在人工確認的範圍內 / outside the safety limits;
                not covered by the human approval.
        """
        cid, _, fld = path.partition(".")
        self.limits.check(cid, fld, float(value))
        self._approved(path, float(value))

    def _approved(self, path: str, value: float | None) -> None:
        if self.gate is not None:
            self.gate(path, value)
        elif self.real:
            raise HardwareError(
                "HW-E009",
                f"真實儀器的寫入要先由人確認；{path} 沒有寫入",
                f"a person must approve writes to real instruments first; {path} was not written",
                "先呼叫 open_lab() 回傳物件的 approve()，它會列出控制量與範圍並詢問",
                "call approve() of the object open_lab() returned first; it lists the controls with their ranges "
                "and asks",
            )

    def scope(self) -> dict[str, tuple[float, float]]:
        """可以寫入的控制量（接了儀器，也有安全限制）→ 範圍（SI）；雷射另有輸出開關 ``<雷射>.emission``（0 關、1 開）。
        The controls that can be written (wired, and with a safety limit) → range (SI); lasers also have the switch
        ``<laser>.emission`` (0 off, 1 on)."""
        out = {
            p: (v.lo, v.hi)
            for p, v in self.limits.limits.items()
            if is_control(p) and p.rpartition(".")[0] in self.wired
        }
        lasers = [p.removesuffix(".average_power") for p in out if p.endswith(".average_power")]
        return out | {f"{c}.emission": (0.0, 1.0) for c in lasers}

    def write(
        self, path: str, value: float, send: Callable[[float], None], read: Callable[[], float] | None
    ) -> None:
        """檢查 → 送出 → 讀回 → 記錄 / check → send → read back → record.

        ``send`` 收到的一律是 Python float：NumPy 數值的文字形式不是合法的儀器指令 / ``send`` always gets a
        Python float: the text of a NumPy value is not a valid instrument command.

        Raises:
            HardwareError: HW-E001 超出安全限制（什麼都不送出）；HW-E003 儀器錯誤 / outside the limits
                (nothing is sent); instrument error.
        """
        value = float(value)
        self.check(path, value)
        send(value)
        back = None if read is None else _finite(path, read())
        t = self.now()
        self.runtime.set(path, value if back is None else back, t)
        self.log.append(self._record(t, path, value, back))

    def switch(self, path: str, on: bool, send: Callable[[bool], None], read: Callable[[], bool]) -> None:
        """開關（雷射輸出）：人工確認 → 送出 → 讀回 → 記錄 / a switch (laser emission): approval → send → read back →
        record.

        Raises:
            HardwareError: HW-E009 不在人工確認的範圍內（什麼都不送出）；HW-E003 儀器錯誤 / not covered by the
                human approval (nothing is sent); instrument error.
        """
        self._approved(path, float(on))
        send(on)
        back = bool(read())
        t = self.now()
        self.runtime.set(path, float(back), t)
        self.log.append(WriteRecord(t, path, float(on), float(back), back is not on))
        if back is not on:
            zh, en = ("關閉", "開啟"), ("off", "on")
            self._warn(path, (zh[on], en[on]), (zh[back], en[back]))

    def arrived(self, path: str, read: Callable[[], float]) -> None:
        """馬達到位：讀回並補進那次移動的紀錄 / a motor has arrived: read back and complete the record of that
        move.

        Raises:
            HardwareError: HW-E003。
        """
        back = _finite(path, read())
        self.runtime.set(path, back, self.now())
        i = next((i for i in reversed(range(len(self.log))) if self.log[i].path == path), None)
        if i is not None and self.log[i].readback is None:
            self.log[i] = self._record(self.log[i].t_s, path, self.log[i].value, back)

    def _record(self, t: float, path: str, value: float | None, back: float | None) -> WriteRecord:
        if value is None or back is None:
            return WriteRecord(t, path, value, back)
        lim = self.limits.limits[path]
        off, span = back - value, lim.hi - lim.lo
        if path.endswith(".fast_axis_angle"):
            off, span = math.remainder(off, math.tau), min(span, math.tau)
        share = self.tolerance.get(path.rpartition(".")[0], READBACK_TOLERANCE)
        # 換算單位的捨入誤差不算 / the rounding of unit conversions does not count
        tol = max(share * span, 1e-9 * max(abs(lim.lo), abs(lim.hi)))
        if abs(off) <= tol:
            return WriteRecord(t, path, value, back)
        asked, got, diff, allowed = (with_unit(path, v) for v in (value, back, abs(off), tol))
        self._warn(
            path,
            (asked, asked),
            (got, got),
            f"（相差 {diff}，允差 {allowed}）",
            f" (off by {diff}, tolerance {allowed})",
        )
        return WriteRecord(t, path, value, back, True)

    def _warn(
        self, path: str, asked: tuple[str, str], got: tuple[str, str], more_zh: str = "", more_en: str = ""
    ) -> None:
        """記下並立刻說出一個控制量的第一次不符；每對文字是 (中文, 英文) / note the first deviation of a control and
        say it right away; the pairs are (Chinese, English)."""
        if path in self._deviations:
            return
        self._deviations[path] = text = (
            f"{CRITICAL} {path}：要求 {asked[0]}，儀器讀回 {got[0]}{more_zh}；工作繼續，但結果可能是在"
            f"錯誤的條件下得到的，請檢查儀器 / {path}: requested {asked[1]}, the instrument reports {got[1]}{more_en}; "
            "the work goes on, but its results may come from the wrong conditions: check the instrument"
        )
        # 量測可能要好幾小時，所以當下就說 / a measurement may take hours, so say it right away
        _LOG.critical("⚠ %s", text)

    def mark(self) -> int:
        """寫入紀錄目前的位置，用作 ``since`` / the present position in the log, to be used as ``since``."""
        return len(self.log)

    def deviating(self, since: int = 0) -> frozenset[str]:
        """``since`` 之後讀回值與要求值相差超過允差的控制量 / the controls whose read-back differed from the
        request by more than the tolerance after ``since``."""
        return frozenset(r.path for r in self.log[since:] if r.deviates)

    def warnings(self, since: int = 0) -> tuple[str, ...]:
        """:meth:`deviating` 的每個控制量一則嚴重警告；文字在整個連線期間不變（第一次不符）/ one critical warning
        for every control of :meth:`deviating`; its text stays the same for the whole connection (the first
        deviation)."""
        late = self.deviating(since)
        return tuple(text for path, text in self._deviations.items() if path in late)

    def command(self, name: str, value: float | None = None) -> None:
        """記錄不含類比量的指令 / record a command that sets no analogue quantity."""
        self._approved(name, value)
        self.log.append(WriteRecord(self.now(), name, value))


def only(allowed: Callable[[str, float], bool]) -> Callable[[str, float | None], None]:
    """人工確認的關卡：放行 ``allowed`` 同意的寫入、關閉雷射輸出，以及不改變類比控制量的指令。
    The gate of a human approval: it lets through the writes that ``allowed`` agrees to, switching a laser off, and
    the commands that set no analogue control.

    其餘的寫入是 HW-E009 / every other write is HW-E009.
    """

    def gate(path: str, value: float | None) -> None:
        command = path in _COMMANDS or path.endswith(".sequence")
        off = path.endswith(".emission") and value == 0.0
        if not command and not off and not (value is not None and allowed(path, value)):
            raise HardwareError(
                "HW-E009",
                f"{path} = {value} 不在人工確認的範圍內，拒絕寫入",
                f"{path} = {value} is not covered by the approval; the write is refused",
                "重新確認：閉環校正再執行一次 step()，其他情況呼叫 open_lab() 回傳物件的 approve()；確認之後改變的設定"
                "也要重新確認",
                "ask again: run step() of the closed loop once more, or else call approve() of the object open_lab() "
                "returned; a setting changed after the approval needs a new one",
            )

    return gate


def _finite(path: str, value: float) -> float:
    back = float(value)
    if not math.isfinite(back):
        raise HardwareError(
            "HW-E003",
            f"{path} 讀回的值不是有限值",
            f"the value read back from {path} is not finite",
            "先在儀器面板確認此通道的狀態與單位；讀值正常後再繼續",
            "look at this channel on the front panel of the instrument, and go on once the reading is a "
            "number again",
        )
    return back


class GuardedInstrument:
    """``open_lab`` 交出的每個驅動：只有 spec §12.3 介面的方法，每個寫入都經過同一個 :class:`Guard`。
    Every driver that ``open_lab`` hands out: it has only the methods of its spec §12.3 interface, and each write goes
    through the same :class:`Guard`."""

    def __init__(self, guard: Guard) -> None:
        self._g = guard


class _Routed(GuardedInstrument):
    def __init__(self, guard: Guard, routes: Mapping[str, object]) -> None:
        super().__init__(guard)
        self._routes = dict(routes)

    def _to(self, channel: str) -> object:
        if channel not in self._routes:
            raise BackendError(
                "BACK-E004",
                f"沒有儀器連接到 '{channel}'",
                f"no instrument is connected to '{channel}'",
                "在實驗室檔加入它的通道",
                "add its channel to the lab file",
            )
        return self._routes[channel]


class _Heater(_Routed, HeaterDriver):
    def connect(self, address: str) -> None:
        del address

    def _driver(self, channel: str) -> HeaterDriver:
        d = self._to(channel)
        assert isinstance(d, HeaterDriver)
        return d

    def set_power(self, channel: str, watts: float) -> None:
        d = self._driver(channel)
        self._g.write(
            f"{channel}.power", watts, lambda v: d.set_power(channel, v), lambda: d.get_power(channel)
        )

    def get_power(self, channel: str) -> float:
        return self._driver(channel).get_power(channel)


class _Laser(_Routed, LaserDriver):
    def _driver(self, channel: str) -> LaserDriver:
        d = self._to(channel)
        assert isinstance(d, LaserDriver)
        return d

    def set_power(self, channel: str, watts: float) -> None:
        d = self._driver(channel)
        self._g.write(
            f"{channel}.average_power",
            watts,
            lambda v: d.set_power(channel, v),
            lambda: d.get_power(channel),
        )

    def get_power(self, channel: str) -> float:
        return self._driver(channel).get_power(channel)

    def set_emission(self, channel: str, on: bool) -> None:
        d = self._driver(channel)
        if on:  # 開啟前確認設定的功率在限制內 / the set power must be within limits before switching on
            self._g.limits.check(channel, "average_power", d.get_power(channel))
        self._g.switch(
            f"{channel}.emission",
            on,
            lambda v: d.set_emission(channel, v),
            lambda: d.get_emission(channel),
        )

    def get_emission(self, channel: str) -> bool:
        return self._driver(channel).get_emission(channel)


class _Eo(_Routed, EODriver):
    def set_voltage(self, channel: str, volts: float) -> None:
        d = self._to(channel)
        assert isinstance(d, EODriver)
        self._g.write(
            f"{channel}.voltage", volts, lambda v: d.set_voltage(channel, v), lambda: d.get_voltage(channel)
        )

    def get_voltage(self, channel: str) -> float:
        d = self._to(channel)
        assert isinstance(d, EODriver)
        return d.get_voltage(channel)


class _Tuning(_Routed, SourceTuningDriver):
    def set_voltage(self, channel: str, volts: float) -> None:
        d = self._to(channel)
        assert isinstance(d, SourceTuningDriver)
        self._g.write(
            f"{channel}.stark_voltage",
            volts,
            lambda v: d.set_voltage(channel, v),
            lambda: d.get_voltage(channel),
        )

    def get_voltage(self, channel: str) -> float:
        d = self._to(channel)
        assert isinstance(d, SourceTuningDriver)
        return d.get_voltage(channel)


class _Delay(_Routed, DelayStageDriver):
    def set_position(self, channel: str, meters: float) -> None:
        d = self._to(channel)
        assert isinstance(d, DelayStageDriver)
        self._g.write(
            f"{channel}.delay_stage",
            meters,
            lambda v: d.set_position(channel, v),
            lambda: d.get_position(channel),
        )

    def get_position(self, channel: str) -> float:
        d = self._to(channel)
        assert isinstance(d, DelayStageDriver)
        return d.get_position(channel)


class _Mount(GuardedInstrument, WaveplateDriver):
    def __init__(self, guard: Guard, plate: str, driver: WaveplateDriver) -> None:
        super().__init__(guard)
        self._path = f"{plate}.fast_axis_angle"
        self._d = driver

    def connect(self, port: str) -> None:
        del port  # 連線在 open_lab 時已建立 / open_lab has connected already

    def set_angle(self, rad: float) -> None:
        self._g.write(self._path, rad, self._d.set_angle, self._d.get_angle)

    def get_angle(self) -> float:
        return self._d.get_angle()

    def move_to(self, rad: float) -> None:
        self._g.write(self._path, rad, self._d.move_to, None)

    def wait_until_ready(self, timeout_s: float) -> None:
        self._d.wait_until_ready(timeout_s)
        self._g.arrived(self._path, self._d.get_angle)


class _Switch(_Routed, SwitchDriver):
    def load_sequence(self, channel: str, slots: NDArray[np.int64], states: NDArray[np.float64]) -> None:
        d = self._to(channel)
        assert isinstance(d, SwitchDriver)
        self._g.command(f"{channel}.sequence")
        d.load_sequence(channel, slots, states)


class _Detectors(GuardedInstrument, PhotonDetectorDriver):
    """開始記錄也要先經人工確認；觸發幾個 shot，標記器就必須記到幾個。
    Starting a recording needs the approval too; the tagger must have seen as many shots as were triggered."""

    def __init__(self, guard: Guard, driver: PhotonDetectorDriver) -> None:
        super().__init__(guard)
        self._d = driver
        self._started = False
        self._shots: int | None = None  # 這次記錄觸發的 shot 數 / shots triggered during this recording
        self._since = 0

    def start(self) -> None:
        self._g.command("recording")
        self._started = True
        self._shots, self._since = None, self._g.mark()
        self._d.start()

    def stop(self) -> None:
        if not self._started:  # 開始被拒絕時，沒有要停止的 / a start that was refused leaves nothing to stop
            return
        self._d.stop()
        self._shots = sum(int(r.value or 0) for r in self._g.log[self._since :] if r.path == "trigger")

    def get_counts(self) -> Mapping[str, int]:
        return self._d.get_counts()

    def get_timestamps(self) -> TimeTagStream:
        """
        Raises:
            HardwareError: HW-E003，標記器記到的 shot 數與觸發的不同 / the tagger saw another number of shots than
                were triggered.
        """
        stream = self._d.get_timestamps()
        if self._shots is not None and stream.n_shots != self._shots:
            # 少掉的 shot 會被當成沒有點擊 / missing shots would be read as shots without clicks
            raise HardwareError(
                "HW-E003",
                f"觸發了 {self._shots} 個 shot，時間標記器記到 {stream.n_shots} 個；這次的資料沒有使用",
                f"{self._shots} shots were triggered and the time tagger saw {stream.n_shots}; these data were not used",
                "檢查序列器到時間標記器的同步線、它的輸入編號與觸發電平，再執行一次",
                "check the sync cable from the sequencer to the time tagger, the number of its input and its trigger "
                "level, then run again",
            )
        return stream


class _Monitor(GuardedInstrument, MonitorDriver):
    """唯讀儀器；讀值必須是有限值 / a read-only instrument, whose readings must be finite."""

    def __init__(self, guard: Guard, instrument: str, driver: MonitorDriver) -> None:
        super().__init__(guard)
        self._id, self._d = instrument, driver

    def read(self) -> Mapping[str, float]:
        return {str(k): _finite(f"{self._id}.{k}", v) for k, v in self._d.read().items()}


class _Timing(GuardedInstrument, TimingController):
    def __init__(self, guard: Guard, driver: TimingController, identity: Mapping[str, str]) -> None:
        super().__init__(guard)
        self._d = driver
        self._identity = dict(identity)

    def configure_sequence(self, pir: PhysicalIR) -> None:
        # EO 電壓也可能寫在時序指令裡；一律換成 V，檢查的值就是序列器收到的值 / EO voltages may also come as
        # timed instructions; all are converted to V, so the value checked is the one the sequencer gets
        pir = eo_in_volts(pir)
        for ins in pir.instructions:
            if (volts := eo_volts(ins)) is not None:
                self._g.check(f"{ins.target}.voltage", volts)
        self._g.command("sequence")
        self._d.configure_sequence(pir)

    def load_feedforward(self, rules: Sequence[FFRule]) -> None:
        self._g.command("feedforward", float(len(rules)))
        self._d.load_feedforward(rules)

    def trigger(self, n_shots: int = 1) -> None:
        self._g.command("trigger", float(n_shots))
        self._d.trigger(n_shots)

    def synchronize(self) -> None:
        self._g.command("synchronize")
        self._d.synchronize()

    def wait(self, seconds: float) -> None:
        self._g.command("wait", float(seconds))
        self._d.wait(seconds)

    def identify(self) -> Mapping[str, str]:
        return dict(self._identity)


def guard_of(drivers: DriverSet) -> Guard | None:
    """這組驅動的安全檢查；沒有受保護時為 None / the guard of these drivers; None when they are unguarded."""
    return drivers.timing._g if isinstance(drivers.timing, _Timing) else None


@dataclass(frozen=True, slots=True)
class _Guarded(DriverSet):
    """讀回值由 ``Guard`` 比對的驅動 / drivers whose read-backs the ``Guard`` compares."""

    @property
    def guarded(self) -> bool:
        return guard_of(self) is not None

    def check(self, path: str, value: float) -> None:
        g = guard_of(self)
        if g is not None:
            g.check(path, value)

    def reported(self, path: str, requested: float) -> float:
        g = guard_of(self)
        return requested if g is None or not g.runtime.has(path) else g.runtime.get(path)

    def mark(self) -> int:
        g = guard_of(self)
        return 0 if g is None else g.mark()

    def deviating(self, since: int = 0) -> frozenset[str]:
        g = guard_of(self)
        return frozenset() if g is None else g.deviating(since)

    def warnings(self, since: int = 0) -> tuple[str, ...]:
        g = guard_of(self)
        return () if g is None else g.warnings(since)


def guard_drivers(
    guard: Guard,
    timing: TimingController,
    detectors: PhotonDetectorDriver,
    routes: Mapping[type, Mapping[str, object]],
    identity: Mapping[str, str],
    monitors: Mapping[str, MonitorDriver] | None = None,
) -> DriverSet:
    """把驅動包成受保護的 ``DriverSet`` / wrap drivers into a guarded ``DriverSet``.

    Args:
        routes: 介面 → 通道 → 驅動物件 / interface → channel → driver object.
        identity: ``identify()`` 回報的身分 / the identity reported by ``identify()``.
        monitors: 儀器 id → 唯讀儀器 / instrument id → read-only instruments.
    """

    def get(kind: type) -> Mapping[str, object]:
        return routes.get(kind) or {}

    mounts: dict[str, WaveplateDriver] = {}
    for plate, d in get(WaveplateDriver).items():
        assert isinstance(d, WaveplateDriver)
        mounts[plate] = _Mount(guard, plate, d)
    return _Guarded(
        timing=_Timing(guard, timing, identity),
        detectors=_Detectors(guard, detectors),
        heater=_Heater(guard, get(HeaterDriver)) if get(HeaterDriver) else None,
        switch=_Switch(guard, get(SwitchDriver)) if get(SwitchDriver) else None,
        eo=_Eo(guard, get(EODriver)) if get(EODriver) else None,
        tuning=_Tuning(guard, get(SourceTuningDriver)) if get(SourceTuningDriver) else None,
        delay=_Delay(guard, get(DelayStageDriver)) if get(DelayStageDriver) else None,
        waveplates=mounts,
        laser=_Laser(guard, get(LaserDriver)) if get(LaserDriver) else None,
        monitors={i: _Monitor(guard, i, m) for i, m in (monitors or {}).items()},
    )
