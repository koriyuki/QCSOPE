"""AC-18.1、18.2、18.3：驅動外掛、協定模擬器、安全限制與預演（spec §12.6.4）。

AC-18.1, 18.2, 18.3: driver plug-ins, protocol simulators, safety limits and dry run (spec §12.6.4).
"""

from __future__ import annotations

import re
import socket
import sys
import threading
import types
from collections.abc import Iterator, Mapping
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml
from instrument_helpers import install_acme
from pack_helpers import use_packs, write_pack

from qcsope.backends import RealBackend
from qcsope.backends.drivers import (
    DriverSet,
    EODriver,
    HeaterDriver,
    LaserDriver,
    PhotonDetectorDriver,
    TimingController,
    WaveplateDriver,
    apply_control,
)
from qcsope.backends.mocklab import MockLab
from qcsope.calibration import run_calibration
from qcsope.errors import HardwareError, QCSOPEError
from qcsope.experiment.presets import device_path
from qcsope.hardware import load_device
from qcsope.integration import active_pack, open_pack
from qcsope.integration.drivers import (
    DRIVER_API,
    Limit,
    SafetyLimits,
    Transport,
    check_plugin,
    driver_plugins,
    find_plugin,
    open_lab,
    open_transport,
)
from qcsope.integration.drivers import plugin as plugin_module
from qcsope.integration.drivers.memory import MemoryLab
from qcsope.integration.drivers.mock_scpi import MockScpiHeater
from qcsope.integration.drivers.safety import load_safety_file
from qcsope.integration.readiness import check_pack, readiness

BENCH = device_path("p1_lab_bench")
B1 = device_path("b1_polarization")
WIDE = SafetyLimits.from_device(
    load_device(BENCH), load_safety_file(open_pack("standin").path("safety.yaml"))
)


@pytest.fixture(autouse=True)
def _acme(monkeypatch: pytest.MonkeyPatch) -> None:
    install_acme(monkeypatch)


def _memory(**extra: Any) -> list[dict[str, Any]]:
    names = ("voltage", "heater", "rotation", "delay", "tagger", "fpga")
    return [{"id": n, "driver": f"mock-scpi-{n}", "address": "sim://memory", **extra} for n in names]


# ---------------------------------------------------------------------------------- AC-18.1
def _entry(monkeypatch: pytest.MonkeyPatch, obj: object) -> EntryPoint:
    mod = types.ModuleType("acme_driver")
    mod.plugin = obj  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "acme_driver", mod)
    ep = EntryPoint("acme", "acme_driver:plugin", plugin_module.GROUP)
    installed = {**driver_plugins(), "acme": ep}
    monkeypatch.setattr(plugin_module, "driver_plugins", lambda: installed)
    return ep


def test_ac_18_1_reference_drivers_load_from_entry_points() -> None:
    names = set(driver_plugins())
    assert {
        "mock-scpi-laser",
        "mock-scpi-voltage",
        "mock-scpi-heater",
        "mock-scpi-rotation",
        "mock-scpi-tagger",
        "mock-scpi-fpga",
    } <= names
    assert find_plugin(part="QCSOPE-StandIn:TAGGER-16@0").name == "mock-scpi-tagger"
    for bad in ({"name": "nope"}, {"part": "NoVendor:X"}):
        with pytest.raises(HardwareError) as err:
            find_plugin(**bad)
        assert err.value.code == "HW-E002"


@pytest.mark.parametrize("version", ["2.0", "0.9", "1.7", "latest"])
def test_ac_18_1_wrong_driver_api_is_refused(version: str, monkeypatch: pytest.MonkeyPatch) -> None:
    class Acme(MockScpiHeater):
        name = "acme"
        driver_api = version

    _entry(monkeypatch, Acme)
    with pytest.raises(HardwareError) as err:
        plugin_module.find_plugin("acme")
    assert err.value.code == "HW-E002"
    assert DRIVER_API in err.value.message_en


def test_ac_18_1_third_party_driver_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    class Acme(MockScpiHeater):
        name = "acme"
        supported_parts = ("Acme:HEAT-*",)

    _entry(monkeypatch, Acme)
    assert plugin_module.find_plugin(part="Acme:HEAT-8@B").name == "acme"
    _entry(monkeypatch, object())
    with pytest.raises(HardwareError, match="HW-E002"):
        plugin_module.find_plugin("acme")


class _Server:
    """把協定模擬器放到真的 TCP 埠上 / a protocol simulator on a real TCP port."""

    def __init__(self, handler: Any) -> None:
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.address = f"tcp://127.0.0.1:{self.sock.getsockname()[1]}"
        self.handler = handler
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        try:
            conn, _ = self.sock.accept()
            with conn, conn.makefile("rb") as lines:
                for line in lines:
                    ans = self.handler(line.rstrip(b"\n"))
                    if ans is not None:
                        half = len(ans) // 2  # 分兩段送出 / sent in two pieces
                        conn.sendall(ans[:half])
                        conn.sendall(ans[half:] + b"\r\n")
        except OSError:
            return


@pytest.fixture
def heater_server() -> Iterator[tuple[_Server, MemoryLab]]:
    lab = MemoryLab()
    sim = MockScpiHeater().simulator(lab.drivers, {"channels": {"mzi_a.internal_phase": "3"}})
    server = _Server(sim.handle)
    yield server, lab
    server.sock.close()


def test_ac_18_1_tcp_transport(heater_server: tuple[_Server, MemoryLab]) -> None:
    server, lab = heater_server
    t = open_transport(server.address)
    d = MockScpiHeater().create(t, {"channels": {"mzi_a.internal_phase": 3}})
    d.set_power("mzi_a.internal_phase", 0.0125)
    assert lab.values == {"heater:mzi_a.internal_phase": 0.0125}
    assert d.get_power("mzi_a.internal_phase") == 0.0125
    with pytest.raises(HardwareError, match="HW-E010"):
        d.set_power("mzi_b.internal_phase", 0.0)  # 沒有接線 / not wired
    t.write(b"NONSENSE 1")
    with pytest.raises(HardwareError, match="Undefined header"):
        d.set_power("mzi_a.internal_phase", 0.001)
    t.close()


def test_ac_18_1_transport_failures_are_hw_e003() -> None:
    silent = _Server(lambda _: None)
    t = open_transport(silent.address)
    with pytest.raises(HardwareError, match="HW-E003"):
        t.query(b"*IDN?", 0.05)
    with pytest.raises(HardwareError, match="HW-E003"):
        t.query(b"*IDN?", 0.05)  # 逾時後連線已關閉，不會讀到遲來的答案 / closed after the timeout
    silent.sock.close()
    free = socket.create_server(("127.0.0.1", 0))
    port = free.getsockname()[1]
    free.close()
    for address in (f"tcp://127.0.0.1:{port}", "tcp://host", "gpib://1", "nothing", "serial://X?baud=fast"):
        with pytest.raises(HardwareError, match="HW-E003"):
            open_transport(address, 0.5)


class _Port:
    """pyserial 與 pyvisa 物件的替身 / stands in for pyserial and pyvisa objects."""

    def __init__(self, *args: Any, **kw: Any) -> None:
        self.args, self.kw, self.out, self.timeout = args, kw, b"", 0.0
        sim = MockScpiHeater().simulator(MemoryLab().drivers, {"channels": {"h": "1"}})
        self.handle = sim.handle

    def write(self, data: bytes) -> None:
        ans = self.handle(data.rstrip(b"\n"))
        self.out = b"" if ans is None else ans + b"\r\n"

    write_raw = write

    def read_until(self, term: bytes) -> bytes:
        return self.out

    def read_raw(self) -> bytes:
        if not self.out:
            raise OSError("timeout")
        return self.out

    def reset_input_buffer(self) -> None:
        self.out = b""

    def close(self) -> None:
        self.handle = lambda _: None


def test_ac_18_1_serial_and_visa_transports(monkeypatch: pytest.MonkeyPatch) -> None:
    serial = types.ModuleType("serial")
    serial.Serial, serial.SerialException = _Port, OSError  # type: ignore[attr-defined]
    visa = types.ModuleType("pyvisa")
    visa.errors = types.SimpleNamespace(Error=OSError)  # type: ignore[attr-defined]
    manager = types.SimpleNamespace(open_resource=_Port)
    visa.ResourceManager = lambda: manager  # type: ignore[attr-defined]
    for name in ("serial", "pyvisa"):
        monkeypatch.setitem(sys.modules, name, None)
    for address in ("serial:///dev/ttyUSB0?baud=9600", "visa://TCPIP0::1.2.3.4::INSTR"):
        with pytest.raises(HardwareError, match="pip install"):
            open_transport(address)
    monkeypatch.setitem(sys.modules, "serial", serial)
    monkeypatch.setitem(sys.modules, "pyvisa", visa)
    for address in ("serial:///dev/ttyUSB0?baud=9600", "visa://TCPIP0::1.2.3.4::INSTR"):
        t = open_transport(address)
        d = MockScpiHeater().create(t, {"channels": {"h": 1}})
        d.set_power("h", 0.02)
        assert d.get_power("h") == 0.02
        t.close()
        with pytest.raises(HardwareError, match="HW-E003"):
            t.query(b"*IDN?", 0.01)


# ---------------------------------------------------------------------------------- AC-18.2
@pytest.mark.parametrize("name", sorted(driver_plugins()))
def test_ac_18_2_reference_drivers_conform(name: str) -> None:
    if name.startswith("qcodes-"):
        pytest.importorskip("qcodes")  # extra [lab]
    assert check_plugin(find_plugin(name)) == []


def test_ac_18_2_the_six_instrument_classes_are_covered() -> None:
    kinds = {k for n in driver_plugins() for k in find_plugin(n).implements}
    six = {LaserDriver, EODriver, HeaterDriver, WaveplateDriver, PhotonDetectorDriver, TimingController}
    assert six <= kinds


def test_ac_18_2_conformance_finds_a_faulty_driver() -> None:
    class WrongUnit(MockScpiHeater):
        name = "wrong"

        def create(self, transport: Transport, config: Mapping[str, Any]) -> Any:
            good = super().create(transport, config)
            send = good.set_power
            good.set_power = lambda c, w: send(c, 1e3 * w)  # 送出 mW / sends mW
            return good

    class Silent(MockScpiHeater):
        name = "silent"

        def create(self, transport: Transport, config: Mapping[str, Any]) -> Any:
            return MemoryLab().drivers.heater  # 不碰連線 / never touches the connection

    assert any("wrote" in p for p in check_plugin(WrongUnit()))
    assert any("no error on sim://broken" in p for p in check_plugin(Silent()))


def test_ac_18_2_calibration_over_the_wire_equals_direct_drivers() -> None:
    """同一個 MockLab：經協定與直接呼叫的擬合結果位元相同 / bit-identical results over the protocol."""
    dev = load_device(BENCH, preset="literature_2026")
    model = dev.realize(0).known()
    out = []
    with open_lab(dev) as lab:
        assert (lab.source, lab.missing) == ("mocklab", ())
        for drivers in (lab.drivers, MockLab(dev, seed=4).drivers):
            cal = run_calibration(drivers, model, ["mzi_fringe"], targets=["mzi_a"], points=15, shots=2000)
            out.append({k: (p.value, p.sigma) for k, p in cal.entries().items()})
        # 儀器回報的狀態進入 RuntimeState / the reported state goes into the RuntimeState
        assert lab.runtime.get("mzi_a.internal_phase.power") == 0.0
        writes = [r for r in lab.log if r.path == "mzi_a.internal_phase.power"]
        assert max(r.readback or 0.0 for r in writes) > 0.02
    assert out[0] == out[1]


# ---------------------------------------------------------------------------------- AC-18.3
class _Wire(Transport):
    """記下送出的每個指令 / records every command sent."""

    address = "tcp://test"
    sent: list[bytes]

    def __init__(self) -> None:
        self.sent = []

    def write(self, cmd: bytes) -> None:
        self.sent.append(cmd)

    def query(self, cmd: bytes, timeout_s: float) -> bytes:
        self.sent.append(cmd)
        return b"0" if cmd != b"*OPC?" else b"1"


def _real(dev: Any) -> list[dict[str, Any]]:
    """所有通道都寫明、位址為真實儀器 / every channel stated, real addresses."""
    with open_lab(dev, instruments=_memory(), limits=WIDE) as lab:
        return [
            {
                "id": i.id,
                "driver": i.plugin.replace("mock-scpi", "acme"),
                "address": "tcp://test:1",
                "channels": dict(i.channels),
            }
            for i in lab.instruments
        ]


@pytest.mark.parametrize(
    ("path", "ok", "bad"),
    [
        ("mzi_a.internal_phase.power", 0.06, 0.0601),
        ("mzi_a.internal_phase.power", 0.0, -1e-6),
        ("eo_e.voltage", 3.0, 3.1),
        ("qd_h2.stark_voltage", -3.0, -3.5),
        ("path_h1.delay_stage", 0.2, 0.21),
        ("mzi_a.internal_phase.power", 0.01, float("nan")),
    ],
)
def test_ac_18_3_writes_outside_the_limits_never_reach_the_wire(path: str, ok: float, bad: float) -> None:
    dev = load_device(BENCH)
    wire = _Wire()
    lab = open_lab(dev, instruments=_real(dev), limits=WIDE, opener=lambda *_: wire)
    lab.approve(lambda _text: True)
    wire.sent.clear()
    with pytest.raises(HardwareError) as err:
        apply_control(lab.drivers, path, bad)
    assert err.value.code == "HW-E001"
    assert wire.sent == []
    assert not lab.log
    apply_control(lab.drivers, path, ok)
    assert wire.sent


def test_ac_18_3_limits_come_from_the_design_and_can_only_tighten() -> None:
    dev = load_device(BENCH)
    p = "mzi_a.internal_phase.power"
    base = SafetyLimits.from_device(dev)
    assert (base.limits[p].lo, base.limits[p].hi) == (0.0, pytest.approx(0.06))
    assert SafetyLimits.from_device(dev, {p: Limit(0.0, 1.0, "file")}).limits[p].hi == pytest.approx(0.06)
    assert SafetyLimits.from_device(dev, {p: Limit(0.0, 0.02, "file")}).limits[p].hi == 0.02
    for kind in ("type:mzi.internal_phase.power", "mzi_b.internal_phase.power"):
        tight = SafetyLimits.from_device(dev, {kind: Limit(0.0, 0.02, "file")})
        assert tight.limits["mzi_b.internal_phase.power"].hi == 0.02
    with pytest.raises(HardwareError, match="HW-E001"):
        SafetyLimits.from_device(dev, {p: Limit(0.1, 0.2, "file")})
    # 沒有限制就不寫入 / no limit, no write
    with pytest.raises(HardwareError, match="has no safety limit"):
        base.check("path_h1", "delay_stage", 0.0)


def test_ac_18_3_laser_power_and_emission(tmp_path: Path) -> None:
    src = BENCH.read_text(encoding="utf-8").replace(
        "p1_calibration_bench", str(device_path("p1_calibration_bench"))[: -len(".qhdl.yaml")]
    )
    laser = (
        "components:\n  - id: pump\n    type: pulsed_laser\n    fidelity: L1\n    design:\n"
        "      wavelength: {value: 925, unit: nm}\n      repetition_rate: {value: 80, unit: MHz}\n"
        "      pulse_fwhm: {value: 5, unit: ps}\n      average_power: {value: 20, unit: mW}\n"
        "    ports: {out: {kind: optical_out}}\n"
    )
    f = tmp_path / "bench.qhdl.yaml"
    f.write_text(src + laser, encoding="utf-8")
    dev = load_device(f)
    instruments = [*_memory(), {"id": "laser", "driver": "mock-scpi-laser", "address": "sim://memory"}]
    lab = open_lab(dev, instruments=instruments, limits=SafetyLimits.from_device(dev, dict(WIDE.limits)))
    laser_driver = lab.drivers.laser
    assert laser_driver is not None
    apply_control(lab.drivers, "pump.average_power", 0.015)
    laser_driver.set_emission("pump", True)
    assert laser_driver.get_emission("pump")
    with pytest.raises(HardwareError, match="HW-E001"):
        apply_control(lab.drivers, "pump.average_power", 0.021)
    assert lab.runtime.get("pump.average_power") == 0.015


def test_ac_18_3_dry_run_opens_nothing_and_checks_everything() -> None:
    dev = load_device(BENCH, preset="literature_2026")
    model = dev.realize(0).known()
    instruments = _real(dev)

    def refuse(address: str, timeout_s: float) -> Transport:
        raise AssertionError(f"dry run opened {address}")

    lab = open_lab(dev, instruments=instruments, limits=WIDE, dry_run=True, opener=refuse)
    assert (lab.dry_run, lab.source) == (True, "simulation")
    run_calibration(lab.drivers, model, ["mzi_fringe"], targets=["mzi_a"], points=15, shots=2000)
    assert sum(r.path == "mzi_a.internal_phase.power" for r in lab.log) == 16  # 15 點 + 還原 / + restore
    with pytest.raises(HardwareError, match="HW-E001"):
        apply_control(lab.drivers, "eo_e.voltage", 50.0)
    with pytest.raises(AssertionError, match="opened"):
        open_lab(dev, instruments=instruments, limits=WIDE, opener=refuse)


def test_ac_18_3_a_failed_scan_puts_the_instruments_back() -> None:
    dev = load_device(BENCH, preset="literature_2026")
    limits = SafetyLimits({**WIDE.limits, "eo_e.voltage": Limit(-3.0, 1.0, "test")})
    lab = open_lab(dev, instruments=_memory(), limits=limits)
    with pytest.raises(HardwareError, match="HW-E001"):
        run_calibration(lab.drivers, dev.realize(0).known(), ["eo_vpi"], shots=100)
    assert lab.runtime.get("eo_e.voltage") == 0.0


# ---------------------------------------------------------------------------------- lab files
def _pack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, instruments: list[dict[str, Any]] | None) -> None:
    top: dict[str, Any] = {}
    d = tmp_path / "my_lab"
    d.mkdir(parents=True)
    if instruments is not None:
        doc = {"lab_schema": "1.0", "devices": {"*": {"instruments": instruments}}}
        (d / "lab.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
        limits = {k: {"min": v.lo, "max": v.hi, "unit": u} for k, v, u in (
            ("type:qd_single_photon_source.stark_voltage", Limit(-1, 1, ""), "V"),)}  # fmt: skip
        doc = {"safety_schema": "1.0", "limits": limits}
        (d / "safety.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
        top = {"drivers": "lab.yaml", "safety": "safety.yaml"}
    write_pack(tmp_path, "my_lab", **top)
    use_packs(tmp_path, monkeypatch, "my_lab")


def test_switching_the_pack_switches_the_instruments(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """同一行 ``open_lab(device)``：替代資料包是模擬器，真實資料包是真實儀器 / the same call opens simulators or
    real instruments, depending on the pack."""
    dev = load_device(BENCH)
    assert open_lab(dev).source == "mocklab"
    _pack(tmp_path, monkeypatch, _real(dev))
    assert active_pack().name == "my_lab"
    wire = _Wire()
    lab = open_lab(dev, opener=lambda *_: wire)
    assert (lab.source, lab.missing) == ("hardware", ())
    ident = lab.drivers.timing.identify()
    assert ident["source"] == "hardware"
    assert "twin_level" not in ident
    assert (lab.guard.limits.limits["qd_h2.stark_voltage"].hi) == 1.0
    assert RealBackend(dev, lab.drivers).identity["source"] == "hardware"
    items = {i.key: i.status for i in readiness(active_pack())}
    assert (items["drivers"], items["safety"]) == ("real", "real")
    check_pack(tmp_path / "my_lab")


def test_a_real_pack_never_falls_back_to_simulators(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dev = load_device(BENCH)
    _pack(tmp_path, monkeypatch, None)
    with pytest.raises(HardwareError, match="has no drivers entry"):
        open_lab(dev)


def test_one_simulated_instrument_makes_the_lab_a_simulation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dev = load_device(BENCH)
    mixed = _real(dev)
    mixed[0]["address"] = "sim://memory"
    _pack(tmp_path, monkeypatch, mixed)
    lab = open_lab(dev, opener=lambda *_: _Wire())
    assert lab.source == lab.drivers.timing.identify()["source"] == "simulation"
    assert {i.key: i.status for i in readiness(active_pack())}["drivers"] == "stand_in"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"channels": {}}, "must state channels"),
        ({"channels": {"mzi_z.internal_phase": 1}}, "has no channels"),
        ({"channels": {"mzi_a.internal_phase": 1, "mzi_b.internal_phase": 1}}, "share one"),
        ({"driver": "acme-tagger"}, "already provided|has no channels"),
    ],
)
def test_wiring_mistakes_are_reported(change: dict[str, Any], message: str) -> None:
    dev = load_device(BENCH)
    ins = [{**i, **change} if i["id"] == "heater" else i for i in _real(dev)]
    with pytest.raises(HardwareError, match=message) as err:
        open_lab(dev, instruments=ins, limits=WIDE, opener=lambda *_: _Wire())
    assert err.value.code == "HW-E010"


def test_double_wiring_and_missing_instruments() -> None:
    dev = load_device(BENCH)
    twice = [*_memory(), {"id": "h2", "driver": "mock-scpi-heater", "address": "sim://memory"}]
    with pytest.raises(HardwareError, match="already wired"):
        open_lab(dev, instruments=twice, limits=WIDE)
    with pytest.raises(HardwareError, match="TimingController"):
        open_lab(dev, instruments=[i for i in _memory() if i["id"] != "fpga"], limits=WIDE)
    lab = open_lab(dev, instruments=[i for i in _memory() if i["id"] != "delay"], limits=WIDE)
    assert lab.missing == ("DelayStageDriver:path_h1",)
    with pytest.raises(QCSOPEError, match="BACK-E004"):
        apply_control(lab.drivers, "path_h1.delay_stage", 0.0)


@pytest.mark.parametrize(
    "text",
    [
        "limits: {}",
        'safety_schema: "1.0"\nlimits: {"eo_e.voltage": {min: 0, max: 1, unit: W}}',
        'safety_schema: "1.0"\nlimits: {"eo_e.voltage": {min: 2, max: 1, unit: V}}',
        'safety_schema: "1.0"\nlimits: {"eo_e.voltage": {min: 0, unit: V}}',
        'safety_schema: "1.0"\nlimits: {"eo_e.colour": {min: 0, max: 1, unit: V}}',
        "a: [",
    ],
)
def test_malformed_safety_files(text: str, tmp_path: Path) -> None:
    f = tmp_path / "safety.yaml"
    f.write_text(text, encoding="utf-8")
    with pytest.raises(HardwareError, match="HW-E010"):
        load_safety_file(f)


@pytest.mark.platform_b1
def test_wave_plate_mounts_over_the_wire() -> None:
    dev = load_device(B1)
    lab = open_lab(dev, instruments=_memory())
    plates: DriverSet = lab.drivers
    apply_control(plates, "hwp0.fast_axis_angle", np.radians(22.5))
    apply_control(plates, "qwp0.fast_axis_angle", np.radians(-45.0))
    assert np.degrees(plates.waveplates["hwp0"].get_angle()) == pytest.approx(22.5)
    assert np.degrees(lab.runtime.get("qwp0.fast_axis_angle")) == pytest.approx(-45.0)


# ---------------------------------------------------------------------------------- AC-18.6
def test_ac_18_6_hardware_tests_are_skipped_by_default(request: pytest.FixtureRequest) -> None:
    conftest = (request.config.rootpath / "tests/conftest.py").read_text(encoding="utf-8")
    assert re.search(r'get\("QCSOPE_HARDWARE"\) == "1"', conftest)
    text = Path(__file__).with_name("test_ac_18_hardware.py").read_text(encoding="utf-8")
    assert "pytestmark = pytest.mark.hardware" in text
