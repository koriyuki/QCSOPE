"""儀器驅動介面（spec §12.3）/ instrument driver interfaces (spec §12.3).

``RealBackend`` 只透過這些介面接觸實驗室；``MockLab`` 與真實儀器都實作它們。
``RealBackend`` touches a lab only through these interfaces; ``MockLab`` and real instruments both
implement them.

通道名稱 / channel names::

    加熱器 heater            "<mzi>.internal_phase" | "<mzi>.external_phase" | "<shifter>"
    開關 switch              "<demux>"
    電光 EO                  "<eo_phase_modulator>"
    Stark 調諧 tuning        "<qd>"
    延遲台 delay stage       "<free_space_path>"
    雷射 laser               "<pulsed_laser>"
    探測器 detector          "<detector>"

spec §12.3 之外的擴充（以 [ext] 標示）：``LaserDriver`` 對應 §12.6.4 的雷射類驅動；``EODriver``、
``SourceTuningDriver``、``DelayStageDriver`` 給 §12.5 的 eo_vpi、source_tuning、hom_dip 流程使用；``MonitorDriver`` 是唯讀儀器
（溫控器、光功率計）；``TimingController.trigger`` 接受 shot 數，``wait`` 讓實驗室時鐘前進（暗計數量測），``identify`` 回報儀器身分（含
``twin_level``）。
Extensions beyond spec §12.3 (marked [ext]): ``LaserDriver`` is the §12.6.4 laser class; ``EODriver``, ``SourceTuningDriver`` and
``DelayStageDriver`` serve the §12.5 eo_vpi, source_tuning and hom_dip routines; ``MonitorDriver`` is a read-only instrument (temperature
controller, optical power meter);
``TimingController.trigger`` takes a shot count, ``wait`` advances the lab clock (dark-count runs) and
``identify`` reports the instrument identity (incl. ``twin_level``).
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Iterator, Mapping, MutableMapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from functools import partial
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from qcsope.compiler.pir import PhysicalIR, eo_volts
from qcsope.errors import BackendError, HardwareError, QCSOPEError, choices
from qcsope.results.events import EventBatch

__all__ = [
    "DelayStageDriver",
    "DriverSet",
    "EODriver",
    "FFRule",
    "HeaterDriver",
    "LaserDriver",
    "MonitorDriver",
    "PhotonDetectorDriver",
    "SourceTuningDriver",
    "SwitchDriver",
    "TimeTagStream",
    "TimingController",
    "WaveplateDriver",
    "add_warnings",
    "apply_control",
    "apply_pir",
    "brief",
    "check_pir",
    "put_back",
    "recording",
    "require_guard",
    "restore_controls",
    "restored_on_failure",
    "run_source",
]

TimeTagStream = EventBatch
"""時間標記串流：每個事件的 shot、探測器、時間戳 / time-tag stream (shot, detector, timestamp)."""


@dataclass(frozen=True, slots=True)
class FFRule:
    """feed-forward 規則（CP10 使用）/ a feed-forward rule (used from CP10)."""

    condition: str
    action: str


class HeaterDriver(ABC):
    """熱光相移器的電流源 / current source of thermo-optic shifters."""

    @abstractmethod
    def connect(self, address: str) -> None: ...

    @abstractmethod
    def set_power(self, channel: str, watts: float) -> None: ...

    @abstractmethod
    def get_power(self, channel: str) -> float: ...


class SwitchDriver(ABC):
    """主動開關（解多工）的時序 / timing of active switches (demux)."""

    @abstractmethod
    def load_sequence(self, channel: str, slots: NDArray[np.int64], states: NDArray[np.float64]) -> None: ...


class WaveplateDriver(ABC):
    """一個電動旋轉台 / one motorised rotation mount."""

    @abstractmethod
    def connect(self, port: str) -> None: ...

    @abstractmethod
    def set_angle(self, rad: float) -> None: ...

    @abstractmethod
    def get_angle(self) -> float: ...

    @abstractmethod
    def move_to(self, rad: float) -> None: ...

    @abstractmethod
    def wait_until_ready(self, timeout_s: float) -> None: ...


class EODriver(ABC):
    """[ext] 電光調變器的電壓源 / voltage source of EO modulators."""

    @abstractmethod
    def set_voltage(self, channel: str, volts: float) -> None: ...

    @abstractmethod
    def get_voltage(self, channel: str) -> float: ...


class SourceTuningDriver(ABC):
    """[ext] 量子點 Stark 調諧電壓 / quantum-dot Stark tuning voltage."""

    @abstractmethod
    def set_voltage(self, channel: str, volts: float) -> None: ...

    @abstractmethod
    def get_voltage(self, channel: str) -> float: ...


class DelayStageDriver(ABC):
    """[ext] 電動延遲平移台（光程，m）/ motorised delay stage (path length in m)."""

    @abstractmethod
    def set_position(self, channel: str, meters: float) -> None: ...

    @abstractmethod
    def get_position(self, channel: str) -> float: ...


class LaserDriver(ABC):
    """[ext] 雷射：平均功率與輸出開關 / a laser: average power and output switch."""

    @abstractmethod
    def set_power(self, channel: str, watts: float) -> None: ...

    @abstractmethod
    def get_power(self, channel: str) -> float: ...

    @abstractmethod
    def set_emission(self, channel: str, on: bool) -> None: ...

    @abstractmethod
    def get_emission(self, channel: str) -> bool: ...


class MonitorDriver(ABC):
    """[ext] 唯讀儀器：溫控器、光功率計。讀值記錄在每次執行的 manifest，不參與控制。
    A read-only instrument: a temperature controller, an optical power meter. Its readings are recorded in the
    manifest of every run and control nothing."""

    @abstractmethod
    def read(self) -> Mapping[str, float]:
        """名稱 → 目前的讀值（SI）/ name → present reading (SI)."""


class PhotonDetectorDriver(ABC):
    """時間標記器 + 探測器 / time tagger and detectors."""

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...

    @abstractmethod
    def get_counts(self) -> Mapping[str, int]: ...

    @abstractmethod
    def get_timestamps(self) -> TimeTagStream: ...


class TimingController(ABC):
    """主時鐘與序列器（FPGA）/ master clock and sequencer (FPGA)."""

    @abstractmethod
    def configure_sequence(self, pir: PhysicalIR) -> None: ...

    @abstractmethod
    def load_feedforward(self, rules: Sequence[FFRule]) -> None: ...

    @abstractmethod
    def trigger(self, n_shots: int = 1) -> None: ...

    @abstractmethod
    def synchronize(self) -> None: ...

    # -- 擴充（非 spec §12.3 介面的一部分，有預設實作）/ extensions with defaults (not part of the
    # §12.3 abstract interface, so a driver implementing only the four spec methods is complete) -------
    def wait(self, seconds: float) -> None:
        """[ext] 讓時間經過（不觸發）；預設為牆鐘等待 / let time pass without triggering (default:
        wall-clock sleep, as on real hardware)."""
        if seconds > 0:
            time.sleep(float(seconds))

    def identify(self) -> Mapping[str, str]:
        """[ext] 儀器身分；MockLab 回報 ``twin_level = "V3-mock"``；預設為類別名稱 / identity
        (MockLab: V3-mock; default: the class name)."""
        return {"lab": type(self).__name__}


@dataclass(frozen=True, slots=True)
class DriverSet:
    """一組實驗室驅動 / the drivers of one lab.

    Attributes:
        timing: 序列器（必要）/ sequencer (required).
        detectors: 探測器（必要）/ detectors (required).
        heater, switch, eo, tuning, delay, laser: 其餘驅動，可省略 / optional drivers.
        waveplates: 波片 id → 旋轉台驅動 / wave-plate id → mount driver.
        monitors: 儀器 id → 唯讀儀器 / instrument id → read-only instrument.

    讀回值由受保護的驅動（``open_lab``）比對；這裡是沒有比對時的答案 / guarded drivers (``open_lab``) compare the
    values read back; the answers here are those of drivers that do not.
    """

    timing: TimingController
    detectors: PhotonDetectorDriver
    heater: HeaterDriver | None = None
    switch: SwitchDriver | None = None
    eo: EODriver | None = None
    tuning: SourceTuningDriver | None = None
    delay: DelayStageDriver | None = None
    waveplates: Mapping[str, WaveplateDriver] = field(default_factory=dict)
    laser: LaserDriver | None = None
    monitors: Mapping[str, MonitorDriver] = field(default_factory=dict)

    @property
    def guarded(self) -> bool:
        """每次寫入是否都經過安全限制、人工確認與讀回（``open_lab``）/ whether every write passes the safety limits, the
        human approval and the read-back (``open_lab``)."""
        return False

    def readings(self) -> dict[str, float]:
        """唯讀儀器目前的讀值（SI），鍵為 ``儀器 id.名稱`` / the present readings (SI) of the read-only
        instruments, keyed ``instrument id.name``."""
        return {f"{i}.{name}": float(v) for i, m in self.monitors.items() for name, v in m.read().items()}

    def check(self, path: str, value: float) -> None:
        """寫入前的檢查，什麼都不送出；沒有安全限制的驅動不檢查 / the checks of a write, sending nothing; drivers
        without safety limits have none.

        Raises:
            HardwareError: 這次寫入會被拒絕 / this write would be refused.
        """
        return None

    def reported(self, path: str, requested: float) -> float:
        """儀器回報的控制量（SI）；沒有讀回時為要求的值 / the control value the instrument reports (SI), or the
        requested one when nothing is read back."""
        return requested

    def mark(self) -> int:
        """寫入紀錄目前的位置，用作 ``since`` / the present position in the write log, to be used as ``since``."""
        return 0

    def deviating(self, since: int = 0) -> frozenset[str]:
        """``since`` 之後讀回值與要求值相差超過允差的控制量 / the controls whose read-back differed from the
        request by more than the tolerance after ``since``."""
        return frozenset()

    def warnings(self, since: int = 0) -> tuple[str, ...]:
        """:meth:`deviating` 的每個控制量一則嚴重警告（:data:`~qcsope.errors.CRITICAL`）/ one critical warning for
        every control of :meth:`deviating`."""
        return ()


#: 模擬的實驗室 → manifest ``source`` / simulated labs and their manifest ``source`` (spec §21.1)
_SIMULATED_LABS = {"MockLab": "mocklab", "SimulatedLab": "simulation", "MemoryLab": "simulation"}


def run_source(identity: Mapping[str, object]) -> str:
    """結果的來源標記（§21.1 ``source``）/ the result's provenance source.

    驅動可在 ``identify()`` 直接回報 ``source``；否則 MockLab → ``"mocklab"``，SimulatedLab 與 MemoryLab →
    ``"simulation"``，其餘（真實儀器驅動）→ ``"hardware"`` / a driver may report ``source`` itself; otherwise MockLab is
    ``"mocklab"``, SimulatedLab and MemoryLab are ``"simulation"`` and any other driver is ``"hardware"``.
    """
    if "source" in identity:
        return str(identity["source"])
    return _SIMULATED_LABS.get(str(identity.get("lab", "")), "hardware")


def require_guard(drivers: DriverSet) -> None:
    """真實儀器只能經由 ``open_lab`` 的驅動操作；自己組成的 ``DriverSet`` 沒有安全檢查，只能是模擬的實驗室。
    Real instruments are operated only through the drivers of ``open_lab``; a ``DriverSet`` put together by hand has no
    safety checks and must be a simulated lab.

    Raises:
        HardwareError: HW-E001。
    """
    if not drivers.guarded and run_source(drivers.timing.identify()) == "hardware":
        raise HardwareError(
            "HW-E001",
            "真實儀器只能在安全限制、人工確認與讀回的保護下操作，這組驅動沒有",
            "real instruments are operated only behind safety limits, a person's approval and the read-back, which "
            "these drivers lack",
            "以 qcsope.integration.drivers.open_lab(device) 連線；自己的驅動寫成外掛（docs/hardware.md）",
            "connect with qcsope.integration.drivers.open_lab(device); make your own driver a plug-in "
            "(docs/hardware.md)",
        )


def _need(driver: object | None, kind: str, path: str) -> object:
    if driver is None:
        raise BackendError(
            "BACK-E004",
            f"設定 '{path}' 需要 {kind} 驅動，但實驗室沒有提供",
            f"setting '{path}' needs a {kind} driver, which the lab does not provide",
            f"在實驗室檔為 '{path.split('.', 1)[0]}' 加入 {kind} 驅動的通道，或把該驅動加進 DriverSet",
            f"add a channel of a {kind} driver for '{path.split('.', 1)[0]}' to the lab file, or add that "
            "driver to the DriverSet",
        )
    return driver


def _setter(drivers: DriverSet, path: str) -> Callable[[float], None]:
    """寫入 ``元件.欄位`` 的函式；還沒有寫入 / the function that writes ``component.field``; nothing is written yet.

    Raises:
        BackendError: BACK-E004，沒有對應的驅動或不支援的欄位 / no driver or unsupported field.
    """
    cid, _, fld = path.partition(".")
    if fld in ("internal_phase.power", "external_phase.power"):
        heater = _need(drivers.heater, "heater", path)
        assert isinstance(heater, HeaterDriver)
        return partial(heater.set_power, f"{cid}.{fld.split('.', 1)[0]}")
    if fld == "power":
        heater = _need(drivers.heater, "heater", path)
        assert isinstance(heater, HeaterDriver)
        return partial(heater.set_power, cid)
    if fld == "voltage":
        eo = _need(drivers.eo, "EO", path)
        assert isinstance(eo, EODriver)
        return partial(eo.set_voltage, cid)
    if fld == "stark_voltage":
        tuning = _need(drivers.tuning, "source-tuning", path)
        assert isinstance(tuning, SourceTuningDriver)
        return partial(tuning.set_voltage, cid)
    if fld == "delay_stage":
        delay = _need(drivers.delay, "delay-stage", path)
        assert isinstance(delay, DelayStageDriver)
        return partial(delay.set_position, cid)
    if fld == "average_power":
        laser = _need(drivers.laser, "laser", path)
        assert isinstance(laser, LaserDriver)
        return partial(laser.set_power, cid)
    if fld == "fast_axis_angle":
        mount = drivers.waveplates.get(cid)
        if mount is None:
            raise BackendError(
                "BACK-E004",
                f"'{cid}' 沒有旋轉台驅動",
                f"'{cid}' has no mount driver",
                f"在實驗室檔為 '{cid}' 加入旋轉台的通道，或加進 DriverSet 的 waveplates；目前有："
                f"{choices(drivers.waveplates, cid)}",
                f"add a rotation-mount channel for '{cid}' to the lab file, or add it to the waveplates of "
                f"the DriverSet; now present: {choices(drivers.waveplates, cid)}",
            )
        return mount.set_angle
    raise BackendError(
        "BACK-E004",
        f"沒有驅動能執行靜態設定 '{path}'",
        f"no driver can apply the static setting '{path}'",
        "真實機器只能設定致動器量（功率、電壓、角度、位置）",
        "a real machine can only set actuator quantities (power, voltage, angle, position)",
    )


def apply_control(drivers: DriverSet, path: str, value: float) -> None:
    """把一個靜態控制量（``元件.欄位``，SI 值）交給對應的驅動 / route one static control to its driver.

    Raises:
        BackendError: BACK-E004，沒有對應的驅動或不支援的欄位 / no driver or unsupported field.
    """
    _setter(drivers, path)(value)


def check_pir(drivers: DriverSet, pir: PhysicalIR) -> None:
    """:func:`apply_pir` 會不會被拒絕；什麼都不寫入 / whether :func:`apply_pir` would be refused; nothing is written.

    Raises:
        BackendError: BACK-E004，沒有對應的驅動、不支援的欄位或指令 / no driver, unsupported field or instruction.
        PIRError: PIR-E003，EO 指令的單位不是電壓 / the unit of an EO instruction is not a voltage.
        HardwareError: HW-E001 超出安全限制；HW-E009 不在人工確認的範圍內 / outside the safety limits; not
            covered by the human approval.
    """
    values = []
    for st in pir.static_settings:
        path = f"{st.component}.{st.field}"
        _setter(drivers, path)
        values.append((path, st.value))
    for ins in pir.instructions:
        if ins.op == "set_switch" and ins.value is not None:
            _need(drivers.switch, "switch", ins.target)
        elif ins.op not in ("trigger_source", "set_switch", "detect_window", "set_eo_phase"):
            raise BackendError(
                "BACK-E004",
                f"序列器不支援指令 '{ins.op}'",
                f"the sequencer does not support '{ins.op}'",
                "序列器只執行 trigger_source、set_switch、set_eo_phase 與 detect_window；以本版的編譯器重新"
                "編譯電路，不要手改 PIR 的 op",
                "the sequencer runs only trigger_source, set_switch, set_eo_phase and detect_window; "
                "compile the circuit again with this version instead of editing the ops of the PIR",
            )
        elif (volts := eo_volts(ins)) is not None:
            values.append((f"{ins.target}.voltage", volts))
    for path, value in values:
        drivers.check(path, value)


def apply_pir(drivers: DriverSet, pir: PhysicalIR) -> None:
    """把 PIR 交給實驗室：靜態設定 → 慢速驅動；開關時序 → SwitchDriver；整份 → 序列器。整份檢查過
    （:func:`check_pir`）才開始寫入，所以被拒絕的 PIR 什麼都不會送出。
    Hand a PIR to the lab: static settings → slow drivers; switch timing → SwitchDriver; the whole
    program → the sequencer. All of it is checked (:func:`check_pir`) before the first write, so nothing of a
    refused PIR is sent.

    Raises:
        QCSOPEError: 見 :func:`check_pir` / see :func:`check_pir`.
    """
    check_pir(drivers, pir)
    for st in pir.static_settings:
        apply_control(drivers, f"{st.component}.{st.field}", st.value)
    switch: dict[str, tuple[list[int], list[float]]] = {}
    for ins in pir.instructions:
        if ins.op == "set_switch" and ins.value is not None:
            slots, states = switch.setdefault(ins.target, ([], []))
            slots.append(ins.slot)
            states.append(float(ins.value))
    for ch, (slots, states) in switch.items():
        sw = _need(drivers.switch, "switch", ch)
        assert isinstance(sw, SwitchDriver)
        sw.load_sequence(ch, np.asarray(slots, dtype=np.int64), np.asarray(states, dtype=float))
    drivers.timing.configure_sequence(pir)


def put_back(actions: Mapping[str, Callable[[], None]]) -> dict[str, Exception]:
    """執行每個還原動作，一個失敗不影響其他；連線類的失敗在全部試過之後再試一次。
    Run every recovery action; one failure does not stop the others, and connection failures get a second try
    after all of them had their first.

    Args:
        actions: 名稱 → 動作；動作必須可重複執行 / name → action, which must be safe to repeat.
    Returns:
        仍然失敗的項目與原因 / what still fails, and why.
    """
    failed: dict[str, Exception] = {}
    todo = list(actions)
    for _ in range(2):
        for name in todo:
            failed.pop(name, None)
            try:
                actions[name]()
            except Exception as exc:  # 外掛驅動可能丟出任何例外 / a plug-in driver may raise anything
                failed[name] = exc
        # 安全限制之類的拒絕不會因重試而改變 / a refusal, e.g. by the safety limits, will not change
        todo = [n for n, e in failed.items() if not isinstance(e, QCSOPEError) or e.code == "HW-E003"]
    return failed


def restore_controls(drivers: DriverSet, initial: MutableMapping[str, float]) -> None:
    """把控制量寫回 ``initial`` 的值；每一個都會嘗試，成功的從 ``initial`` 移除。
    Write the controls back to their values in ``initial``; every one is tried and those restored are removed.

    Raises:
        HardwareError: HW-E003，列出沒有還原的控制量 / names the controls that could not be restored.
    """

    def back(path: str) -> Callable[[], None]:
        def write() -> None:
            apply_control(drivers, path, initial[path])
            del initial[path]

        return write

    try:
        failed = put_back({p: back(p) for p in initial})
    except BaseException as exc:  # 還原途中再次中斷 / interrupted again while restoring
        exc.add_note(" / ".join(_not_restored(initial)))
        raise
    if failed:
        zh, en = _not_restored(initial)
        why = "".join(f"\n    {p}: {brief(e)}" for p, e in failed.items())
        raise HardwareError(
            "HW-E003",
            zh,
            en + why,
            "在儀器上手動關閉，或排除連線問題後再還原一次",
            "switch them off at the instrument, or fix the connection and restore again",
        )


class _Restorable(Protocol):
    """動過控制量、可以還原的物件 / something that moved controls and can put them back."""

    @property
    def touched(self) -> tuple[str, ...]: ...

    def restore(self) -> None: ...


@contextmanager
def restored_on_failure(owner: _Restorable) -> Iterator[None]:
    """失敗或中斷（Ctrl-C）時把 ``owner`` 動過的控制量寫回初始值，並把結果附在原本的錯誤上。
    On a failure or an interrupt (Ctrl-C) put the controls ``owner`` moved back to their initial values, and
    attach the outcome to the original error."""
    try:
        yield
    except BaseException as exc:
        moved = ", ".join(owner.touched)
        try:
            owner.restore()
        except Exception as err:
            exc.add_note(f"⚠ {err}")
        else:
            if moved:
                exc.add_note(f"✓ 動過的控制量都已還原 / every touched control was restored: {moved}")
        raise


def _not_restored(initial: Mapping[str, float]) -> tuple[str, str]:
    names = "; ".join(f"{p} → {v:.6g}" for p, v in initial.items())
    return (
        f"沒有還原的控制量，儀器可能仍在輸出（應為，SI）：{names}",
        f"controls NOT restored, the instruments may still be energised (should be, SI): {names}",
    )


def add_warnings(exc: BaseException, warnings: Iterable[str]) -> None:
    """把提醒附在錯誤上，已附的不重複 / attach warnings to an error; those it already carries are not repeated."""
    said: list[str] = []
    with suppress(AttributeError):  # 沒有附註時不存在 / absent without notes
        said = exc.__notes__
    for note in [f"⚠ {w}" for w in warnings]:
        if note not in said:
            exc.add_note(note)


def brief(exc: Exception) -> str:
    """錯誤的代碼與訊息，不含修正建議 / an error's code and message without its hint."""
    if isinstance(exc, QCSOPEError):
        return f"[{exc.code}] {exc.message_zh} / {exc.message_en}"
    return f"{type(exc).__name__}: {exc}"


@contextmanager
def recording(drivers: DriverSet) -> Iterator[None]:
    """開始記錄點擊，離開時停止；中途失敗也會停止 / record clicks; recording stops on leaving, also after a
    failure."""
    try:
        drivers.detectors.start()
        yield
    except BaseException as exc:
        for name, err in put_back({"detectors": drivers.detectors.stop}).items():
            exc.add_note(f"探測器可能仍在記錄 / the {name} may still be recording: {brief(err)}")
        raise
    drivers.detectors.stop()
