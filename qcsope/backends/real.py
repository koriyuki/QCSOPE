"""真實（抽象）後端（spec §12.3，CP7）/ the real (abstract) backend (spec §12.3, CP7).

``RealBackend`` 透過 :class:`~qcsope.backends.drivers.DriverSet` 操作實驗室——真實機器或
:class:`~qcsope.backends.mocklab.MockLab`，兩者對它而言沒有差別。它只知道控制系統的模型
（QHDL 設計 + 已知量測 + 校正 overlay），從不讀取隱藏的真實參數（AC-07.4；import-linter 合約
``real-backend-isolation`` 禁止本模組匯入 mocklab）。
``RealBackend`` operates a lab — a real machine or a :class:`~qcsope.backends.mocklab.MockLab`, which
it cannot tell apart — through a :class:`~qcsope.backends.drivers.DriverSet`. It knows only the
control system's model (QHDL design + known measurements + calibration overlays) and never reads
hidden true parameters (AC-07.4; the import-linter contract ``real-backend-isolation`` forbids this
module from importing mocklab).

流程 / flow::

    backend = RealBackend(device, lab.drivers)
    backend.calibrate("all")                 # §12.5 校正 → 模型 / calibration → model
    job = backend.run(circuit, shots=10_000) # 編譯 → apply_pir → trigger → 時間標記 → 解碼
    twin = backend.twin()                    # 同一模型的 VirtualBackend（測試 C）/ digital twin
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, Protocol

from qcsope.backends.base import BackendCapabilities, Job, QuantumBackend, checked_seed, checked_shots
from qcsope.backends.drivers import (
    DriverSet,
    FFRule,
    TimeTagStream,
    apply_pir,
    check_pir,
    recording,
    restore_controls,
    restored_on_failure,
)
from qcsope.backends.executor import pir_runtime, shot_period, wavelength_of
from qcsope.backends.virtual import (
    Program,
    Runnable,
    VirtualBackend,
    device_capabilities,
    logical_circuit_of,
)
from qcsope.compiler import (
    CompiledProgram,
    CompileOptions,
    MBQCProgram,
    PostselectedProgram,
    validate_pir_against_device,
)
from qcsope.compiler import compile as compile_program
from qcsope.compiler.compile import COMPILER_VERSION
from qcsope.compiler.entry import AnyProgram, program_options
from qcsope.compiler.linear_optics import actuator_power
from qcsope.compiler.pir import PhysicalIR, StaticSetting, eo_in_volts, eo_volts
from qcsope.compiler.provenance import op_traces
from qcsope.errors import BackendError
from qcsope.experiment.core import Experiment
from qcsope.frontend import LogicalIR, QuantumCircuit
from qcsope.hardware import DEFAULT_PRESET, Device, RealizedDevice, load_device
from qcsope.hardware.overlays import Overlay
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.literature import literature_manifest_fields
from qcsope.physics.models import validity_manifest_fields
from qcsope.provenance.manifest import run_manifest
from qcsope.provenance.version import qcsope_version
from qcsope.results import Result, platform_label_for
from qcsope.results.decode import DecodedShots, decode_events
from qcsope.results.result import RunOrigin

__all__ = ["RealBackend", "run_source"]

#: 模擬的實驗室 → manifest ``source`` / simulated labs and their manifest ``source`` (spec §21.1)
_SIMULATED_LABS = {"MockLab": "mocklab", "SimulatedLab": "simulation"}


def run_source(identity: Mapping[str, Any]) -> str:
    """結果的來源標記（§21.1 ``source``）/ the result's provenance source.

    驅動可在 ``identify()`` 直接回報 ``source``；否則 MockLab → ``"mocklab"``、SimulatedLab →
    ``"simulation"``，其餘（真實儀器驅動）→ ``"hardware"`` / a driver may report ``source`` itself;
    otherwise MockLab is ``"mocklab"``, SimulatedLab ``"simulation"`` and any other driver ``"hardware"``.
    """
    if "source" in identity:
        return str(identity["source"])
    return _SIMULATED_LABS.get(str(identity.get("lab", "")), "hardware")


class Lab(Protocol):
    """以驅動操作的實驗室 / a lab operated through drivers."""

    @property
    def drivers(self) -> DriverSet: ...


class RealBackend(QuantumBackend):
    """經由驅動操作的量子電腦 / a quantum computer operated through drivers.

    Args:
        device: ``Device`` 或 QHDL 路徑（設計；可含 instance 量測）/ the design (may carry instance data).
        drivers: 實驗室驅動，或有 ``drivers`` 的實驗室，例如 :class:`~qcsope.backends.mocklab.MockLab`；後端只保留驅動 / the
            lab drivers, or a lab that has ``drivers``, such as MockLab; the backend keeps the drivers only.
        preset: 路徑載入時使用的 preset / preset used when loading from a path.
        calibration: 既有的 calibration overlay（例如先前寫出的 ``*.cal.yaml``）/ existing overlays.
        seed: 校正流程與分身的根 seed / root seed for calibration routines and the twin.
    """

    def __init__(
        self,
        device: Device | str | Path,
        drivers: DriverSet | Lab,
        preset: str | None = DEFAULT_PRESET,
        calibration: Overlay | Sequence[Overlay] | None = None,
        seed: int = 0,
    ) -> None:
        found: object = drivers
        if not isinstance(drivers, DriverSet):
            with contextlib.suppress(AttributeError):  # 沒有 drivers 的物件在下面報錯 / refused below
                found = drivers.drivers
        if not isinstance(found, DriverSet):
            raise BackendError(
                "BACK-E003",
                f"drivers 必須是 DriverSet 或有 drivers 的實驗室（得到 {type(drivers).__name__}）",
                f"drivers must be a DriverSet or a lab that has drivers (got {type(drivers).__name__})",
                "傳入 open_lab(…) 的回傳值，或 MockLab(device, seed=1)",
                "pass what open_lab(…) returns, or MockLab(device, seed=1)",
            )
        self.drivers: DriverSet = found
        self.seed = checked_seed(seed)
        self._overlays: tuple[Overlay, ...] = ()
        self._last_pir: PhysicalIR | None = None
        self._touched: dict[str, float] = {}
        self.configure(device, preset)
        if isinstance(calibration, Overlay):
            calibration = (calibration,)
        self._overlays = tuple(calibration or ())

    def configure(self, device: Device | str | Path, preset: str | None = DEFAULT_PRESET) -> None:
        """設定控制系統所用的裝置設計（spec §12.1）/ set the device design the control system uses.

        換裝置後，先前的 calibration overlay 與已載入的 PIR 都屬於舊裝置，因此清除；需要時重新
        ``calibrate()``。
        Changing the device drops the previous calibration overlays and the loaded PIR, which belong to
        the old device; ``calibrate()`` again as needed.
        """
        self.device = device if isinstance(device, Device) else load_device(device, preset=preset)
        self._overlays = ()
        self._last_pir = None

    # -- model -----------------------------------------------------------------------------------
    @property
    def realized(self) -> None:
        """真實機器的實體參數未知（只有控制模型）；run bundle 的 ``realized_device.json`` 寫的是數位分身的
        模型（``role = "control_model"``）/ the real machine's instance parameters are unknown; run
        bundles write the digital twin's model with ``role = "control_model"``."""
        return None

    @property
    def calibration(self) -> tuple[Overlay, ...]:
        """目前的 calibration overlay（依套用順序）/ calibration overlays in application order."""
        return self._overlays

    @calibration.setter
    def calibration(self, overlays: Sequence[Overlay]) -> None:
        """換成另一組 calibration overlay；與裝置不符時保留原狀並拋出 QHDL 錯誤。只改變模型，不寫入儀器。
        Replace the calibration overlays; on a mismatch with the device the present ones stay and the QHDL
        error is raised. Changes the model only and writes nothing to the instruments."""
        before = self._overlays
        self._overlays = tuple(overlays)
        try:
            self.model  # noqa: B018 - 驗證 / validates
        except BaseException:
            self._overlays = before
            raise

    @property
    def model(self) -> RealizedDevice:
        """控制系統的模型 = 已知部分 + calibration overlay / the control system's model."""
        rd = self.device.realize(0).known()
        for ov in self._overlays:
            rd = rd.with_calibration(ov, self.device.reference_time)
        return rd

    def calibrate(self, routines: Sequence[str] | Literal["all"] = "all", **options: Any) -> Any:
        """在實驗室上執行 §12.5 校正流程；結果加入模型 / run the §12.5 routines on the lab.

        Returns:
            ``qcsope.calibration.CalibrationSet``。
        """
        from qcsope.calibration import run_calibration

        model = self.model
        cal = run_calibration(self.drivers, model, routines, seed=self.seed, **options)
        # 標記量測來源，決定 twin_level（spec §4.5）/ tag the origin, which sets the twin level
        if cal.results:
            overlay = dataclasses.replace(cal.to_overlay(model), origin=run_source(self.identity))
            self._overlays = (*self._overlays, overlay)
        return cal

    def twin(self, env_batches: int = 16) -> VirtualBackend:
        """數位分身：模擬控制系統所知的裝置（測試 C）/ digital twin of the modelled device (Test C)."""
        return VirtualBackend(
            self.device,
            seed=self.seed,
            env_batches=env_batches,
            fabrication="known",
            calibration=self._overlays,
        )

    def experiment(self) -> Experiment[VirtualBackend]:
        """故障注入實驗（spec §12.1、§18），作用在數位分身上。

        實驗室的硬體無法被軟體注入故障，所以注入作用在控制系統模型的分身（:meth:`twin`）上：
        結果回答「若這台機器有這個故障會怎樣」，manifest 標示為虛擬後端，不會被當成實驗室量測。
        Fault-injection experiment (spec §12.1, §18) on the digital twin. Software cannot inject faults
        into lab hardware, so injections act on the twin of the control model (:meth:`twin`): results
        answer "what if this machine had this fault", and their manifests name the virtual backend, so
        they are never mistaken for lab measurements.
        """
        return Experiment(self.twin())

    # -- identity --------------------------------------------------------------------------------
    @property
    def identity(self) -> dict[str, str]:
        """實驗室自報的身分（``twin_level`` 等）/ the lab's self-reported identity."""
        return {str(k): str(v) for k, v in self.drivers.timing.identify().items()}

    @property
    def platform(self) -> str:
        return str((self.device.raw.get("device") or {}).get("platform", ""))

    @property
    def capabilities(self) -> BackendCapabilities:
        # qubit 數與編碼取自裝置（gate_model／plug-in dialect），不寫死（SPEC-ENG-016）/ qubit count and
        # encoding come from the device (gate_model / plug-in dialect), not hard-coded
        level = str(self.identity.get("twin_level", self.model.twin_level))
        return device_capabilities(self.model, self.platform, (level,))

    # -- compile ---------------------------------------------------------------------------------
    def compile(
        self, circuit: QuantumCircuit | LogicalIR, options: CompileOptions | None = None
    ) -> AnyProgram:
        """以控制系統的模型編譯（路線同 :func:`qcsope.compiler.compile`：單 qubit 的 P4.5、多 qubit 的
        FBQC 或 postselected CZ）/ compile with the control system's model (routes as in
        :func:`qcsope.compiler.compile`)."""
        return compile_program(circuit, self.model, options)

    def _pir(
        self, program: Runnable
    ) -> tuple[PhysicalIR, int, str, CompiledProgram | PostselectedProgram | MBQCProgram | None]:
        if isinstance(program, PhysicalIR):
            n = max((b.clbit for b in program.logical_bits), default=-1) + 1
            return program, n, str(program.metadata.get("circuit", "pir")), None
        prog = self.compile(program) if isinstance(program, QuantumCircuit | LogicalIR) else program
        if isinstance(prog, MBQCProgram):
            # 模擬實驗室由 layout 重建設定所隱含的光路 / simulated labs rebuild the wiring from the layout
            pir = dataclasses.replace(prog.physical_ir, layout=prog)
            return pir, prog.logical_ir.n_clbits, prog.logical_ir.name, prog
        if isinstance(prog, CompiledProgram | PostselectedProgram):
            return prog.physical_ir, prog.logical_ir.n_clbits, prog.logical_ir.name, prog
        raise BackendError(
            "BACK-E003",
            f"RealBackend 不執行 {type(prog).__name__}（以 CompileOptions.qec 編譯的邏輯程式只在 T3 執行）",
            f"RealBackend does not run {type(prog).__name__} (logical programs compiled with "
            "CompileOptions.qec run at T3 only)",
            "以 VirtualBackend(device, tier='T3') 執行邏輯程式；要在機器上執行，請不要設定 "
            "CompileOptions.qec",
            "run the logical program with VirtualBackend(device, tier='T3'); to run on the machine, "
            "compile without CompileOptions.qec",
        )

    # -- low-level lab control (spec §12.3) ------------------------------------------------------
    def load(self, pir: PhysicalIR) -> None:
        """驗證並把 PIR 交給實驗室 / validate and hand a PIR to the lab."""
        validate_pir_against_device(pir, self.device)
        act = self._actuated(pir)
        check_pir(self.drivers, act)
        rt0 = self.device.runtime_state()
        for st in act.static_settings:
            path = f"{st.component}.{st.field}"
            self._touched.setdefault(path, float(rt0.get(path)) if rt0.has(path) else 0.0)
        apply_pir(self.drivers, act)
        # feed-forward 規則交給序列器（FBQC 的自適應量測角度）/ feed-forward rules go to the sequencer
        self.drivers.timing.load_feedforward(
            tuple(FFRule(json.dumps(r["logic"], sort_keys=True), str(r["id"])) for r in pir.feedforward)
        )
        self._last_pir = pir

    @property
    def touched(self) -> tuple[str, ...]:
        """:meth:`load` 設定過、還沒還原的控制量 / controls :meth:`load` set and that are not restored yet."""
        return tuple(self._touched)

    def restore(self) -> None:
        """把 :meth:`load` 設定過的控制量寫回裝置的初始 runtime 值；每一個都會嘗試。
        Write every control set by :meth:`load` back to the device's initial runtime value; all are tried.

        Raises:
            HardwareError: HW-E003，列出沒有還原的控制量 / names the controls that could not be restored.
        """
        restore_controls(self.drivers, self._touched)

    def _actuated(self, pir: PhysicalIR) -> PhysicalIR:
        """相位指令（``target_phase``）→ 加熱器功率（控制系統依已知模型換算；驅動只接受致動器量），時序裡的 EO
        電壓一律寫成 V。
        Phase commands (``target_phase``) → heater powers, converted by the control system with the
        known model (drivers take actuator quantities only); timed EO voltages are written in V.

        Raises:
            PIRError: PIR-E003，EO 指令的單位不是電壓 / the unit of an EO instruction is not a voltage.
            BackendError: BACK-E004，已知模型在功率範圍內達不到指令相位 / the known model cannot reach
                the commanded phase within its power range.
        """
        pir = eo_in_volts(pir)
        if not any(s.field == "target_phase" for s in pir.static_settings):
            return pir
        env = EnvironmentModel.from_device(self.model).nominal()
        lam = wavelength_of(pir)
        out = []
        for s in pir.static_settings:
            if s.field != "target_phase":
                out.append(s)
                continue
            power, residual = actuator_power(self.model, s.component, s.value, env, lam)
            if residual > 1e-6:
                raise BackendError(
                    "BACK-E004",
                    f"{s.component} 在功率範圍內達不到指令相位 {s.value:.6g} rad（殘差 {residual:.2e}）",
                    f"{s.component} cannot reach the commanded phase {s.value:.6g} rad within its power "
                    f"range (residual {residual:.2e})",
                    f"把 QHDL 中 {s.component}.design.power 的 range 上限提高到能產生 2π 相移的功率（沒有設"
                    "定時為 0–0.1 W）",
                    f"raise the upper end of the range of {s.component}.design.power in the QHDL to the "
                    "power that gives a 2π shift (0–0.1 W when no range is set)",
                )
            out.append(StaticSetting(s.component, "power", power, "W"))
        return dataclasses.replace(pir, static_settings=tuple(out))

    def controls(self, program: Runnable) -> dict[str, float]:
        """執行這個程式會設定的控制量（SI），不接觸實驗室 / the controls (SI) running this program would set;
        the lab is not touched.

        鍵是 ``元件.欄位``；時序中的 EO 電壓另加時槽與時槽內偏移 ``@slot+offset`` / keys are ``component.field``; EO
        voltages in the timed sequence carry their slot and in-slot offset as ``@slot+offset``.
        """
        pir = self._actuated(self._pir(program)[0])
        out = {f"{s.component}.{s.field}": float(s.value) for s in pir.static_settings}
        for ins in pir.instructions:
            if (volts := eo_volts(ins)) is not None:
                at = f"@{ins.slot}+{ins.offset_s:g}s" if ins.offset_s else f"@{ins.slot}"
                out[f"{ins.target}.voltage{at}"] = volts
        return out

    def start(self) -> None:
        self.drivers.detectors.start()

    def trigger(self, shots: int) -> None:
        self.drivers.timing.trigger(checked_shots(shots))

    def stop(self) -> None:
        self.drivers.detectors.stop()

    def get_timestamps(self) -> TimeTagStream:
        return self.drivers.detectors.get_timestamps()

    def decode(
        self, stream: TimeTagStream, pir: PhysicalIR | None = None, n_clbits: int | None = None
    ) -> DecodedShots:
        """時間標記 → 邏輯位元（依 PIR 的偵測視窗）/ time tags → logical bits (PIR windows)."""
        p = pir if pir is not None else self._last_pir
        if p is None:
            raise BackendError(
                "BACK-E003",
                "沒有已載入的 PIR",
                "no PIR has been loaded",
                "先呼叫 load()",
                "call load() first",
            )
        n = n_clbits if n_clbits is not None else max((b.clbit for b in p.logical_bits), default=-1) + 1
        if p.metadata.get("route") == "fbqc":
            # 每個量測的點擊與 Pauli frame XOR（spec §11、§13.2）/ per-measurement clicks + frame XOR
            meas = json.loads(str(p.metadata.get("measurements") or "[]"))
            return decode_events(stream, (), p.heralds, p.windows(), n, measurements=meas)
        recs = p.frame_records()
        lbits = p.rail_bits() if recs is None else []
        return decode_events(stream, lbits, p.heralds, p.windows(), n, measurements=recs)

    # -- run -------------------------------------------------------------------------------------
    def run(self, program: Runnable, shots: int, seed: int | None = None, settle_s: float = 0.0) -> Job:
        """在實驗室上執行（電路、已編譯程式或 PIR）/ run on the lab (circuit, compiled program or PIR).

        ``settle_s``：設定控制量後、觸發前多等的時間，讓熱暫態消失 / extra wait between setting the controls
        and the trigger, for thermal transients to die out.

        ``seed`` 只記錄在 manifest；真實機器的雜訊不受控制 / recorded only — a real lab's noise is not
        seeded.

        成功後控制量留在這次的設定；失敗或中斷時全部寫回初始值，沒有還原的列在錯誤的附註 / after a success the
        controls keep their settings; after a failure or an interrupt all of them go back to their initial
        values, and the notes of the error name any that did not.

        Raises:
            PIRError: PIR 與裝置不符 / the PIR does not match the device.
            BackendError: BACK-E003（shots 不合法）、BACK-E004（驅動不支援的控制）。
        """
        if not isinstance(shots, int | np.integer) or shots <= 0:
            raise BackendError(
                "BACK-E003",
                f"shots 必須為正整數（得到 {shots!r}）",
                f"shots must be a positive integer (got {shots!r})",
                "給 shots=1000 之類的整數；浮點數先以 int() 轉換",
                "give an integer such as shots=1000; convert a float with int()",
            )
        with restored_on_failure(self):
            return self._run(program, shots, seed, settle_s)

    def _run(self, program: Runnable, shots: int, seed: int | None, settle_s: float) -> Job:
        t0 = time.perf_counter()
        pir, n_clbits, name, prog = self._pir(program)
        start = self.drivers.mark()
        self.load(pir)
        if settle_s > 0:
            self.drivers.timing.wait(float(settle_s))
        with recording(self.drivers):
            self.trigger(int(shots))
        stream = self.get_timestamps()
        decoded = self.decode(stream, pir, n_clbits)
        model = self.model
        ident = self.identity
        manifest: dict[str, Any] = {
            **model.manifest_fields(),
            # 含沒有照要求設定的控制量 / incl. the controls that were not set as requested
            **literature_manifest_fields(model.device, self.drivers.warnings(start)),
            # 控制系統模型的適用範圍（spec §7.17）/ validity of the control model (spec §7.17)
            **validity_manifest_fields(model, wavelength_of(pir), pir_runtime(model, pir)),
            "qcsope_version": qcsope_version(),
            "compiler_version": COMPILER_VERSION,
            "tier": "lab",
            "abstraction_level": "physical",
            "twin_level": ident.get("twin_level", self.model.twin_level),
            "lab": ident,
            "device_platform": self.platform,
            "source": run_source(ident),
            "platform_label": platform_label_for(self.platform),
            "seed": seed,
            "shots": int(shots),
            "shot_period_s": shot_period(pir),
            "calibration_overlays": [ov.source for ov in self._overlays],
            "circuit": name,
            "route": str(pir.metadata.get("route", "direct")),
            "pir_sha256": hashlib.sha256(pir.dumps().encode("utf-8")).hexdigest(),
            "wall_time_s": time.perf_counter() - t0,
            "simulated_machine_time_s": int(shots) * shot_period(pir),
        }
        opts = program_options(prog)
        if isinstance(opts, CompileOptions):  # SPEC-API-009
            manifest["compile_options"] = opts.to_json()
        # 實驗室結果的 trace 依控制系統的模型（真實機器的參數未知）/ lab traces use the control model
        traces = op_traces(prog, model) if prog is not None else ()
        # 重跑類分析與 run bundle 需要來源（SPEC-ENG-012）；noise budget 是模型量，在數位分身上計算 /
        # analyses and bundles need the origin; the noise budget is a model quantity, computed on the twin
        origin = RunOrigin(self, logical_circuit_of(program), int(shots), seed, program, self.twin())
        return Job(
            Result(decoded, run_manifest(manifest), stream, pir.to_json(), op_traces=traces, origin=origin)
        )

    def get_results(self, job: Job) -> Result:
        return job.result()

    def exact_model(self, program: Program) -> Mapping[str, float]:
        """模型（分身）預測的精確機率 / the model's (twin's) exact outcome probabilities."""
        return self.twin().exact(self._program(program))

    def _program(self, program: Program) -> CompiledProgram:
        if isinstance(program, CompiledProgram):
            return program
        prog = self.compile(program) if isinstance(program, QuantumCircuit | LogicalIR) else None
        if not isinstance(prog, CompiledProgram):
            raise BackendError(
                "BACK-E003",
                "exact_model 只用於直接路線（T0 精確機率）；其他程式請在分身上執行",
                "exact_model serves the direct route only (T0 exact probabilities); run other programs on "
                "the twin",
                "以 VirtualBackend 的 exact()，或 run() 加上足夠的 shots 取得這個程式的機率",
                "get the probabilities of this program from exact() of a VirtualBackend, or from run() "
                "with enough shots",
            )
        return prog
