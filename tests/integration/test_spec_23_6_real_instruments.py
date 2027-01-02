"""SPEC-OSS PR-6（spec §12.6.4 規則 6、§23.6）：沒有人確認就不寫入真實儀器；模擬用的協定不會送到真實儀器；廠商 SDK 的外掛。

SPEC-OSS PR-6 (spec §12.6.4 rule 6, §23.6): nothing is written to a real instrument before a person approves; the
protocol for simulations is never sent to a real one; plug-ins on a vendor's SDK.

``acme-*`` 是測試用的驅動，程式把它們的儀器當成真實儀器（instrument_helpers）/ ``acme-*`` are drivers for tests whose
instruments the software takes for real ones (instrument_helpers).
"""

from __future__ import annotations

import inspect
import re
import sys
import types
from collections.abc import Callable, Iterator, Mapping
from dataclasses import fields, replace
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any
from unittest.mock import create_autospec

import numpy as np
import pytest
from instrument_helpers import BENCH, Bench, install_acme

from qcsope.backends import RealBackend
from qcsope.backends.drivers import (
    DelayStageDriver,
    DriverSet,
    EODriver,
    HeaterDriver,
    LaserDriver,
    MonitorDriver,
    PhotonDetectorDriver,
    SourceTuningDriver,
    SwitchDriver,
    TimingController,
    WaveplateDriver,
    apply_control,
)
from qcsope.calibration import run_calibration
from qcsope.cli import main
from qcsope.errors import CRITICAL, HardwareError
from qcsope.experiment.presets import device_path
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device
from qcsope.integration import drivers as drivers_package
from qcsope.integration.closed_loop import ClosedLoopCalibrator
from qcsope.integration.drivers import (
    DriverPlugin,
    GuardedInstrument,
    Limit,
    SafetyLimits,
    SdkSimulator,
    Simulator,
    Transport,
    check_plugin,
    find_plugin,
    open_lab,
    open_transport,
)
from qcsope.integration.drivers import plugin as plugin_module
from qcsope.integration.drivers.conformance import _pir
from qcsope.integration.drivers.guard import Guard, guard_drivers, only
from qcsope.integration.drivers.memory import MemoryLab
from qcsope.integration.drivers.mock_scpi import MockScpiHeater, MockScpiLaser
from qcsope.integration.drivers.transport import is_local

HEAT = "mzi_a.internal_phase"
ROOT = Path(__file__).resolve().parents[2]


def _yes(_text: str) -> bool:
    return True


@pytest.fixture(autouse=True)
def _acme(monkeypatch: pytest.MonkeyPatch) -> None:
    install_acme(monkeypatch)


@pytest.fixture
def real() -> Iterator[Bench]:
    lab = Bench({}, "acme")
    yield lab
    lab.close()


def _changes(lab: Bench) -> list[bytes]:
    """所有儀器收到的指令，不含查詢 / every command the instruments received, queries aside."""
    return [c for s in lab.servers.values() for c in s.sent if b"?" not in c]


# ---------------------------------------------------------------------------- the mock protocol stays offline
@pytest.mark.parametrize(
    "address",
    [
        "tcp://192.168.0.20:5025", "tcp://lab-pc:5025", "serial://COM3", "visa://USB0::1::2::P1::INSTR", "sdk://SN1",
        "tcp://127.0.0.1.example.org:5025",
    ],
)  # fmt: skip
def test_the_mock_protocol_is_never_sent_to_a_real_instrument(address: str) -> None:
    def refuse(where: str, _timeout_s: float) -> Transport:
        raise AssertionError(f"opened {where}")

    dev = load_device(BENCH)
    instruments = [
        {"id": "heaters", "driver": "mock-scpi-heater", "address": address, "channels": {HEAT: 1}},
        *({"id": n, "driver": f"mock-scpi-{n}", "address": "sim://memory"} for n in ("tagger", "fpga")),
    ]
    with pytest.raises(HardwareError, match="offline simulation only") as err:
        open_lab(dev, instruments=instruments, opener=refuse)
    assert err.value.code == "HW-E010"
    assert "qcodes-heater" in (err.value.hint_en or "")


def test_which_addresses_are_this_computer() -> None:
    for address in (
        "sim://mocklab",
        "tcp://127.0.0.1:1",
        "tcp://127.8.9.10:1",
        "tcp://localhost:1",
        "tcp://[::1]:1",
    ):
        assert is_local(address), address
    for address in ("tcp://10.0.0.1:1", "serial://COM1", "visa://X", "sdk://1", "tcp://localhost.evil.org:1"):
        assert not is_local(address), address


def test_mock_drivers_on_a_local_port_are_a_simulation() -> None:
    """協定模擬器放在 TCP 埠上仍是模擬，結果不會標成 hardware / a protocol simulator behind a TCP port is still a
    simulation; its results are not labelled hardware."""
    lab = Bench({})
    try:
        assert lab.conn.source == "simulation"
        assert all(i.simulated for i in lab.conn.instruments)
        apply_control(lab.conn.drivers, f"{HEAT}.power", 0.01)  # 不需要確認 / no approval needed
        lab.conn.approve(lambda _text: pytest.fail("a simulation asked"))
    finally:
        lab.close()


@pytest.mark.parametrize("name", ["scpi-heater", "scpi-tagger"])
def test_the_old_driver_names_say_what_changed(name: str) -> None:
    with pytest.raises(HardwareError, match=f"now called 'mock-{name}'") as err:
        find_plugin(name)
    assert err.value.code == "HW-E002"


# ---------------------------------------------------------------------------- every driver is guarded
@pytest.mark.platform_b1
def test_every_driver_a_lab_hands_out_is_guarded() -> None:
    seen: dict[str, object] = {}
    for device in (BENCH, device_path("b1_polarization"), device_path("p1_single_qubit")):
        names = ("voltage", "heater", "rotation", "delay", "tagger", "fpga")
        instruments = [{"id": n, "driver": f"mock-scpi-{n}", "address": "sim://memory"} for n in names]
        with open_lab(load_device(device), instruments=instruments) as lab:
            for f in fields(DriverSet):
                d = getattr(lab.drivers, f.name)
                seen |= {f.name: d} if d is not None and not isinstance(d, Mapping) else dict(d or {})
    memory = MemoryLab().drivers
    limits = SafetyLimits({"pump.average_power": Limit(0.0, 1.0, "test")})
    extra = guard_drivers(
        Guard(limits), memory.timing, memory.detectors, {LaserDriver: {"pump": memory.laser}}, {}, {"t": _Thermometer(3.0)}
    )  # fmt: skip
    seen |= {"laser": extra.laser, "monitor": extra.monitors["t"]}
    assert {"timing", "detectors", "heater", "switch", "eo", "tuning", "delay", "laser", "monitor"} <= set(
        seen
    )
    assert any(name.startswith(("hwp", "qwp")) for name in seen), sorted(seen)
    assert {name for name, d in seen.items() if not isinstance(d, GuardedInstrument)} == set()


def test_drivers_put_together_by_hand_must_be_a_simulated_lab() -> None:
    """不經 ``open_lab`` 就沒有安全限制、人工確認與讀回，所以不操作真實儀器 / without ``open_lab`` there are no safety
    limits, no approval and no read-back, so no real instrument is operated."""
    dev, memory = load_device(BENCH), MemoryLab()
    timing = memory.drivers.timing

    class Lab7(type(timing)):  # type: ignore[misc]
        def identify(self) -> dict[str, str]:
            return {"lab": "Lab-7"}

    bare = replace(memory.drivers, timing=Lab7(memory))
    backend, model = RealBackend(dev, bare), dev.realize(0).known()
    pir = backend.compile(_circuit()).physical_ir
    refused: list[Callable[[], object]] = [
        lambda: backend.load(pir),
        lambda: backend.trigger(1),
        lambda: backend.run(_circuit(), 10),
        lambda: run_calibration(bare, model, ["mzi_fringe"], targets=["mzi_a"], points=3, shots=10),
        lambda: ClosedLoopCalibrator(backend, backend.twin(), "all", [_circuit()]),
    ]
    for operate in refused:
        with pytest.raises(HardwareError, match="open_lab") as err:
            operate()
        assert err.value.code == "HW-E001"
    assert memory.values == {}
    RealBackend(dev, memory.drivers).load(pir)
    assert memory.values != {}


class _Thermometer(MonitorDriver):
    def __init__(self, value: float) -> None:
        self.value = value

    def read(self) -> Mapping[str, float]:
        return {"chip": self.value}


def test_a_monitor_without_a_number_is_hw_e003() -> None:
    memory = MemoryLab().drivers
    lab = guard_drivers(
        Guard(SafetyLimits({})), memory.timing, memory.detectors, {}, {}, {"t": _Thermometer(float("nan"))}
    )
    with pytest.raises(HardwareError, match=r"t\.chip") as err:
        lab.readings()
    assert err.value.code == "HW-E003"


# ---------------------------------------------------------------------------- a person approves first
def test_real_instruments_can_only_be_read_before_the_approval(real: Bench) -> None:
    d, model = real.conn.drivers, real.model
    assert real.conn.source == "hardware"
    assert d.heater is not None
    assert d.heater.get_power(HEAT) == 0.0
    pir = RealBackend(real.dev, d).compile(_circuit()).physical_ir
    refused: list[Callable[[], object]] = [
        lambda: apply_control(d, f"{HEAT}.power", 0.01),
        lambda: apply_control(d, "eo_e.voltage", 1.0),
        lambda: apply_control(d, "qd_h2.stark_voltage", 1.0),
        lambda: apply_control(d, "path_h1.delay_stage", 0.01),
        lambda: d.timing.configure_sequence(pir),
        lambda: d.timing.load_feedforward(()),
        lambda: d.timing.trigger(1),
        lambda: d.timing.synchronize(),
        lambda: d.timing.wait(0.0),
        lambda: d.detectors.start(),
        lambda: RealBackend(real.dev, d).run(_circuit(), 10),
        lambda: run_calibration(d, model, ["mzi_fringe"], targets=["mzi_a"], points=3, shots=10),
    ]
    for write in refused:
        with pytest.raises(HardwareError, match="a person must approve") as err:
            write()
        assert err.value.code == "HW-E009"
    d.detectors.stop()  # 沒有開始，就沒有要停止的 / nothing was started, so there is nothing to stop
    assert _changes(real) == []
    assert not real.conn.log


#: 只讀取的方法 / the methods that only read
_ANALOGUE = ("get_power", "get_voltage", "get_position", "get_angle")
_READS = {*_ANALOGUE, "get_emission", "get_counts", "get_timestamps", "read", "wait_until_ready"}


def test_no_method_of_any_interface_acts_before_the_approval() -> None:
    """走訪 spec §12.3 每個介面的每個方法：確認之前驅動只被要求讀取，確認之後每個方法都到得了驅動。
    Every method of every spec §12.3 interface: before the approval the drivers are only ever asked to read, and after
    it every method reaches its driver."""
    channels = (
        HeaterDriver, LaserDriver, EODriver, SourceTuningDriver, DelayStageDriver, WaveplateDriver, SwitchDriver,
    )  # fmt: skip
    drivers = {
        k: create_autospec(k, instance=True)
        for k in (*channels, MonitorDriver, PhotonDetectorDriver, TimingController)
    }
    for driver in drivers.values():
        for name in _ANALOGUE:
            if hasattr(driver, name):
                getattr(driver, name).return_value = 0.5
    controls = ("power", "average_power", "voltage", "stark_voltage", "delay_stage", "fast_axis_angle")
    guard = Guard(SafetyLimits({f"c.{f}": Limit(0.0, 1.0, "test") for f in controls}), real=True)
    d = guard_drivers(
        guard,
        drivers[TimingController],
        drivers[PhotonDetectorDriver],
        {k: {"c": drivers[k]} for k in channels},
        {"lab": "x"},
        {"m": drivers[MonitorDriver]},
    )
    guarded = (
        d.heater, d.laser, d.eo, d.tuning, d.delay, d.waveplates["c"], d.switch, d.monitors["m"], d.detectors, d.timing,
    )  # fmt: skip
    given: dict[str, object] = {"channel": "c", "on": True, "n_shots": 1, "pir": _pir(), "rules": ()}
    given |= {"slots": np.zeros(1, np.int64), "states": np.zeros(1)}
    for approved in (False, True):
        guard.gate = only(lambda _path, _value: True) if approved else None
        for (kind, driver), outer in zip(drivers.items(), guarded, strict=True):
            for name, method in inspect.getmembers(kind, inspect.isfunction):
                args = [given.get(p, 0.5) for p in list(inspect.signature(method).parameters)[1:]]
                driver.reset_mock()
                refused = None
                try:
                    getattr(outer, name)(*args)
                except HardwareError as exc:
                    refused = exc.code
                reached = {call[0] for call in driver.method_calls}
                where = f"{kind.__name__}.{name}"
                if name in ("connect", "identify"):  # open_lab 已經做過 / open_lab has done both already
                    assert (refused, reached) == (None, set()), where
                elif approved or name in _READS:
                    assert (refused, name in reached) == (None, True), where
                else:  # 沒有開始的記錄不必停止 / a recording that never started needs no stop
                    assert (refused, reached - _READS) == (None if name == "stop" else "HW-E009", set()), (
                        where
                    )


@pytest.mark.parametrize("answer", [False, None, "yes", "no", 1])
def test_only_a_clear_yes_approves(real: Bench, answer: object) -> None:
    with pytest.raises(HardwareError, match="not approved") as err:
        real.conn.approve(lambda _text: answer)  # type: ignore[arg-type,return-value]
    assert err.value.code == "HW-E009"
    with pytest.raises(HardwareError, match="HW-E009"):
        apply_control(real.conn.drivers, f"{HEAT}.power", 0.01)
    assert _changes(real) == []


def test_the_question_lists_instruments_controls_and_ranges(real: Bench) -> None:
    asked: list[str] = []
    real.conn.approve(lambda text: asked.append(text) is None)
    (text,) = asked
    heater = next(i for i in real.conn.instruments if i.id == "heater")
    assert f"heater: acme-heater @ {heater.address}" in text
    for line in (
        rf"{HEAT}\.power +0 mW … 60 mW",
        r"eo_e\.voltage +-3 V … 3 V",
        r"path_h1\.delay_stage +-200 mm … 200 mm",
    ):
        assert re.search(line, text), (line, text)
    apply_control(real.conn.drivers, f"{HEAT}.power", 0.01)
    assert real.hot() == {HEAT: 0.01}
    with pytest.raises(HardwareError, match="HW-E001"):  # 確認不會放寬安全範圍 / the safe range still holds
        apply_control(real.conn.drivers, f"{HEAT}.power", 0.07)


def test_the_approval_ends_with_the_connection(real: Bench) -> None:
    real.conn.approve(_yes)
    apply_control(real.conn.drivers, f"{HEAT}.power", 0.01)
    instruments = [
        {"id": i.id, "driver": i.plugin, "address": i.address, "channels": dict(i.channels)}
        for i in real.conn.instruments
    ]
    with (
        open_lab(real.dev, instruments=instruments, limits=real.limits) as again,
        pytest.raises(HardwareError, match="HW-E009"),
    ):
        apply_control(again.drivers, f"{HEAT}.power", 0.02)
    assert real.hot() == {HEAT: 0.01}


def test_one_real_instrument_is_enough(real: Bench) -> None:
    """其餘都是模擬時也要確認，且不能無人值守 / the rest being simulated changes nothing: a person approves, and nothing
    runs unattended."""
    heater = next(i for i in real.conn.instruments if i.id == "heater")
    instruments = [
        {"id": n, "driver": f"mock-scpi-{n}", "address": "sim://mocklab?seed=4"}
        for n in ("voltage", "delay", "tagger", "fpga")
    ] + [
        {
            "id": "heater",
            "driver": "acme-heater",
            "address": heater.address,
            "channels": dict(heater.channels),
        }
    ]
    with open_lab(real.dev, instruments=instruments, limits=real.limits) as lab:
        assert lab.source != "hardware"  # 結果不標成真實硬體 / its results are not labelled hardware
        for path in (f"{HEAT}.power", "eo_e.voltage"):
            with pytest.raises(HardwareError, match="HW-E009"):
                apply_control(lab.drivers, path, 0.01)
        backend = RealBackend(real.dev, lab.drivers)
        with pytest.raises(HardwareError, match="simulated labs only"):
            ClosedLoopCalibrator(backend, backend.twin(), ["mzi_fringe"], [_circuit()], 0.01, False)
        asked: list[str] = []
        lab.approve(lambda text: asked.append(text) is None)
        assert "acme-heater" in asked[0]
        assert "mock-scpi" not in asked[0]
        apply_control(lab.drivers, f"{HEAT}.power", 0.01)
    assert real.hot() == {HEAT: 0.01}


def test_a_rehearsal_does_not_ask(real: Bench) -> None:
    instruments = [
        {"id": i.id, "driver": i.plugin, "address": i.address, "channels": dict(i.channels)}
        for i in real.conn.instruments
    ]
    with open_lab(real.dev, instruments=instruments, limits=real.limits, dry_run=True) as lab:
        lab.approve(lambda _text: pytest.fail("a rehearsal asked"))
        apply_control(lab.drivers, f"{HEAT}.power", 0.01)
    assert _changes(real) == []


def _circuit() -> QuantumCircuit:
    qc = QuantumCircuit(1, 1, name="ry")
    qc.ry(1.0, 0)
    qc.measure(0, 0)
    return qc


# ---------------------------------------------------------------------------- the emission of a laser
def _pump(guard: Guard, driver: LaserDriver | None = None) -> tuple[LaserDriver, MemoryLab]:
    lab = MemoryLab()
    laser = guard_drivers(
        guard,
        lab.drivers.timing,
        lab.drivers.detectors,
        {LaserDriver: {"pump": driver or lab.drivers.laser}},
        {},
    ).laser
    assert laser is not None
    return laser, lab


def _laser_guard(**options: Any) -> Guard:
    limits = SafetyLimits({"pump.average_power": Limit(0.0, 0.02, "test")})
    return Guard(limits, wired=frozenset({"pump"}), **options)


def test_switching_a_laser_needs_the_approval_too() -> None:
    guard = _laser_guard(real=True)
    laser, lab = _pump(guard)
    for on in (True, False):
        with pytest.raises(HardwareError, match="HW-E009"):
            laser.set_emission("pump", on)
    assert lab.values == {}
    assert guard.scope() == {"pump.average_power": (0.0, 0.02), "pump.emission": (0.0, 1.0)}
    guard.gate = only(lambda path, _value: path in guard.scope())
    laser.set_emission("pump", True)
    assert laser.get_emission("pump")
    assert guard.runtime.get("pump.emission") == 1.0


def test_off_is_allowed_where_on_is_not() -> None:
    """確認範圍以外只能關：還原與暗計數不會因此卡住 / outside the approval a laser can only be switched off, so that
    putting things back never gets stuck."""
    guard = _laser_guard(real=True, gate=only(lambda _path, _value: False))
    laser, lab = _pump(guard)
    with pytest.raises(HardwareError, match=r"pump\.emission = 1\.0 is not covered"):
        laser.set_emission("pump", True)
    laser.set_emission("pump", False)
    assert lab.values == {"emission:pump": 0.0}


def test_a_laser_that_does_not_switch_is_a_critical_warning() -> None:
    """例如安全聯鎖沒有接通 / an open interlock, for instance."""

    class Interlocked(type(MemoryLab().drivers.laser)):  # type: ignore[misc]
        def set_emission(self, channel: str, on: bool) -> None:
            return None

    guard = _laser_guard()
    laser, _ = _pump(guard, Interlocked(MemoryLab()))
    laser.set_emission("pump", False)
    assert guard.warnings() == ()
    laser.set_emission("pump", True)
    (warning,) = guard.warnings()
    assert warning.startswith(f"{CRITICAL} pump.emission")
    assert "requested on, the instrument reports off" in warning
    assert guard.runtime.get("pump.emission") == 0.0


# ---------------------------------------------------------------------------- shots the tagger did not see
def test_shots_the_tagger_missed_are_no_empty_shots(real: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    """同步脈衝漏掉時報錯；否則少掉的 shot 會被當成沒有點擊 / a lost sync pulse is an error; the missing shots would
    otherwise count as shots without a click."""
    real.conn.approve(_yes)
    tagger = real.conn.drivers.detectors._d  # type: ignore[attr-defined]
    complete = tagger.get_timestamps
    monkeypatch.setattr(tagger, "get_timestamps", lambda: replace(complete(), n_shots=complete().n_shots - 1))
    with pytest.raises(HardwareError, match="100 shots were triggered and the time tagger saw 99") as err:
        RealBackend(real.dev, real.conn.drivers).run(_circuit(), 100)
    assert err.value.code == "HW-E003"
    assert real.hot() == {}
    with pytest.raises(HardwareError, match="the time tagger saw 199"):
        run_calibration(real.conn.drivers, real.model, ["mzi_fringe"], targets=["mzi_a"], points=5, shots=200)
    monkeypatch.undo()


# ---------------------------------------------------------------------------- conformance: no acting, no memory
def _violations(plugin: DriverPlugin) -> str:
    return "\n".join(check_plugin(plugin))


def test_conformance_finds_a_driver_that_acts_when_connecting() -> None:
    class Eager(MockScpiHeater):
        name = "eager"

        def create(self, transport: Transport, config: Mapping[str, Any]) -> Any:
            driver = super().create(transport, config)
            driver.set_power("alpha", 0.0)
            return driver

    assert "create() changes the instrument before anyone approved a write" in _violations(Eager())


def test_conformance_finds_remembered_values() -> None:
    class Remembers(MockScpiLaser):
        name = "remembers"

        def create(self, transport: Transport, config: Mapping[str, Any]) -> Any:
            driver, last = super().create(transport, config), {}
            power, emission = driver.set_power, driver.set_emission
            driver.set_power = lambda c, w: (power(c, w), last.__setitem__(c, w))
            driver.get_power = lambda c: last[c]
            driver.set_emission = lambda c, on: (emission(c, on), last.__setitem__(("on", c), on))
            driver.get_emission = lambda c: last["on", c]
            return driver

    found = _violations(Remembers())
    assert "alpha: reads 0.125 while the instrument is at 0.2; it must ask the instrument" in found
    assert "emission reads True after the instrument switched" in found


class _SdkHeater(DriverPlugin):
    """最小的 SDK 外掛；``checked`` 為假時 SDK 的例外會漏出去 / the smallest plug-in on an SDK; unless ``checked`` the
    exceptions of the SDK escape."""

    name = "sdk-heater"
    version = "1"
    implements = (HeaterDriver,)
    checked = True
    opened: Callable[[str], Any] = staticmethod(lambda serial: pytest.fail(f"opened {serial}"))

    def create(self, transport: Transport, config: Mapping[str, Any]) -> Any:
        sdk = transport.sdk(type(self).opened, lambda device: device.close())
        outputs, checked = {c: int(n) for c, n in config["channels"].items()}, self.checked

        class Driver(HeaterDriver):
            def connect(self, address: str) -> None:
                del address

            def _do(self, what: str, fn: Callable[[Any], Any]) -> Any:
                return sdk.call(what, fn) if checked else fn(sdk._link())

            def set_power(self, channel: str, watts: float) -> None:
                self._do("set_power", lambda d: d.write(outputs[channel], 1e3 * watts))  # mW

            def get_power(self, channel: str) -> float:
                return float(self._do("get_power", lambda d: 1e-3 * float(d.read(outputs[channel]))))

        return Driver()

    def simulator(self, backing: DriverSet, config: Mapping[str, Any]) -> Simulator:
        heater, name = backing.heater, {int(n): c for c, n in config["channels"].items()}
        assert heater is not None

        class Sim(SdkSimulator):
            device = types.SimpleNamespace(
                write=lambda n, mw: heater.set_power(name[n], 1e-3 * mw),
                read=lambda n: 1e3 * heater.get_power(name[n]),
            )

        return Sim()


def test_conformance_of_a_plug_in_on_an_sdk() -> None:
    assert check_plugin(_SdkHeater()) == []

    class Leaky(_SdkHeater):
        checked = False

    found = _violations(Leaky())
    assert "OSError on sim://broken, expected HW-E003" in found
    assert "on sim://garbage, expected HW-E003" in found


# ---------------------------------------------------------------------------- connections of a vendor's SDK
class _Device:
    def __init__(self, serial: str) -> None:
        self.serial, self.closed = serial, 0

    def close(self) -> None:
        self.closed += 1


def test_an_sdk_connection_reopens_after_a_failure_and_stays_closed_after_close() -> None:
    made: list[_Device] = []

    def connect(serial: str) -> _Device:
        made.append(_Device(serial))
        return made[-1]

    transport = open_transport("sdk://1947000ABC")
    assert made == []
    sdk = transport.sdk(connect, _Device.close)
    assert sdk.call("serial", lambda d: d.serial) == "1947000ABC"
    with pytest.raises(HardwareError, match=r"read failed \(unplugged\)") as err:
        sdk.call("read", _raise(OSError("unplugged")))
    assert err.value.code == "HW-E003"
    assert made[0].closed == 1
    for stop in (KeyboardInterrupt(), HardwareError("HW-E001", "x", "x")):  # 原樣傳出 / passed on as they are
        with pytest.raises(type(stop)):
            sdk.call("read", _raise(stop))
    assert sdk.call("serial", lambda d: d.serial) == "1947000ABC"
    assert [d.closed for d in made] == [1, 1, 1, 0]
    transport.close()
    assert made[-1].closed == 1
    with pytest.raises(HardwareError, match="the connection is closed"):
        sdk.call("serial", lambda d: d.serial)
    assert len(made) == 4


def _raise(exc: BaseException) -> Callable[[Any], Any]:
    def fn(_device: Any) -> Any:
        raise exc

    return fn


def test_wrong_combinations_of_address_and_driver_say_what_to_change() -> None:
    def absent(_serial: str) -> Any:
        raise ImportError("No module named 'Swabian'")

    def busy(_serial: str) -> Any:
        raise RuntimeError("in use by another program")

    sdk = open_transport("sdk://SN1")
    for act, hint in (
        (
            lambda: open_transport("sdk://SN1").sdk(absent, _Device.close),
            "proprietary SDK comes from its vendor",
        ),
        (lambda: open_transport("sdk://SN1").sdk(busy, _Device.close), "check power"),
        (lambda: sdk.query(b"*IDN?", 1.0), "use a tcp://"),
        (lambda: sdk.write(b"POW 1"), "use a tcp://"),
        (lambda: MemoryTransport().sdk(busy, _Device.close), "write the address as sdk://"),
    ):
        with pytest.raises(HardwareError) as err:
            act()
        assert err.value.code == "HW-E003"
        assert hint in (err.value.hint_en or "")
        assert err.value.hint_zh


class MemoryTransport(Transport):
    address = "tcp://h:1"

    def write(self, cmd: bytes) -> None:
        raise AssertionError(cmd)

    def query(self, cmd: bytes, timeout_s: float) -> bytes:
        raise AssertionError(cmd)


# ---------------------------------------------------------------------------- the example of docs/hardware.md
@pytest.fixture
def timetagger(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """docs/hardware.md 的完整範例，安裝成驅動 / the complete example of docs/hardware.md, installed as a driver."""
    text = (ROOT / "docs/hardware.md").read_text(encoding="utf-8")
    (source,) = [b for b in re.findall(r"```python\n(.*?)```", text, re.S) if "class TimeTaggerPlugin" in b]
    module = types.ModuleType("qcsope_timetagger")
    exec(compile(source, "docs/hardware.md", "exec"), module.__dict__)
    monkeypatch.setitem(sys.modules, "qcsope_timetagger", module)
    entry = re.search(r'^swabian-timetagger = "(.*)"$', text, re.M)
    assert entry is not None
    installed = plugin_module.driver_plugins()
    installed["swabian-timetagger"] = EntryPoint("swabian-timetagger", entry[1], plugin_module.GROUP)
    for where in (plugin_module, drivers_package):
        monkeypatch.setattr(where, "driver_plugins", lambda: installed)
    return module


class _Sdk:
    """Swabian SDK 中範例會用到的部分；標記來自 MockLab / the part of Swabian's SDK that the example uses; the tags come
    from a MockLab."""

    def __init__(self, simulator: Any) -> None:
        self.sim, self.open, self.lost, self.inputs = simulator, [], False, []

    def createTimeTagger(self, serial: str) -> _Sdk:
        self.open.append(serial)
        return self

    def freeTimeTagger(self, tagger: _Sdk) -> None:
        self.open.remove("1947000ABC")

    def sync(self) -> None:
        return None

    def TimeTagStream(self, tagger: _Sdk, n_max_events: int, channels: list[int]) -> _Sdk:
        self.inputs = channels
        self.sim.start(channels)
        return self

    def stop(self) -> None:
        self.tags = self.sim.stop()

    def getData(self) -> Any:
        inputs, ps = self.tags
        return types.SimpleNamespace(
            hasOverflows=self.lost, size=len(ps), getChannels=lambda: inputs, getTimestamps=lambda: ps
        )


def test_the_documented_tagger_measures_like_the_built_in_one(
    timetagger: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = find_plugin("swabian-timetagger")
    assert check_plugin(plugin) == []
    assert find_plugin(part="Swabian:TT-Ultra").name == "swabian-timetagger"
    fits = []
    for ours in (
        False,
        True,
    ):  # 兩次都是同一顆模擬晶片、同一個 seed / the same simulated chip and seed both times
        bench = Bench({})
        instruments = [
            {"id": i.id, "driver": i.plugin, "address": i.address, "channels": dict(i.channels)}
            for i in bench.conn.instruments
        ]
        if ours:
            tagger = next(i for i in instruments if i["id"] == "tagger")
            sdk = _Sdk(plugin.simulator(bench.lab.drivers, {"channels": tagger["channels"]}))
            swabian = types.ModuleType("Swabian")
            swabian.TimeTagger = sdk  # type: ignore[attr-defined]
            monkeypatch.setitem(sys.modules, "Swabian", swabian)
            tagger |= {"driver": plugin.name, "address": "sdk://1947000ABC"}
        with open_lab(bench.dev, instruments=instruments, limits=bench.limits) as lab:
            lab.approve(_yes)
            cal = run_calibration(
                lab.drivers, bench.model, ["mzi_fringe"], targets=["mzi_a"], points=9, shots=500
            )
            fits.append({k: (p.value, p.sigma) for k, p in cal.entries().items()})
            if ours:
                assert sdk.open == ["1947000ABC"]
                assert sdk.inputs == [8, *(int(n) for n in tagger["channels"].values())]
                sdk.lost = True
                with pytest.raises(HardwareError, match="time tags were lost") as err:
                    RealBackend(bench.dev, lab.drivers).run(_circuit(), 50)
                assert err.value.code == "HW-E003"
        bench.close()
    assert fits[0] == fits[1]
    assert sdk.open == []  # 關閉實驗室時釋放 / released when the lab was closed
    monkeypatch.setitem(sys.modules, "Swabian", None)
    with pytest.raises(HardwareError, match="the SDK of the vendor is not installed"):
        open_transport("sdk://1947000ABC").sdk(timetagger.Tagger, timetagger.Tagger.close)


def test_the_documented_tagger_numbers_shots_by_the_sync_pulses(timetagger: types.ModuleType) -> None:
    tags = [(1, 10), (8, 1000), (1, 1250), (2, 1900), (8, 2000), (8, 3010), (2, 3020), (-1, 3050)]

    class Sim(SdkSimulator):
        def start(self, inputs: list[int]) -> None:
            return None

        def stop(self) -> tuple[list[int], list[int]]:
            return [i for i, _ in tags if i > 0], [t for i, t in tags if i > 0]

    sim = Sim()
    sim.device = sim
    from qcsope.integration.drivers.lab import SimulatorTransport

    driver = timetagger.TaggerDriver(SimulatorTransport("sim://x", sim), {"channels": {"a": 1, "b": "2"}})
    driver.start()
    driver.stop()
    ev = driver.get_timestamps()
    assert ev.n_shots == 3
    assert ev.shot.tolist() == [
        0,
        0,
        2,
    ]  # 第一個脈衝之前的點擊不屬於任何 shot / a click before the first pulse is in no shot
    assert [ev.detector_table[j] for j in ev.detector] == ["a", "b", "b"]
    assert np.allclose(ev.t_click_s - ev.shot * ev.slot_s, [250e-12, 900e-12, 10e-12], atol=1e-15)
    assert driver.get_counts() == {"a": 2, "b": 2}


def test_lab_drivers_lists_the_plug_in(
    timetagger: types.ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["lab", "drivers"]) == 0
    assert "swabian-timetagger" in capsys.readouterr().out


def test_switch_patterns_need_the_approval() -> None:
    lab = MemoryLab()
    guard = Guard(SafetyLimits({}), real=True)
    drivers = guard_drivers(
        guard, lab.drivers.timing, lab.drivers.detectors, {SwitchDriver: {"demux": lab.drivers.switch}}, {}
    )
    assert drivers.switch is not None
    with pytest.raises(HardwareError, match="HW-E009"):
        drivers.switch.load_sequence("demux", np.zeros(1, np.int64), np.zeros(1))
    assert lab.sequences == {}
