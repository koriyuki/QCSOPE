"""驅動外掛的符合性測試：不需要硬體 / conformance checks of driver plug-ins, without hardware.

``check_plugin(plugin)`` 以外掛自己的協定模擬器檢查每個介面；驅動作者可直接放進 CI：

* 寫入的值原樣到達儀器，讀回的值來自儀器，不是驅動記住的上一次要求；
* ``create()`` 不改變儀器：寫入一律經過人工確認，連線時不能先動；
* 逾時與無法解讀的回應是 HW-E003。

``check_plugin(plugin)`` exercises every interface against the plug-in's own protocol simulator; driver
authors can run it in their CI:

* what is written arrives unchanged, and what is read back comes from the instrument, not from the driver's memory of
  the last request;
* ``create()`` changes nothing at the instrument: every write needs a person's approval, so connecting may not move
  anything;
* timeouts and answers that make no sense are HW-E003.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import numpy as np
from numpy.typing import NDArray

from qcsope.backends.drivers import (
    DelayStageDriver,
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
from qcsope.compiler.pir import Instruction, PhysicalIR
from qcsope.errors import HardwareError
from qcsope.integration.drivers.lab import SimulatorTransport
from qcsope.integration.drivers.memory import MemoryLab
from qcsope.integration.drivers.plugin import DriverPlugin, _check_api
from qcsope.integration.drivers.transport import SdkTransport, Transport, transport_error

__all__ = ["check_plugin"]

_CHANNELS = {"alpha": "1", "beta": "2"}


class _Device:
    """廠商 SDK 物件的替身：每個方法的結果都是 ``answer()`` / stands in for the object of a vendor's SDK: every method
    gives ``answer()``."""

    def __init__(self, answer: Callable[[], Any]) -> None:
        self._answer = answer

    def __getattr__(self, name: str) -> Callable[..., Any]:
        return lambda *_args, **_options: self._answer()


def _lost() -> Any:
    raise OSError("timed out")


class _Broken(Transport):
    """永遠逾時的連線 / a connection that always times out."""

    address = "sim://broken"

    def sdk(self, open_: Callable[[str], Any], close: Callable[[Any], None]) -> SdkTransport:
        return SdkTransport(self.address, "").sdk(lambda _: _Device(_lost), lambda _: None)

    def write(self, cmd: bytes) -> None:
        raise transport_error(self.address, "逾時", "timed out")

    def query(self, cmd: bytes, timeout_s: float) -> bytes:
        raise transport_error(self.address, "逾時", "timed out")


class _Garbage(Transport):
    """對每個查詢都回傳亂碼 / answers every query with garbage."""

    address = "sim://garbage"

    def sdk(self, open_: Callable[[str], Any], close: Callable[[Any], None]) -> SdkTransport:
        return SdkTransport(self.address, "").sdk(lambda _: _Device(lambda: b"\xff?!"), lambda _: None)

    def write(self, cmd: bytes) -> None:
        return None

    def query(self, cmd: bytes, timeout_s: float) -> bytes:
        return b"\xff?!"


def _pir() -> PhysicalIR:
    instr = (
        Instruction(0, 0.0, "trigger_source", "src"),
        Instruction(0, 1e-9, "detect_window", "alpha", None, None, 2e-9),
    )
    return PhysicalIR("sha256:" + "0" * 64, "pump_laser", 12.5e-9, (), instr, (), metadata={"circuit": "c"})


def check_plugin(plugin: DriverPlugin) -> list[str]:
    """檢查一個外掛；回傳問題清單，空清單表示通過 / check one plug-in; an empty list means it passes."""
    problems: list[str] = []
    try:
        _check_api(plugin)
    except HardwareError as exc:
        return [str(exc)]
    if not plugin.name or not plugin.version:
        problems.append("name / version missing")
    if any(
        ":" not in p for p in plugin.supported_parts
    ):  # 沒有時只能依名稱選用 / without any: chosen by name only
        problems.append("supported_parts must be 'Vendor:PN' globs")
    if not plugin.implements or any(k not in _CHECKS for k in plugin.implements):
        return [*problems, "implements must list §12.3 driver interfaces"]
    for kind in plugin.implements:
        lab = MemoryLab(_CHANNELS, _CHANNELS)
        tuning = tuple(_CHANNELS) if kind is SourceTuningDriver else ()
        config: dict[str, Any] = {"channels": _CHANNELS, "tuning_channels": tuning}
        if kind is WaveplateDriver:
            config["channel"] = "1"
        transport = SimulatorTransport("sim://memory", plugin.simulator(lab.drivers, config))
        untouched = _state(lab)
        driver = plugin.create(transport, config)
        if _state(lab) != untouched:
            problems.append(
                f"{kind.__name__}: create() changes the instrument before anyone approved a write"
            )
        if not isinstance(driver, kind):
            problems.append(f"create() does not return a {kind.__name__}")
            continue
        try:
            problems += [f"{kind.__name__}: {p}" for p in _CHECKS[kind](driver, lab)]
        except Exception as exc:
            problems.append(f"{kind.__name__}: {type(exc).__name__}: {exc}")
        for bad in (_Broken(), _Garbage()):
            try:
                _CHECKS[kind](plugin.create(bad, config), lab)
                problems.append(f"{kind.__name__}: no error on {bad.address}")
            except HardwareError as exc:
                if exc.code != "HW-E003":
                    problems.append(f"{kind.__name__}: {exc.code} on {bad.address}, expected HW-E003")
            except Exception as exc:
                problems.append(f"{kind.__name__}: {type(exc).__name__} on {bad.address}, expected HW-E003")
    return problems


def _state(lab: MemoryLab) -> tuple[Any, ...]:
    """儀器收到過的一切 / everything the instruments were ever told."""
    return dict(lab.values), dict(lab.sequences), lab.pir, lab.rules, lab.shots, lab.recording


def _analogue(
    setter: Callable[[str, float], None],
    getter: Callable[[str], float],
    lab: MemoryLab,
    kind: str,
    scale: float,
) -> list[str]:
    out = []
    want = {"alpha": 0.125 * scale, "beta": 0.3 * scale}
    for c, v in want.items():
        setter(c, v)
    for c, v in want.items():
        arrived = lab.values.get(f"{kind}:{c}", np.nan)
        if not np.isclose(arrived, v, rtol=1e-6):
            out.append(f"{c}: instrument has {arrived}, wrote {v}")
        if not np.isclose(getter(c), v, rtol=1e-6):
            out.append(f"{c}: read back {getter(c)}, wrote {v}")
        lab.values[f"{kind}:{c}"] = 0.2 * scale  # 儀器自己改變 / the instrument changes on its own
        if not np.isclose(got := getter(c), 0.2 * scale, rtol=1e-6):
            out.append(
                f"{c}: reads {got} while the instrument is at {0.2 * scale}; it must ask the instrument"
            )
    return out


def _heater(d: Any, lab: MemoryLab) -> list[str]:
    return _analogue(d.set_power, d.get_power, lab, "heater", 0.01)


def _laser(d: Any, lab: MemoryLab) -> list[str]:
    out = _analogue(d.set_power, d.get_power, lab, "laser", 1.0)
    for on in (True, False):
        d.set_emission("alpha", on)
        if d.get_emission("alpha") is not on or bool(lab.values["emission:alpha"]) is not on:
            out.append(f"emission {on} not applied")
        lab.values["emission:alpha"] = float(not on)  # 例如聯鎖 / an interlock, for instance
        if d.get_emission("alpha") is on:
            out.append(f"emission reads {on} after the instrument switched; it must ask the instrument")
    return out


def _voltage(kind: str) -> Callable[[Any, MemoryLab], list[str]]:
    def check(d: Any, lab: MemoryLab) -> list[str]:
        return [p for s in (5.0, -5.0) for p in _analogue(d.set_voltage, d.get_voltage, lab, kind, s)]

    return check


def _delay(d: Any, lab: MemoryLab) -> list[str]:
    return _analogue(d.set_position, d.get_position, lab, "delay", 0.01)


def _mount(d: Any, lab: MemoryLab) -> list[str]:
    out = []
    for rad in (0.4, -1.1):
        d.set_angle(rad)
        if not np.isclose(lab.values.get("angle:alpha", np.nan), rad, rtol=1e-6):
            out.append(f"instrument has {lab.values.get('angle:alpha')}, wrote {rad} rad")
        if not np.isclose(d.get_angle(), rad, rtol=1e-6):
            out.append(f"read back {d.get_angle()}, wrote {rad} rad")
    d.move_to(0.2)
    d.wait_until_ready(1.0)
    if not np.isclose(d.get_angle(), 0.2, rtol=1e-6):
        out.append("move_to + wait_until_ready did not arrive")
    lab.values["angle:alpha"] = 0.3  # 有人轉動了它 / somebody turned it
    if not np.isclose(got := d.get_angle(), 0.3, rtol=1e-6):
        out.append(f"reads {got} rad while the instrument is at 0.3 rad; it must ask the instrument")
    return out


def _monitor(d: Any, lab: MemoryLab) -> list[str]:
    first = d.read()
    out = [f"{name}: {v!r} is not a finite number" for name, v in first.items() if not np.isfinite(float(v))]
    if not first or set(d.read()) != set(first):
        out.append("read() must always give the same names, and at least one")
    return out


def _switch(d: Any, lab: MemoryLab) -> list[str]:
    slots, states = np.array([0, 3, 7], np.int64), np.array([0.0, 1.0, 0.5])
    d.load_sequence("beta", slots, states)
    got = lab.sequences.get("beta")
    ok = got is not None and np.array_equal(got[0], slots) and np.allclose(got[1], states)
    return [] if ok else [f"sequence arrived as {got}"]


def _by_time(stream: TimeTagStream) -> tuple[NDArray[np.float64], list[str], NDArray[np.int64]]:
    """(時間, 探測器, shot)，依時間排序：標記的順序沒有意義 / (time, detector, shot) sorted by time: the order of the tags
    means nothing."""
    names = np.array(stream.detector_table)[stream.detector] if len(stream) else np.zeros(0, np.str_)
    order = np.lexsort((names, stream.t_click_s))
    return stream.t_click_s[order], names[order].tolist(), stream.shot[order]


def _detectors(d: Any, lab: MemoryLab) -> list[str]:
    lab.drivers.timing.configure_sequence(_pir())
    d.start()
    lab.drivers.timing.trigger(101)
    d.stop()
    got = d.get_timestamps()
    out = []
    (want_s, want_det, want_shot), (t_s, det, shot) = _by_time(lab.stream()), _by_time(got)
    if got.n_shots != 101 or det != want_det or not np.array_equal(shot, want_shot):
        out.append("time tags differ from the instrument's")
    elif not np.allclose(
        t_s - shot * got.slot_s, want_s - want_shot * lab.stream().slot_s, rtol=0, atol=1e-12
    ):
        out.append("click times within the shot differ by more than 1 ps")
    if dict(d.get_counts()) != dict(lab.drivers.detectors.get_counts()):
        out.append("counts differ from the instrument's")
    return out


def _timing(d: Any, lab: MemoryLab) -> list[str]:
    out = []
    pir = _pir()
    d.configure_sequence(pir)
    if lab.pir is None or lab.pir.dumps() != pir.dumps():
        out.append("the sequence did not arrive unchanged")
    rules = (FFRule('{"kind": "parity_angle"}', "r1"),)
    d.load_feedforward(rules)
    if lab.rules != rules:
        out.append("feed-forward rules did not arrive unchanged")
    lab.drivers.detectors.start()
    d.trigger(37)
    d.synchronize()
    if lab.shots != 37:
        out.append(f"{lab.shots} shots triggered, asked for 37")
    d.wait(0.01)
    if not isinstance(d.identify(), Mapping) or not d.identify():
        out.append("identify() is empty")
    return out


_CHECKS: dict[type, Callable[[Any, MemoryLab], list[str]]] = {
    HeaterDriver: _heater,
    LaserDriver: _laser,
    EODriver: _voltage("eo"),
    SourceTuningDriver: _voltage("tuning"),
    DelayStageDriver: _delay,
    WaveplateDriver: _mount,
    SwitchDriver: _switch,
    PhotonDetectorDriver: _detectors,
    TimingController: _timing,
    MonitorDriver: _monitor,
}
