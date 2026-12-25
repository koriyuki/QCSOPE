"""儀器連線（spec §12.6.4）/ instrument connections (spec §12.6.4).

位址 / addresses::

    tcp://192.168.0.20:5025                 LAN 儀器（SCPI raw socket）/ LAN instrument
    visa://USB0::0x1313::0x8078::P1::INSTR  VISA（需要 pyvisa）/ VISA (needs pyvisa)
    serial:///dev/ttyUSB0?baud=115200       序列埠（需要 pyserial；Windows 寫 serial://COM3）/ serial port
    sim://mocklab?seed=1                    協定模擬器，背後是 MockLab / protocol simulator on a MockLab
    sim://memory                            協定模擬器，只記住寫入的值 / protocol simulator, memory only

任何連線失敗、逾時或儀器回報的錯誤都是 HW-E003，不會被當成量測值。失敗或中斷（Ctrl-C）後連線作廢，下一個指令重新連線
（還原控制量需要），因此上一個查詢遲到的回應不會被當成下一個查詢的答案；指令不會自動重送。被中斷的指令可能還沒執行，所以
重新連線前先等它的回應（最多一次逾時），否則它會在還原之後才執行。``close()`` 之後不再連線。
Every connection failure, timeout or instrument-reported error is HW-E003; none is read as a measurement. A
failure or an interrupt (Ctrl-C) drops the connection and the next command opens a new one (restoring the
controls needs it), so the late answer to one query is never taken for the answer to the next; commands are
never sent again on their own. The instrument may not have carried out an interrupted command yet, so its
answer is waited for (one timeout at most) before the new connection; otherwise it could still act after the
controls were restored. Nothing is reopened after ``close()``.
"""

from __future__ import annotations

import contextlib
import socket
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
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
#: 序列線安靜這麼久就算沒有遲到的回應 / a serial line silent for this long holds no late answer
_QUIET_S = 0.2


def transport_error(
    address: str,
    zh: str,
    en: str,
    hint_zh: str = "檢查電源、接線與位址",
    hint_en: str = "check power, cabling and the address",
) -> HardwareError:
    """HW-E003；預設的建議適用於沒有回應的儀器 / HW-E003; the default hint suits an instrument that is silent."""
    return HardwareError("HW-E003", f"{address}：{zh}", f"{address}: {en}", hint_zh, hint_en)


def _is_closed(address: str) -> HardwareError:
    return transport_error(
        address,
        "連線已關閉",
        "the connection is closed",
        "close() 之後不能再使用；以 open_transport() 或 open_lab() 重新開啟",
        "it cannot be used after close(); open it again with open_transport() or open_lab()",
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


class _Dropping(Transport):
    """中途失敗就作廢連線的 transport / a transport that drops its connection when anything goes wrong."""

    #: 被中斷的指令還沒有回應：重新連線前最多等這麼久 / a command was interrupted before its answer came: wait
    #: this long at most before the connection is replaced
    _owed_s = 0.0

    @abstractmethod
    def _drop(self) -> None: ...

    def _outstanding(self, timeout_s: float) -> None:
        """等被中斷指令的回應，讀到就丟掉 / wait for the answer of an interrupted command and discard it."""
        return None

    @contextlib.contextmanager
    def _whole(self, timeout_s: float) -> Iterator[None]:
        """指令與它的回應是一個整體：不論因什麼原因沒有做完（包括 Ctrl-C），連線都作廢，否則之後每個查詢都會讀到
        前一個的回應。
        A command and its answer belong together: whatever keeps them from completing (Ctrl-C included), the
        connection is dropped; otherwise every later query would read the answer to the one before it."""
        if self._owed_s:
            self._outstanding(self._owed_s)
            self._drop()
            self._owed_s = 0.0
        try:
            yield
        except HardwareError:
            self._drop()
            raise
        except BaseException:
            self._owed_s = timeout_s
            raise


class TcpTransport(_Dropping):
    """TCP raw socket。"""

    def __init__(self, host: str, port: int, timeout_s: float = 5.0) -> None:
        self.address = f"tcp://{host}:{port}"
        self._where = (host, port)
        self._timeout_s = timeout_s
        self._buf = b""
        self._closed = False
        self._sock: socket.socket | None = None
        self._link()

    def _link(self) -> socket.socket:
        """目前的連線；失敗過就重新連線 / the present connection, reopened after a failure."""
        if self._closed:
            raise _is_closed(self.address)
        if self._sock is None:
            self._buf = b""
            try:
                self._sock = socket.create_connection(self._where, timeout=self._timeout_s)
            except OSError as exc:
                raise transport_error(self.address, f"無法連線（{exc}）", f"cannot connect ({exc})") from exc
        return self._sock

    def _drop(self) -> None:
        sock, self._sock = self._sock, None
        if sock is not None:
            sock.close()

    def _outstanding(self, timeout_s: float) -> None:
        sock, end = self._sock, time.monotonic() + timeout_s
        if sock is None:
            return
        with contextlib.suppress(OSError):  # 包括逾時 / a timeout included
            sock.shutdown(
                socket.SHUT_WR
            )  # 沒有回應的指令：儀器做完後關閉連線 / no answer due: it closes when done
            while (left := end - time.monotonic()) > 0:
                sock.settimeout(left)
                chunk = sock.recv(1 << 16)
                if not chunk or _TERM in chunk:
                    return

    def write(self, cmd: bytes) -> None:
        with self._whole(self._timeout_s):
            sock = self._link()
            try:
                sock.settimeout(self._timeout_s)
                sock.sendall(cmd + _TERM)
            except OSError as exc:
                raise transport_error(self.address, f"寫入失敗（{exc}）", f"write failed ({exc})") from exc

    def query(self, cmd: bytes, timeout_s: float) -> bytes:
        with self._whole(timeout_s):
            self.write(cmd)
            sock = self._link()
            end = time.monotonic() + timeout_s
            while _TERM not in self._buf:
                left = end - time.monotonic()
                if left <= 0:
                    raise self._timeout(cmd, timeout_s)
                try:
                    sock.settimeout(left)
                    chunk = sock.recv(1 << 16)
                except TimeoutError as exc:
                    raise self._timeout(cmd, timeout_s) from exc
                except OSError as exc:
                    raise transport_error(self.address, f"讀取失敗（{exc}）", f"read failed ({exc})") from exc
                if not chunk:
                    raise transport_error(
                        self.address, "儀器關閉了連線", "the instrument closed the connection"
                    )
                self._buf += chunk
            line, _, self._buf = self._buf.partition(_TERM)
            return line.rstrip(b"\r")

    def _timeout(self, cmd: bytes, timeout_s: float) -> HardwareError:
        name = cmd[:40].decode("ascii", "replace")
        return transport_error(
            self.address,
            f"'{name}' 在 {timeout_s:g} s 內沒有回應",
            f"no answer to '{name}' in {timeout_s:g} s",
        )

    def close(self) -> None:
        self._closed = True
        self._drop()


class _LibraryTransport(_Dropping):
    """以第三方函式庫的物件讀寫 / reads and writes through a third-party library object."""

    def __init__(
        self, address: str, opener: Callable[[], Any], errors: tuple[type[BaseException], ...]
    ) -> None:
        self.address = address
        self._open = opener
        self._errors = errors
        self._open_errors: tuple[type[BaseException], ...] = (ValueError, *errors)
        self._closed = False
        self._handle: Any = None
        self._link()

    def _link(self) -> Any:
        """目前的物件；失敗過就重新開啟 / the present object, reopened after a failure."""
        if self._closed:
            raise _is_closed(self.address)
        if self._handle is None:
            try:
                self._handle = self._open()
            except self._open_errors as exc:
                raise transport_error(self.address, f"無法開啟（{exc}）", f"cannot open ({exc})") from exc
        return self._handle

    def _drop(self) -> None:
        handle, self._handle = self._handle, None
        if handle is not None:
            with contextlib.suppress(*self._errors):  # 已經壞掉的連線 / it is broken already
                handle.close()

    def _io(self, what: str, fn: Callable[[Any], Any]) -> Any:
        handle = self._link()
        try:
            return fn(handle)
        except self._errors as exc:
            self._drop()
            raise transport_error(self.address, f"{what} 失敗（{exc}）", f"{what} failed ({exc})") from exc

    def close(self) -> None:
        self._closed = True
        self._drop()


class SerialTransport(_LibraryTransport):
    """序列埠（pyserial）/ a serial port (pyserial)."""

    def __init__(self, port: str, baud: int = 115_200, timeout_s: float = 5.0) -> None:
        address = f"serial://{port}"
        serial = _library("serial", "pyserial", address)
        #: 上一個回應可能還在路上：最多等這麼久；``_owed`` 表示連一次逾時都還沒等過 / an answer may still be on its
        #: way: wait this long at most; ``_owed`` means that not even one timeout has passed yet
        self._late_s = 0.0
        self._owed = False
        super().__init__(
            address,
            lambda: serial.Serial(port, baudrate=baud, timeout=timeout_s, write_timeout=timeout_s),
            (OSError, serial.SerialException),
        )

    def write(self, cmd: bytes) -> None:
        if self._late_s:
            self._io("read", self._discard_late)
        self._io("write", lambda h: h.write(cmd + _TERM))

    def query(self, cmd: bytes, timeout_s: float) -> bytes:
        if not self._late_s:
            self._io("read", lambda h: h.reset_input_buffer())

        def read(h: Any) -> bytes:
            h.timeout = timeout_s
            return bytes(h.read_until(_TERM))

        try:
            self.write(cmd)
            line = self._io("read", read)
        except BaseException:  # 例如 Ctrl-C：回應還在路上 / e.g. Ctrl-C: the answer is still on its way
            self._late_s, self._owed = timeout_s, True
            raise
        if not line.endswith(_TERM):
            self._late_s = timeout_s
            raise transport_error(
                self.address, f"在 {timeout_s:g} s 內沒有完整回應", f"no complete answer in {timeout_s:g} s"
            )
        return bytes(line.rstrip(b"\r\n"))

    def _discard_late(self, h: Any) -> None:
        # 序列線沒有「新連線」可以丟掉遲到的回應，所以逾時或中斷後先等到線路安靜 / a serial line has no new
        # connection that would discard a late answer, so after a timeout or interrupt wait until it is quiet
        end = time.monotonic() + self._late_s
        if self._owed:
            h.timeout = self._late_s
            h.read_until(_TERM)
        h.timeout = _QUIET_S
        while h.read(1 << 12) and time.monotonic() < end:
            pass
        self._late_s, self._owed = 0.0, False


class VisaTransport(_LibraryTransport):
    """VISA 資源（pyvisa）/ a VISA resource (pyvisa)."""

    def __init__(self, resource: str, timeout_s: float = 5.0) -> None:
        address = f"visa://{resource}"
        pyvisa = _library("pyvisa", "pyvisa pyvisa-py", address)

        errors = (OSError, pyvisa.errors.Error)
        self._reopening = False

        def opener() -> Any:
            handle = pyvisa.ResourceManager().open_resource(resource)
            handle.timeout = 1000.0 * timeout_s
            if self._reopening:
                # USB 與 GPIB 儀器的輸出佇列不隨連線消失 / the output queue of a USB or GPIB instrument outlives
                # the session; raw sockets know no device clear
                with contextlib.suppress(*errors):
                    handle.clear()
            self._reopening = True
            return handle

        self._timeout_s = timeout_s
        super().__init__(address, opener, errors)

    def _outstanding(self, timeout_s: float) -> None:
        if self._handle is not None:
            with contextlib.suppress(*self._errors):  # 包括逾時 / a timeout included
                self._handle.timeout = 1000.0 * timeout_s
                self._handle.read_raw()

    def write(self, cmd: bytes) -> None:
        with self._whole(self._timeout_s):
            self._io("write", lambda h: h.write_raw(cmd + _TERM))

    def query(self, cmd: bytes, timeout_s: float) -> bytes:
        def read(h: Any) -> bytes:
            h.timeout = 1000.0 * timeout_s
            return bytes(h.read_raw())

        with self._whole(timeout_s):
            self.write(cmd)
            return bytes(self._io("read", read).rstrip(b"\r\n"))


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
        raise transport_error(
            address,
            "位址格式錯誤",
            "malformed address",
            "寫成 <種類>://<目標>，例如 tcp://192.168.0.5:5025、serial://COM3 或 sim://mocklab",
            "write <kind>://<target>, e.g. tcp://192.168.0.5:5025, serial://COM3 or sim://mocklab",
        )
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
            raise transport_error(
                address,
                "需要 tcp://主機:埠",
                "needs tcp://host:port",
                "寫出主機與 1–65535 的埠號，例如 tcp://192.168.0.5:5025（許多 SCPI 儀器使用 5025）",
                "give the host and a port from 1 to 65535, e.g. tcp://192.168.0.5:5025 (common for SCPI)",
            )
        return TcpTransport(host, port, timeout_s)
    if scheme == "serial":
        baud = opts.get("baud", "115200")
        if not baud.isdigit():
            raise transport_error(
                address,
                "baud 必須是整數",
                "baud must be an integer",
                f"目前為 '{baud}'；寫成例如 serial://{target}?baud=115200，與儀器的設定相同",
                f"got '{baud}'; write e.g. serial://{target}?baud=115200, the rate set at the instrument",
            )
        return SerialTransport(target, int(baud), timeout_s)
    if scheme == "visa":
        return VisaTransport(target, timeout_s)
    raise transport_error(
        address,
        f"不支援的連線種類 '{scheme}'",
        f"unsupported transport '{scheme}'",
        "使用 tcp://、serial:// 或 visa://；sim:// 由 open_lab() 開啟",
        "use tcp://, serial:// or visa://; sim:// addresses are opened by open_lab()",
    )
