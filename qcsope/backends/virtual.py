"""虛擬後端（spec §12.1、§12.2 的 CP3 版本）/ the virtual backend (CP3 version of spec §12.1, §12.2).

``VirtualBackend`` 把 QHDL 裝置抽樣成一個實體（``realize(seed)``），編譯器只看到它的已知部分，
執行器則以完整實體（含未知製程誤差）與環境樣本做 T0 模擬。
``VirtualBackend`` realizes the QHDL device into one instance; the compiler sees only its known part
while the executor simulates the full instance (incl. unknown fabrication error) with T0.

``fabrication="known"`` 建立數位分身：模擬對象就是控制系統所知的裝置（設計 + 量測 + 校正），
用於與 MockLab／真實機器比對（測試 C，spec §12.5）。``calibrate()`` 在模擬的實體上執行 §12.5 的
校正流程，結果只進入控制系統的模型（編譯器），不改變被模擬的物理。
``fabrication="known"`` builds a digital twin: the simulated object is the device as the control
system knows it (design + measurements + calibration), used for comparisons with MockLab or a real
machine (Test C, spec §12.5). ``calibrate()`` runs the §12.5 routines on the simulated instance; the
results enter only the control system's model (the compiler), never the simulated physics.

``Job`` 為同步執行；checkpoint / resume 與多工於 CP10 加入（AC-10.6）。
Jobs run synchronously; checkpoint / resume and multiprocessing arrive in CP10 (AC-10.6).
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import math
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, get_args

from qcsope.backends.architecture import (
    architecture_of,
    check_overrides,
    compile_architecture,
    exact_architecture,
    run_architecture,
)
from qcsope.backends.base import (
    BackendCapabilities,
    Job,
    QuantumBackend,
    checked_count,
    checked_interval,
    checked_seed,
    checked_shots,
)
from qcsope.backends.executor import (
    BatchPhysics,
    ExecutionSettings,
    batch_physics,
    exact_outcomes,
    operating_wavelength,
    pir_runtime,
    resolve_workers,
    run_instance,
    settings_to_json,
    shot_period,
    simulate_events,
)
from qcsope.channels.extraction import CacheDir, Instrument, extract_measurement
from qcsope.compiler import (
    CompiledProgram,
    CompileOptions,
    QECOptions,
    compile_circuit,
    validate_pir_against_device,
)
from qcsope.compiler import compile as compile_program
from qcsope.compiler.clifford_t import CliffordTProgram
from qcsope.compiler.compile import COMPILER_VERSION
from qcsope.compiler.dialects import ArchitectureProgram
from qcsope.compiler.entry import program_logical_ir, program_options
from qcsope.compiler.linear_optics import PostselectedProgram, compile_postselected
from qcsope.compiler.logical_route import LogicalProgram, compile_logical
from qcsope.compiler.mbqc import MBQCProgram, compile_mbqc
from qcsope.compiler.pir import PhysicalIR
from qcsope.compiler.provenance import IID_PRIMITIVE_ENV, op_traces
from qcsope.errors import BackendError, choices
from qcsope.experiment.core import Experiment
from qcsope.frontend import LogicalIR, QuantumCircuit
from qcsope.hardware import DEFAULT_PRESET, Device, RealizedDevice, load_device
from qcsope.hardware.overlays import Overlay
from qcsope.hardware.registry import get_spec
from qcsope.physics.env_model import EnvironmentModel, with_crosstalk
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.literature import literature_manifest_fields
from qcsope.physics.models import inert_overrides, validity_manifest_fields
from qcsope.provenance.manifest import run_manifest
from qcsope.provenance.version import qcsope_version
from qcsope.results import B1_LABEL_EN, B1_LABEL_ZH, Result, platform_label_for
from qcsope.results.decode import SHOT_CLASSES, decode_events
from qcsope.results.result import RunOrigin
from qcsope.rng import make_generator

__all__ = ["BackendCapabilities", "Job", "VirtualBackend"]

Program = CompiledProgram | PostselectedProgram | ArchitectureProgram | QuantumCircuit | LogicalIR
Runnable = (
    CompiledProgram
    | PostselectedProgram
    | ArchitectureProgram
    | QuantumCircuit
    | LogicalIR
    | PhysicalIR
    | MBQCProgram
    | LogicalProgram
)
#: VirtualBackend 的選項值 / option values of VirtualBackend
Fabrication = Literal["sampled", "known"]
Sampling = Literal["auto", "direct", "fusions"]
_MULTI = {"cx", "cz", "ccx", "ccz", "swap", "cswap"}
#: auto 抽樣：預期接受 shot 少於此數時改用重要性抽樣 / auto sampling threshold (expected accepted shots).
_MIN_EXPECTED_ACCEPTED = 50.0


#: :meth:`VirtualBackend.exact`：因低於 ``w_min`` 而略過的權重至多是接受率的這個比例 / the weight skipped below
#: ``w_min`` is at most this fraction of the acceptance
EXACT_TRUNCATION_RTOL = 1e-3


def logical_circuit_of(program: Any) -> QuantumCircuit | LogicalIR | None:
    """程式的邏輯電路（裸 PIR 沒有）/ the logical circuit behind a program (None for a bare PIR)."""
    if isinstance(program, QuantumCircuit | LogicalIR):
        return program
    if isinstance(program, LogicalProgram):
        return program.ir
    return program_logical_ir(program)


def _reject_settings(settings: ExecutionSettings | None, where: str, supported: tuple[str, ...]) -> None:
    """不支援的 ExecutionSettings 欄位要明確拒絕，不得靜默丟棄（spec §3 P8、§17）/ unsupported
    ExecutionSettings fields are rejected, never silently dropped.

    Raises:
        BackendError: BACK-E003。
    """
    if settings is None:
        return
    d = ExecutionSettings()
    # env_batches 只是抽樣上限，沒有環境抽樣的層級不受影響 / env_batches only caps sampling, which
    # these tiers do not do
    given = {
        "overrides": dict(settings.overrides) != dict(d.overrides),
        "fidelity": dict(settings.fidelity) != dict(d.fidelity),
        "environment": settings.environment is not None,
        "max_photons": settings.max_photons != d.max_photons,
        "max_source_occupation": settings.max_source_occupation is not None,
        "w_min": settings.w_min != d.w_min,
        "spectral_bins": settings.spectral_bins != d.spectral_bins,
        "ideal_fusion": settings.ideal_fusion,
        "reference": settings.reference is not None,
    }
    bad = [name for name, set_ in given.items() if set_ and name not in supported]
    if bad:
        raise BackendError(
            "BACK-E003",
            f"{where} 執行不支援 ExecutionSettings 的 {', '.join(bad)}（支援：{', '.join(supported)}）",
            f"{where} execution does not support ExecutionSettings.{', '.join(bad)} "
            f"(supported: {', '.join(supported)})",
            f"移除 {', '.join(bad)}，或改用支援它的層級（tier）",
            f"leave out {', '.join(bad)}, or use a tier that supports it",
        )


def _check_settings(rd: RealizedDevice, settings: ExecutionSettings | None) -> None:
    """設定指名的元件、參數與精度層級必須存在（拼錯時報錯，不是沒有作用）/ the components, parameters and
    fidelity levels the settings name must exist: a misspelt one is an error, not a no-op.

    Raises:
        BackendError: BACK-E003。
    """
    if settings is None:
        return
    checked_count("ExecutionSettings.env_batches", settings.env_batches)
    check_overrides(rd, settings.overrides)
    if not 0.0 <= settings.w_min < 1.0:  # 含 NaN / NaN included
        raise BackendError(
            "BACK-E003",
            f"ExecutionSettings.w_min 必須在 0 與 1 之間（得到 {settings.w_min}）",
            f"ExecutionSettings.w_min must be between 0 and 1 (got {settings.w_min})",
            "使用預設值 1e-7；越小越精確也越慢，0 = 不略過任何光源組態",
            "use the default 1e-7; a smaller value is more exact and slower, and 0 skips no source "
            "configuration",
        )
    bad = []
    for cid, level in settings.fidelity.items():
        comp = rd.device.components.get(cid)
        spec = get_spec(comp.type) if comp is not None else None
        if spec is None or level not in spec.fidelity_levels:
            bad.append(f"{cid}: {level}")
    if bad:
        raise BackendError(
            "BACK-E003",
            f"ExecutionSettings.fidelity 指向不存在的元件或精度層級：{'; '.join(bad)}",
            f"ExecutionSettings.fidelity names unknown components or fidelity levels: {'; '.join(bad)}",
            f"寫成 fidelity={{'元件 id': 'L1'}}；此裝置的元件："
            f"{choices(rd.device.components, bad[0].split(':', 1)[0])}，精度層級為 L0–L3，各型別支援的不同",
            f"write fidelity={{'component id': 'L1'}}; components of this device: "
            f"{choices(rd.device.components, bad[0].split(':', 1)[0])}; the levels are L0 to L3, and "
            "not every type has all of them",
        )


def device_capabilities(
    model: RealizedDevice, platform: str, tiers: tuple[str, ...] | None = None
) -> BackendCapabilities:
    """裝置的能力（VirtualBackend 與 RealBackend 共用）：qubit 數取自架構的 PIR dialect（plug-in）或
    光量子裝置的 ``gate_model.qubits``；``tiers`` 未給時依裝置推得的模擬層級。
    The device's capabilities, shared by VirtualBackend and RealBackend: the qubit count comes from the
    architecture's PIR dialect (plug-ins) or the photonic ``gate_model.qubits``; ``tiers`` defaults to
    the simulation tiers the device supports."""
    arch = architecture_of(model)
    raw = model.device.raw
    if arch != "photonic":
        from qcsope.compiler.dialects import pir_dialect

        d = pir_dialect(arch)
        n = d.n_qubits(model) if d.n_qubits is not None else 0
        return BackendCapabilities(n, d.encoding, tiers or ("T0",), platform, (), arch)
    enc = (raw.get("device") or {}).get("encoding") or {}
    notes = (f"{B1_LABEL_ZH} / {B1_LABEL_EN}",) if platform == "B1" else ()
    fbqc = isinstance(raw.get("fbqc"), Mapping)
    gm = raw.get("gate_model")
    n_q = len(gm.get("qubits") or []) if isinstance(gm, Mapping) else 1
    return BackendCapabilities(
        max(n_q, 1),
        str(enc.get("primary", "")),
        tiers or (("T0", "T1", "T3") if fbqc else ("T0",)),
        platform,
        notes,
        "photonic",
    )


class VirtualBackend(QuantumBackend):
    """虛擬（模擬）量子電腦 / the virtual (simulated) quantum computer.

    Args:
        device: ``Device`` 或 QHDL 路徑 / a ``Device`` or a QHDL path.
        preset: 路徑載入時使用的 preset / preset used when loading from a path.
        tier: ``"T0"``（多光子引擎，單 qubit 靜態路徑）、``"T1"``（MBQC/FBQC 軌跡引擎，CP8）或
            ``"auto"``（裝置有 fbqc 區塊且電路有多 qubit 閘時用 T1）/ T0 multi-photon engine, T1
            MBQC trajectories (CP8), or automatic.
        seed: 實體抽樣與執行的根 seed / root seed for realization and runs.
        workers: T0 環境批次的平行 worker 數（``multiprocessing`` spawn）；``"auto"`` 在第一批夠慢時
            用 ``min(CPU 數, 批數)``；結果與 worker 數無關（spec §12.2）；大於 1 時，腳本需要
            ``if __name__ == "__main__":`` / parallel workers for T0 environment batches and T1 chunks; results do
            not depend on their number; more than one needs that guard in a script.
        cache_dir: 通道萃取的磁碟快取（T1 的 fusion／量測 instrument 與 ``extract_measurement``；
            spec §9.3 步驟 5）；``None`` = 預設 ``~/.qcsope/cache/channels/``（或 ``$QCSOPE_CACHE_DIR``），
            ``False`` 不快取 / disk cache for channel extraction (None: the default directory, False: off).
        checkpoint_every_s: T1 執行的存檔間隔：``run()`` 超過此時間時在 ``$QCSOPE_RUNS_DIR``（預設
            ``~/.qcsope/runs``）建立可 ``qcsope resume`` 的 bundle 並定期存檔；
            :func:`~qcsope.backends.longrun.run_resumable` 也用它 / checkpoint interval of T1 runs:
            once ``run()`` outlasts it, a resumable bundle is written under ``$QCSOPE_RUNS_DIR``.
        env_batches: 每次執行的環境抽樣批數 / environment draws per run.
        fabrication: ``"sampled"``（預設）以 ``realize(seed)`` 抽樣製程誤差；``"known"`` 只模擬已知
            部分（數位分身）/ ``"sampled"`` draws fabrication error; ``"known"`` simulates the known
            part only (digital twin).
        calibration: 疊加到裝置上的 calibration overlay / calibration overlays to apply.
        sampling: T1 的抽樣方式：``"direct"`` 直接抽樣；``"fusions"`` 對預告與 fusion 成功做重要性抽樣
            （結果帶權重）；``"auto"``（預設）在預期接受 shot 數少於 50 時用 ``"fusions"`` / T1
            sampling: direct, importance sampling of heralds and fusion success (weighted results), or
            automatic (importance sampling when fewer than 50 accepted shots are expected).
        qec: ``tier="T3"`` 的 QEC 選項（預設 ``QECOptions()``，d = 3）/ QEC options of ``tier="T3"``.
        logical_error_model: 直接使用的 :class:`~qcsope.logical.LogicalErrorModel`（例如理想極限），
            不由裝置推導 / a logical error model to use instead of deriving one (e.g. the ideal limit).
    """

    def __init__(
        self,
        device: Device | str | Path | None = None,
        preset: str | None = DEFAULT_PRESET,
        tier: Literal["auto", "T0", "T1", "T2", "T3"] = "auto",
        seed: int = 0,
        workers: int | Literal["auto"] = "auto",
        cache_dir: CacheDir = None,
        checkpoint_every_s: float = 600.0,
        *,
        env_batches: int = 16,
        keep_events: bool = True,
        fabrication: Fabrication = "sampled",
        calibration: Overlay | Sequence[Overlay] | None = None,
        sampling: Sampling = "auto",
        qec: QECOptions | None = None,
        logical_error_model: Any = None,
    ) -> None:
        if tier not in ("auto", "T0", "T1", "T3"):
            raise BackendError(
                "BACK-E003",
                f"直接執行只提供 T0、T1 與 T3 引擎（要求 {tier}；T2 只用於 QEC 記憶實驗）",
                f"direct runs use the T0, T1 or T3 engines ({tier} requested; T2 serves QEC memory experiments)",
                "使用 tier='auto'、'T0'、'T1' 或 'T3'",
                "use tier='auto', 'T0', 'T1' or 'T3'",
            )
        for name, given, allowed in (
            ("fabrication", fabrication, get_args(Fabrication)),
            ("sampling", sampling, get_args(Sampling)),
        ):
            if given not in allowed:
                raise BackendError(
                    "BACK-E003",
                    f"{name} 必須是 {'、'.join(allowed)} 之一（得到 {given!r}）",
                    f"{name} must be one of {', '.join(allowed)} (got {given!r})",
                    f"省略 {name} 以使用預設值，或寫成 {name}='{allowed[0]}'",
                    f"leave out {name} for the default, or write {name}='{allowed[0]}'",
                )
        self.requested_tier = tier
        self.tier = tier if tier in ("T1", "T3") else "T0"
        self.qec = qec if qec is not None else (QECOptions() if tier == "T3" else None)
        #: 使用者給的模型；推導的模型只在 ``_qec_models`` 快取，換裝置或實體時才能安全清掉 / the user's own
        #: model; derived ones live only in the ``_qec_models`` cache, cleared with the device or instance
        self._supplied_model = logical_error_model
        self._qec_models: dict[tuple[QECOptions, str], Any] = {}
        self.seed = checked_seed(seed)
        self.env_batches = checked_count("env_batches", env_batches)
        self.keep_events = keep_events
        self.fabrication = fabrication
        self.sampling = sampling
        self.checkpoint_every_s = checked_interval(checkpoint_every_s)
        resolve_workers(workers, 1, 0.0)  # 立即驗證 / validate now
        self.workers = workers
        self.cache_dir = cache_dir
        if isinstance(calibration, Overlay):
            calibration = (calibration,)
        self._calibration: tuple[Overlay, ...] = tuple(calibration or ())
        self._model_calibration: tuple[Overlay, ...] = ()
        self._device: Device | None = None
        self._realized: RealizedDevice | None = None
        #: 控制系統所知的裝置（``calibrate()`` 之前）；None = 模擬實體的已知部分 / the device as the control
        #: system knows it (before ``calibrate()``); None: the known part of the simulated instance
        self._control: RealizedDevice | None = None
        #: ``configure()`` 得到的實體；``_rebuild_fields`` 由它判斷實體是否換過 / the instance ``configure()``
        #: made; ``_rebuild_fields`` tells from it whether the instance was replaced
        self._configured: RealizedDevice | None = None
        #: :meth:`_run_view` 的後端補進每次執行的選項 / the options a :meth:`_run_view` adds to every run
        self._base_settings: ExecutionSettings | None = None
        self._mods: tuple[tuple[str, str, int], Any] | None = None
        if device is not None:
            self.configure(device, preset)

    # -- configuration ---------------------------------------------------------------------------
    def configure(self, device: Device | str | Path, preset: str | None = None) -> None:
        """設定裝置並抽樣實體 / set the device and realize its instance."""
        self._device = device if isinstance(device, Device) else load_device(device, preset=preset)
        rd = self._device.realize(self.seed)
        for cal in self._calibration:
            rd = rd.with_calibration(cal, self._device.reference_time)
        self._realized = rd.known() if self.fabrication == "known" else rd
        self._configured = self._realized
        self._control = None
        self._model_calibration = ()
        self._qec_models = {}

    @property
    def model(self) -> RealizedDevice:
        """控制系統的模型：已知部分 + ``calibrate()`` 的結果（編譯器使用）。
        The control system's model: the known part plus ``calibrate()`` results (used by the compiler)."""
        rd = self._control if self._control is not None else self.realized.known()
        for cal in self._model_calibration:
            rd = rd.with_calibration(cal, self.device.reference_time)
        return rd

    def calibrate(self, routines: Sequence[str] | Literal["all"] = "all", **options: Any) -> Any:
        """在模擬的實體上執行 §12.5 校正流程，結果進入控制系統模型 / run the §12.5 routines.

        Returns:
            ``qcsope.calibration.CalibrationSet``。
        """
        from qcsope.backends.lab import SimulatedLab
        from qcsope.calibration import run_calibration

        lab = SimulatedLab(self.realized, seed=self.seed + 1)
        cal = run_calibration(lab.drivers, self.model, routines, seed=self.seed, **options)
        if cal.results:
            self._model_calibration = (*self._model_calibration, cal.to_overlay(self.model))
        return cal

    @property
    def device(self) -> Device:
        if self._device is None:
            raise BackendError(
                "BACK-E003",
                "後端尚未設定裝置",
                "the backend has no device",
                "呼叫 configure()",
                "call configure()",
            )
        return self._device

    @property
    def realized(self) -> RealizedDevice:
        """模擬用的完整實體 / the full instance being simulated."""
        if self._realized is None:
            raise BackendError(
                "BACK-E003",
                "後端尚未設定裝置",
                "the backend has no device",
                "呼叫 configure()",
                "call configure()",
            )
        return self._realized

    @property
    def architecture(self) -> str:
        """QHDL ``device.architecture``；不是 ``photonic`` 時委派給 plugin（CP15）/ delegates to plug-ins."""
        return architecture_of(self.realized)

    @property
    def platform(self) -> str:
        return str((self.device.raw.get("device") or {}).get("platform", ""))

    @property
    def capabilities(self) -> BackendCapabilities:
        return device_capabilities(self.model, self.platform)

    # -- QEC / T3 (CP12) ----------------------------------------------------------------------------
    def logical_error_model(
        self,
        qec: QECOptions | None = None,
        overrides: Mapping[str, Mapping[str, float]] | None = None,
        environment: EnvironmentSample | None = None,
    ) -> Any:
        """T3 使用的 :class:`~qcsope.logical.LogicalErrorModel`（第一次呼叫時由模擬的裝置推導並快取）。
        The logical error model used by T3 (derived from the simulated device on first use, cached).

        ``qec`` 與後端的 QEC 選項不同時（``CompileOptions.qec`` 編譯的程式）另外推導並快取 / a ``qec``
        that differs from the backend's (a program compiled with ``CompileOptions.qec``) gets its own
        cached model. ``overrides`` 與固定的 ``environment``（``ExecutionSettings`` 的同名欄位）另外推導並
        快取 / ``overrides`` and a fixed ``environment`` (the ``ExecutionSettings`` fields) get their own
        cached model too. 建構時給了 ``logical_error_model`` 就用它；它不隨元件參數與環境改變，所以拒絕這兩者
        / a ``logical_error_model`` given to the constructor is used as is; it depends on neither
        component parameters nor the environment, so both are refused.

        Raises:
            BackendError: BACK-E003，overrides 或固定環境與自帶的模型並用，或 overrides 指向未知元件／參數
                / overrides or a fixed environment together with a supplied model, or overrides naming
                an unknown component or parameter.
        """
        own = self.qec or QECOptions()
        opts = qec if qec is not None else own
        if self._supplied_model is not None:
            if overrides or environment is not None:
                raise BackendError(
                    "BACK-E003",
                    "後端使用自帶的 logical_error_model，元件 overrides 與固定環境對它沒有作用",
                    "the backend uses the logical_error_model it was given, on which component overrides "
                    "and a fixed environment have no effect",
                    "不給 logical_error_model，讓後端由裝置推導",
                    "omit logical_error_model so that the backend derives one from the device",
                )
            if opts == own:
                return self._supplied_model
        check_overrides(self.realized, overrides)
        model = self.model
        env_key = None if environment is None else environment.key()
        given = sorted((c, sorted(v.items())) for c, v in (overrides or {}).items())
        key = (opts, repr((env_key, given, model.simulation_hash())))
        if key not in self._qec_models:
            from qcsope.backends.t3 import logical_model_for

            fixed = {} if environment is None else {"environment": environment}
            self._qec_models[key] = logical_model_for(
                self.realized, opts, overrides or None, known=model, **fixed
            )
        return self._qec_models[key]

    def _run_t3(
        self,
        circuit: QuantumCircuit | LogicalIR,
        shots: int,
        seed: int | None,
        qec: QECOptions | None = None,
        clifford_t: CliffordTProgram | None = None,
        settings: ExecutionSettings | None = None,
    ) -> Job:
        from qcsope.backends.t3 import run_t3

        run_seed = self.seed if seed is None else int(seed)
        opts = qec if qec is not None else (self.qec or QECOptions())
        _reject_settings(settings, "T3", ("overrides", "environment"))
        overrides = dict(settings.overrides) if settings is not None else {}
        env = settings.environment if settings is not None else None
        model = self.logical_error_model(opts, overrides, env)
        applied: dict[str, Any] = {}
        if overrides:
            applied["overrides"] = {c: dict(v) for c, v in overrides.items()}
        if env is not None:
            applied["environment"] = dict(env.key())
        res = run_t3(
            self.realized, model, circuit, int(shots), run_seed, opts, self.platform, clifford_t, applied
        )
        return Job(res)

    # -- compile & run ---------------------------------------------------------------------------
    def _use_mbqc(self, circuit: QuantumCircuit | LogicalIR, options: CompileOptions | None) -> bool:
        route = options.route if options is not None else "auto"
        if route == "mbqc" or self.requested_tier == "T1":
            return True
        if route == "direct" or self.requested_tier == "T0":
            return False
        ir = circuit.to_ir() if isinstance(circuit, QuantumCircuit) else circuit
        multi = ir.n_qubits > 1 or any(op.name in _MULTI for op in ir.ops)
        return multi and isinstance(self.device.raw.get("fbqc"), Mapping)

    def _use_postselected(self, circuit: QuantumCircuit | LogicalIR, options: CompileOptions | None) -> bool:
        if options is not None and options.entangling_route == "postselected_cz":
            return True
        if not isinstance(self.device.raw.get("gate_model"), Mapping) or self.requested_tier == "T1":
            return False
        return not isinstance(self.device.raw.get("fbqc"), Mapping)

    def compile(self, circuit: QuantumCircuit | LogicalIR, options: CompileOptions | None = None) -> Any:
        """編譯（只用控制系統的模型）；多 qubit 電路在 FBQC 裝置上走 MBQC 路線（CP8），在有 ``gate_model``
        區塊的晶片上（或 ``entangling_route="postselected_cz"``）走 postselected CZ 路線（CP14）。
        Compile (the control system's model only); multi-qubit circuits on FBQC devices take the MBQC
        route (CP8), chips with a ``gate_model`` block (or ``entangling_route="postselected_cz"``) take the
        post-selected CZ route (CP14); other architectures go to their plug-in path generator (CP15)."""
        if self.architecture != "photonic":
            return compile_architecture(circuit, self.model, options)
        if options is not None and options.qec is not None:
            # CompileOptions.qec：邏輯程式，T3 執行（spec §10.1、§15）/ a logical program run at T3
            return compile_logical(circuit, self.model, options)
        if self.tier == "T3":
            # T3 執行邏輯電路：編譯結果就是 LogicalIR，降階到 Clifford + T 在 run 內進行（spec §8.5）/
            # T3 runs logical circuits: the compiled program is the LogicalIR, lowered inside run
            return circuit.to_ir() if isinstance(circuit, QuantumCircuit) else circuit
        if self.requested_tier in ("T0", "T1"):
            # 指定層級即指定路線：T1 只執行 MBQC，T0 只執行直接或 postselected 光路 / a requested tier
            # fixes the route: T1 runs MBQC only, T0 the direct or post-selected circuit only
            if self._use_postselected(circuit, options):
                return compile_postselected(circuit, self.model, options)
            if self._use_mbqc(circuit, options):
                return compile_mbqc(circuit, self.model, options)
            return compile_circuit(circuit, self.model, options)
        # 其餘交給頂層路由（P4.5 單 qubit 路徑搜尋、多 qubit 路線比較，spec §10.1、§10.6）/ everything
        # else goes through the top-level router (P4.5 and the multi-qubit route comparison)
        return compile_program(circuit, self.model, options)

    def run_t1(
        self,
        program: MBQCProgram | QuantumCircuit | LogicalIR,
        shots: int,
        seed: int | None = None,
        *,
        condition_on_heralds: bool = False,
        condition_on_fusions: bool = False,
        record: bool = False,
        sample_env: bool = True,
        independence_assumption: bool = False,
        max_live: int = 24,
    ) -> Any:
        """在 T1 上執行並回傳 ``T1Result``（含條件化抽樣等選項）/ run on T1, returning a ``T1Result``."""
        from qcsope.backends.fbqc import executable_pattern
        from qcsope.engines.t1 import T1Engine

        prog = program if isinstance(program, MBQCProgram) else compile_mbqc(program, self.model)
        exe, _ = executable_pattern(
            prog,
            self.realized,
            self.module_instruments(),
            sample_env=sample_env,
            independence_assumption=independence_assumption,
        )
        rng = make_generator(self.seed if seed is None else int(seed), (8,))
        return T1Engine(max_live, rng).run_pattern(
            exe,
            int(shots),
            record=record,
            condition_on_heralds=condition_on_heralds or condition_on_fusions,
            condition_on_fusions=condition_on_fusions,
        )

    def module_instruments(self) -> Any:
        """被模擬實體的 FBQC 模組 instrument（快取；T1 執行與 provenance trace 共用）。
        FBQC module instruments of the simulated instance (cached; shared by T1 runs and traces)."""
        from qcsope.compiler.modules import ModuleInstruments

        rd = self.realized
        # 控制量由控制系統的模型反解，含 calibrate() 的結果（spec §12.5）/ controls are inverted with
        # the control system's model, calibrate() results included
        model = self.model
        # overlay 可能不改變物理，只改變來源記錄 / an overlay may change the provenance only, not the physics
        key = (rd.simulation_hash(), model.simulation_hash(), len(self._model_calibration))
        if self._mods is None or self._mods[0] != key:
            self._mods = (key, ModuleInstruments(rd, known=model, cache_dir=self.cache_dir))
        return self._mods[1]

    def sampling_mode(self, prog: MBQCProgram, shots: int) -> Literal["direct", "fusions"]:
        """``sampling="auto"`` 的實際選擇 / the concrete choice behind ``sampling="auto"``."""
        if self.sampling != "auto":
            return self.sampling
        return "fusions" if prog.predicted_shot_success * shots < _MIN_EXPECTED_ACCEPTED else "direct"

    def _run_mbqc(
        self,
        prog: MBQCProgram,
        shots: int,
        seed: int | None,
        t0: float,
        settings: ExecutionSettings | None = None,
    ) -> Job:
        run_seed = self.seed if seed is None else int(seed)
        # ExecutionSettings 必須作用在 T1 上，不可靜默丟棄（SPEC-EXP-004）/ the settings must act on T1,
        # never be dropped silently (SPEC-EXP-004)
        _reject_settings(settings, "FBQC (T1)", ("overrides", "environment", "ideal_fusion"))
        _check_settings(self.realized, settings)
        # 區塊串流；超過 checkpoint_every_s 時寫入可續跑的 bundle，settings 也記在 job.json 中（spec §12.2，
        # SPEC-ENG-016）/ chunk streams; a resumable bundle is written once the run outlasts
        # checkpoint_every_s, with the settings recorded in job.json
        from qcsope.backends.longrun import run_checkpointed

        return Job(run_checkpointed(self, prog, shots, run_seed, t0, settings=settings))

    def mbqc_result(
        self, prog: MBQCProgram, res: Any, run_seed: int, shots: int, mode: str, t0: float, mods: Any = None
    ) -> Result:
        """T1 結果 → ``Result``（含 manifest）；續跑（``longrun``）也用它 / T1 result → ``Result`` with
        its manifest; also used by resumable runs."""
        from qcsope.backends.fbqc import abort_budget, t1_decoded

        decoded = t1_decoded(res, prog.logical_ir.n_clbits)
        rd = self.realized
        pir = prog.physical_ir
        ind = (IID_PRIMITIVE_ENV,) if res.independence_assumption else ()
        manifest = {
            **rd.manifest_fields(),
            **_validity_fields(rd, pir, mods.overrides if mods is not None else {}),
            "qcsope_version": qcsope_version(),
            "compiler_version": COMPILER_VERSION,
            "tier": "T1",
            "route": "fbqc",
            "abstraction_level": "physical",
            "platform_label": platform_label_for(self.platform),
            "device_platform": self.platform,
            "seed": run_seed,
            "shots": int(shots),
            "sampling": mode,
            "presurvival": res.presurvival,
            "effective_samples": res.effective_samples(),
            "multiplexing": prog.multiplexing,
            "predicted_shot_success": prog.predicted_shot_success,
            "predicted_log_success": prog.cost.log_success,
            "accepted_fraction": res.accepted_fraction,
            # 接受率可能小到浮點下溢 / the accepted fraction may underflow a float
            "log10_accepted_fraction": res.log_accepted_fraction() / math.log(10.0),
            "accepted_fraction_sigma": res.accepted_fraction_sigma(),
            "abort_budget": dict(abort_budget(res)),
            "abort_budget_conditioned": res.conditioned,
            "max_live_qubits": res.max_live,
            "independence_assumption": bool(res.independence_assumption),
            "independence_assumptions": list(ind),
            "compiled_with_known_answer": bool(
                prog.logical_ir.metadata.get("compiled_with_known_answer", False)
            ),
            # 在這裡就寫入，續跑與檢查點的 bundle 也有（SPEC-API-009）/ set here, so that resumed runs and
            # checkpoint bundles have them too
            "compile_options": prog.options.to_json() if isinstance(prog.options, CompileOptions) else {},
            "program_cost": prog.plan.program_cost.as_dict(),
            "resources": dict(prog.cost.resources),
            "circuit": prog.logical_ir.name,
            "pir_sha256": hashlib.sha256(pir.dumps().encode("utf-8")).hexdigest(),
            "wall_time_s": time.perf_counter() - t0,
            "simulated_machine_time_s": int(shots) * prog.schedule.duration_s,
            "feed_forward_latency_s": prog.schedule.latency_s if prog.schedule.ff_rules else None,
            "feed_forward_latencies_s": {r.id: r.latency_s for r in prog.schedule.ff_rules},
        }
        weights = None
        if res.weights is not None:
            sq = res.weights_sq or {}
            weights = {k: (float(w), float(sq.get(k, 0.0))) for k, w in res.weights.items()}
        used: dict[str, Any] = {}
        # trace 引用實際執行用的 instrument（含 settings 的 overrides）/ traces cite the instruments that
        # actually ran (settings overrides included)
        mi = mods if mods is not None else self.module_instruments()
        traces = op_traces(prog, mi.rd, mods=mi, independence_assumptions=ind, instruments=used)
        return Result(
            decoded,
            run_manifest(manifest),
            None,
            pir.to_json(),
            weights=weights,
            op_traces=traces,
            instruments=used,
        )

    def _instance(self, seed: int) -> VirtualBackend:
        """同一裝置的另一個實體：製程抽樣 seed 不同，參數由 ``parameter_uncertainties`` 抽樣，控制模型不變
        （供模型不確定度使用）。
        Another instance of the same device: a different fabrication seed and parameters drawn from
        ``parameter_uncertainties``, with the same control model (used for model uncertainty)."""
        other = copy.copy(self)
        rd = self.realized.device.realize(int(seed))
        # 只有製程抽樣換新：校正、實驗注入與覆寫屬於被研究的實體 / only the fabrication samples are new: the
        # calibration, the experiment's injections and the overrides belong to the instance under study
        rd = self.realized.with_fabrication_of(rd)
        # 參數不確定度（校正與量測值的 ± 不確定度）也抽樣（spec §7.17 規則 3）/ the parameter
        # uncertainties (± of calibrated and measured values) are sampled too
        base = rd.known() if self.fabrication == "known" else rd
        other._realized = base.with_parameter_sample(int(seed))
        # 控制系統仍用名目的校正值：抽到的「真值」不得進入控制模型，否則會被反解抵消 / the control system
        # keeps the nominal calibrated values: the drawn "true" values must not enter the control model,
        # whose inversion would cancel them
        other._control = self._control if self._control is not None else self.realized.known()
        other.seed = int(seed)
        # 推導的邏輯錯誤模型屬於實體，不得沿用名目實體的快取 / derived logical models belong to the instance
        other._qec_models = {}
        return other

    def with_realized(self, realized: RealizedDevice) -> VirtualBackend:
        """模擬另一個實體（例如注入故障後，spec §18）的後端；控制模型（``model``）不變。
        A backend simulating another instance (e.g. with injected faults); the control model is kept,
        because ``known()`` drops fabrication samples and experiment injections."""
        other = copy.copy(self)
        other._realized = realized
        other._qec_models = {}
        return other

    def _run_view(self, settings: ExecutionSettings | None) -> VirtualBackend:
        """已帶有 ``settings`` 的後端：覆寫與精度層級寫入實體，其餘選項補進之後的每次執行。``Result`` 的重跑類分析（
        斷層掃描、noise budget）與由 bundle 重建的執行用它，才會分析同一個條件。
        This backend with ``settings`` built in: overrides and fidelity levels go into the instance, the other
        options are added to every later run. The re-running analyses of a ``Result`` (tomography, noise
        budget) and runs rebuilt from a bundle use it, so that they study the conditions of the run."""
        if settings is None or settings == ExecutionSettings():
            return self
        other = self.with_realized(run_instance(self.realized, settings))
        other._base_settings = dataclasses.replace(settings, overrides={}, fidelity={})
        other.env_batches = settings.env_batches
        return other

    def _merged(self, settings: ExecutionSettings | None) -> ExecutionSettings | None:
        """``settings`` 中未指定的選項取自 :meth:`_run_view` / options ``settings`` leaves at their defaults come
        from :meth:`_run_view`."""
        base = self._base_settings
        if base is None or settings is None:
            return settings if base is None else base
        d = ExecutionSettings()
        s = settings
        return dataclasses.replace(
            s,
            env_batches=base.env_batches if s.env_batches == d.env_batches else s.env_batches,
            environment=base.environment if s.environment is None else s.environment,
            max_photons=base.max_photons if s.max_photons == d.max_photons else s.max_photons,
            max_source_occupation=(
                base.max_source_occupation if s.max_source_occupation is None else s.max_source_occupation
            ),
            w_min=base.w_min if s.w_min == d.w_min else s.w_min,
            spectral_bins=base.spectral_bins if s.spectral_bins is None else s.spectral_bins,
            ideal_fusion=s.ideal_fusion or base.ideal_fusion,
            reference=base.reference if s.reference is None else s.reference,
        )

    def _rebuild_fields(self, settings: ExecutionSettings | None) -> dict[str, Any]:
        """由 bundle 重建同一次執行所需、但裝置文件與 seed 沒有說明的部分：換過的實體（``instance_state``）、控制系統的
        模型（``control_state``）與非預設的執行選項（``run_settings``）/ what rebuilding the run from its bundle
        needs beyond the device document and the seed: a replaced instance (``instance_state``), the control
        system's model (``control_state``) and the options that are not the defaults (``run_settings``)."""
        out: dict[str, Any] = {}
        if (
            self._realized is not self._configured
            or self.fabrication != "sampled"
            or self._calibration
            or self.realized.device is not self.device
        ):
            out["instance_state"] = self.realized.state_json()
        if self._control is not None or self._model_calibration:
            out["control_state"] = self.model.state_json()
        given = self._merged(settings)
        if given is not None and given != ExecutionSettings():
            out["run_settings"] = settings_to_json(given)
        return out

    def experiment(self) -> Experiment[VirtualBackend]:
        """故障注入實驗（spec §18、§19.1）/ a fault-injection experiment."""
        return Experiment(self)

    def _program(self, program: Program) -> CompiledProgram | PostselectedProgram:
        if isinstance(program, CompiledProgram | PostselectedProgram):
            return program
        if isinstance(program, ArchitectureProgram):
            raise BackendError(
                "BACK-E003",
                "這個操作只適用於光量子程式",
                "this operation applies to photonic programs only",
                f"對 {program.architecture} 程式使用 run() 與 exact()；這個操作需要光量子裝置的程式",
                f"use run() and exact() for a {program.architecture} program; this operation needs a "
                "program of a photonic device",
            )
        out = program if isinstance(program, MBQCProgram | LogicalProgram) else self.compile(program)
        if not isinstance(out, CompiledProgram | PostselectedProgram):
            route = "FBQC (T1)" if isinstance(out, MBQCProgram) else "T3"
            raise BackendError(
                "BACK-E003",
                f"這個操作（例如 shots=None 的精確機率）只適用於 T0 程式；這個電路在 {route} 路線以抽樣執行",
                f"this operation (e.g. exact probabilities with shots=None) needs a T0 program; this "
                f"circuit runs on the {route} route, which is sampled",
                "給定 shots",
                "give a number of shots",
            )
        return out

    def physics(
        self,
        program: Program,
        settings: ExecutionSettings | None = None,
        env: EnvironmentSample | None = None,
    ) -> BatchPhysics:
        """單一環境樣本下的物理結果：``env``，否則 ``settings.environment``，否則設定值 / physics for one
        environment sample: ``env``, else ``settings.environment``, else the set-points."""
        prog = self._program(program)
        rd = self.realized
        settings = self._merged(settings)
        _check_settings(rd, settings)
        if env is None and settings is not None:
            env = settings.environment
        e = env if env is not None else EnvironmentModel.from_device(run_instance(rd, settings)).nominal()
        return batch_physics(rd, prog.physical_ir, e, settings)

    def exact(
        self,
        program: Program,
        settings: ExecutionSettings | None = None,
        env: EnvironmentSample | None = None,
    ) -> dict[str, float]:
        """精確結果機率（固定環境）/ exact outcome probabilities (fixed environment).

        接受率很低時（例如低亮度的預告光源），低於 ``w_min`` 的光源組態可能就是主要的結果：略過的權重超過接受率的
        :data:`EXACT_TRUNCATION_RTOL` 時，自動降低 ``w_min`` 重算。
        When few shots are accepted (e.g. dim heralded sources), the source configurations below ``w_min`` may
        be most of the result: while the skipped weight exceeds :data:`EXACT_TRUNCATION_RTOL` of the
        acceptance, ``w_min`` is lowered and the calculation repeated.
        """
        if self.architecture != "photonic":
            arch = program if isinstance(program, ArchitectureProgram) else None
            if arch is None and isinstance(program, QuantumCircuit | LogicalIR):
                arch = compile_architecture(program, self.model)
            if arch is None:
                raise BackendError(
                    "BACK-E003",
                    "需要電路或 ArchitectureProgram",
                    "a circuit or ArchitectureProgram is needed",
                    f"傳入 QuantumCircuit，或此後端 compile() 的結果（得到 {type(program).__name__}）",
                    "pass a QuantumCircuit or the result of compile() of this backend (got "
                    f"{type(program).__name__})",
                )
            # settings 不得靜默丟棄：overrides 與固定環境交給 plugin（spec §5.5）/ settings are never
            # dropped: overrides and a fixed environment go to the plug-in
            _reject_settings(settings, self.architecture, ("overrides", "environment"))
            ov = dict(settings.overrides) if settings is not None else {}
            fixed_env = env if env is not None else (settings.environment if settings is not None else None)
            return exact_architecture(arch, self.realized, ov, fixed_env)
        prog = self._program(program)
        _reject_settings(
            settings, "T0", ("overrides", "fidelity", "environment", "max_photons", "max_source_occupation",
                             "w_min", "spectral_bins", "reference"),
        )  # fmt: skip
        return self.exact_physics(prog, settings, env)[0]

    def exact_physics(
        self,
        program: Program,
        settings: ExecutionSettings | None = None,
        env: EnvironmentSample | None = None,
    ) -> tuple[dict[str, float], BatchPhysics]:
        """:meth:`exact` 的結果（光子裝置）與所用的物理 / the outcome of :meth:`exact` (photonic devices) and the
        physics it came from (e.g. its ``truncated_weight``)."""
        prog = self._program(program)
        pir = prog.physical_ir
        recs = pir.frame_records()
        lbits = pir.rail_bits() if recs is None else []
        opts = self._merged(settings) or ExecutionSettings()
        while True:
            phys = self.physics(prog, opts, env)
            out = exact_outcomes(phys, lbits, pir.heralds, prog.logical_ir.n_clbits, measurements=recs)
            tol = EXACT_TRUNCATION_RTOL * math.fsum(p for k, p in out.items() if k not in SHOT_CLASSES)
            if phys.below_w_min <= tol:
                return out, phys
            w = min(0.1 * opts.w_min, max(tol, 1e-4 * opts.w_min))
            opts = dataclasses.replace(opts, w_min=w if w > 1e-40 else 0.0)

    def extract_measurement(
        self,
        program: Program,
        env: EnvironmentSample | None = None,
        overrides: Mapping[str, Mapping[str, float]] | None = None,
        cache_dir: CacheDir = None,
    ) -> Instrument:
        """萃取程式的量測模組 instrument（dr_measure / pol_measure，spec §9.4）。
        Extract the instrument of the program's measurement module."""
        prog = self._program(program)
        if isinstance(prog, PostselectedProgram):
            raise BackendError(
                "BACK-E003",
                "postselected CZ 程式沒有獨立的量測模組 instrument",
                "post-selected CZ programs have no separate measurement-module instrument",
                "使用 exact() 或 run() 的整體機率；單一量測模組的 instrument 請由單 qubit 的直接路線程式萃取",
                "use the overall probabilities from exact() or run(); extract the instrument of a single "
                "measurement module from a one-qubit direct-route program",
            )
        check_overrides(self.realized, overrides)
        rd = self.realized.with_run_overrides(overrides)
        pir = prog.physical_ir
        runtime, lam = pir_runtime(rd, pir), operating_wavelength(rd, pir)
        # 與 run()、exact() 相同的溫升 / the same heating as in run() and exact()
        env = env if env is not None else EnvironmentModel.from_device(rd).nominal()
        return extract_measurement(
            rd,
            prog.layout.rail_ports,
            prog.layout.detectors,
            runtime,
            with_crosstalk(rd, runtime, env, lam),
            lam,
            pir.windows(),
            None,
            self.seed,
            cache_dir=cache_dir if cache_dir is not None else self.cache_dir,
        )

    def run(
        self,
        program: Runnable,
        shots: int,
        seed: int | None = None,
        settings: ExecutionSettings | None = None,
    ) -> Job:
        """執行；結果帶 ``rerun`` 函式，可在其他裝置實體上重跑（``Result.model_uncertainty``）。
        Run; the result carries a ``rerun`` hook that re-runs on other device instances
        (``Result.model_uncertainty``).

        Raises:
            PIRError: PIR-E002/E003/E005（PIR 與裝置不符 / PIR does not match the device）。
            BackendError: BACK-E002（光路無法組裝）、BACK-E003（shots 不合法 / invalid shots）。
        """
        shots = checked_shots(shots)  # 所有架構與層級共用 / shared by every architecture and tier
        seed = None if seed is None else checked_seed(seed)
        settings = self._merged(settings)
        job = self._dispatch(program, shots, seed, settings)
        # 重跑類分析（Result.tomography、noise_budget）與 run bundle 需要電路、程式與後端；任何可執行的
        # 程式都設定（SPEC-ENG-012）/ re-running analyses and the run bundle need the circuit, the
        # program and the backend; set for every runnable (SPEC-ENG-012)
        origin = RunOrigin(
            self,
            logical_circuit_of(program),
            int(shots),
            seed,
            program,
            rerun_backend=self._run_view(settings),
        )
        res = job.result()
        if self.architecture == "photonic":
            res = dataclasses.replace(res, manifest={**self._rebuild_fields(settings), **res.manifest})
        # 實際使用的編譯選項（SPEC-API-009）：已編譯程式帶自己的選項；由電路編譯時為預設值 /
        # the compile options actually used: compiled programs carry theirs; circuits use the defaults
        opts = program_options(program)
        if opts is None and isinstance(program, QuantumCircuit | LogicalIR):
            # T3 後端執行電路時，實際用的是後端的 QEC 選項 / a T3 backend runs circuits with its QEC options
            opts = (
                CompileOptions(qec=self.qec or QECOptions())
                if self.architecture == "photonic" and self.tier == "T3"
                else CompileOptions()
            )
        if isinstance(opts, CompileOptions) and not res.manifest.get("compile_options"):
            res = dataclasses.replace(res, manifest={**res.manifest, "compile_options": opts.to_json()})
        return Job(dataclasses.replace(res, origin=origin))

    def _dispatch(
        self, program: Runnable, shots: int, seed: int | None, settings: ExecutionSettings | None
    ) -> Job:
        if self.architecture != "photonic":
            return self._run_architecture(program, shots, seed, settings)
        if isinstance(program, LogicalProgram):
            if self.requested_tier not in ("auto", "T3"):
                raise BackendError(
                    "BACK-E003",
                    f"以 CompileOptions.qec 編譯的邏輯程式只在 T3 執行（後端要求 {self.requested_tier}）",
                    f"a logical program compiled with CompileOptions.qec runs at T3 only "
                    f"(the backend requests {self.requested_tier})",
                    "使用 tier='auto' 或 'T3' 的後端",
                    "use a backend with tier='auto' or 'T3'",
                )
            lp = program

            def rerun_logical(k: int) -> Result:
                return self._instance(k)._run_t3(lp.ir, shots, seed, lp.qec, lp.clifford_t, settings).result()

            job = self._run_t3(program.ir, shots, seed, program.qec, program.clifford_t, settings)
            return Job(dataclasses.replace(job.result(), rerun=rerun_logical))
        if self.tier == "T3":
            if not isinstance(program, QuantumCircuit | LogicalIR):
                raise BackendError(
                    "BACK-E003",
                    "T3 執行邏輯電路（QuantumCircuit 或 LogicalIR），不執行已編譯的物理程式",
                    "T3 runs logical circuits (QuantumCircuit or LogicalIR), not compiled physical programs",
                    "傳入原本的電路；要執行已編譯的物理程式，請建立 tier='auto' 的後端（得到 "
                    f"{type(program).__name__}）",
                    "pass the original circuit; to run a compiled physical program, build a backend with "
                    f"tier='auto' (got {type(program).__name__})",
                )
            circ = program

            def rerun_t3(k: int) -> Result:
                return self._instance(k)._run_t3(circ, shots, seed, None, None, settings).result()

            job = self._run_t3(program, shots, seed, None, None, settings)
            return Job(dataclasses.replace(job.result(), rerun=rerun_t3))
        if isinstance(program, QuantumCircuit | LogicalIR):
            program = self.compile(program)
        job = self._run_impl(program, shots, seed, settings)
        prog = program

        def rerun(k: int) -> Result:
            return self._instance(k)._run_impl(prog, shots, seed, settings).result()

        return Job(dataclasses.replace(job.result(), rerun=rerun))

    def _run_architecture(
        self, program: Runnable, shots: int, seed: int | None, settings: ExecutionSettings | None = None
    ) -> Job:
        if self.requested_tier not in ("auto", "T0"):
            raise BackendError(
                "BACK-E003",
                f"{self.architecture} 架構只提供 T0（主方程式）模擬（要求 {self.requested_tier}）",
                f"the {self.architecture} architecture offers T0 (master-equation) simulation only "
                f"({self.requested_tier} requested)",
                "建立後端時省略 tier，或使用 tier='T0'",
                "leave out tier when building the backend, or use tier='T0'",
            )
        prog = program if isinstance(program, ArchitectureProgram) else None
        if prog is None:
            if not isinstance(program, QuantumCircuit | LogicalIR):
                raise BackendError(
                    "BACK-E003",
                    f"{self.architecture} 後端執行電路或 ArchitectureProgram",
                    f"the {self.architecture} backend runs circuits or ArchitectureProgram objects",
                    f"傳入 QuantumCircuit，或此後端 compile() 的結果（得到 {type(program).__name__}）",
                    "pass a QuantumCircuit or the result of compile() of this backend (got "
                    f"{type(program).__name__})",
                )
            prog = compile_architecture(program, self.model)
        run_seed = self.seed if seed is None else int(seed)
        # overrides 經 plugin override 通道（spec §5.5）交給萃取器；固定環境同樣傳入 / overrides reach the
        # extractor through the plug-in override channel; a fixed environment is passed as well
        _reject_settings(settings, self.architecture, ("overrides", "environment"))
        meta: dict[str, Any] = {"device_platform": self.platform}
        env = settings.environment if settings is not None else None
        ov = {c: dict(v) for c, v in settings.overrides.items()} if settings is not None else {}
        applied: dict[str, Any] = {}
        if env is not None:
            applied["environment"] = repr(env)
        if ov:
            applied["overrides"] = ov
        if applied:
            meta["execution_settings"] = applied
        res = run_architecture(prog, self.realized, int(shots), run_seed, meta, env, ov)
        fixed = prog

        def rerun(k: int) -> Result:
            inst = self._instance(k)
            # 系集的每個實體有自己的偏移；警告只留在 manifest / every ensemble member has its own offset:
            # its warnings stay in the manifest
            return run_architecture(fixed, inst.realized, int(shots), run_seed, meta, env, ov, quiet=True)

        return Job(dataclasses.replace(res, rerun=rerun))

    def _run_impl(
        self,
        program: Runnable,
        shots: int,
        seed: int | None = None,
        settings: ExecutionSettings | None = None,
    ) -> Job:
        """執行 / run.

        Raises:
            PIRError: PIR-E002/E003/E005（PIR 與裝置不符 / PIR does not match the device）。
            BackendError: BACK-E002（光路無法組裝）、BACK-E003（shots 不合法 / invalid shots）。
        """
        shots = checked_shots(shots)
        if isinstance(program, LogicalProgram):
            # settings 不得靜默丟棄（T3 支援 overrides）/ settings are never dropped silently
            return self._run_t3(program.ir, int(shots), seed, program.qec, settings=settings)
        t0 = time.perf_counter()
        if isinstance(program, MBQCProgram):
            return self._run_mbqc(program, int(shots), seed, t0, settings)
        opts = settings or ExecutionSettings(env_batches=self.env_batches)
        # fusion 的反事實只存在於 FBQC（T1）路線 / the fusion counterfactual exists on the FBQC route only
        _reject_settings(
            opts, "T0", ("overrides", "fidelity", "environment", "max_photons", "max_source_occupation",
                         "w_min", "spectral_bins", "reference"),
        )  # fmt: skip
        _check_settings(self.realized, opts)
        extra: dict[str, Any] = {}
        traced: CompiledProgram | PostselectedProgram | None = None
        if isinstance(program, PhysicalIR):
            pir = program
            n_clbits = max((b.clbit for b in pir.logical_bits), default=-1) + 1
            name = str(pir.metadata.get("circuit", "pir"))
            known_answer = bool(pir.metadata.get("compiled_with_known_answer", False))
        elif isinstance(program, PostselectedProgram):
            traced = program
            pir = program.physical_ir
            n_clbits = program.logical_ir.n_clbits
            name = program.logical_ir.name
            known_answer = bool(program.logical_ir.metadata.get("compiled_with_known_answer", False))
            extra = {
                "route": "postselected_cz",
                "n_cz": program.n_cz,
                "resources": program.resources(),
                "compile_diagnostics": list(program.diagnostics),
                "conditioned_on": "coincidence (one photon per qubit) / 符合計數（每個 qubit 一個光子）",
            }
        else:
            prog = self._program(program)
            traced = prog
            pir = prog.physical_ir
            n_clbits = prog.logical_ir.n_clbits
            name = prog.logical_ir.name
            known_answer = bool(prog.logical_ir.metadata.get("compiled_with_known_answer", False))
        rd = self.realized
        validate_pir_against_device(pir, rd.device)
        run_seed = self.seed if seed is None else int(seed)
        period = shot_period(pir)
        events, trunc, effects, n_env = simulate_events(rd, pir, int(shots), run_seed, opts, self.workers)
        recs = pir.frame_records()
        lbits = pir.rail_bits() if recs is None else []
        decoded = decode_events(events, lbits, pir.heralds, pir.windows(), n_clbits, measurements=recs)
        manifest = {
            **rd.manifest_fields(),
            **_validity_fields(rd, pir, opts.overrides, opts.fidelity),
            "qcsope_version": qcsope_version(),
            "compiler_version": COMPILER_VERSION,
            "tier": self.tier,
            "abstraction_level": "physical",
            "device_platform": self.platform,
            "platform_label": platform_label_for(self.platform),
            "seed": run_seed,
            "shots": int(shots),
            "shot_period_s": period,
            "env_batches": n_env,
            "t0_truncated_weight": trunc,
            "effects": list(effects),
            "overrides": {k: dict(v) for k, v in opts.overrides.items()},
            "fidelity_overrides": dict(opts.fidelity),
            **({} if opts.reference is None else {"reference_optics": opts.reference.to_json()}),
            "circuit": name,
            "compiled_with_known_answer": known_answer,
            "pir_sha256": hashlib.sha256(pir.dumps().encode("utf-8")).hexdigest(),
            "wall_time_s": time.perf_counter() - t0,
            "simulated_machine_time_s": int(shots) * period,
            **extra,
        }
        traces = op_traces(traced, run_instance(rd, opts)) if traced is not None else ()
        res = Result(
            decoded,
            run_manifest(manifest),
            events if self.keep_events else None,
            pir.to_json(),
            op_traces=traces,
        )
        return Job(res)

    def get_results(self, job: Job) -> Result:
        return job.result()

    def with_settings(self, overrides: Mapping[str, Mapping[str, float]]) -> ExecutionSettings:
        """方便函式：建立帶 overrides 的執行設定 / helper: execution settings with overrides."""
        return ExecutionSettings(overrides=overrides, env_batches=self.env_batches)


def _validity_fields(
    rd: RealizedDevice,
    pir: PhysicalIR,
    overrides: Mapping[str, Mapping[str, float]],
    fidelity: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """manifest 的模型適用範圍欄位：QHDL 解析期 + 執行期（實際參數、runtime、注入、波長）的 QHDL-W004，以及 L0 元件
    忽略的覆寫。Manifest validity fields: parse-time plus run-time QHDL-W004 (effective parameters, runtime,
    injections, wavelength) — spec §7.17 rule 2 — and the overrides that parts at L0 ignore."""
    run_rd = rd.with_run_overrides(overrides, fidelity)
    lam = operating_wavelength(run_rd, pir)
    ignored = (
        inert_overrides(rd, overrides, EnvironmentModel.from_device(rd).nominal(), lam, fidelity)
        if overrides
        else ()
    )
    return {
        # 以執行時的參數檢查 / checked at the parameters of the run
        **validity_manifest_fields(run_rd, lam, pir_runtime(rd, pir)),
        # spec §0 [verify]：裝置用到的未查證常數（SPEC-ENV-010）/ unverified constants the device uses
        **literature_manifest_fields(rd.device, ignored),
    }
