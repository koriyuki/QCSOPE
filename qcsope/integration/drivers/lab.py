"""由實驗室檔開啟一組儀器（spec §12.6.4）/ open a set of instruments from a lab file (spec §12.6.4).

實驗室檔是資料包的 ``drivers`` 項目 / the lab file is the data pack's ``drivers`` entry::

    lab_schema: "1.0"
    devices:
      my_chip:
        instruments:
          - id: heaters
            driver: qcodes-heater               # 或 part: "Vendor:PN" / or part: "Vendor:PN"
            address: tcp://192.168.0.20:5025
            channels: {mzi_a.internal_phase: 1, mzi_a.external_phase: 2}
            options: {timeout_s: 5, power: {set: "SOUR{ch}:POW {value}", get: "SOUR{ch}:POW?", unit: W}}
            readback_tolerance: 0.01            # 可省略 / optional

``channels`` 把元件通道對應到儀器通道，真實儀器必須寫明；模擬器可省略。
``channels`` maps component channels to instrument channels. Real instruments must state it; simulators may
omit it.

``readback_tolerance`` 是讀回值與要求值可相差多少，以每個控制量安全範圍的比例計（預設 1 %）；超過時是嚴重警告，不中止
（:mod:`~qcsope.integration.drivers.guard`）。
``readback_tolerance`` is how far a read-back may be from the request, as a fraction of each control's safe
range (default 1 %); beyond it there is a critical warning, and the run goes on
(:mod:`~qcsope.integration.drivers.guard`).
"""

from __future__ import annotations

import fnmatch
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Any

import yaml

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
    add_warnings,
    put_back,
)
from qcsope.backends.lab import SimulatedLab
from qcsope.backends.mocklab import MockLab
from qcsope.errors import HardwareError, choices
from qcsope.hardware import Device, RuntimeState
from qcsope.hardware.yamlio import load_file
from qcsope.integration.datapack import DataPack, active_pack
from qcsope.integration.drivers.guard import READBACK_TOLERANCE, Guard, WriteRecord, guard_drivers, only
from qcsope.integration.drivers.memory import MemoryLab
from qcsope.integration.drivers.plugin import DriverPlugin, SdkSimulator, Simulator, find_plugin
from qcsope.integration.drivers.safety import SafetyLimits, load_safety_file, range_text
from qcsope.integration.drivers.transport import (
    SdkTransport,
    Transport,
    is_local,
    open_transport,
    split_address,
    transport_error,
)

__all__ = [
    "Instrument",
    "LabConnection",
    "SimulatorTransport",
    "ask_at_terminal",
    "load_lab_file",
    "open_lab",
    "simulated",
    "wiring",
]

LAB_SCHEMA = "1.0"
_CHANNELLED = (HeaterDriver, EODriver, SourceTuningDriver, DelayStageDriver, WaveplateDriver, SwitchDriver,
               LaserDriver)  # fmt: skip


def wiring(device: Device) -> dict[type, tuple[str, ...]]:
    """裝置需要的通道：介面 → 元件通道 / the channels a device needs: interface → component channels."""
    out: dict[type, list[str]] = {k: [] for k in (*_CHANNELLED, PhotonDetectorDriver)}
    for cid, comp in device.components.items():
        t = comp.type
        if t == "mzi":
            out[HeaterDriver] += [f"{cid}.internal_phase", f"{cid}.external_phase"]
        elif t == "thermo_optic_phase_shifter":
            out[HeaterDriver].append(cid)
        elif t == "eo_phase_modulator":
            out[EODriver].append(cid)
        elif t == "qd_single_photon_source" and "stark_tuning_coefficient" in comp.layer("design"):
            out[SourceTuningDriver].append(cid)
        elif t == "free_space_path" and "delay_stage" in comp.layer("runtime"):
            out[DelayStageDriver].append(cid)
        elif t in ("half_wave_plate", "quarter_wave_plate"):
            out[WaveplateDriver].append(cid)
        elif t in ("active_demux", "eo_switch"):
            out[SwitchDriver].append(cid)
        elif t == "pulsed_laser":
            out[LaserDriver].append(cid)
        elif t in ("snspd", "spad"):
            out[PhotonDetectorDriver].append(cid)
    return {k: tuple(sorted(v)) for k, v in out.items()}


class SimulatorTransport(Transport):
    """連到協定模擬器的 transport / a transport connected to a protocol simulator."""

    def __init__(self, address: str, simulator: Simulator) -> None:
        self.address = address
        self._sim = simulator

    def sdk(self, open_: Callable[[str], Any], close: Callable[[Any], None]) -> SdkTransport:
        sim = self._sim
        if not isinstance(sim, SdkSimulator):
            return super().sdk(open_, close)
        # 不開啟真的 SDK / the real SDK is not opened
        return SdkTransport(self.address, "").sdk(lambda _: sim.device, lambda _: None)

    def write(self, cmd: bytes) -> None:
        self._sim.handle(cmd)

    def query(self, cmd: bytes, timeout_s: float) -> bytes:
        ans = self._sim.handle(cmd)
        if ans is None:
            raise transport_error(
                self.address, f"在 {timeout_s:g} s 內沒有回應", f"no answer in {timeout_s:g} s"
            )
        return ans


def ask_at_terminal(text: str) -> bool:
    """在終端機請人確認；沒有輸入時視為不同意 / ask a person at the terminal; no input means no."""
    print(text)
    try:
        return input("輸入 yes 確認，其他則不寫入 / type yes to approve, anything else to refuse: ") == "yes"
    except EOFError:
        print()
        return False


@dataclass(frozen=True, slots=True)
class Instrument:
    """一台已連線的儀器；``simulated`` 也包含 ``offline_only`` 驅動背後的儀器 / one connected instrument;
    ``simulated`` includes whatever answers an ``offline_only`` driver."""

    id: str
    plugin: str
    address: str
    simulated: bool
    channels: Mapping[str, str]


@dataclass
class LabConnection:
    """已開啟的實驗室；離開 ``with`` 時關閉連線 / an open lab; connections close when leaving ``with``.

    Attributes:
        drivers: 受安全限制保護的驅動 / the guarded drivers.
        guard: 安全限制、執行期狀態與寫入紀錄 / limits, runtime state and the write log.
        instruments: 已連線的儀器 / the connected instruments.
        source: ``"hardware"``、``"mocklab"`` 或 ``"simulation"``；只有全部是真實儀器才是 hardware /
            only a lab made of real instruments alone is ``"hardware"``.
        dry_run: 是否為預演（沒有開啟任何儀器）/ whether this is a rehearsal (no instrument was opened).
        missing: 沒有接儀器的通道 / channels without an instrument.
    """

    drivers: DriverSet
    guard: Guard
    instruments: tuple[Instrument, ...]
    source: str
    dry_run: bool = False
    missing: tuple[str, ...] = ()
    _transports: list[Transport] = field(default_factory=list)

    @property
    def runtime(self) -> RuntimeState:
        return self.guard.runtime

    @property
    def log(self) -> list[WriteRecord]:
        return self.guard.log

    @property
    def warnings(self) -> tuple[str, ...]:
        """讀回值與要求值不符的控制量，每個一則嚴重警告 / a critical warning for every control whose read-back
        differed from the request."""
        return self.guard.warnings()

    def approve(self, ask: Callable[[str], bool] = ask_at_terminal) -> None:
        """請人確認這次連線可以寫入的控制量；有真實儀器時，在這之前只能讀取，其餘一律是 HW-E009。
        Ask a person to approve the controls this connection may write; real instruments can only be read before
        that, and everything else is HW-E009.

        確認涵蓋列出的控制量（在安全範圍內）與不設定它們的指令：開關時序、觸發、同步與開始記錄。它在連線關閉時失效；模擬的
        實驗室不會詢問。
        The approval covers the controls listed, within their safe ranges, and the commands that set none of them: switch
        patterns, triggers, synchronising and the start of a recording. It ends when the connection is closed; a
        simulated lab is not asked about.

        Args:
            ask: 把文字拿給人看，回傳他是否同意；預設在終端機詢問 / shows the text to a person and returns whether
                they agree; the default asks at the terminal.
        Raises:
            HardwareError: HW-E009，沒有得到同意，什麼都沒有寫入 / no consent; nothing was written.
        """
        if not self.guard.real:
            return
        scope = self.guard.scope()
        lines = [
            "這次連線會操作真實儀器，可能寫入下列控制量 / this connection operates real instruments and may write "
            "these controls",
            *(f"  {i.id}: {i.plugin} @ {i.address}" for i in self.instruments if not i.simulated),
            *(range_text(path, lo, hi) for path, (lo, hi) in sorted(scope.items())),
        ]
        if ask("\n".join(lines)) is not True:
            raise HardwareError(
                "HW-E009",
                "沒有得到確認，沒有寫入任何控制量",
                "not approved; no control was written",
                "確認範圍無誤後再執行一次並輸入 yes；範圍太大時先在資料包的 safety 檔收緊",
                "run it again and type yes once the ranges are right; tighten them in the safety file of the data "
                "pack if they are too wide",
            )
        self.guard.gate = only(
            lambda path, _value: path in scope
        )  # 範圍由安全限制檢查 / limits check the range

    def close(self) -> None:
        """關閉所有連線（不改變儀器設定）/ close every connection (instrument settings stay)."""
        # 一條連線關閉失敗不影響其他連線，也不影響儀器的狀態 / a connection that fails to close affects neither
        # the others nor the state of the instruments
        put_back({str(i): t.close for i, t in enumerate(self._transports)})
        self._transports.clear()

    def __enter__(self) -> LabConnection:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        if exc is not None:  # 可能就是失敗的原因 / possibly the very cause
            add_warnings(exc, self.warnings)
        self.close()


def _bad(source: str, zh: str, en: str, hint_zh: str, hint_en: str) -> HardwareError:
    return HardwareError("HW-E010", f"{source}：{zh}", f"{source}: {en}", hint_zh, hint_en)


def _tolerance(source: str, ins: Mapping[str, Any]) -> float:
    """儀器的讀回允差 / the read-back tolerance of an instrument.

    Raises:
        HardwareError: HW-E010，不是有限且 ≥ 0 的數字 / not a finite number ≥ 0.
    """
    v = ins.get("readback_tolerance", READBACK_TOLERANCE)
    if isinstance(v, bool) or not isinstance(v, int | float) or not 0 <= v <= sys.float_info.max:
        raise _bad(
            source,
            f"'{ins.get('id')}' 的 readback_tolerance 必須是 ≥ 0 的有限數字，得到 {v!r}（安全範圍的比例，例如 0.01 = 1 %）",
            f"'{ins.get('id')}': readback_tolerance must be a finite number ≥ 0, got {v!r} (a fraction of the "
            "safe range, e.g. 0.01 = 1 %)",
            f"移除 readback_tolerance 以使用預設的 {READBACK_TOLERANCE:g}，或填儀器規格的讀回誤差",
            f"remove readback_tolerance to use the default {READBACK_TOLERANCE:g}, or give the read-back "
            "error of the instrument",
        )
    return float(v)


def load_lab_file(path: str | Path) -> dict[str, list[dict[str, Any]]]:
    """讀取實驗室檔：裝置樣式 → 儀器 / read a lab file: device glob → instruments.

    Raises:
        HardwareError: HW-E010。
    """
    p = Path(path)
    try:
        doc = load_file(p)
    except (OSError, yaml.YAMLError) as exc:
        raise _bad(
            p.name,
            f"無法讀取（{exc}）",
            f"cannot be read ({exc})",
            "確認 datapack.yaml 中 drivers 的路徑，以及檔案是合法的 YAML",
            "check the drivers path in datapack.yaml and that the file is valid YAML",
        ) from exc
    if not isinstance(doc, Mapping) or str(doc.get("lab_schema")) != LAB_SCHEMA:
        raise _bad(
            p.name,
            f'需要 lab_schema: "{LAB_SCHEMA}"',
            f'needs lab_schema: "{LAB_SCHEMA}"',
            "在檔案最上層加上這一行；舊格式的檔案要先改寫",
            "add this line at the top level of the file, and convert a file in an older format first",
        )
    devices = doc.get("devices") or {}
    if not isinstance(devices, Mapping):
        raise _bad(
            p.name,
            "devices 必須是對應表",
            "devices must be a mapping",
            "寫成 devices: 底下縮排的 <裝置 id>: {instruments: [...]}",
            "write indented <device id>: {instruments: [...]} lines under devices:",
        )
    out: dict[str, list[dict[str, Any]]] = {}
    for pat, entry in devices.items():
        instruments = entry.get("instruments") if isinstance(entry, Mapping) else None
        if not isinstance(instruments, list) or not instruments:
            raise _bad(
                p.name,
                f"'{pat}' 需要 instruments 清單",
                f"'{pat}' needs an instruments list",
                f"在 '{pat}' 之下加上 instruments:，每台儀器一項，以 - 開頭",
                f"put instruments: under '{pat}', with one item per instrument that starts with -",
            )
        seen: set[str] = set()
        for ins in instruments:
            if not isinstance(ins, Mapping):
                raise _bad(
                    p.name,
                    f"'{pat}' 的儀器必須是對應表",
                    f"'{pat}': an instrument must be a mapping",
                    "寫成例如 - {id: tagger, driver: <驅動>, address: tcp://192.168.0.5:5025}",
                    "write e.g. - {id: tagger, driver: <driver>, address: tcp://192.168.0.5:5025}",
                )
            iid = str(ins.get("id", ""))
            known = {"id", "driver", "part", "address", "channels", "options", "readback_tolerance"}
            extra = sorted(set(ins) - known)
            if not iid or iid in seen or extra or not ins.get("address"):
                raise _bad(
                    p.name,
                    f"儀器 '{iid}' 需要唯一的 id 與 address（未知鍵 {extra}）",
                    f"instrument '{iid}' needs a unique id and an address (unknown keys {extra})",
                    f"可用的鍵：{', '.join(sorted(known))}；address 例如 tcp://192.168.0.5:5025 或 "
                    "sim://mocklab",
                    f"available keys: {', '.join(sorted(known))}; an address reads e.g. "
                    "tcp://192.168.0.5:5025 or sim://mocklab",
                )
            for key in ("channels", "options"):
                if not isinstance(ins.get(key) or {}, Mapping):
                    raise _bad(
                        p.name,
                        f"'{iid}' 的 {key} 必須是對應表",
                        f"'{iid}': {key} must be a mapping",
                        f"{'寫成例如 channels: {snspd0: 1}' if key == 'channels' else '寫成縮排的「鍵: 值」，內容見該驅動的說明'}",
                        f"{'write e.g. channels: {snspd0: 1}' if key == 'channels' else 'write indented key: value lines; the driver documents them'}",
                    )
            if not ins.get("driver") and not ins.get("part"):
                raise _bad(
                    p.name,
                    f"'{iid}' 需要 driver 或 part",
                    f"'{iid}' needs driver or part",
                    "driver 填 `qcsope lab drivers` 列出的名稱，或以 part 填零件參照，由程式找驅動",
                    "give a name from `qcsope lab drivers` as driver, or a part reference as part, for "
                    "which the driver is looked up",
                )
            _tolerance(p.name, ins)
            seen.add(iid)
        out[str(pat)] = [dict(i) for i in instruments]
    return out


def _instruments_for(pack: DataPack, device: Device) -> list[dict[str, Any]]:
    rel = pack.doc.get("drivers")
    if not rel:
        # 真實資料包缺少儀器設定時不退回模擬器 / a real pack never falls back to the simulators
        raise HardwareError(
            "HW-E010",
            f"資料包 '{pack.name}' 沒有 drivers（儀器連線設定）",
            f"data pack '{pack.name}' has no drivers entry (instrument connections)",
            "在 datapack.yaml 加入 drivers: lab.yaml",
            "add drivers: lab.yaml to datapack.yaml",
        )
    by_device = load_lab_file(pack.path(str(rel)))
    hits = [p for p in by_device if fnmatch.fnmatchcase(device.id, p)]
    if not hits:
        raise _bad(
            f"{pack.name}/{rel}",
            f"沒有裝置 '{device.id}'",
            f"no entry for device '{device.id}'",
            f"在 devices: 加入 '{device.id}'；檔案中的樣式：{choices(by_device, device.id)}",
            f"add '{device.id}' under devices:; patterns in the file: {choices(by_device, device.id)}",
        )
    return by_device[max(hits, key=lambda p: len(p.replace("*", "").replace("?", "")))]


def open_lab(
    device: Device,
    pack: DataPack | None = None,
    *,
    instruments: list[dict[str, Any]] | None = None,
    limits: SafetyLimits | None = None,
    dry_run: bool = False,
    opener: Callable[[str, float], Transport] = open_transport,
) -> LabConnection:
    """開啟裝置的實驗室；資料包決定是模擬器還是真實儀器 / open a device's lab; the data pack decides whether
    it is made of simulators or real instruments.

    有真實儀器時只能讀取，直到有人確認（:meth:`LabConnection.approve`）/ with real instruments it can only be read until
    a person approves (:meth:`LabConnection.approve`).

    Args:
        pack: 資料包；預設為作用中的 / the data pack (default: the active one).
        instruments: 直接給定儀器設定，不讀資料包 / instrument settings instead of the pack's.
        limits: 安全限制；預設由 design 與資料包的 ``safety`` 檔產生 / safety limits (default: from the
            design and the pack's ``safety`` file).
        dry_run: 預演：檢查並記錄每次寫入，量測由控制模型模擬，不開啟任何連線 / rehearsal: every write is
            checked and logged, measurements come from the control model, and no connection is opened.
        opener: 開啟連線的函式（測試用）/ opens connections (for tests).
    Raises:
        HardwareError: HW-E001、HW-E002、HW-E003、HW-E010。
    """
    if pack is None and (instruments is None or limits is None):
        pack = active_pack()
    if instruments is None:
        assert pack is not None
        instruments = _instruments_for(pack, device)
    if limits is None:
        rel = pack.doc.get("safety") if pack is not None else None
        extra = load_safety_file(pack.path(str(rel))) if pack is not None and rel else None
        limits = SafetyLimits.from_device(device, extra)
    needs = wiring(device)
    plan = _plan(instruments, needs)
    tolerance = {c: _tolerance("instruments", i) for i, _, ch in plan for c in ch}
    guard = Guard(limits, tolerance=tolerance, wired=frozenset(tolerance))
    wired = {(k, c) for _, plugin, ch in plan for k in plugin.implements for c in ch if c in needs.get(k, ())}
    missing = tuple(
        sorted(f"{k.__name__}:{c}" for k, chans in needs.items() for c in chans if (k, c) not in wired)
    )
    listed = tuple(
        Instrument(str(i["id"]), pl.name, str(i["address"]), simulated(pl, str(i["address"])), ch)
        for i, pl, ch in plan
    )
    if dry_run:
        lab = SimulatedLab(device.realize(0).known(), identity={"lab": "DryRun", "source": "simulation"})
        return _rehearsal(lab, guard, plan, needs, listed, missing)

    guard.real = not all(i.simulated for i in listed)
    conn = LabConnection(lab_placeholder(), guard, listed, "hardware", False, missing)
    backings: dict[str, DriverSet] = {}
    routes: dict[type, dict[str, object]] = {}
    timing: list[TimingController] = []
    detectors: list[PhotonDetectorDriver] = []
    monitors: dict[str, MonitorDriver] = {}
    try:
        for ins, plugin, channels in plan:
            address = str(ins["address"])
            config: dict[str, Any] = {
                **(ins.get("options") or {}),
                "channels": channels,
                "tuning_channels": needs[SourceTuningDriver],
            }
            if _simulated(address):
                backing = backings.setdefault(address, _backing(address, device, needs))
                transport: Transport = SimulatorTransport(address, plugin.simulator(backing, config))
            else:
                transport = opener(address, float(config.get("timeout_s", 5.0)))
            conn._transports.append(transport)
            if WaveplateDriver in plugin.implements:
                for plate, ch in channels.items():
                    mount = plugin.create(transport, {**config, "channel": ch, "component": plate})
                    routes.setdefault(WaveplateDriver, {})[plate] = _checked(plugin, mount)
                if len(plugin.implements) == 1:
                    continue
            driver = _checked(plugin, plugin.create(transport, config))
            for kind in plugin.implements:
                if kind is TimingController:
                    timing.append(driver)
                elif kind is PhotonDetectorDriver:
                    detectors.append(driver)
                elif kind is MonitorDriver:
                    monitors[str(ins["id"])] = driver
                elif kind is not WaveplateDriver:
                    mine = {c: driver for c in channels if c in needs.get(kind, ())}
                    routes.setdefault(kind, {}).update(mine)
        conn.source = _source(listed, backings)
        conn.drivers = guard_drivers(
            guard, timing[0], detectors[0], routes, _identity(conn.source, timing[0], backings), monitors
        )
    except BaseException:
        conn.close()
        raise
    return conn


def lab_placeholder() -> DriverSet:
    """連線完成前的空驅動 / the empty drivers used until every connection is open."""
    return MemoryLab().drivers


def simulated(plugin: DriverPlugin, address: str) -> bool:
    """這台儀器是否為模擬器 / whether this instrument is a simulator."""
    return plugin.offline_only or _simulated(address)


def _simulated(address: str) -> bool:
    return split_address(address)[0] == "sim"


def _plan(
    instruments: list[dict[str, Any]], needs: Mapping[type, tuple[str, ...]]
) -> list[tuple[dict[str, Any], DriverPlugin, dict[str, str]]]:
    """每台儀器的外掛與通道；通道不可重複 / plug-in and channels of every instrument; no channel twice."""
    out = []
    owner: dict[tuple[type, str], str] = {}
    kinds: dict[type, str] = {}
    for ins in instruments:
        iid = str(ins["id"])
        plugin = find_plugin(
            str(ins["driver"]) if ins.get("driver") else None, str(ins["part"]) if ins.get("part") else None
        )
        if plugin.offline_only and not is_local(str(ins["address"])):
            raise _bad(
                iid,
                f"驅動 '{plugin.name}' 只供離線模擬，它的協定不屬於任何真實儀器，不能用在 {ins['address']}",
                f"driver '{plugin.name}' is for offline simulation only; its protocol belongs to no real "
                f"instrument and is not sent to {ins['address']}",
                "真實儀器改用 qcodes-laser、qcodes-voltage、qcodes-heater 或廠商 SDK 的外掛（docs/hardware.md）；"
                "要離線試跑，位址改為 sim://mocklab",
                "for a real instrument use qcodes-laser, qcodes-voltage, qcodes-heater or a plug-in on the SDK of "
                "its vendor (docs/hardware.md); for an offline trial make the address sim://mocklab",
            )
        for kind in (TimingController, PhotonDetectorDriver):
            if kind in plugin.implements:
                if kind in kinds:
                    raise _bad(
                        iid,
                        f"{kind.__name__} 已由 '{kinds[kind]}' 提供，一個實驗室只能有一台",
                        f"{kind.__name__} is already provided by '{kinds[kind]}'; a lab has exactly one",
                        f"移除 '{kinds[kind]}' 或 '{iid}'，只留一台",
                        f"remove either '{kinds[kind]}' or '{iid}'",
                    )
                kinds[kind] = iid
        valid = [(k, c) for k in plugin.implements for c in needs.get(k, ())]
        if ins.get("channels"):
            channels = {str(k): str(v) for k, v in ins["channels"].items()}
        elif _simulated(str(ins["address"])):
            channels = {c: str(n) for n, (_, c) in enumerate(valid, 1)}
        elif valid:
            raise _bad(
                iid,
                "真實儀器必須寫明 channels（元件通道 → 儀器通道）",
                "a real instrument must state channels (component channel → instrument channel)",
                f"加上例如 channels: {{{valid[0][1]}: 1}}；需要接線的元件通道："
                f"{choices(c for _, c in valid)}",
                f"add e.g. channels: {{{valid[0][1]}: 1}}; component channels to wire: "
                f"{choices(c for _, c in valid)}",
            )
        else:
            channels = {}
        unknown = sorted(set(channels) - {c for _, c in valid})
        if unknown:
            raise _bad(
                iid,
                f"裝置沒有通道 {unknown}（可用：{[c for _, c in valid]}）",
                f"the device has no channels {unknown} (available: {[c for _, c in valid]})",
                "channels 的左邊是元件通道、右邊是儀器通道；確認沒有寫反，也沒有拼錯",
                "the component channel stands on the left and the instrument channel on the right; look "
                "for a swap or a typo",
            )
        if len(set(channels.values())) != len(channels):
            raise _bad(
                iid,
                "兩個元件接到同一個儀器通道",
                "two components share one instrument channel",
                f"每個元件通道對應一個不同的儀器通道：{channels}",
                f"map every component channel to an instrument channel of its own: {channels}",
            )
        for key in valid:
            if key[1] in channels:
                if key in owner:
                    raise _bad(
                        iid,
                        f"'{key[1]}' 已接到 '{owner[key]}'",
                        f"'{key[1]}' is already wired to '{owner[key]}'",
                        f"從 '{owner[key]}' 或 '{iid}' 的 channels 移除 '{key[1]}'",
                        f"remove '{key[1]}' from the channels of '{owner[key]}' or of '{iid}'",
                    )
                owner[key] = iid
        out.append((ins, plugin, channels))
    for kind in (TimingController, PhotonDetectorDriver):
        if kind not in kinds:
            raise _bad(
                "instruments",
                f"缺少 {kind.__name__}",
                f"no instrument provides a {kind.__name__}",
                "加入一台提供它的儀器；`qcsope lab drivers` 列出各驅動提供的介面",
                "add an instrument that provides it; `qcsope lab drivers` lists what each driver offers",
            )
    return out


def _checked(plugin: DriverPlugin, driver: Any) -> Any:
    lacking = [k.__name__ for k in plugin.implements if not isinstance(driver, k)]
    if lacking:
        raise HardwareError(
            "HW-E002",
            f"驅動 '{plugin.name}' 沒有實作 {lacking}",
            f"driver '{plugin.name}' does not implement {lacking}",
            "在驅動類別加上這些介面的方法，或從 implements 移除它們",
            "add the methods of these interfaces to the driver class, or drop them from implements",
        )
    return driver


def _backing(address: str, device: Device, needs: Mapping[type, tuple[str, ...]]) -> DriverSet:
    _, target, opts = split_address(address)
    if target == "mocklab":
        seed = opts.get("seed", "1")
        if not seed.isdigit():
            raise transport_error(
                address,
                "seed 必須是整數",
                "seed must be an integer",
                f"目前為 '{seed}'；寫成例如 sim://mocklab?seed=1",
                f"got '{seed}'; write e.g. sim://mocklab?seed=1",
            )
        return MockLab(device, seed=int(seed)).drivers
    if target == "memory":
        return MemoryLab(needs[PhotonDetectorDriver], needs[WaveplateDriver]).drivers
    raise transport_error(
        address,
        "需要 sim://mocklab 或 sim://memory",
        "needs sim://mocklab or sim://memory",
        "mocklab 模擬整個實驗；memory 只記住寫入的值，用於檢查接線設定",
        "mocklab simulates the whole experiment; memory only keeps what is written, to test the wiring setup",
    )


def _source(instruments: tuple[Instrument, ...], backings: Mapping[str, DriverSet]) -> str:
    if not any(i.simulated for i in instruments):
        return "hardware"
    labs = {b.timing.identify().get("lab") for b in backings.values()}
    return "mocklab" if labs == {"MockLab"} and all(i.simulated for i in instruments) else "simulation"


def _identity(source: str, timing: TimingController, backings: Mapping[str, DriverSet]) -> dict[str, str]:
    """實驗室身分；``source`` 由連線方式決定，不採信驅動自報的值 / the lab's identity; ``source`` follows from
    the connections, never from what a driver claims."""
    own = {str(k): str(v) for k, v in timing.identify().items() if k not in ("source", "twin_level")}
    if source != "hardware":
        for b in backings.values():
            own = {**own, **b.timing.identify()}
    return {**own, "source": source}


def _rehearsal(
    lab: SimulatedLab,
    guard: Guard,
    plan: list[tuple[dict[str, Any], DriverPlugin, dict[str, str]]],
    needs: Mapping[type, tuple[str, ...]],
    listed: tuple[Instrument, ...],
    missing: tuple[str, ...],
) -> LabConnection:
    d = lab.drivers
    memory = MemoryLab().drivers
    by_kind: dict[type, object | None] = {
        HeaterDriver: d.heater,
        EODriver: d.eo,
        SourceTuningDriver: d.tuning,
        DelayStageDriver: d.delay,
        SwitchDriver: d.switch,
        LaserDriver: memory.laser,
    }
    routes: dict[type, dict[str, object]] = {}
    for _, plugin, channels in plan:
        for kind in plugin.implements:
            for c in channels:
                target = d.waveplates.get(c) if kind is WaveplateDriver else by_kind.get(kind)
                if c in needs.get(kind, ()) and target is not None:
                    routes.setdefault(kind, {})[c] = target
    drivers = guard_drivers(guard, d.timing, d.detectors, routes, d.timing.identify())
    return LabConnection(drivers, guard, listed, "simulation", True, missing)
