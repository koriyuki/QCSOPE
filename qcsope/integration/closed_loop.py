"""閉環校正（spec §12.6.6，CP19）/ closed-loop calibration (spec §12.6.6, CP19).

一次循環 / one loop::

    量測 → 擬合（TwinBuilder）→ 更新 calibration overlay → 重新編譯 → 以基準電路驗證 → TVD < 門檻則接受，否則警示
    measure → fit (TwinBuilder) → update the calibration overlay → recompile → verify on the benchmark circuits
            → accept if TVD < threshold, otherwise alert

人工確認 / human approval
    ``require_human_approval=True``（預設）時，每次循環停在兩個關卡，等人確認後才繼續：
    With ``require_human_approval=True`` (the default) every loop stops at two gates until a person confirms:

    * ``measure``：校正掃描會動到的控制量與允許範圍 / the controls the scans may move, with their safe ranges;
    * ``apply``：每個新控制量的舊值與新值 / the old and new value of every control that changes.

    確認只對那一份內容有效一次。沒有確認時不寫入任何控制量；接在受保護的驅動（:func:`~qcsope.integration.
    drivers.open_lab`）上時，驅動層另外擋下確認範圍以外的寫入（HW-E009）。
    An approval covers exactly that content, once. Without it no control is written; on guarded drivers the
    driver layer also refuses every write outside the approved scope (HW-E009).

輸出 / outputs
    基準電路與校正掃描量完就把動過的控制量寫回初始值，所以不論循環如何結束（接受、警示、等待或拒絕、失敗、Ctrl-C），
    以及等人確認的時候，都沒有輸出留在開啟的狀態。寫不回去的控制量是嚴重警告，或列在錯誤的附註。接受的校正保留，
    下次執行時才寫入儀器。
    The benchmarks and the calibration scans put the controls they moved back to their initial values as soon as
    they have measured, so no output stays on however a loop ends (accepted, alert, waiting or refused, failed,
    Ctrl-C) or while a person is being asked. A control that cannot be put back is a critical warning or is
    named in the notes of the error. The accepted calibration stays, and the next run writes it to the
    instruments.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import math
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from qcsope.backends.base import checked_seed, checked_shots
from qcsope.backends.drivers import brief, restored_on_failure
from qcsope.backends.real import RealBackend, run_source
from qcsope.backends.virtual import VirtualBackend
from qcsope.calibration import CalibrationError, routine_names, run_calibration
from qcsope.compiler import CompiledProgram
from qcsope.compiler.entry import AnyProgram
from qcsope.errors import CRITICAL, HardwareError, QCSOPEError, critical_first
from qcsope.frontend import QuantumCircuit
from qcsope.hardware.overlays import Overlay
from qcsope.integration.dataset import MeasurementDataset, Recorder
from qcsope.integration.drift import DriftTracker, Schedule
from qcsope.integration.drivers.guard import guard_of
from qcsope.integration.history import UNKNOWN_CHIP, CalibrationHistory, HistoryEntry, utc_text
from qcsope.integration.twin import FitReport, TwinBuilder

__all__ = ["ApprovalRequest", "ClosedLoopCalibrator", "ControlChange", "LoopReport"]

#: 不改變類比控制量的指令 / commands that set no analogue control
_COMMANDS = ("sequence", "feedforward", "trigger")

#: 驗證前等待的熱時間常數倍數；殘餘的功率誤差 e⁻¹² ≈ 6e-6，相位影響可忽略（只等 5 倍時殘餘 0.7 %，TVD 可差 0.02）/
#: thermal time constants to wait before verifying: the remaining power error is e⁻¹² ≈ 6e-6 (after only five
#: it is 0.7 %, enough to move the TVD by 0.02)
_SETTLE_TAUS = 12.0


@dataclass(frozen=True, slots=True)
class ControlChange:
    """一個控制量的改變（SI）/ the change of one control (SI).

    Attributes:
        control: ``元件.欄位`` / ``component.field``.
        circuit: 哪個基準電路 / which benchmark circuit.
        old, new: 舊值與新值；None 表示原本沒有設定 / None when it was not set before.
    """

    control: str
    circuit: str
    old: float | None
    new: float


@dataclass(frozen=True)
class ApprovalRequest:
    """請人確認的內容 / what a person is asked to approve.

    Attributes:
        stage: ``"measure"`` 或 ``"apply"``。
        routines: 要執行的校正流程 / the calibration routines to run.
        ranges: 掃描可動到的控制量 → 安全範圍（SI）/ controls the scans may move → safe range (SI).
        changes: 新舊控制量 / old and new controls.
        warnings: 決定前要知道的事 / what to know before deciding.
    """

    stage: Literal["measure", "apply"]
    device_id: str
    version: int
    routines: tuple[str, ...] = ()
    ranges: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    changes: tuple[ControlChange, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def id(self) -> str:
        """內容的雜湊：確認只對這份內容有效 / hash of the content: an approval covers this content only."""
        return hashlib.sha256(json.dumps(self.to_json(), sort_keys=True).encode()).hexdigest()[:16]

    def to_json(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "device_id": self.device_id,
            "version": self.version,
            "routines": list(self.routines),
            "ranges": {k: list(v) for k, v in self.ranges.items()},
            "changes": [[c.control, c.circuit, c.old, c.new] for c in self.changes],
            "warnings": list(self.warnings),
        }

    def text(self) -> str:
        if self.stage == "measure":
            lines = [
                f"第 {self.version} 次校正會掃描 {self.device_id} 的控制量 / "
                f"calibration {self.version} will scan controls of {self.device_id}",
                f"  流程 / routines: {', '.join(self.routines)}",
                *(f"  {k:<40} [{lo:.6g}, {hi:.6g}]" for k, (lo, hi) in sorted(self.ranges.items())),
            ]
        else:
            lines = [
                f"第 {self.version} 次校正要寫入 {len(self.changes)} 個新控制量 / "
                f"calibration {self.version} will write {len(self.changes)} new control value(s)"
            ]
            for c in self.changes:
                old = "—" if c.old is None else f"{c.old:.6g}"
                lines.append(f"  {c.control:<40} {old} → {c.new:.6g}  ({c.circuit})")
        return "\n".join([*lines, *(f"  ⚠ {w}" for w in self.warnings)])


@dataclass(frozen=True)
class LoopReport:
    """一次循環的報告 / the report of one loop.

    Attributes:
        status: ``"accepted"``（所有基準 TVD < 門檻）、``"alert"`` 或 ``"awaiting_approval"``。
        version: 校正紀錄的版本 / the version in the calibration history.
        tvd_before, tvd: 基準電路 → 真實與虛擬結果的 TVD（校正前、後）/ benchmark → TVD between the real and
            virtual result, before and after.
        tvd_sigma: TVD 的標準誤 / standard errors of ``tvd``.
        applied: 新校正是否成為使用中的 / whether the new calibration became the active one.
        request: 等待確認的內容 / what is waiting for approval.
        schedule: 下一次校正 / the next calibration.
    """

    status: Literal["accepted", "alert", "awaiting_approval"]
    version: int
    at: str
    threshold: float
    tvd_before: Mapping[str, float] = field(default_factory=dict)
    tvd: Mapping[str, float] = field(default_factory=dict)
    tvd_sigma: Mapping[str, float] = field(default_factory=dict)
    applied: bool = False
    fit: FitReport | None = None
    changes: tuple[ControlChange, ...] = ()
    request: ApprovalRequest | None = None
    schedule: Schedule | None = None
    warnings: tuple[str, ...] = ()

    @property
    def accepted(self) -> bool:
        return self.status == "accepted"

    def to_json(self) -> dict[str, Any]:
        return {
            "report_schema": "1.0",
            "status": self.status,
            "version": self.version,
            "at": self.at,
            "tvd_threshold": self.threshold,
            "tvd_before": dict(self.tvd_before),
            "tvd": dict(self.tvd),
            "tvd_sigma": dict(self.tvd_sigma),
            "applied": self.applied,
            "changes": [[c.control, c.circuit, c.old, c.new] for c in self.changes],
            "fit": None if self.fit is None else self.fit.to_json(),
            "warnings": list(self.warnings),
        }

    def text(self) -> str:
        mark = {
            "accepted": "✓ 接受 / accepted",
            "alert": "✗ 警示 / alert",
            "awaiting_approval": "… 等待人工確認，沒有寫入新控制量 / waiting for approval; no new control written",
        }[self.status]
        lines = [f"第 {self.version} 次校正 / calibration {self.version} ({self.at}): {mark}"]
        for k, v in self.tvd.items():
            before = f"{self.tvd_before[k]:.4f} → " if k in self.tvd_before else ""
            lines.append(
                f"  {k:<24} TVD {before}{v:.4f} ± {self.tvd_sigma[k]:.4f} (門檻 / threshold {self.threshold:g})"
            )
        if self.request is not None:
            lines.append(self.request.text())
        lines += [f"  ⚠ {w}" for w in self.warnings]
        if self.schedule is not None:
            lines.append("  " + self.schedule.text())
        return "\n".join(lines)


@dataclass(frozen=True)
class _Candidate:
    """量測並擬合完、還沒套用的校正 / a calibration measured and fitted but not applied yet."""

    version: int
    at: _dt.datetime
    overlays: tuple[Overlay, ...]
    fit: FitReport
    data: MeasurementDataset
    tvd_before: Mapping[str, float]
    changes: tuple[ControlChange, ...]
    controls: frozenset[tuple[str, float]]
    warnings: tuple[str, ...]


class ClosedLoopCalibrator:
    """真實 ↔ 虛擬的閉環校正 / closed-loop calibration between the real and the virtual machine.

    Args:
        backend: 真實機器（或 MockLab）；接受的校正寫回 ``backend.calibration`` / the real machine (or
            MockLab); accepted calibrations go to ``backend.calibration``.
        twin: 同一裝置的虛擬機器；每次循環後由 :attr:`twin` 取得更新後的分身 / the virtual machine of the same
            device; :attr:`twin` is the updated one after every loop.
        routines: 校正流程或 ``"all"`` / calibration routines or ``"all"``.
        benchmarks: 驗證用的電路，名稱不可重複 / the circuits used for verification, with distinct names.
        tvd_threshold: 接受門檻 / the acceptance threshold.
        require_human_approval: 寫入前是否需要人工確認 / whether writes need a person's approval.
        approver: 詢問人的函式；沒有時 :meth:`step` 回報 ``"awaiting_approval"``，由 :meth:`approve` 確認後再
            呼叫一次 / asks a person; without one :meth:`step` returns ``"awaiting_approval"``: call
            :meth:`approve`, then :meth:`step` again.
        history: 這顆晶片的版本紀錄；預設只留在記憶體 / this chip's version history; in memory by default.
        shots: 每個基準電路的 shot 數 / shots per benchmark circuit.
        options, seed: 傳給校正流程 / passed to the calibration routines.
        instance_id: 晶片編號，寫入資料集與紀錄；沒有給時沿用 ``history`` 的晶片 / the chip's id, written into the
            datasets and the history; without one the chip of ``history`` is meant.
        builder: 分身擬合器 / the twin builder.
        clock: 目前時間 / the present time.
    Raises:
        HardwareError: HW-E001，真實儀器沒有經由安全限制連線；HW-E008，``history`` 屬於別的晶片 / real
            instruments without safety limits; ``history`` belongs to another chip.
    """

    def __init__(
        self,
        backend: RealBackend,
        twin: VirtualBackend,
        routines: Sequence[str] | Literal["all"],
        benchmarks: Sequence[QuantumCircuit],
        tvd_threshold: float = 0.01,
        require_human_approval: bool = True,
        *,
        approver: Callable[[ApprovalRequest], bool] | None = None,
        history: CalibrationHistory | None = None,
        shots: int = 100_000,
        options: Mapping[str, Mapping[str, Any]] | None = None,
        seed: int = 0,
        instance_id: str = UNKNOWN_CHIP,
        builder: TwinBuilder | None = None,
        clock: Callable[[], _dt.datetime] = lambda: _dt.datetime.now(_dt.UTC),
    ) -> None:
        names = [c.name for c in benchmarks]
        if not names or len(set(names)) != len(names):
            raise ValueError("benchmarks need at least one circuit, all with distinct names")
        if twin.device.design_hash() != backend.device.design_hash():
            raise ValueError("backend and twin must use the same device design")
        self.backend = backend
        self.source = run_source(backend.identity)
        self._guard = guard_of(backend.drivers)
        if self.source == "hardware" and self._guard is None:
            raise HardwareError(
                "HW-E001",
                "閉環校正只操作受安全限制保護的真實儀器",
                "the closed loop operates real instruments only behind safety limits",
                "以 qcsope.integration.drivers.open_lab(device) 連線",
                "connect with qcsope.integration.drivers.open_lab(device)",
            )
        self.twin = twin
        self.routines: Sequence[str] | Literal["all"] = (
            routines if routines == "all" else routine_names(routines)
        )
        self.benchmarks = tuple(benchmarks)
        self.tvd_threshold = float(tvd_threshold)
        self.require_human_approval = bool(require_human_approval)
        self.approver = approver
        self.history = history if history is not None else CalibrationHistory()
        self.shots = checked_shots(shots)
        self.options = dict(options or {})
        self.seed = checked_seed(seed)
        self.builder = builder or TwinBuilder()
        self.clock = clock
        self.tracker = DriftTracker(backend.device.calibration_validity_s, tvd_threshold)
        self._pending: ApprovalRequest | None = None
        self._granted: str | None = None
        self._candidate: _Candidate | None = None
        self.instance_id = self.history.claim(instance_id, self.source)
        if not self.history.entries:  # 可回到開始前的狀態 / the state before the loop can be restored too
            self.history.commit(clock(), "initial", True, backend.calibration)

    # -- approval ----------------------------------------------------------------------------------
    @property
    def pending(self) -> ApprovalRequest | None:
        """等待確認的內容 / what is waiting for approval."""
        return self._pending

    def approve(self) -> None:
        """確認目前等待的內容；只對那份內容有效一次 / approve the pending content: that content only, once.

        Raises:
            HardwareError: HW-E009，沒有等待確認的內容 / nothing is waiting for approval.
        """
        if self._pending is None:
            raise HardwareError(
                "HW-E009",
                "沒有等待確認的內容",
                "nothing is waiting for approval",
                "先呼叫 step()；pending 有內容時才呼叫 approve()，之後再呼叫一次 step()",
                "call step() first, approve() only while pending holds something, and then step() again",
            )
        self._granted, self._pending = self._pending.id, None

    def discard(self) -> None:
        """放棄等待中的校正；儀器與模型都不變 / drop the waiting calibration; nothing changes."""
        self._pending = self._granted = self._candidate = None

    def _approved(self, request: ApprovalRequest) -> bool:
        granted, self._granted = self._granted, None
        if not self.require_human_approval or granted == request.id:
            self._pending = None
            return True
        if self.approver is not None and self.approver(request) is True:
            self._pending = None
            return True
        self._pending = request
        return False

    @contextmanager
    def _writes(self, allowed: Callable[[str, float], bool]) -> Iterator[None]:
        """只放行確認過的寫入 / let only approved writes through."""
        if self._guard is None:
            yield
            return

        rt0 = self.backend.device.runtime_state()

        def initial(path: str, value: float) -> bool:
            """寫回這次循環動過的控制量 / putting back a control this loop has moved."""
            return path in self.backend.touched and value == (rt0.get(path) if rt0.has(path) else 0.0)

        def gate(path: str, value: float | None) -> None:
            command = path in _COMMANDS or path.endswith((".sequence", ".emission"))
            if not command and not (value is not None and (allowed(path, value) or initial(path, value))):
                raise HardwareError(
                    "HW-E009",
                    f"{path} = {value} 不在人工確認的範圍內，拒絕寫入",
                    f"{path} = {value} is not covered by the approval; the write is refused",
                    "對這次的內容重新執行 step() 並確認；確認之後設定改變時，要重新確認",
                    "run step() again and approve its content; a setting changed after the approval needs "
                    "a new one",
                )

        before, self._guard.gate = self._guard.gate, gate
        try:
            yield
        finally:
            self._guard.gate = before

    def _outputs_off(self) -> tuple[str, ...]:
        """把基準電路設定的控制量寫回初始值；不需要確認，仍受安全限制。寫不回去時量測結果仍然有效，所以是嚴重警告而
        不是錯誤，下一次會再試。
        Write the controls the benchmarks set back to their initial values; this needs no approval, and the
        safety limits still apply. The measurements stay valid when it fails, so that is a critical warning
        rather than an error, and the next time tries again."""
        try:
            self.backend.restore()
        except HardwareError as exc:
            return (f"{CRITICAL} {brief(exc)}",)
        return ()

    # -- loop --------------------------------------------------------------------------------------
    def step(self) -> LoopReport:
        """執行一次循環，或到下一個需要確認的關卡 / run one loop, or up to the next gate.

        Raises:
            HardwareError: 儀器、安全限制（儀器已還原）/ instrument or safety errors (controls restored).
            CalibrationError: 擬合失敗 / a fit failed.
        """
        with restored_on_failure(self.backend):
            if self._candidate is None:
                waiting = self._measure()
                if waiting is not None:
                    return waiting
            assert self._candidate is not None
            return self._apply(self._candidate)

    def run(self, until: Callable[[LoopReport], bool], max_loops: int = 10) -> Sequence[LoopReport]:
        """重複循環直到 ``until`` 成立、需要人工確認，或達到 ``max_loops`` / repeat until ``until`` holds, a
        person must approve, or ``max_loops`` is reached."""
        out: list[LoopReport] = []
        while len(out) < max_loops:
            out.append(self.step())
            if out[-1].status == "awaiting_approval" or until(out[-1]):
                break
        return out

    def schedule(self) -> Schedule:
        """下一次校正的時間（AC-19.4）/ when the next calibration is due (AC-19.4)."""
        return self.tracker.schedule(self.history, self.clock())

    def rollback(self, version: int) -> HistoryEntry:
        """回到某個版本的校正（AC-19.3）；只改變模型，下次執行才會用到 / return to the calibration of a version
        (AC-19.3); only the model changes, and the next run uses it.

        Raises:
            HardwareError: HW-E008，沒有這個版本 / there is no such version.
        """
        entry = self.history.entry(version)
        self.discard()
        self._use(entry.overlays)
        return self.history.rollback(version, self.clock())

    def _use(self, overlays: Sequence[Overlay]) -> None:
        self.backend.calibration = tuple(overlays)
        self.twin = self.backend.twin(self.twin.env_batches)

    def _measure(self) -> LoopReport | None:
        version = self.history.next_version()
        names = ("all",) if self.routines == "all" else tuple(self.routines)
        limits = {} if self._guard is None else self._guard.limits.limits
        request = ApprovalRequest(
            "measure",
            self.backend.device.id,
            version,
            names,
            {k: (v.lo, v.hi) for k, v in limits.items() if _is_control(k)},
        )
        if not self._approved(request):
            return self._waiting(request)
        at = self.clock()
        model = self.backend.model
        start = self.backend.drivers.mark()

        def allowed(path: str, _value: float) -> bool:
            return path in request.ranges

        with self._writes(allowed):
            before, _ = self._verify([self.backend.compile(c) for c in self.benchmarks])
        # 掃描開始前關掉，殘留的加熱功率才不會經熱串擾影響擬合 / off before the scans: a leftover heater power would
        # bias the fits through thermal crosstalk
        left = self._outputs_off()
        with self._writes(allowed):
            rec = Recorder(self.backend.drivers)
            cal = run_calibration(
                self.backend.drivers,
                model,
                self.routines,
                seed=self.seed,
                options=self.options,
                session_factory=rec.session,
            )
            if not cal.results:
                raise CalibrationError(
                    "CAL-E002",
                    f"沒有校正任何東西：裝置沒有 {'、'.join(cal.skipped)} 需要的元件",
                    f"nothing was calibrated: the device has no component for {', '.join(cal.skipped)}",
                    "以 routines 指定適用於此裝置的流程；routines='all' 也沒有結果時，此裝置沒有可校正的元件",
                    "name routines that apply to this device; if routines='all' finds nothing either, the "
                    "device has no part to calibrate",
                )
        data = replace(
            rec.dataset(self.backend.device, self.source, self.instance_id), recorded_at=utc_text(at)
        )
        data = replace(data, sha256=data.digest())
        _, overlay, fit = self.builder.fit(model, data, self.routines)
        new = replace(overlay, source=f"<loop:{version}>")
        overlays = (*(o for o in self.backend.calibration if not _superseded(o, new)), new)
        old = self._controls()
        present = self.backend.calibration
        self.backend.calibration = overlays
        try:
            wanted = self._controls()
        finally:
            self.backend.calibration = present
        changes = tuple(
            ControlChange(c, name, old[name].get(c), v)
            for name, ctl in wanted.items()
            for c, v in sorted(ctl.items())
            if old[name].get(c) != v
        )
        warnings = [*left, *self.backend.drivers.warnings(start), *fit.warnings]
        if fit.missing_physics:
            warnings.append(
                "模型可能缺少物理效應 / the model may be missing physics: " + ", ".join(fit.missing_physics)
            )
        self._candidate = _Candidate(
            version,
            at,
            overlays,
            fit,
            data,
            before,
            changes,
            frozenset((c.partition("@")[0], v) for ctl in wanted.values() for c, v in ctl.items()),
            tuple(warnings),
        )
        return None

    def _apply(self, cand: _Candidate) -> LoopReport:
        request = ApprovalRequest(
            "apply", self.backend.device.id, cand.version, changes=cand.changes, warnings=cand.warnings
        )
        if cand.changes and not self._approved(request):
            return self._waiting(request, cand)
        present = self.backend.calibration
        self._use(cand.overlays)
        start = self.backend.drivers.mark()

        def allowed(path: str, value: float) -> bool:
            return any(p == path and math.isclose(v, value, abs_tol=1e-15) for p, v in cand.controls)

        try:
            with self._writes(allowed):
                tvd, sigma = self._verify([self.backend.compile(c) for c in self.benchmarks])
            left = self._outputs_off()
        except BaseException:
            self._use(present)
            raise
        accepted = all(v < self.tvd_threshold for v in tvd.values())
        # 未達門檻仍比原來好時留用，否則退回原本的校正 / below par but better than before: keep it; otherwise
        # return to the previous calibration
        applied = accepted or max(tvd.values()) < max(cand.tvd_before.values())
        warnings = [*cand.warnings, *left, *self.backend.drivers.warnings(start)]
        for k, s in sigma.items():
            if 2.0 * s > self.tvd_threshold:
                warnings.append(
                    f"{k}：shot 數不足以分辨門檻 / too few shots to resolve the threshold (± {s:.4f})"
                )
        if not applied:
            self._use(present)
            warnings.append("已退回原本的校正 / returned to the previous calibration")
        report = LoopReport(
            "accepted" if accepted else "alert",
            cand.version,
            utc_text(cand.at),
            self.tvd_threshold,
            cand.tvd_before,
            tvd,
            sigma,
            applied,
            cand.fit,
            cand.changes,
            warnings=critical_first(warnings),
        )
        self.history.commit(
            cand.at,
            report.status,
            applied,
            cand.overlays,
            cand.fit,
            cand.data,
            lambda _version: report.to_json(),
        )
        self._candidate = None
        return replace(report, schedule=self.schedule())

    def _waiting(self, request: ApprovalRequest, cand: _Candidate | None = None) -> LoopReport:
        return LoopReport(
            "awaiting_approval",
            request.version,
            utc_text(self.clock()),
            self.tvd_threshold,
            tvd_before={} if cand is None else cand.tvd_before,
            fit=None if cand is None else cand.fit,
            changes=request.changes,
            request=request,
        )

    def _controls(self) -> dict[str, dict[str, float]]:
        return {c.name: self.backend.controls(c) for c in self.benchmarks}

    def _verify(self, programs: Sequence[AnyProgram]) -> tuple[dict[str, float], dict[str, float]]:
        """每個基準的 TVD 與標準誤 / TVD and standard error of every benchmark."""
        tvd, sigma = {}, {}
        settle = _SETTLE_TAUS * _slowest_heater_s(self.backend)
        for circuit, prog in zip(self.benchmarks, programs, strict=True):
            real = self.backend.run(prog, self.shots, seed=self.seed, settle_s=settle).result()
            if isinstance(prog, CompiledProgram):
                # 與 counts 相同，只比較被接受的 shot / accepted shots only, like the counts
                exact = {k: v for k, v in self.twin.exact(prog).items() if set(k) <= {"0", "1"}}
                est, extra = real.tvd_to(exact), 0.0
            else:
                virtual = self.twin.run(prog, self.shots, seed=self.seed).result()
                est = real.tvd_to(virtual.probabilities())
                extra = virtual.tvd_to(real.probabilities()).std_error
            tvd[circuit.name] = float(est.value)
            sigma[circuit.name] = math.hypot(float(est.std_error), extra)
        return tvd, sigma


def _slowest_heater_s(backend: RealBackend) -> float:
    """最慢的加熱器熱時間常數 / the longest thermal time constant of any heater."""
    taus = [0.0]
    for cid, comp in backend.device.components.items():
        for name in ("control.internal_phase.time_constant", "control.external_phase.time_constant",
                     "time_constant"):  # fmt: skip
            if comp.type in ("mzi", "thermo_optic_phase_shifter"):
                try:
                    taus.append(backend.model.resolve(f"{cid}.{name}").value_si)
                except QCSOPEError:
                    continue
    return max(taus)


def _is_control(path: str) -> bool:
    return path.rsplit(".", 1)[-1] in (
        "power",
        "voltage",
        "stark_voltage",
        "delay_stage",
        "fast_axis_angle",
        "average_power",
    )


def _superseded(old: Overlay, new: Overlay) -> bool:
    """新 overlay 是否涵蓋舊 overlay 的每一項 / whether the new overlay replaces every item of the old one."""

    def links(ov: Overlay) -> set[tuple[str, str]]:
        thermal = ov.extra.get("thermal")
        found = thermal.get("crosstalk") if isinstance(thermal, Mapping) else None
        return {
            (str(x["heater"]), str(x["target"]))
            for x in (found if isinstance(found, list) else [])
            if isinstance(x, Mapping)
        }

    return set(old.entries) <= set(new.entries) and links(old) <= links(new)
