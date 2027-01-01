"""驅動外掛（spec §12.6.4）/ driver plug-ins (spec §12.6.4).

外掛以 entry point ``qcsope.drivers`` 登錄 / plug-ins register through the ``qcsope.drivers`` entry point::

    [project.entry-points."qcsope.drivers"]
    acme-heater = "acme_qcsope:AcmeHeater"

每個外掛必須附協定模擬器，讓 :func:`~qcsope.integration.drivers.conformance.check_plugin` 不需硬體就能測試。
Every plug-in ships a protocol simulator so that ``check_plugin`` can test it without hardware.

使用廠商 SDK 的外掛以 ``transport.sdk(開啟, 關閉)`` 取得連線（位址 ``sdk://<序號>``），模擬器是 :class:`SdkSimulator`；
範例見 docs/hardware.md。
A plug-in on a vendor's SDK gets its connection from ``transport.sdk(open, close)`` (address ``sdk://<serial
number>``), and its simulator is an :class:`SdkSimulator`; docs/hardware.md has an example.
"""

from __future__ import annotations

import fnmatch
from abc import ABC, abstractmethod
from collections.abc import Mapping
from importlib.metadata import EntryPoint, entry_points
from typing import Any

from qcsope.backends.drivers import DriverSet
from qcsope.errors import HardwareError
from qcsope.integration.drivers.transport import Transport

__all__ = [
    "DRIVER_API",
    "GROUP",
    "DriverPlugin",
    "SdkSimulator",
    "Simulator",
    "driver_plugins",
    "find_plugin",
    "load_plugin",
]

#: 驅動與核心之間的介面版本；主版本相同且次版本不高於此值的外掛可以使用。1.1：``offline_only``、``sdk://`` 連線、
#: ``MonitorDriver`` / the driver ↔ core interface version: plug-ins with the same major and a minor no higher than
#: this one are accepted. 1.1: ``offline_only``, ``sdk://`` connections, ``MonitorDriver``
DRIVER_API = "1.1"
GROUP = "qcsope.drivers"


class Simulator(ABC):
    """儀器端的協定模擬器 / the instrument side of a protocol."""

    @abstractmethod
    def handle(self, cmd: bytes) -> bytes | None:
        """處理一個指令；查詢回傳答案，寫入回傳 None / handle one command; queries return an answer."""


class SdkSimulator(Simulator):
    """廠商 SDK 的替身 / the stand-in for a vendor's SDK.

    Attributes:
        device: 有驅動會呼叫的那些方法的物件 / an object with the methods of the SDK that the driver calls.
    """

    device: Any

    def handle(self, cmd: bytes) -> bytes | None:
        raise NotImplementedError("SDK 沒有文字協定 / an SDK has no text protocol")


class DriverPlugin(ABC):
    """一種儀器的驅動 / the driver of one kind of instrument.

    Attributes:
        name: 外掛名稱 / plug-in name.
        version: 外掛版本 / plug-in version.
        driver_api: 外掛針對的介面版本 / the interface version it was written for.
        supported_parts: 支援的零件（``"Vendor:PN"`` 樣式）/ supported parts as ``"Vendor:PN"`` globs.
        implements: 實作的 §12.3 介面 / the §12.3 interfaces it implements.
        offline_only: 協定不屬於任何真實儀器，只接受 ``sim://`` 與本機的 TCP 位址 / the protocol belongs to no real
            instrument: only ``sim://`` and TCP addresses of this computer are accepted.
    """

    name: str = ""
    version: str = "0"
    driver_api: str = DRIVER_API
    supported_parts: tuple[str, ...] = ()
    implements: tuple[type, ...] = ()
    offline_only: bool = False

    @abstractmethod
    def create(self, transport: Transport, config: Mapping[str, Any]) -> Any:
        """建立驅動物件，實作 ``implements`` 的所有介面 / create the driver object.

        Args:
            transport: 已開啟的連線 / an open connection.
            config: 實驗室檔中的 ``options``，加上 ``channels``（元件通道 → 儀器通道）；旋轉台另有
                ``channel``（單一儀器通道）/ the lab file's ``options`` plus ``channels`` (component channel →
                instrument channel); wave-plate mounts also get ``channel``, one instrument channel.
        """

    @abstractmethod
    def simulator(self, backing: DriverSet, config: Mapping[str, Any]) -> Simulator:
        """協定模擬器；``backing`` 是被模擬的儀器所連接的實驗室 / the protocol simulator; ``backing`` is the
        lab the simulated instrument is wired to."""

    def supports(self, part_ref: str) -> bool:
        """是否支援零件 ``Vendor:PN[@rev]`` / whether a part is supported."""
        ref = part_ref.split("@", 1)[0]
        return any(fnmatch.fnmatchcase(ref, pat) for pat in self.supported_parts)


def _check_api(plugin: DriverPlugin) -> None:
    ours = tuple(int(x) for x in DRIVER_API.split("."))
    try:
        major, minor = (int(x) for x in str(plugin.driver_api).split("."))
    except ValueError:
        major, minor = -1, 0
    if major != ours[0] or minor > ours[1]:
        raise HardwareError(
            "HW-E002",
            f"驅動 '{plugin.name}' 使用 driver_api {plugin.driver_api}，此版本支援 {DRIVER_API}",
            f"driver '{plugin.name}' uses driver_api {plugin.driver_api}; this version supports {DRIVER_API}",
            "更新驅動外掛或 QCSOPE",
            "update the driver plug-in or QCSOPE",
        )


def load_plugin(ep: EntryPoint) -> DriverPlugin:
    """載入並檢查一個 entry point / load and check one entry point.

    Raises:
        HardwareError: HW-E002，介面版本不符或物件不是 DriverPlugin / wrong interface version, or the
            object is not a DriverPlugin.
    """
    try:
        obj = ep.load()
        plugin = obj() if isinstance(obj, type) else obj
    except Exception as exc:
        raise HardwareError(
            "HW-E002",
            f"無法載入驅動 '{ep.name}'：{exc}",
            f"cannot load driver '{ep.name}': {exc}",
            "重新安裝提供它的套件（連同相依套件），再以 qcsope lab drivers 檢查",
            "reinstall the package that provides it together with its dependencies, then check with "
            "qcsope lab drivers",
        ) from exc
    if not isinstance(plugin, DriverPlugin):
        raise HardwareError(
            "HW-E002",
            f"'{ep.name}' 不是 DriverPlugin",
            f"'{ep.name}' is not a DriverPlugin",
            f"進入點要指向 DriverPlugin 的類別或物件；得到 {type(plugin).__name__}",
            f"the entry point has to name a DriverPlugin class or object; got {type(plugin).__name__}",
        )
    _check_api(plugin)
    return plugin


def driver_plugins() -> dict[str, EntryPoint]:
    """已安裝的驅動（名稱 → entry point，不載入）/ installed drivers (name → entry point, not loaded)."""
    return {ep.name: ep for ep in sorted(entry_points(group=GROUP), key=lambda e: e.name)}


def find_plugin(name: str | None = None, part: str | None = None) -> DriverPlugin:
    """依名稱或零件找驅動；依零件時必須恰好一個符合 / find a driver by name or part (exactly one match).

    Raises:
        HardwareError: HW-E002。
    """
    eps = driver_plugins()
    if name is not None:
        if (
            name not in eps and f"mock-{name}" in eps
        ):  # 改名前的實驗室檔 / a lab file from before the renaming
            raise HardwareError(
                "HW-E002",
                f"驅動 '{name}' 已改名為 'mock-{name}'：它只供離線模擬，不是任何廠商的協定",
                f"driver '{name}' is now called 'mock-{name}': it is for offline simulation only and not the "
                "protocol of any vendor",
                f"sim:// 位址改寫 driver: mock-{name}；真實儀器改用 qcodes-* 或廠商 SDK 的外掛（docs/hardware.md）",
                f"with a sim:// address write driver: mock-{name}; for a real instrument use qcodes-* or a plug-in "
                "on the SDK of its vendor (docs/hardware.md)",
            )
        if name not in eps:
            raise HardwareError(
                "HW-E002",
                f"沒有安裝驅動 '{name}'（已安裝：{', '.join(eps) or '無'}）",
                f"driver '{name}' is not installed (installed: {', '.join(eps) or 'none'})",
                f"改正名稱，或以 pip 安裝提供 '{name}' 的套件",
                f"correct the name, or install the package that provides '{name}' with pip",
            )
        return load_plugin(eps[name])
    hits: list[DriverPlugin] = []
    for ep in eps.values():
        try:
            plugin = load_plugin(ep)
        except HardwareError:
            continue  # 其他外掛的問題不影響這個零件 / another plug-in's problem does not affect this part
        if part is not None and plugin.supports(part):
            hits.append(plugin)
    if len(hits) != 1:
        names = ", ".join(p.name for p in hits) or "0"
        raise HardwareError(
            "HW-E002",
            f"零件 '{part}' 需要恰好一個驅動（找到：{names}）",
            f"part '{part}' needs exactly one driver (found: {names})",
            "在實驗室檔以 driver: 指定",
            "name it with driver: in the lab file",
        )
    return hits[0]
