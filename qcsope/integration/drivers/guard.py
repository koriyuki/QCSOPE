"""受保護的驅動：每次寫入先檢查安全限制，再記錄儀器回報的狀態（spec §12.6.4 規則 3、4）。

Guarded drivers: every write passes the safety limits first, and the state the instrument reports back goes
into the ``RuntimeState`` (spec §12.6.4 rules 3 and 4).

同一介面可由多台儀器分擔，依通道轉送 / several instruments may share one interface; calls are routed by
channel.
"""

from __future__ import annotations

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
    PhotonDetectorDriver,
    SourceTuningDriver,
    SwitchDriver,
    TimeTagStream,
    TimingController,
    WaveplateDriver,
)
from qcsope.compiler.pir import PhysicalIR
from qcsope.errors import BackendError, HardwareError
from qcsope.hardware import RuntimeState
from qcsope.integration.drivers.safety import SafetyLimits

__all__ = ["Guard", "WriteRecord", "guard_drivers", "guard_of"]


@dataclass(frozen=True, slots=True)
class WriteRecord:
    """一次寫入 / one write.

    Attributes:
        t_s: 開啟實驗室後的秒數 / seconds since the lab was opened.
        path: ``元件.欄位`` 或指令名稱 / ``component.field`` or the command name.
        value: 要求的值（SI）/ the requested value (SI).
        readback: 儀器回報的值；沒有時為 None / the value reported back, if any.
    """

    t_s: float
    path: str
    value: float | None = None
    readback: float | None = None


@dataclass
class Guard:
    """安全限制、執行期狀態與寫入紀錄 / limits, runtime state and the write log."""

    limits: SafetyLimits
    runtime: RuntimeState = field(default_factory=RuntimeState)
    log: list[WriteRecord] = field(default_factory=list)
    #: 寫入前的額外關卡（閉環校正的人工確認，AC-19.2）/ an extra gate before writes (the closed loop's
    #: human approval, AC-19.2)
    gate: Callable[[str, float | None], None] | None = None
    _t0: float = field(default_factory=time.monotonic)

    def now(self) -> float:
        return time.monotonic() - self._t0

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
        cid, _, fld = path.partition(".")
        value = float(value)
        self.limits.check(cid, fld, value)
        if self.gate is not None:
            self.gate(path, value)
        send(value)
        back = None if read is None else float(read())
        if back is not None and not np.isfinite(back):
            raise HardwareError(
                "HW-E003", f"{path} 讀回的值不是有限值", f"the value read back from {path} is not finite"
            )
        t = self.now()
        self.runtime.set(path, value if back is None else back, t)
        self.log.append(WriteRecord(t, path, value, back))

    def command(self, name: str, value: float | None = None) -> None:
        """記錄不含類比量的指令 / record a command that sets no analogue quantity."""
        if self.gate is not None:
            self.gate(name, value)
        self.log.append(WriteRecord(self.now(), name, value))


class _Routed:
    def __init__(self, guard: Guard, routes: Mapping[str, object]) -> None:
        self._g = guard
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
        self._g.command(f"{channel}.emission", float(on))
        d.set_emission(channel, on)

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


class _Mount(WaveplateDriver):
    def __init__(self, guard: Guard, plate: str, driver: WaveplateDriver) -> None:
        self._g = guard
        self._path = f"{plate}.fast_axis_angle"
        self._d = driver

    def connect(self, port: str) -> None:
        self._d.connect(port)

    def set_angle(self, rad: float) -> None:
        self._g.write(self._path, rad, self._d.set_angle, self._d.get_angle)

    def get_angle(self) -> float:
        return self._d.get_angle()

    def move_to(self, rad: float) -> None:
        self._g.write(self._path, rad, self._d.move_to, None)

    def wait_until_ready(self, timeout_s: float) -> None:
        self._d.wait_until_ready(timeout_s)
        self._g.runtime.set(self._path, self._d.get_angle(), self._g.now())


class _Switch(_Routed, SwitchDriver):
    def load_sequence(self, channel: str, slots: NDArray[np.int64], states: NDArray[np.float64]) -> None:
        d = self._to(channel)
        assert isinstance(d, SwitchDriver)
        self._g.command(f"{channel}.sequence")
        d.load_sequence(channel, slots, states)


class _Detectors(PhotonDetectorDriver):
    """探測器只接收，沒有需要限制的寫入 / detectors only receive; there is nothing to limit."""

    def __init__(self, driver: PhotonDetectorDriver) -> None:
        self._d = driver

    def start(self) -> None:
        self._d.start()

    def stop(self) -> None:
        self._d.stop()

    def get_counts(self) -> Mapping[str, int]:
        return self._d.get_counts()

    def get_timestamps(self) -> TimeTagStream:
        return self._d.get_timestamps()


class _Timing(TimingController):
    def __init__(self, guard: Guard, driver: TimingController, identity: Mapping[str, str]) -> None:
        self._g = guard
        self._d = driver
        self._identity = dict(identity)

    def configure_sequence(self, pir: PhysicalIR) -> None:
        # EO 電壓也可能寫在時序指令裡 / EO voltages may also come as timed instructions
        for ins in pir.instructions:
            if ins.op == "set_eo_phase" and ins.value is not None and ins.unit == "V":
                self._g.limits.check(ins.target, "voltage", ins.value)
        self._g.command("sequence")
        self._d.configure_sequence(pir)

    def load_feedforward(self, rules: Sequence[FFRule]) -> None:
        self._g.command("feedforward", float(len(rules)))
        self._d.load_feedforward(rules)

    def trigger(self, n_shots: int = 1) -> None:
        self._g.command("trigger", float(n_shots))
        self._d.trigger(n_shots)

    def synchronize(self) -> None:
        self._d.synchronize()

    def wait(self, seconds: float) -> None:
        self._d.wait(seconds)

    def identify(self) -> Mapping[str, str]:
        return dict(self._identity)


def guard_of(drivers: DriverSet) -> Guard | None:
    """這組驅動的安全檢查；沒有受保護時為 None / the guard of these drivers; None when they are unguarded."""
    return drivers.timing._g if isinstance(drivers.timing, _Timing) else None


def guard_drivers(
    guard: Guard,
    timing: TimingController,
    detectors: PhotonDetectorDriver,
    routes: Mapping[type, Mapping[str, object]],
    identity: Mapping[str, str],
) -> DriverSet:
    """把驅動包成受保護的 ``DriverSet`` / wrap drivers into a guarded ``DriverSet``.

    Args:
        routes: 介面 → 通道 → 驅動物件 / interface → channel → driver object.
        identity: ``identify()`` 回報的身分 / the identity reported by ``identify()``.
    """

    def get(kind: type) -> Mapping[str, object]:
        return routes.get(kind) or {}

    mounts: dict[str, WaveplateDriver] = {}
    for plate, d in get(WaveplateDriver).items():
        assert isinstance(d, WaveplateDriver)
        mounts[plate] = _Mount(guard, plate, d)
    return DriverSet(
        timing=_Timing(guard, timing, identity),
        detectors=_Detectors(detectors),
        heater=_Heater(guard, get(HeaterDriver)) if get(HeaterDriver) else None,
        switch=_Switch(guard, get(SwitchDriver)) if get(SwitchDriver) else None,
        eo=_Eo(guard, get(EODriver)) if get(EODriver) else None,
        tuning=_Tuning(guard, get(SourceTuningDriver)) if get(SourceTuningDriver) else None,
        delay=_Delay(guard, get(DelayStageDriver)) if get(DelayStageDriver) else None,
        waveplates=mounts,
        laser=_Laser(guard, get(LaserDriver)) if get(LaserDriver) else None,
    )
