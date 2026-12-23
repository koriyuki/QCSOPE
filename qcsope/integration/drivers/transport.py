"""儀器連線（spec §12.6.4）/ instrument connections (spec §12.6.4).

位址 / addresses::

    tcp://192.168.0.20:5025                 LAN 儀器（SCPI raw socket）/ LAN instrument
    visa://USB0::0x1313::0x8078::P1::INSTR  VISA（需要 pyvisa）/ VISA (needs pyvisa)
    serial:///dev/ttyUSB0?baud=115200       序列埠（需要 pyserial；Windows 寫 serial://COM3）/ serial port
    sim://mocklab?seed=1                    協定模擬器，背後是 MockLab / protocol simulator on a MockLab
    sim://memory                            協定模擬器，只記住寫入的值 / protocol simulator, memory only

任何連線失敗、逾時或儀器回報的錯誤都是 HW-E003，不會被當成量測值。
Every connection failure, timeout or instrument-reported error is HW-E003; none is read as a measurement.
"""

from __future__ import annotations

import socket
import time
from abc import ABC, abstractmethod
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

from qcsope.errors import HardwareError

__all__ = [
    "SerialTransport",
    "TcpTransport",
    "Transport",
    "VisaTransport",
    "open_transport",
    "split_address",
    "transport_error",
]

_TERM = b"\n"


def transport_error(address: str, zh: str, en: str) -> HardwareError:
    """HW-E003。"""
    return HardwareError(
        "HW-E003",
        f"{address}：{zh}",
        f"{address}: {en}",
        "檢查電源、接線與位址",
        "check power, cabling and the address",
    )


class Transport(ABC):
    """送出與接收位元組 / sends and receives bytes.

    ``cmd`` 不含結尾字元；``query`` 的回應也已去掉結尾 / ``cmd`` carries no terminator and the answer of
    ``query`` has it removed.
    """

    address: str = ""

    @abstractmethod
    def write(self, cmd: bytes) -> None: ...

    @abstractmethod
    def query(self, cmd: bytes, timeout_s: float) -> bytes: ...

    def close(self) -> None:
        """關閉連線；沒有資源的 transport 不需覆寫 / close the connection (override if there is one)."""
        return None


class TcpTransport(Transport):
    """TCP raw socket。"""

    def __init__(self, host: str, port: int, timeout_s: float = 5.0) -> None:
        self.address = f"tcp://{host}:{port}"
        self._buf = b""
        try:
            self._sock = socket.create_connection((host, port), timeout=timeout_s)
        except OSError as exc:
            raise transport_error(self.address, f"無法連線（{exc}）", f"cannot connect ({exc})") from exc

    def write(self, cmd: bytes) -> None:
        try:
            self._sock.sendall(cmd + _TERM)
        except OSError as exc:
            raise transport_error(self.address, f"寫入失敗（{exc}）", f"write failed ({exc})") from exc

    def query(self, cmd: bytes, timeout_s: float) -> bytes:
        self.write(cmd)
        end = time.monotonic() + timeout_s
        while _TERM not in self._buf:
            left = end - time.monotonic()
            if left <= 0:
                raise self._timeout(cmd, timeout_s)
            self._sock.settimeout(left)
            try:
                chunk = self._sock.recv(1 << 16)
            except TimeoutError as exc:
                raise self._timeout(cmd, timeout_s) from exc
            except OSError as exc:
                raise transport_error(self.address, f"讀取失敗（{exc}）", f"read failed ({exc})") from exc
            if not chunk:
                raise transport_error(self.address, "儀器關閉了連線", "the instrument closed the connection")
            self._buf += chunk
        line, _, self._buf = self._buf.partition(_TERM)
        return line.rstrip(b"\r")

    def _timeout(self, cmd: bytes, timeout_s: float) -> HardwareError:
        # 遲到的回應會被誤認為下一個查詢的答案，所以逾時後關閉連線 / a late answer would be taken for the
        # next query's, so the connection is closed after a timeout
        self.close()
        name = cmd[:40].decode("ascii", "replace")
        return transport_error(
            self.address,
            f"'{name}' 在 {timeout_s:g} s 內沒有回應",
            f"no answer to '{name}' in {timeout_s:g} s",
        )

    def close(self) -> None:
        self._sock.close()


class _LibraryTransport(Transport):
    """以第三方函式庫的物件讀寫 / reads and writes through a third-party library object."""

    _errors: tuple[type[BaseException], ...] = (OSError,)

    def __init__(self, address: str, handle: Any) -> None:
        self.address = address
        self._h = handle

    def _io(self, what: str, fn: Any) -> Any:
        try:
            return fn()
        except self._errors as exc:
            raise transport_error(self.address, f"{what} 失敗（{exc}）", f"{what} failed ({exc})") from exc

    def close(self) -> None:
        self._h.close()


class SerialTransport(_LibraryTransport):
    """序列埠（pyserial）/ a serial port (pyserial)."""

    def __init__(self, port: str, baud: int = 115_200, timeout_s: float = 5.0) -> None:
        address = f"serial://{port}"
        serial = _library("serial", "pyserial", address)
        self._errors = (OSError, serial.SerialException)
        try:
            handle = serial.Serial(port, baudrate=baud, timeout=timeout_s, write_timeout=timeout_s)
        except (OSError, ValueError, serial.SerialException) as exc:
            raise transport_error(address, f"無法開啟（{exc}）", f"cannot open ({exc})") from exc
        super().__init__(address, handle)

    def write(self, cmd: bytes) -> None:
        self._io("write", lambda: self._h.write(cmd + _TERM))

    def query(self, cmd: bytes, timeout_s: float) -> bytes:
        self._h.reset_input_buffer()
        self._h.timeout = timeout_s
        self.write(cmd)
        line = bytes(self._io("read", lambda: self._h.read_until(_TERM)))
        if not line.endswith(_TERM):
            raise transport_error(
                self.address, f"在 {timeout_s:g} s 內沒有完整回應", f"no complete answer in {timeout_s:g} s"
            )
        return line.rstrip(b"\r\n")


class VisaTransport(_LibraryTransport):
    """VISA 資源（pyvisa）/ a VISA resource (pyvisa)."""

    def __init__(self, resource: str, timeout_s: float = 5.0) -> None:
        address = f"visa://{resource}"
        pyvisa = _library("pyvisa", "pyvisa pyvisa-py", address)
        self._errors = (OSError, pyvisa.errors.Error)
        try:
            handle = pyvisa.ResourceManager().open_resource(resource)
        except (OSError, ValueError, pyvisa.errors.Error) as exc:
            raise transport_error(address, f"無法開啟（{exc}）", f"cannot open ({exc})") from exc
        handle.timeout = 1000.0 * timeout_s
        super().__init__(address, handle)

    def write(self, cmd: bytes) -> None:
        self._io("write", lambda: self._h.write_raw(cmd + _TERM))

    def query(self, cmd: bytes, timeout_s: float) -> bytes:
        self._h.timeout = 1000.0 * timeout_s
        self.write(cmd)
        return bytes(self._io("read", self._h.read_raw)).rstrip(b"\r\n")


def _library(module: str, package: str, address: str) -> Any:
    import importlib

    try:
        return importlib.import_module(module)
    except ImportError as exc:
        raise HardwareError(
            "HW-E003",
            f"{address} 需要 {package}",
            f"{address} needs {package}",
            f"pip install {package}",
            f"pip install {package}",
        ) from exc


def split_address(address: str) -> tuple[str, str, dict[str, str]]:
    """``scheme://target?key=value`` → (scheme, target, options)。

    Raises:
        HardwareError: HW-E003，沒有 scheme / no scheme.
    """
    scheme, sep, rest = address.partition("://")
    if not sep or not rest:
        raise transport_error(address, "位址格式錯誤", "malformed address")
    target, _, query = rest.partition("?")
    return scheme.lower(), unquote(target), dict(parse_qsl(query))


def open_transport(address: str, timeout_s: float = 5.0) -> Transport:
    """開啟真實儀器的連線（``sim://`` 由 :func:`~qcsope.integration.drivers.lab.open_lab` 處理）。
    Open a connection to a real instrument (``sim://`` is handled by ``open_lab``).

    Raises:
        HardwareError: HW-E003。
    """
    scheme, target, opts = split_address(address)
    if scheme == "tcp":
        url = urlsplit(address)
        try:
            host, port = url.hostname, url.port
        except ValueError:
            host, port = None, None
        if not host or port is None:
            raise transport_error(address, "需要 tcp://主機:埠", "needs tcp://host:port")
        return TcpTransport(host, port, timeout_s)
    if scheme == "serial":
        baud = opts.get("baud", "115200")
        if not baud.isdigit():
            raise transport_error(address, "baud 必須是整數", "baud must be an integer")
        return SerialTransport(target, int(baud), timeout_s)
    if scheme == "visa":
        return VisaTransport(target, timeout_s)
    raise transport_error(address, f"不支援的連線種類 '{scheme}'", f"unsupported transport '{scheme}'")
