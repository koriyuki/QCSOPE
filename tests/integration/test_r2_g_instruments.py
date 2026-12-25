"""bug-2.md G-01、G-03、G-04：EO 時序電壓的單位與安全限制、中斷後的連線、結束後的輸出。

bug-2.md G-01, G-03, G-04: units and safety limits of timed EO voltages, connections after an interrupt, outputs
after the end.
"""

from __future__ import annotations

import json
import sys
import threading
import time
import types
from collections.abc import Callable
from dataclasses import replace
from typing import Any, ClassVar

import pytest
from instrument_helpers import Bench, Server, once

from qcsope.backends import RealBackend
from qcsope.backends.drivers import apply_control
from qcsope.backends.executor import pir_runtime
from qcsope.calibration import run_calibration
from qcsope.compiler.pir import Instruction, PhysicalIR, validate_pir_against_device
from qcsope.errors import CRITICAL, HardwareError, PIRError, QCSOPEError
from qcsope.frontend import QuantumCircuit
from qcsope.integration.closed_loop import ApprovalRequest, ClosedLoopCalibrator
from qcsope.integration.drivers import open_transport
from qcsope.integration.drivers.transport import TcpTransport

EO = "eo_e"  # ±1.5 V_π = ±3 V


def _circuit(theta: float = 1.0, name: str = "c") -> QuantumCircuit:
    qc = QuantumCircuit(1, 1, name=name)
    qc.ry(theta, 0)
    qc.measure(0, 0)
    return qc


def _with_eo(backend: RealBackend, *drives: tuple[float, str | None]) -> PhysicalIR:
    """電路的 PIR，加上時序中的 EO 電壓；經過 JSON，與手寫的檔案相同 / the circuit's PIR plus timed EO voltages, by
    way of JSON, as a hand-written file."""
    pir = backend.compile(_circuit()).physical_ir
    eo = tuple(Instruction(k, 0.0, "set_eo_phase", EO, v, u) for k, (v, u) in enumerate(drives))
    return PhysicalIR.loads(replace(pir, instructions=(*pir.instructions, *eo)).dumps())


def _wire(b: Bench) -> list[bytes]:
    """所有儀器收到的寫入（查詢除外）/ the writes that reached any instrument, queries excluded."""
    return [c for s in b.servers.values() for c in s.sent if not c.split(b" ")[0].endswith(b"?")]


# ---------------------------------------------------------------------------------- G-01
class _Interrupted:
    """第 ``n`` 次接收時按下 Ctrl-C；那個回應稍後仍會送達舊連線 / Ctrl-C during the ``n``-th receive; that answer
    still arrives on the old connection."""

    def __init__(self, sock: Any, n: int = 1) -> None:
        self._sock, self._left = sock, n

    def recv(self, size: int) -> bytes:
        self._left -= 1
        if self._left == 0:
            raise KeyboardInterrupt
        return bytes(self._sock.recv(size))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._sock, name)


def _interrupt(b: Bench, instrument: str, n: int) -> None:
    (link,) = [t for t in b.conn._transports if t.address == b.servers[instrument].address]
    assert isinstance(link, TcpTransport)
    link._sock = _Interrupted(link._sock, n)  # type: ignore[assignment]


def test_r2_g_01_after_ctrl_c_every_answer_belongs_to_its_own_question(bench: Callable[..., Bench]) -> None:
    b = bench()
    heater = b.conn.drivers.heater
    assert heater is not None
    wanted = {"mzi_a.internal_phase": 0.005, "mzi_a.external_phase": 0.012, "mzi_b.internal_phase": 0.0}
    for channel, power in wanted.items():
        heater.set_power(channel, power)
    _interrupt(b, "heater", 1)
    with pytest.raises(KeyboardInterrupt):
        heater.get_power("mzi_a.internal_phase")
    for channel in ("mzi_a.external_phase", "mzi_b.internal_phase", "mzi_a.internal_phase"):
        assert heater.get_power(channel) == wanted[channel]
    assert b.servers["heater"].connections == 2


@pytest.mark.parametrize("n", [15, 16])  # 一次在 POW?、一次在 SYST:ERR? / once at POW?, once at SYST:ERR?
def test_r2_g_01_an_interrupted_calibration_reports_its_restore_truthfully(
    n: int, bench: Callable[..., Bench]
) -> None:
    b = bench()
    _interrupt(b, "heater", n)
    with pytest.raises(KeyboardInterrupt) as err:
        run_calibration(b.conn.drivers, b.model, ["mzi_fringe"], targets=["mzi_a"], points=15, shots=200)
    assert b.hot() == {}
    (note,) = err.value.__notes__
    assert "every touched control was restored" in note


def test_r2_g_01_an_interrupted_command_cannot_act_after_the_restore() -> None:
    """儀器分別處理每條連線：舊連線上還沒執行的設定不能晚於還原 / the instrument serves each connection on its own: a
    setting still waiting on the old one must not come after the restore."""
    state, done = {"power": 0.0}, threading.Event()

    def handle(cmd: bytes) -> bytes | None:
        name, _, value = cmd.partition(b" ")
        if name == b"POW":
            if float(value):  # 慢的儀器 / a slow instrument
                time.sleep(0.3)
            state["power"] = float(value)
            if state["power"]:
                done.set()
            return None
        return b"0" if name == b"ERR?" else str(state["power"]).encode()

    server = Server(handle)
    link = open_transport(server.address)
    assert isinstance(link, TcpTransport)
    link._sock = _Interrupted(link._sock)  # type: ignore[assignment]
    link.write(b"POW 5")
    with pytest.raises(KeyboardInterrupt):
        link.query(b"ERR?", 30.0)
    link.write(b"POW 0")  # 還原 / the restore
    assert link.query(b"ERR?", 30.0) == b"0"
    assert done.wait(30.0)
    assert link.query(b"POW?", 30.0) == b"0.0"
    link.close()
    server.sock.close()


class _LateSession:
    """pyvisa／pyserial 物件的替身：第一次讀取被 Ctrl-C 中斷，回應之後才到 / stands in for a pyvisa or pyserial
    object: Ctrl-C interrupts the first read, and the answer arrives afterwards."""

    #: 儀器端的輸出佇列，不隨連線消失 / the instrument's output queue outlives a session
    queue: ClassVar[list[bytes]] = []
    interrupts: ClassVar[list[str]] = []
    timeout = 0.0

    def __init__(self, *_: Any, **__: Any) -> None:
        return None

    def write(self, data: bytes) -> None:
        self.queue.append(b"answer to " + data)

    write_raw = write

    def read_until(self, _term: bytes = b"\n") -> bytes:
        if self.interrupts:
            raise KeyboardInterrupt(self.interrupts.pop())
        return self.queue.pop(0) if self.queue else b""

    def read_raw(self) -> bytes:
        return self.read_until()

    def read(self, _size: int) -> bytes:
        return self.queue.pop(0) if self.queue else b""

    def reset_input_buffer(self) -> None:
        """回應還沒到，沒有東西可清 / the answer has not arrived yet, so there is nothing to clear."""

    def clear(self) -> None:
        self.queue.clear()

    def close(self) -> None:
        return None


@pytest.mark.parametrize("address", ["serial:///dev/ttyUSB0", "visa://USB0::1::INSTR"])
def test_r2_g_01_serial_and_visa_do_not_shift_either(address: str, monkeypatch: pytest.MonkeyPatch) -> None:
    port = type("Port", (_LateSession,), {"queue": [], "interrupts": ["Ctrl-C"]})
    serial = types.ModuleType("serial")
    serial.Serial, serial.SerialException = port, OSError  # type: ignore[attr-defined]
    visa = types.ModuleType("pyvisa")
    visa.errors = types.SimpleNamespace(Error=OSError)  # type: ignore[attr-defined]
    visa.ResourceManager = lambda: types.SimpleNamespace(open_resource=port)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "serial", serial)
    monkeypatch.setitem(sys.modules, "pyvisa", visa)
    link = open_transport(address)
    with pytest.raises(KeyboardInterrupt):
        link.query(b"SOUR1:POW?", 1.0)
    assert link.query(b"SOUR2:POW?", 1.0) == b"answer to SOUR2:POW?"
    assert link.query(b"SOUR3:POW?", 1.0) == b"answer to SOUR3:POW?"


# ---------------------------------------------------------------------------------- G-04
@pytest.mark.parametrize(
    ("value", "unit", "code"),
    [
        (50.0, "V", "HW-E001"),
        (50.0, None, "HW-E001"),
        (50.0, "", "HW-E001"),
        (0.05, "kV", "HW-E001"),
        (50_000.0, "mV", "HW-E001"),
        (
            1.0,
            "rad",
            "PIR-E003",
        ),  # 1 V 在限制內，但 rad 不是電壓 / 1 V is within limits, but rad is no voltage
        (1.0, "volts", "PIR-E003"),
    ],
)
def test_r2_g_04_a_refused_eo_voltage_leaves_every_instrument_alone(
    value: float, unit: str | None, code: str, bench: Callable[..., Bench]
) -> None:
    b = bench()
    backend = RealBackend(b.dev, b.conn.drivers)
    # 第一個值合法，後面的才超出：整份 PIR 先檢查 / the first value is fine, a later one is not: all is checked first
    pir = _with_eo(backend, (1.0, "V"), (value, unit))
    with pytest.raises(QCSOPEError) as err:
        backend.run(pir, 10)
    assert err.value.code == code
    assert _wire(b) == []
    assert b.conn.log == []


@pytest.mark.parametrize(("value", "unit"), [(2.0, None), (2.0, ""), (2000.0, "mV"), (0.002, "kV")])
def test_r2_g_04_the_sequencer_gets_volts(
    value: float, unit: str | None, bench: Callable[..., Bench]
) -> None:
    b = bench()
    backend = RealBackend(b.dev, b.conn.drivers)
    pir = _with_eo(backend, (value, unit))
    assert backend.controls(pir)[f"{EO}.voltage@0"] == pytest.approx(2.0, rel=1e-15)
    backend.run(pir, 10)
    (loaded,) = [json.loads(c.split(b" ", 1)[1]) for c in b.servers["fpga"].sent if c.startswith(b"SEQ:LOAD")]
    (eo,) = [i for i in loaded["instructions"] if i["op"] == "set_eo_phase"]
    assert (eo["value"], eo["unit"]) == (pytest.approx(2.0, rel=1e-15), "V")
    # 虛擬後端讀到同樣的電壓 / the virtual back end reads the same voltage
    assert pir_runtime(b.model, pir).get(f"{EO}.voltage") == pytest.approx(2.0, rel=1e-15)


def test_r2_g_04_the_sequencer_itself_is_guarded(bench: Callable[..., Bench]) -> None:
    b = bench()
    pir = _with_eo(RealBackend(b.dev, b.conn.drivers), (0.05, "kV"))
    with pytest.raises(HardwareError, match="HW-E001"):
        b.conn.drivers.timing.configure_sequence(pir)
    assert _wire(b) == []


def test_r2_g_04_timed_voltages_need_the_approval_too(bench: Callable[..., Bench]) -> None:
    b = bench()
    backend = RealBackend(b.dev, b.conn.drivers)
    asked: list[tuple[str, float | None]] = []

    def gate(path: str, value: float | None) -> None:
        asked.append((path, value))
        if path == f"{EO}.voltage":
            raise HardwareError("HW-E009", "沒有確認", "not approved")

    b.conn.guard.gate = gate
    with pytest.raises(HardwareError, match="HW-E009"):
        backend.run(_with_eo(backend, (1500.0, "mV")), 10)
    assert (f"{EO}.voltage", 1.5) in asked
    assert _wire(b) == []


def test_r2_g_04_a_static_setting_in_another_unit_is_refused(bench: Callable[..., Bench]) -> None:
    b = bench()
    pir = RealBackend(b.dev, b.conn.drivers).compile(_circuit()).physical_ir
    path = ("mzi_a", "internal_phase.power")
    validate_pir_against_device(pir.with_setting(*path, 0.01, "W"), b.dev)
    validate_pir_against_device(pir.with_setting(*path, 0.01, ""), b.dev)
    for value, unit in ((0.01, "mW"), (0.01, "V")):  # 0.01 mW 會被當成 10 mW 寫入 / would be written as 10 mW
        with pytest.raises(PIRError, match="PIR-E003"):
            validate_pir_against_device(pir.with_setting(*path, value, unit), b.dev)


# ---------------------------------------------------------------------------------- G-03
OPTS: dict[str, Any] = {"mzi_fringe": {"points": 15, "shots": 2000, "targets": ["mzi_a"]}}


def _loop(b: Bench, approver: Callable[[ApprovalRequest], bool], tvd: float) -> ClosedLoopCalibrator:
    backend = RealBackend(b.dev, b.conn.drivers)
    return ClosedLoopCalibrator(
        backend,
        backend.twin(),
        ["mzi_fringe"],
        [_circuit(1.0, "a"), _circuit(1.6, "b")],
        tvd,
        approver=approver,
        shots=2000,
        options=OPTS,
    )


def _was_hot(b: Bench) -> bool:
    return any(r.path.startswith("mzi_a.") and (r.value or 0.0) > 0.0 for r in b.conn.log)


@pytest.mark.parametrize(
    ("tvd", "answers", "status", "applied"),
    [
        (0.9, (True, True), "accepted", True),
        (1e-9, (True, True), "alert", True),
        (0.9, (True, False), "awaiting_approval", False),
    ],
)
def test_r2_g_03_no_output_stays_on_after_a_loop(
    tvd: float, answers: tuple[bool, ...], status: str, applied: bool, bench: Callable[..., Bench]
) -> None:
    b = bench()
    hot_while_asked, queue = [], list(answers)

    def approver(_request: ApprovalRequest) -> bool:
        hot_while_asked.append(b.hot())
        return queue.pop(0)

    loop = _loop(b, approver, tvd)
    (report,) = loop.run(lambda r: True)
    assert (report.status, report.applied) == (status, applied)
    assert _was_hot(b)
    assert b.hot() == {}
    assert hot_while_asked == [{}, {}]
    # 接受的校正留下 / the applied calibration stays
    assert bool(loop.backend.calibration) is applied
    assert not any(CRITICAL in w for w in report.warnings)


def test_r2_g_03_no_output_stays_on_after_ctrl_c_at_the_prompt(bench: Callable[..., Bench]) -> None:
    b = bench()
    asked = []

    def approver(request: ApprovalRequest) -> bool:
        asked.append(request.stage)
        if len(asked) == 3:  # 第二次循環的第一個問題 / the first question of the second loop
            raise KeyboardInterrupt
        return True

    loop = _loop(b, approver, 1e-9)
    with pytest.raises(KeyboardInterrupt):
        loop.run(lambda r: r.accepted, 5)
    assert _was_hot(b)
    assert b.hot() == {}
    assert loop.backend.calibration != ()


def test_r2_g_03_an_output_that_stays_on_is_named(
    bench: Callable[..., Bench], monkeypatch: pytest.MonkeyPatch
) -> None:
    b = bench()
    loop = _loop(b, lambda _r: True, 0.9)
    restore = loop.backend.restore
    calls = []

    def fails_at_the_end() -> None:
        calls.append(1)
        if len(calls) == 2:  # 驗證之後 / after the verification
            monkeypatch.setattr(b.servers["heater"], "lose", lambda *_: True)
        restore()

    monkeypatch.setattr(loop.backend, "restore", fails_at_the_end)
    report = loop.step()
    assert (report.status, report.applied) == (
        "accepted",
        True,
    )  # 量到的校正沒有丟掉 / nothing measured is lost
    (warning,) = [w for w in report.warnings if w.startswith(CRITICAL)]
    assert "NOT restored" in warning
    assert "mzi_a.internal_phase.power" in warning
    assert set(loop.backend.touched) >= {"mzi_a.internal_phase.power", "mzi_a.external_phase.power"}


@pytest.mark.parametrize("dead", [False, True])
def test_r2_g_03_a_failed_run_restores_or_names_its_controls(dead: bool, bench: Callable[..., Bench]) -> None:
    b = bench({"tagger": once(1, b"TAGS?")})
    if (
        dead
    ):  # 時間標記器失敗之後加熱器電源也不再回應 / the heater supply stops answering after the tagger failed
        b.servers["heater"].lose = lambda *_: b.servers["tagger"].asked > 0
    with pytest.raises(HardwareError, match="TAGS") as err:
        RealBackend(b.dev, b.conn.drivers).run(_circuit(), 10)
    assert _was_hot(b)
    note = "\n".join(err.value.__notes__)
    assert ("NOT restored" if dead else "every touched control was restored") in note
    assert "mzi_a.internal_phase.power" in note
    if not dead:
        assert b.hot() == {}


def test_r2_g_03_an_interrupted_run_restores_its_controls(
    bench: Callable[..., Bench], monkeypatch: pytest.MonkeyPatch
) -> None:
    b = bench()
    backend = RealBackend(b.dev, b.conn.drivers)
    backend.run(_circuit(2.0), 10)
    assert b.hot() != {}  # 成功的執行保留設定 / a successful run keeps its settings

    def interrupted(_shots: int) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(backend, "trigger", interrupted)
    with pytest.raises(KeyboardInterrupt):
        backend.run(_circuit(), 10)
    assert b.hot() == {}
    assert backend.touched == ()


def test_r2_g_03_going_back_needs_no_approval_but_nothing_else_slips_through(
    bench: Callable[..., Bench],
) -> None:
    b = bench()
    loop = _loop(b, lambda _r: False, 0.9)
    path = "mzi_a.internal_phase.power"
    loop.backend.run(_circuit(), 10)
    with loop._writes(lambda _p, _v: False):
        with pytest.raises(HardwareError, match="HW-E009"):
            apply_control(b.conn.drivers, path, 1e-4)
        with pytest.raises(HardwareError, match="HW-E009"):  # 這次沒有動過的 / one that was not moved
            apply_control(b.conn.drivers, "mzi_b.internal_phase.power", 0.0)
        loop.backend.restore()
    assert b.hot() == {}
