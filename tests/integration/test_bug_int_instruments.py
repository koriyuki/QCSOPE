"""bug.md INT-01、02、03、06、07、31、32、33、34：儀器失敗後的還原、安全限制檔、驅動指令。

bug.md INT-01, 02, 03, 06, 07, 31, 32, 33, 34: recovery after instrument failures, safety files, driver commands.
"""

from __future__ import annotations

import socket
import sys
import threading
import types
from collections.abc import Callable, Iterator, Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any, ClassVar

import numpy as np
import pytest

from qcsope.backends import RealBackend
from qcsope.backends.drivers import HeaterDriver, SourceTuningDriver, apply_control, put_back
from qcsope.backends.mocklab import MockLab
from qcsope.calibration import run_calibration
from qcsope.calibration.session import LabSession
from qcsope.cli import main
from qcsope.errors import HardwareError
from qcsope.experiment.presets import device_path
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device
from qcsope.integration import open_pack
from qcsope.integration.closed_loop import ClosedLoopCalibrator
from qcsope.integration.drivers import Limit, SafetyLimits, Transport, find_plugin, open_lab, open_transport
from qcsope.integration.drivers.lab import wiring
from qcsope.integration.drivers.memory import MemoryLab
from qcsope.integration.drivers.reference import ScpiHeater, ScpiTimeTagger
from qcsope.integration.drivers.safety import WRITABLE, load_safety_file
from qcsope.integration.drivers.transport import TcpTransport

BENCH = device_path("p1_lab_bench")
SAFETY = load_safety_file(open_pack("standin").path("safety.yaml"))
Hook = Callable[["Server", bytes], bool]
_QUERY = TcpTransport.query


class Server:
    """真的 TCP 埠後面的協定模擬器；``lose`` 決定哪些回應會遺失，每條連線都接受。由用戶端在送出查詢前決定
    （``_query``），因此忙碌的機器上慢一點的正常回應不會被當成遺失。
    A protocol simulator behind a real TCP port; ``lose`` picks the answers that get lost; it accepts every
    connection. The client decides before it sends the query (``_query``), so a slow ordinary answer on a
    busy machine never counts as lost."""

    at: ClassVar[dict[str, Server]] = {}

    def __init__(self, handle: Callable[[bytes], bytes | None], lose: Hook | None = None) -> None:
        self.handle, self.lose = handle, lose
        self.connections, self.asked = 0, 0
        self.losing, self.lost = False, threading.Semaphore(0)
        self.sent: list[bytes] = []
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.address = f"tcp://127.0.0.1:{self.sock.getsockname()[1]}"
        self.at[self.address] = self
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        with suppress(OSError):
            while True:
                conn, _ = self.sock.accept()
                self.connections += 1
                threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        with suppress(OSError), conn, conn.makefile("rb") as lines:
            for line in lines:
                cmd = line.rstrip(b"\n")
                self.sent.append(cmd)
                ans = self.handle(cmd)
                if ans is not None and self.losing:
                    self.losing = False
                    self.lost.release()
                elif ans is not None:
                    conn.sendall(ans + b"\r\n")


class Bench:
    """每台儀器都是 TCP 伺服器的實驗室 / a lab whose instruments are all TCP servers."""

    def __init__(self, lose: Mapping[str, Hook]) -> None:
        self.dev = load_device(BENCH, preset="literature_2026")
        self.model = self.dev.realize(0).known()
        self.lab = MockLab(self.dev, seed=4)
        self.servers: dict[str, Server] = {}
        needs = wiring(self.dev)
        instruments = []
        for name in ("voltage", "heater", "delay", "tagger", "fpga"):
            plugin = find_plugin(f"scpi-{name}")
            chans = list(dict.fromkeys(c for k in plugin.implements for c in needs.get(k, ())))
            channels = {c: str(i) for i, c in enumerate(chans, 1)}
            config = {"channels": channels, "tuning_channels": needs[SourceTuningDriver]}
            sim = plugin.simulator(self.lab.drivers, config)
            self.servers[name] = Server(sim.handle, lose.get(name))
            address = self.servers[name].address
            instruments.append(
                {"id": name, "driver": plugin.name, "address": address, "channels": channels, "options": {}}
            )
        self.limits = SafetyLimits.from_device(self.dev, SAFETY)
        self.conn = open_lab(self.dev, instruments=instruments, limits=self.limits)

    def hot(self) -> dict[str, float]:
        """儀器上仍開著的加熱器 / the heaters still on at the instrument."""
        heater = self.lab.drivers.heater
        assert heater is not None
        channels = wiring(self.dev)[HeaterDriver]
        return {c: heater.get_power(c) for c in channels if heater.get_power(c)}

    def close(self) -> None:
        self.conn.close()
        for s in self.servers.values():
            s.sock.close()


def _query(transport: TcpTransport, cmd: bytes, _timeout_s: float) -> bytes:
    """遺失的回應很快逾時，其他的有充分時間；伺服器處理完遺失的查詢後才繼續。
    A lost answer times out soon, the others have ample time; go on only after the server handled the lost query."""
    server = Server.at[transport.address]
    if server.lose is None or not server.lose(server, cmd):
        return _QUERY(transport, cmd, 60.0)
    server.losing = True
    try:
        return _QUERY(transport, cmd, 0.05)
    finally:
        assert server.lost.acquire(timeout=60.0)


def _once(n: int, suffix: bytes) -> Hook:
    """第 n 個以 ``suffix`` 結尾的查詢沒有回應 / the n-th query ending in ``suffix`` gets no answer."""

    def lose(server: Server, cmd: bytes) -> bool:
        server.asked += cmd.endswith(suffix)
        return server.asked == n and cmd.endswith(suffix)

    return lose


def _dies(n: int, suffix: bytes) -> Hook:
    def lose(server: Server, cmd: bytes) -> bool:
        server.asked += cmd.endswith(suffix)
        return server.asked >= n

    return lose


@pytest.fixture
def bench(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Bench]]:
    made: list[Bench] = []
    monkeypatch.setattr(TcpTransport, "query", _query)

    def make(lose: Mapping[str, Hook] | None = None) -> Bench:
        made.append(Bench(lose or {}))
        return made[-1]

    yield make
    for b in made:
        b.close()


# ---------------------------------------------------------------------------------- INT-01
def test_bug_int_01_one_late_answer_does_not_leave_the_heater_on(bench: Callable[..., Bench]) -> None:
    b = bench({"heater": _once(8, b"POW?")})
    with pytest.raises(HardwareError, match="HW-E003") as err:
        run_calibration(b.conn.drivers, b.model, ["mzi_fringe"], targets=["mzi_a"], points=15, shots=200)
    assert b.hot() == {}
    assert b.servers["heater"].connections == 2
    assert b.conn.drivers.heater is not None
    assert b.conn.drivers.heater.get_power("mzi_a.internal_phase") == 0.0
    (note,) = err.value.__notes__
    assert "every touched control was restored" in note
    assert "mzi_a.internal_phase.power" in note


def test_bug_int_01_a_dead_heater_supply_is_reported_by_name(bench: Callable[..., Bench]) -> None:
    b = bench({"heater": _dies(8, b"POW?")})
    with pytest.raises(HardwareError, match="no answer") as err:
        run_calibration(b.conn.drivers, b.model, ["mzi_fringe"], targets=["mzi_a"], points=15, shots=200)
    note = "\n".join(err.value.__notes__)
    assert "NOT restored" in note
    assert "mzi_a.internal_phase.power → 0" in note
    assert "mzi_b" not in note


def test_bug_int_01_after_a_failure_only_initial_values_are_written(bench: Callable[..., Bench]) -> None:
    b = bench({"tagger": _once(4, b"TAGS?")})
    with pytest.raises(HardwareError):
        run_calibration(b.conn.drivers, b.model, ["mzi_fringe"], targets=["mzi_a"], points=15, shots=200)
    fourth = [i for i, r in enumerate(b.conn.log) if r.path == "trigger"][3]
    after = [r for r in b.conn.log[fourth + 1 :]]
    rt = b.dev.runtime_state()
    assert {r.path for r in after} == {"mzi_a.internal_phase.power", "mzi_a.external_phase.power"}
    assert all(r.value == (rt.get(r.path) if rt.has(r.path) else 0.0) for r in after)
    assert b.hot() == {}


def test_bug_int_01_a_closed_connection_stays_closed() -> None:
    sim = ScpiHeater().simulator(MemoryLab().drivers, {"channels": {"h": "1"}})
    server = Server(sim.handle)
    t = open_transport(server.address)
    assert t.query(b"SOUR1:POW?", 60.0) == b"0.0"
    t.close()
    with pytest.raises(HardwareError, match="connection is closed"):
        t.write(b"SOUR1:POW 0.01")
    assert server.connections == 1
    server.sock.close()


class _Port:
    """pyserial／pyvisa 物件的替身：可以斷線，也可以回應太晚 / stands in for a pyserial or pyvisa object that can
    be unplugged or answer late."""

    opened = 0
    fail = False
    late = b""
    lab = MemoryLab()

    def __init__(self, *_: Any, **__: Any) -> None:
        type(self).opened += 1
        self.timeout, self.out = 0.0, b""
        self.handle = ScpiHeater().simulator(self.lab.drivers, {"channels": {"h": "1"}}).handle

    def write(self, data: bytes) -> None:
        if type(self).fail:
            type(self).fail = False
            raise OSError("unplugged")
        ans = self.handle(data.rstrip(b"\n"))
        self.out = self.late + (b"" if ans is None else ans + b"\r\n")

    write_raw = write

    def read_until(self, term: bytes) -> bytes:
        line, sep, self.out = self.out.partition(term)
        return line + sep

    def read(self, size: int) -> bytes:
        out, self.out, type(self).late = self.out or self.late, b"", b""
        return out[:size]

    def read_raw(self) -> bytes:
        if not self.out:
            raise OSError("timeout")
        return self.read_until(b"\n")

    def reset_input_buffer(self) -> None:
        self.out = b""

    def close(self) -> None:
        return None


@pytest.mark.parametrize("address", ["serial:///dev/ttyUSB0", "visa://USB0::1::INSTR"])
def test_bug_int_01_serial_and_visa_reopen_after_a_failure(
    address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    port = type("Port", (_Port,), {"lab": MemoryLab()})
    serial = types.ModuleType("serial")
    serial.Serial, serial.SerialException = port, OSError  # type: ignore[attr-defined]
    visa = types.ModuleType("pyvisa")
    visa.errors = types.SimpleNamespace(Error=OSError)  # type: ignore[attr-defined]
    visa.ResourceManager = lambda: types.SimpleNamespace(open_resource=port)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "serial", serial)
    monkeypatch.setitem(sys.modules, "pyvisa", visa)
    heater = ScpiHeater().create(open_transport(address), {"channels": {"h": 1}})
    heater.set_power("h", 0.02)
    port.fail = True
    with pytest.raises(HardwareError, match="HW-E003"):
        heater.set_power("h", 0.03)
    heater.set_power("h", 0.0)
    assert port.opened == 2
    assert port.lab.values == {"heater:h": 0.0}


def test_bug_int_01_a_late_serial_answer_is_not_taken_for_the_next_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    port = type("Port", (_Port,), {"lab": MemoryLab()})
    serial = types.ModuleType("serial")
    serial.Serial, serial.SerialException = port, OSError  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "serial", serial)
    t = open_transport("serial:///dev/ttyUSB0")
    monkeypatch.setattr(port, "read_until", lambda *_: b"")
    with pytest.raises(HardwareError, match="no complete answer"):
        t.query(b"SOUR1:POW?", 0.01)
    monkeypatch.setattr(port, "read_until", _Port.read_until)
    port.late = b"0.0125\r\n"  # 逾時之後才到 / arrives after the timeout
    assert t.query(b"*OPC?", 0.01) == b"1"


# ---------------------------------------------------------------------------------- INT-02
def test_bug_int_02_restore_tries_every_control(bench: Callable[..., Bench]) -> None:
    dead = False
    b = bench({"heater": lambda *_: dead})
    session = LabSession(b.conn.drivers, b.model)
    heat = "mzi_a.internal_phase.power"
    moved = {heat: 0.01, "eo_e.voltage": 1.5, "qd_h2.stark_voltage": 0.7}
    session._touched.update(dict.fromkeys(moved, 0.0))
    for path, value in moved.items():
        apply_control(b.conn.drivers, path, value)
    dead = True
    with pytest.raises(HardwareError, match="NOT restored") as err:
        session.restore()
    lab = b.lab.drivers
    assert lab.eo is not None
    assert lab.tuning is not None
    assert (lab.eo.get_voltage("eo_e"), lab.tuning.get_voltage("qd_h2")) == (0.0, 0.0)
    assert heat in err.value.message_en
    assert "eo_e" not in err.value.message_en
    assert "qd_h2" not in err.value.message_en
    assert session.touched == (heat,)
    dead = False
    session.restore()  # 儀器恢復後可以再試 / works once the instrument is back
    assert session.touched == ()
    assert b.hot() == {}


def test_bug_int_02_an_interrupt_while_restoring_names_what_is_left(bench: Callable[..., Bench]) -> None:
    b = bench()
    session = LabSession(b.conn.drivers, b.model)
    session._touched.update({"eo_e.voltage": 0.0, "qd_h2.stark_voltage": 0.0})

    def gate(path: str, _value: float | None) -> None:
        if path == "qd_h2.stark_voltage":
            raise KeyboardInterrupt

    b.conn.guard.gate = gate
    with pytest.raises(KeyboardInterrupt) as err:
        session.restore()
    assert "qd_h2.stark_voltage" in err.value.__notes__[0]
    assert "eo_e" not in err.value.__notes__[0]


def test_bug_int_02_refusals_are_not_retried() -> None:
    calls: list[str] = []

    def act(name: str, code: str) -> Callable[[], None]:
        def run() -> None:
            calls.append(name)
            if code:
                raise HardwareError(code, "x", "x")

        return run

    failed = put_back({"a": act("a", "HW-E003"), "b": act("b", ""), "c": act("c", "HW-E001")})
    assert calls == ["a", "b", "c", "a"]
    assert sorted(failed) == ["a", "c"]


def test_bug_int_02_the_command_line_prints_what_was_not_restored(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(*_: Any, **__: Any) -> int:
        exc = HardwareError("HW-E003", "壞了", "broken")
        exc.add_note("⚠ mzi_a.internal_phase.power NOT restored")
        raise exc

    monkeypatch.setattr("qcsope.cli_hardware.calibrate_with_lab", fail)
    assert main(["calibrate", "--device", str(BENCH)]) == 1
    assert "mzi_a.internal_phase.power NOT restored" in capsys.readouterr().err


# ---------------------------------------------------------------------------------- INT-03
@pytest.mark.parametrize(
    ("key", "why"),
    [
        ("type:mzi.power", "mzi has no writable field 'power'"),
        ("type:mzi.control.internal_phase.power", "writable: internal_phase.power, external_phase.power"),
        ("type:mzii.internal_phase.power", "mzii has no writable field"),
        ("type:mzi.voltage", "mzi has no writable field 'voltage'"),
        ("mzi_typo.internal_phase.power", "has no component 'mzi_typo'"),
        ("mzi_*.internal_phase.power", "globs are not supported"),
        ("mzi_a.power", "mzi has no writable field 'power'"),
    ],
)
def test_bug_int_03_a_limit_that_matches_nothing_is_an_error(key: str, why: str, tmp_path: Path) -> None:
    f = tmp_path / "safety.yaml"
    unit = "V" if key.endswith("voltage") else "mW"
    f.write_text(
        f'safety_schema: "1.0"\nlimits:\n  "{key}": {{min: 0, max: 0.001, unit: {unit}}}\n', encoding="utf-8"
    )
    with pytest.raises(HardwareError, match="HW-E010") as err:
        SafetyLimits.from_device(load_device(BENCH), load_safety_file(f))
    assert why in str(err.value)


def test_bug_int_03_a_type_the_device_lacks_is_fine() -> None:
    dev = load_device(BENCH)
    given = {
        "type:half_wave_plate.fast_axis_angle": Limit(-1.0, 1.0, "f"),
        "type:mzi.internal_phase.power": Limit(0.0, 0.02, "f"),
        "mzi_a.internal_phase.power": Limit(0.0, 0.01, "f"),
    }
    got = SafetyLimits.from_device(dev, given).limits
    assert (got["mzi_a.internal_phase.power"].hi, got["mzi_b.internal_phase.power"].hi) == (0.01, 0.02)


@pytest.mark.parametrize("path", sorted(BENCH.parent.glob("*.qhdl.yaml")), ids=lambda p: p.stem)
def test_bug_int_03_every_wired_channel_can_be_limited(path: Path) -> None:
    dev = load_device(path)
    suffix = {
        "HeaterDriver": "power",
        "EODriver": "voltage",
        "SourceTuningDriver": "stark_voltage",
        "DelayStageDriver": "delay_stage",
        "WaveplateDriver": "fast_axis_angle",
        "LaserDriver": "average_power",
    }
    for kind, channels in wiring(dev).items():
        for channel in channels if kind.__name__ in suffix else ():
            cid, _, rest = f"{channel}.{suffix[kind.__name__]}".partition(".")
            assert rest in WRITABLE[dev.components[cid].type]


# ---------------------------------------------------------------------------------- INT-06
def test_bug_int_06_an_occupied_dataset_folder_is_refused_before_measuring(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("qcsope.integration.drivers.open_lab", lambda *_, **__: pytest.fail("lab opened"))
    (tmp_path / "old").mkdir()
    (tmp_path / "old/manifest.json").write_text("{}", encoding="utf-8")
    (tmp_path / "file").write_text("", encoding="utf-8")
    for target, why in (("old", "already holds a dataset"), ("file/run", "is not a folder")):
        argv = ["calibrate", "--device", str(BENCH), "--save-data", str(tmp_path / target)]
        assert main([*argv, "--out", str(tmp_path / "cal")]) == 1
        assert why in capsys.readouterr().err
    assert not (tmp_path / "cal").exists()


def test_bug_int_06_measurements_survive_a_target_that_became_unusable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def occupied(*args: Any, **kw: Any) -> Any:
        cal = run_calibration(*args, **kw, targets=["mzi_a"], points=15)
        (tmp_path / "data").mkdir()
        (tmp_path / "data/manifest.json").write_text("{}", encoding="utf-8")
        return cal

    monkeypatch.setattr("qcsope.calibration.run_calibration", occupied)
    argv = ["calibrate", "--device", str(BENCH), "--routines", "mzi_fringe", "--shots", "500"]
    assert main([*argv, "--save-data", str(tmp_path / "data"), "--out", str(tmp_path / "cal")]) == 0
    assert (tmp_path / "cal/calibration.json").is_file()
    (kept,) = tmp_path.glob("cal-data-*/manifest.json")
    assert str(kept.parent) in capsys.readouterr().out


def test_bug_int_06_finished_scans_are_kept_when_a_later_step_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fails(*args: Any, **kw: Any) -> Any:
        run_calibration(*args, **kw, targets=["mzi_a"], points=15)
        raise HardwareError("HW-E003", "斷線", "gone")

    monkeypatch.setattr("qcsope.calibration.run_calibration", fails)
    argv = ["calibrate", "--device", str(BENCH), "--routines", "mzi_fringe", "--shots", "500"]
    assert main([*argv, "--save-data", str(tmp_path / "data"), "--out", str(tmp_path / "cal")]) == 1
    assert (tmp_path / "data/scans/001.csv").is_file()
    assert str(tmp_path / "data") in capsys.readouterr().err


# ---------------------------------------------------------------------------------- INT-07
def test_bug_int_07_numpy_values_reach_the_wire_as_plain_numbers(bench: Callable[..., Bench]) -> None:
    b = bench()
    v = np.linspace(0.0, 1e-3, 3)[1]
    for path in (
        "mzi_a.internal_phase.power",
        "eo_e.voltage",
        "qd_h2.stark_voltage",
        "path_h1.delay_stage",
    ):
        apply_control(b.conn.drivers, path, v)
        assert type(b.conn.log[-1].value) is float
    assert b.conn.runtime.get("mzi_a.internal_phase.power") == 5e-4
    assert not [c for s in b.servers.values() for c in s.sent if b"np." in c]


@pytest.mark.parametrize(
    ("name", "call"),
    [
        ("scpi-laser", lambda d, v: d.set_power("c", v)),
        ("scpi-heater", lambda d, v: d.set_power("c", v)),
        ("scpi-voltage", lambda d, v: d.set_voltage("c", v)),
        ("scpi-rotation", lambda d, v: d.move_to(v)),
        ("scpi-delay", lambda d, v: d.set_position("c", v)),
        ("scpi-fpga", lambda d, v: d.wait(v)),
    ],
)
def test_bug_int_07_every_reference_driver_formats_numpy_values(
    name: str, call: Callable[[Any, Any], None]
) -> None:
    sent: list[bytes] = []

    class Wire(Transport):
        address = "tcp://test"

        def write(self, cmd: bytes) -> None:
            sent.append(cmd)

        def query(self, cmd: bytes, timeout_s: float) -> bytes:
            return b"1" if cmd == b"*OPC?" else b"0"

    driver = find_plugin(name).create(Wire(), {"channels": {"c": 1}, "channel": "1"})
    call(driver, np.float64(0.25))
    assert len(sent) == 1
    float(sent[0].split()[-1])


# ---------------------------------------------------------------------------------- INT-31
def test_bug_int_31_a_failed_trigger_stops_the_tagger(bench: Callable[..., Bench]) -> None:
    b = bench({"fpga": _once(1, b"*OPC?")})
    with pytest.raises(HardwareError, match="OPC"):
        LabSession(b.conn.drivers, b.model).measure(["qd_a"], ["det_a0"], {}, 10)
    assert [c for c in b.servers["tagger"].sent if c.startswith(b"ACQ")] == [b"ACQ:STAR", b"ACQ:STOP"]
    backend = bench({"fpga": _once(1, b"*OPC?")})
    qc = QuantumCircuit(1, 1)
    qc.ry(1.0, 0)
    qc.measure(0, 0)
    real = RealBackend(backend.dev, backend.conn.drivers)
    with pytest.raises(HardwareError, match="OPC"):
        real.run(qc, 10)
    assert backend.servers["tagger"].sent[-2:] == [b"ACQ:STOP", b"SYST:ERR?"]


# ---------------------------------------------------------------------------------- INT-32
def test_bug_int_32_old_instrument_errors_are_not_blamed_on_a_new_command() -> None:
    lab = MemoryLab()
    sim = ScpiHeater().simulator(lab.drivers, {"channels": {"h": "1"}})
    server = Server(sim.handle)
    earlier = open_transport(server.address)
    for _ in range(3):
        earlier.write(b"NONSENSE 1")
    assert earlier.query(b"*IDN?", 60.0)
    heater = ScpiHeater().create(open_transport(server.address), {"channels": {"h": 1}})
    heater.set_power("h", 0.01)
    assert lab.values == {"heater:h": 0.01}
    with pytest.raises(HardwareError, match="instrument error"):
        heater.send("NONSENSE 2")
    heater.set_power("h", 0.0)
    earlier.close()
    server.sock.close()


# ---------------------------------------------------------------------------------- INT-33
@pytest.mark.parametrize(
    "answer", [b'{"1": "many"}', b'{"1": 1.5}', b'{"1": -2}', b'{"1": null}', b'{"1": NaN}']
)
def test_bug_int_33_impossible_counts_are_a_transport_error(answer: bytes) -> None:
    class Wire(Transport):
        address = "tcp://test"

        def write(self, cmd: bytes) -> None:
            return None

        def query(self, cmd: bytes, timeout_s: float) -> bytes:
            return answer

    tagger = ScpiTimeTagger().create(Wire(), {"channels": {"det": 1}})
    with pytest.raises(HardwareError, match="HW-E003"):
        tagger.get_counts()


# ---------------------------------------------------------------------------------- INT-34
def test_bug_int_34_a_failed_loop_puts_the_benchmark_controls_back(bench: Callable[..., Bench]) -> None:
    b = bench({"tagger": _once(2, b"TAGS?")})
    qc = [QuantumCircuit(1, 1, name=f"c{i}") for i in range(2)]
    for i, c in enumerate(qc):
        c.ry(1.0 + i, 0)
        c.measure(0, 0)
    backend = RealBackend(b.dev, b.conn.drivers)
    loop = ClosedLoopCalibrator(
        backend, backend.twin(), ["mzi_fringe"], qc, require_human_approval=False, shots=50
    )
    with pytest.raises(HardwareError, match="TAGS"):
        loop.step()
    assert max(r.value or 0.0 for r in b.conn.log if r.path.endswith("phase.power")) > 0
    assert b.hot() == {}
    assert b.conn.guard.gate is None


def test_bug_int_31_a_failed_dark_run_restores_lasers_and_tagger(tmp_path: Path) -> None:
    base = str(device_path("p1_calibration_bench"))[: -len(".qhdl.yaml")]
    text = BENCH.read_text(encoding="utf-8").replace(
        "p1_calibration_bench", base
    )  # include 的路徑 / its include
    lasers = "".join(
        f"  - id: {c}\n    type: pulsed_laser\n    fidelity: L1\n    design:\n"
        "      wavelength: {value: 925, unit: nm}\n      repetition_rate: {value: 80, unit: MHz}\n"
        "      pulse_fwhm: {value: 5, unit: ps}\n      average_power: {value: 20, unit: mW}\n"
        "    ports: {out: {kind: optical_out}}\n"
        for c in ("pump_a", "pump_b")
    )
    f = tmp_path / "bench.qhdl.yaml"
    f.write_text(text + "components:\n" + lasers, encoding="utf-8")
    lab = MemoryLab(("d",))
    laser = lab.drivers.laser
    assert laser is not None
    for c in ("pump_a", "pump_b"):
        laser.set_emission(c, True)
    switch = laser.set_emission

    def stuck(channel: str, on: bool) -> None:
        if on and channel == "pump_a":
            raise HardwareError("HW-E003", "卡住", "stuck")
        switch(channel, on)

    def wait(_seconds: float) -> None:
        assert not laser.get_emission("pump_a")
        assert lab.recording
        raise HardwareError("HW-E003", "斷線", "gone")

    laser.set_emission = stuck  # type: ignore[method-assign]
    lab.drivers.timing.wait = wait  # type: ignore[method-assign]
    with pytest.raises(HardwareError, match="gone") as err:
        LabSession(lab.drivers, load_device(f).realize(0).known()).dark_scan(["d"], 1.0)
    assert laser.get_emission("pump_b")
    assert not lab.recording
    (note,) = err.value.__notes__
    assert "pump_a.emission" in note
