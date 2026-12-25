"""bug-2.md G-01、G-03、G-04：EO 時序電壓的單位與安全限制、中斷後的連線、結束後的輸出。

bug-2.md G-01, G-03, G-04: units and safety limits of timed EO voltages, connections after an interrupt, outputs
after the end.
"""

from __future__ import annotations

import json
import sys
import types
from collections.abc import Callable
from dataclasses import replace
from typing import Any, ClassVar

import pytest
from instrument_helpers import Bench

from qcsope.backends import RealBackend
from qcsope.backends.executor import pir_runtime
from qcsope.calibration import run_calibration
from qcsope.compiler.pir import Instruction, PhysicalIR, validate_pir_against_device
from qcsope.errors import HardwareError, PIRError, QCSOPEError
from qcsope.frontend import QuantumCircuit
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
