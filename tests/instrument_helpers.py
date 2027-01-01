"""測試用的儀器：可以讓某個回應遺失的 TCP 伺服器，以及程式會當成真實儀器驅動的 ``acme-*``。
Instruments for tests: TCP servers whose answers can get lost, and the drivers ``acme-*``, which the software takes
for those of real instruments."""

from __future__ import annotations

import socket
import sys
import threading
import types
from collections.abc import Callable, Mapping
from contextlib import suppress
from importlib.metadata import EntryPoint
from typing import ClassVar

import pytest

from qcsope.backends.drivers import HeaterDriver, SourceTuningDriver
from qcsope.backends.mocklab import MockLab
from qcsope.experiment.presets import device_path
from qcsope.hardware import load_device
from qcsope.integration import open_pack
from qcsope.integration.drivers import SafetyLimits, find_plugin, mock_scpi, open_lab
from qcsope.integration.drivers import plugin as plugin_module
from qcsope.integration.drivers.lab import wiring
from qcsope.integration.drivers.safety import load_safety_file
from qcsope.integration.drivers.transport import TcpTransport

BENCH = device_path("p1_lab_bench")
SAFETY = load_safety_file(open_pack("standin").path("safety.yaml"))
Hook = Callable[["Server", bytes], bool]
_QUERY = TcpTransport.query


def install_acme(monkeypatch: pytest.MonkeyPatch) -> None:
    """登錄 ``acme-*``：與 ``mock-scpi-*`` 相同的協定，但沒有 ``offline_only``，所以它們的儀器算真實儀器。
    Register ``acme-*``: the protocol of ``mock-scpi-*`` without ``offline_only``, so their instruments count as real."""
    module = types.ModuleType("acme_drivers")
    installed = plugin_module.driver_plugins()
    for name in mock_scpi.__all__:
        mock = getattr(mock_scpi, name)
        own = mock.name.replace("mock-scpi", "acme")
        setattr(
            module, name, type(name, (mock,), {"name": own, "offline_only": False, "supported_parts": ()})
        )
        installed[own] = EntryPoint(own, f"acme_drivers:{name}", plugin_module.GROUP)
    monkeypatch.setitem(sys.modules, "acme_drivers", module)
    monkeypatch.setattr(plugin_module, "driver_plugins", lambda: installed)


class Server:
    """真的 TCP 埠後面的協定模擬器；``lose`` 決定哪些回應會遺失，每條連線都接受。由用戶端在送出查詢前決定
    （``lossy_query``），因此忙碌的機器上慢一點的正常回應不會被當成遺失。
    A protocol simulator behind a real TCP port; ``lose`` picks the answers that get lost; it accepts every
    connection. The client decides before it sends the query (``lossy_query``), so a slow ordinary answer on a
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
    """每台儀器都是 TCP 伺服器的實驗室；``vendor="acme"`` 時算真實儀器 / a lab whose instruments are all TCP servers; they
    count as real with ``vendor="acme"``."""

    def __init__(self, lose: Mapping[str, Hook], vendor: str = "mock-scpi") -> None:
        self.dev = load_device(BENCH, preset="literature_2026")
        self.model = self.dev.realize(0).known()
        self.lab = MockLab(self.dev, seed=4)
        self.servers: dict[str, Server] = {}
        needs = wiring(self.dev)
        instruments = []
        for name in ("voltage", "heater", "delay", "tagger", "fpga"):
            plugin = find_plugin(f"{vendor}-{name}")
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


def lossy_query(transport: TcpTransport, cmd: bytes, _timeout_s: float) -> bytes:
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


def once(n: int, suffix: bytes) -> Hook:
    """第 n 個以 ``suffix`` 結尾的查詢沒有回應 / the n-th query ending in ``suffix`` gets no answer."""

    def lose(server: Server, cmd: bytes) -> bool:
        server.asked += cmd.endswith(suffix)
        return server.asked == n and cmd.endswith(suffix)

    return lose


def dies(n: int, suffix: bytes) -> Hook:
    def lose(server: Server, cmd: bytes) -> bool:
        server.asked += cmd.endswith(suffix)
        return server.asked >= n

    return lose
