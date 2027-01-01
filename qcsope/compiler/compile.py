"""編譯管線（spec §10.1）的 CP3 版本：單 qubit 電路 → Physical IR。

CP3 version of the compile pipeline (spec §10.1): single-qubit circuit → Physical IR.

P1 frontend（驗證）→ P2 分解（以四元數合併為一個旋轉）→ P4.5 物理路徑（dual-rail 或偏振）→
P5 控制合成（MZI 加熱功率或波片角度）→ P6 排程（觸發、開關、偵測視窗）。多 qubit 電路需要 CP8 的
MBQC 編譯器，目前回報 COMP-E020。
P1 frontend → P2 decomposition (merged into one rotation with quaternions) → P4.5 physical path →
P5 control synthesis (MZI heater powers or wave-plate angles) → P6 scheduling. Multi-qubit circuits
need the CP8 MBQC compiler and report COMP-E020 for now.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, NoReturn, get_args

import numpy as np

from qcsope.compiler.angles import Rotation, rotation_of
from qcsope.compiler.layout import QubitLayout, find_layout
from qcsope.compiler.linear_optics import herald_click
from qcsope.compiler.passes import CompileContext, CompilerPass, run_passes
from qcsope.compiler.paths import (
    COST_SCALARS,
    RESOURCE_KEYS,
    RESOURCE_PREFIXES,
    is_resource_key,
    program_violations,
)
from qcsope.compiler.pir import (
    Instruction,
    LogicalBit,
    PhysicalIR,
    StaticSetting,
    photon_sequence,
    sequence_duration,
)
from qcsope.compiler.plan import CostVector, Objective, PhysicalPlan, route_plan
from qcsope.compiler.synthesis import (
    MAX_RESIDUAL,
    TOLERANCE,
    SynthesisResult,
    synthesize_mzi,
    synthesize_waveplates,
)
from qcsope.engines.t0.network import NetworkBuilder, PortMode
from qcsope.errors import CompileError, coded_warning
from qcsope.frontend import LogicalIR, QuantumCircuit, prepare_circuit
from qcsope.frontend.ir import LogicalOp
from qcsope.hardware import RealizedDevice
from qcsope.physics.base import DetectorPOVM, SourceEmission
from qcsope.physics.electronics import detection_window
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.models import source_wavelength
from qcsope.provenance.trace import ProvenanceTrace

__all__ = [
    "COMPILER_VERSION",
    "DIRECT_PASSES",
    "CompileOptions",
    "CompiledProgram",
    "QECOptions",
    "compile_circuit",
    "compile_measurement",
    "compile_readout",
    "source_wavelength",
]

COMPILER_VERSION = "0.3.0"
DEFAULT_WINDOW_S = 1e-9
_SINGLE = {"h", "x", "y", "z", "s", "sdg", "t", "tdg", "rx", "ry", "rz", "u"}
_MULTI = {"cx", "cz", "ccx", "ccz", "swap", "cswap"}


@dataclass(frozen=True, slots=True)
class QECOptions:
    """有 QEC 執行（T3）的選項（spec §10.1、§15；CP12）/ options for runs with QEC (T3).

    Attributes:
        d: 碼距 / code distance.
        resource: FBQC 資源態網路（``ring6_encoded22`` 為預設）/ FBQC resource-state network.
        decoder: ``"union_find"`` 或 ``"mwpm"``。
        shots: 推導邏輯錯誤模型時每個記憶實驗的 shot 數 / shots per memory experiment.
        distillation: ``"none"`` 或 ``"15to1"``（T 閘的 magic state 蒸餾）/ T-state distillation.
        fusion_kind: 物理 fusion 種類 / physical fusion kind.
        seed: 記憶實驗的 seed / memory-experiment seed.
        run_dir: 記憶實驗 run bundle 的根目錄 / root directory of the memory-experiment run bundles.
        synthesis_epsilon: 非 Clifford+T 角度的合成誤差 / synthesis error of arbitrary angles.
    """

    d: int = 3
    resource: Literal["ring6", "ring6_encoded22"] = "ring6_encoded22"
    decoder: Literal["union_find", "mwpm"] = "union_find"
    shots: int = 2000
    distillation: Literal["none", "15to1"] = "none"
    fusion_kind: str = "II_boosted"
    seed: int = 0
    run_dir: str = "runs"
    synthesis_epsilon: float = 1e-4


@dataclass(frozen=True, slots=True)
class CompileOptions:
    """編譯選項（spec §10.1 的子集）/ compile options (subset of spec §10.1).

    Attributes:
        detection_window_s: 偵測視窗寬度下限 / minimum detection-window width.
        optimization_level: 保留 / reserved.
        max_synthesis_residual: 可接受的 Bloch 向量殘差（超過則 COMP-E050）/ largest accepted Bloch
            residual (above it COMP-E050).
        multiplexing: 每個資源態位置的 M；``"auto"`` 解出使預估成功率 ≥ ``min_success_probability``
            （未設定時 0.5）的最小 M / M per resource-state site, or solve for the smallest M.
        route: ``direct``（CP3 單 qubit 靜態路徑）、``mbqc``（FBQC）或 ``auto``（裝置有 fbqc 區塊且
            電路有多 qubit 閘時用 MBQC）/ direct single-qubit path, MBQC, or automatic.
        max_node_degree: 每個圖樣節點最多的 CZ 數（見 :func:`~qcsope.compiler.native.decompose`）；
            ``"auto"`` 從 4 往下試，直到 fusion 網路的串流寬度 ≤ ``max_stream_width``（CP10）/ CZs per
            pattern node, or try 4, 3, 2, 1 until the network's stream width fits ``max_stream_width``.
        max_stream_width: ``"auto"`` 的目標：同時活著的光子 qubit 數（T1 的 max_live）/ the target of
            ``"auto"``: photonic qubits alive at once (T1's max_live).
        其餘欄位見 spec §10.1 / other fields per spec §10.1.
    """

    detection_window_s: float = DEFAULT_WINDOW_S
    optimization_level: int = 1
    max_synthesis_residual: float = MAX_RESIDUAL
    # -- MBQC / FBQC 路線（spec §10.1、§10.5、§10.6；CP8）/ MBQC / FBQC route ---------------------------
    entangling_route: Literal["fbqc", "postselected_cz", "auto"] = "fbqc"
    fusion_boosting: bool | Literal["auto"] = "auto"
    multiplexing: int | Literal["auto"] = "auto"
    optimization_objective: Literal[
        "minimize_total_failure", "maximize_fidelity", "minimize_resources", "minimize_latency", "weighted"
    ] = "minimize_total_failure"
    weights: Mapping[str, float] | None = None
    max_photon_loss: float | None = None
    max_latency: float | None = None
    min_success_probability: float | None = None
    min_fidelity: float | None = None
    max_resources: Mapping[str, int] | None = None
    allow_ancilla: bool = True
    cost_model_tier: Literal["analytic", "T0_extracted"] = "T0_extracted"
    route: Literal["auto", "direct", "mbqc"] = "auto"
    max_node_degree: int | Literal["auto"] | None = "auto"
    max_stream_width: int = 24
    qec: QECOptions | None = None

    def __post_init__(self) -> None:
        """拒絕無效的值與拼錯的名稱 / reject invalid values and misspelt names.

        Raises:
            ValueError: 欄位值無效 / invalid field value.
        """
        literals: tuple[tuple[str, object, tuple[object, ...]], ...] = (
            ("entangling_route", self.entangling_route, ("fbqc", "postselected_cz", "auto")),
            ("optimization_objective", self.optimization_objective, get_args(Objective)),
            ("cost_model_tier", self.cost_model_tier, ("analytic", "T0_extracted")),
            ("route", self.route, ("auto", "direct", "mbqc")),
            ("fusion_boosting", self.fusion_boosting, (True, False, "auto")),
            ("allow_ancilla", self.allow_ancilla, (True, False)),
            ("optimization_level", self.optimization_level, (0, 1, 2, 3)),
        )
        for name, value, allowed in literals:
            if value not in allowed:
                _bad_option(name, value, "one of / 必須為 " + ", ".join(map(repr, allowed)))
        counts: tuple[tuple[str, object, tuple[object, ...]], ...] = (
            ("multiplexing", self.multiplexing, ("auto",)),
            ("max_node_degree", self.max_node_degree, ("auto", None)),
            ("max_stream_width", self.max_stream_width, ()),
        )
        for name, value, words in counts:
            is_word = value is None or isinstance(value, str)
            if not (value in words if is_word else _is_count(value, 1)):
                extra = "".join(f" or / 或 {w!r}" for w in words)
                _bad_option(name, value, f"an integer ≥ 1 / 必須為 ≥ 1 的整數{extra}")
        for name, number, hi in (
            ("max_photon_loss", self.max_photon_loss, 1.0),
            ("min_success_probability", self.min_success_probability, 1.0),
            ("min_fidelity", self.min_fidelity, 1.0),
            ("max_latency", self.max_latency, math.inf),
            ("max_synthesis_residual", self.max_synthesis_residual, math.inf),
        ):
            if number is not None and not (_is_real(number) and 0.0 <= number <= hi):
                _bad_option(name, number, f"in / 必須在 [0, {hi:g}]")
        if not (_is_real(self.detection_window_s) and 0.0 < self.detection_window_s < math.inf):
            _bad_option(
                "detection_window_s", self.detection_window_s, "a positive time in s / 必須為正的秒數"
            )
        for key, limit in dict(self.max_resources or {}).items():
            if not is_resource_key(str(key)):
                known = ", ".join([*sorted(RESOURCE_KEYS), *(f"{p}<kind>" for p in RESOURCE_PREFIXES)])
                _bad_option("max_resources", key, f"a known resource / 必須為已知的資源（{known}）")
            if not _is_count(limit, 0):
                _bad_option(f"max_resources[{key!r}]", limit, "an integer ≥ 0 / 必須為 ≥ 0 的整數")
        for key, weight in dict(self.weights or {}).items():
            if key not in COST_SCALARS and not is_resource_key(str(key)):
                known = ", ".join([*COST_SCALARS, *sorted(RESOURCE_KEYS)])
                _bad_option("weights", key, f"a cost metric / 必須為成本指標（{known}）")
            if not (_is_real(weight) and math.isfinite(weight)):
                _bad_option(f"weights[{key!r}]", weight, "a finite number / 必須為有限數")

    def to_json(self) -> dict[str, Any]:
        """JSON 形式（RunManifest ``compile_options``，spec §21.1）/ JSON form for the manifest."""
        out = _jsonable(dataclasses.asdict(self))
        assert isinstance(out, dict)
        return out

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> CompileOptions:
        """``to_json`` 的反向（重跑 bundle 時用原本的選項）/ inverse of ``to_json`` (bundle re-runs use
        the original options).

        Raises:
            ValueError: 未知欄位 / unknown field.
        """
        names = {f.name for f in dataclasses.fields(cls)}
        unknown = sorted(set(d) - names)
        if unknown:
            raise ValueError(f"unknown CompileOptions fields / 未知欄位: {', '.join(unknown)}")
        kw: dict[str, Any] = dict(d)
        qec = kw.get("qec")
        if isinstance(qec, Mapping):
            kw["qec"] = QECOptions(**qec)
        return cls(**kw)


def _bad_option(name: str, value: object, need: str) -> NoReturn:
    raise ValueError(f"CompileOptions.{name} = {value!r}: must be {need}")


def _is_real(v: object) -> bool:
    if isinstance(v, bool) or not isinstance(v, int | float | np.integer | np.floating):
        return False
    return not math.isnan(float(v))


def _is_count(v: object, least: int) -> bool:
    return isinstance(v, int | np.integer) and not isinstance(v, bool) and int(v) >= least


def _jsonable(v: Any) -> Any:
    if isinstance(v, Mapping):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, tuple | list):
        return [_jsonable(x) for x in v]
    if isinstance(v, np.integer | np.floating | np.bool_):
        return v.item()
    return v


@dataclass(frozen=True, slots=True)
class CompiledProgram:
    """保留所有中間表示供檢視 / holds every intermediate representation for inspection."""

    logical_ir: LogicalIR
    rotation: Rotation
    target: tuple[float, float]
    layout: QubitLayout
    synthesis: SynthesisResult
    physical_ir: PhysicalIR
    diagnostics: tuple[str, ...] = field(default_factory=tuple)
    #: 編譯時使用的控制系統模型（:meth:`trace` 用）/ the control model the program was compiled
    #: against (used by :meth:`trace`).
    model: RealizedDevice | None = field(default=None, repr=False, compare=False)
    #: 編譯選項（記錄於 RunManifest ``compile_options``，SPEC-API-009）/ the compile options, recorded
    #: in the RunManifest.
    options: CompileOptions | None = field(default=None, compare=False)
    #: 直接路徑的 CostVector（P4.5 單 qubit 路線比較，spec §10.6）/ the direct path's CostVector.
    cost: CostVector | None = field(default=None, compare=False)
    #: P4.5 的路徑選擇（spec §10.6；``plan.pareto_front``、``plan.explain(i)``）/ the P4.5 path choice.
    plan: PhysicalPlan | None = field(default=None, compare=False)

    def trace(self, op_index: int) -> ProvenanceTrace:
        """第 ``op_index`` 個邏輯操作的 provenance trace（spec §9.5；參數取自編譯模型）。
        Provenance trace of logical op ``op_index`` (parameters from the compile model).

        Raises:
            LookupError: 沒有該操作或程式沒有編譯模型 / no such op, or no compile model.
        """
        from qcsope.compiler.provenance import program_trace

        if self.model is None:
            raise LookupError("program has no compile model / 程式沒有編譯模型")
        return program_trace(self, self.model, op_index)

    def with_setting(self, component: str, field_: str, value: float) -> CompiledProgram:
        """修改一個靜態控制設定（測試 A）/ change one static control setting (Test A)."""
        return CompiledProgram(
            self.logical_ir,
            self.rotation,
            self.target,
            self.layout,
            self.synthesis,
            self.physical_ir.with_setting(component, field_, value),
            self.diagnostics,
            self.model,
            self.options,
            self.cost,
        )


def _frontend(circuit: QuantumCircuit | LogicalIR) -> LogicalIR:
    """P1：驗證 / validate."""
    ir = prepare_circuit(circuit)
    measured: set[int] = set()
    touched: set[int] = set()
    for op in ir.ops:
        if op.name in _MULTI:
            raise CompileError(
                "COMP-E020",
                f"{op.name} 需要多 qubit 的 MBQC 編譯器（CP8）；目前只支援單 qubit 電路",
                f"{op.name} needs the multi-qubit MBQC compiler (CP8); only single-qubit circuits are supported now",
                "使用含 fbqc 區塊的裝置（例如 devices/photonic/p2_fbqc_small.qhdl.yaml）與 route='mbqc'，或"
                "含 gate_model 區塊的裝置與 entangling_route='postselected_cz'",
                "use a device with an fbqc section (e.g. devices/photonic/p2_fbqc_small.qhdl.yaml) and "
                "route='mbqc', or one with a gate_model section and entangling_route='postselected_cz'",
            )
        if op.name == "reset" and op.condition is None:
            if op.qubits[0] not in touched:
                continue  # 尚未使用的 qubit 本來就是 |0⟩ / an unused qubit is in |0⟩ already
            raise CompileError(
                "COMP-E020",
                "直接路徑每個 shot 只有一顆光子，不能在使用後 reset",
                "the direct path has one photon per shot, so a qubit cannot be reset after it was used",
                "先量測再 reset，並使用 MBQC 路線（route='mbqc'）",
                "measure before the reset and use the MBQC route (route='mbqc')",
            )
        if op.condition is not None or op.name == "rz_if":
            # 直接路徑是靜態光路，沒有 feed-forward 可實現古典條件 / the direct path is a static
            # circuit with no feed-forward to realize a classical condition
            raise CompileError(
                "COMP-E041",
                f"帶古典條件的 '{op.name}' 需要 feed-forward，直接路徑沒有",
                f"a classically conditioned '{op.name}' needs feed-forward, which the direct path lacks",
                "使用 MBQC 路線（route='mbqc'）",
                "use the MBQC route (route='mbqc')",
            )
        if op.name in _SINGLE and op.qubits[0] in measured:
            raise CompileError(
                "COMP-E041",
                "量測後的閘需要 feed-forward（CP8）",
                "gates after a measurement need feed-forward (CP8)",
                f"把 '{op.name}' 移到 measure 之前，或使用含 fbqc 區塊的裝置與 route='mbqc'",
                f"move '{op.name}' before the measurement, or use a device with an fbqc section and "
                "route='mbqc'",
            )
        if op.name != "barrier":
            touched.update(op.qubits)
        if op.name == "measure":
            measured.add(op.qubits[0])
    if ir.n_qubits != 1:
        raise CompileError(
            "COMP-E030",
            f"CP3 的裝置只有一個 qubit（電路有 {ir.n_qubits} 個）",
            f"CP3 devices hold one qubit (circuit has {ir.n_qubits})",
            "把電路縮為 1 個 qubit，或使用含 fbqc 或 gate_model 區塊的裝置（例如 "
            "devices/photonic/p2_fbqc_small.qhdl.yaml）",
            "reduce the circuit to one qubit, or use a device with an fbqc or gate_model section (e.g. "
            "devices/photonic/p2_fbqc_small.qhdl.yaml)",
        )
    return ir


def _decompose(ir: LogicalIR) -> Rotation:
    """P2：合併所有單 qubit 閘為一個旋轉 / merge all single-qubit gates into one rotation."""
    r = Rotation()
    for op in ir.ops:
        if op.name in _SINGLE:
            r = r.then(rotation_of(op))
    return r


def _control_range(rd: RealizedDevice, mzi: str) -> tuple[float, float]:
    fv = rd.device.components[mzi].layer("design").get("control.internal_phase")
    if fv is not None and fv.range_si is not None:
        return fv.range_si
    return (0.0, 0.1)


@dataclass(frozen=True, slots=True)
class Decomposed:
    """P2 的輸出：合併的旋轉與要合成的目標 / P2 output: the merged rotation and the synthesis target."""

    ir: LogicalIR
    rotation: Rotation
    theta: float
    phi: float
    mode: Literal["prepare", "measure"] = "prepare"


@dataclass(frozen=True, slots=True)
class Placed:
    """P4.5 的輸出：物理路徑與工作波長 / P4.5 output: the physical path and operating wavelength."""

    decomposed: Decomposed
    layout: QubitLayout
    wavelength_m: float


@dataclass(frozen=True, slots=True)
class Synthesized:
    """P5 的輸出：控制量 / P5 output: the controls."""

    placed: Placed
    synthesis: SynthesisResult


class FrontendPass(CompilerPass):
    """P1：驗證、補上缺少的量測 / validate and add a missing measurement."""

    name = "P1_frontend"

    def run(self, ir: Any, ctx: CompileContext) -> LogicalIR:
        return _frontend(ir)


class DecomposePass(CompilerPass):
    """P2：合併為一個旋轉，目標為 R|0⟩ 的 Bloch 向量 / merge into one rotation; target R|0⟩."""

    name = "P2_decompose"

    def run(self, ir: Any, ctx: CompileContext) -> Decomposed:
        rot = _decompose(ir)
        theta, phi = rot.bloch_of_zero()
        return Decomposed(ir, rot, theta, phi)


class LayoutPass(CompilerPass):
    """P4.5：在裝置上找到 qubit 的物理路徑 / find the qubit's physical path on the device."""

    name = "P4.5_layout"

    def run(self, ir: Any, ctx: CompileContext) -> Placed:
        layout = find_layout(ctx.known)
        return Placed(ir, layout, source_wavelength(ctx.known, layout.source))


class SynthesisPass(CompilerPass):
    """P5：以控制系統的模型反解控制量（spec §10.7）/ invert the control model for the controls."""

    name = "P5_synthesis"

    def run(self, ir: Any, ctx: CompileContext) -> Synthesized:
        known, opts, dec, layout = ctx.known, ctx.options, ir.decomposed, ir.layout
        env = EnvironmentModel.from_device(known).nominal()  # 設定值 / set-points
        if layout.encoding == "dual_rail":
            syn = synthesize_mzi(
                known,
                layout.rotator[0],
                dec.theta,
                dec.phi,
                ir.wavelength_m,
                _control_range(known, layout.rotator[0]),
                env,
                dec.mode,
                opts.max_synthesis_residual,
            )
        else:
            syn = synthesize_waveplates(
                known,
                layout.rotator,
                layout.source_pol,
                dec.theta,
                dec.phi,
                ir.wavelength_m,
                env,
                dec.mode,
                opts.max_synthesis_residual,
            )
        if syn.residual > TOLERANCE:
            ctx.diagnostics.append(
                coded_warning(
                    "COMP-W050",
                    f"目標態只能近似達到（Bloch 殘差 {syn.residual:.3g}，元件物理極限）",
                    f"the target is only approximately reachable (Bloch residual {syn.residual:.3g}, a physical "
                    "limit of the parts)",
                    f"使 {'、'.join(layout.rotator)} 更接近理想（耦合器 50:50、波片延遲準確），或以 "
                    "max_synthesis_residual 拒絕這種近似；殘差含在結果中",
                    f"bring {', '.join(layout.rotator)} closer to ideal (couplers at 50:50, exact retardance), or "
                    "refuse such approximations with max_synthesis_residual; the results contain the residual",
                )
            )
        return Synthesized(ir, syn)


class SchedulePass(CompilerPass):
    """P6：觸發、開關與偵測視窗排程 → Physical IR / schedule trigger, switch and windows → PIR."""

    name = "P6_schedule"

    def run(self, ir: Any, ctx: CompileContext) -> CompiledProgram:
        known, opts = ctx.known, ctx.options
        syn: SynthesisResult = ir.synthesis
        placed: Placed = ir.placed
        dec, layout, lam = placed.decomposed, placed.layout, placed.wavelength_m
        env = EnvironmentModel.from_device(known).nominal()
        settings = tuple(StaticSetting(c, f, v, u) for c, f, v, u in syn.settings)
        runtime = known.device.runtime_state()
        for s in settings:
            runtime.set(f"{s.component}.{s.field}", s.value, 0.0)
        start = [Instruction(0, 0.0, "trigger_source", layout.source)]
        if layout.demux is not None and layout.routes is not None:
            start.append(Instruction(0, 0.0, "set_switch", layout.demux, float(layout.routes[0])))
            runtime.set(f"{layout.demux}.route", float(layout.routes[0]), 0.0)
        nb = NetworkBuilder(known, runtime, env, lam)
        emission = nb.action(layout.source)
        assert isinstance(emission, SourceEmission)
        starts = [
            PortMode(f"{layout.source}.{m}", emission.polarization.get(m, "")) for m in emission.modes_out
        ]
        net = nb.network(starts)
        arrival: dict[str, float] = {}
        for label, d in zip(net.modes_out, net.delays_s, strict=True):
            arrival.setdefault(label.split(":", 1)[0], float(d))
        # 此設定下振幅為 0 的探測器，也在光會到達的時間開窗 / a detector with zero amplitude at these
        # settings opens its window when light would arrive, too
        for det, d in nb.path_delays(starts).items():
            arrival.setdefault(det, d)
        slot_s = 1.0 / known.device.f_rep_hz if known.device.f_rep_hz else 12.5e-9
        windows: dict[str, tuple[float, float]] = {}
        for det in (*layout.detectors, *layout.heralds):
            resp = nb.action(det)
            assert isinstance(resp, DetectorPOVM)
            width = detection_window(known, det, resp.jitter_sigma_s, opts.detection_window_s)
            windows[det] = (emission.emission_delay_s + arrival.get(det, 0.0), width)
        instr = photon_sequence(start, windows, slot_s)
        cost = _direct_cost(nb, net, emission, layout, syn, sequence_duration(instr, slot_s))
        # 使用者的硬限制同樣約束直接路徑（spec §10.6 步驟 1）/ the user's hard constraints bind the
        # direct path too
        why = program_violations(cost, opts)
        if why:
            detail = "; ".join(why)
            raise CompileError(
                "COMP-E060",
                f"直接路徑不滿足限制（{detail}）",
                f"the direct path violates the constraints ({detail})",
                "放寬限制，或改用 MBQC 路線",
                "relax the constraints, or use the MBQC route",
            )
        raw_dev = known.device.raw.get("device") or {}
        a, b, g = dec.rotation.euler_zyz()
        pir = PhysicalIR(
            device_hash=known.device.hash(),
            clock_source=str((known.device.raw.get("timing") or {}).get("clock_source", "pump_laser")),
            slot_s=slot_s,
            static_settings=settings,
            instructions=instr,
            logical_bits=tuple(
                LogicalBit(op.clbits[0], layout.encoding, layout.detectors)
                for op in dec.ir.ops
                if op.name == "measure"
            ),
            heralds=layout.heralds,
            metadata={
                "compiler_version": COMPILER_VERSION,
                "encoding": layout.encoding,
                "platform": str(raw_dev.get("platform", "")),
                "logical_ops": len(dec.ir.ops),
                "synthesis_mode": dec.mode,
                "target_theta": dec.theta,
                "target_phi": dec.phi,
                "euler_zyz_alpha": a,
                "euler_zyz_beta": b,
                "euler_zyz_gamma": g,
                "predicted_p1": syn.predicted_p1,
                "synthesis_residual": syn.residual,
                "wavelength_m": lam,
            },
        )
        return CompiledProgram(
            dec.ir,
            dec.rotation,
            (dec.theta, dec.phi),
            layout,
            syn,
            pir,
            ctx.diagnostics.items,
            ctx.device,
            ctx.options,
            cost,
            route_plan("direct", cost, opts.optimization_objective),
        )


def _direct_cost(
    nb: NetworkBuilder,
    net: Any,
    emission: SourceEmission,
    layout: QubitLayout,
    syn: SynthesisResult,
    duration_s: float,
) -> CostVector:
    """直接路徑的 CostVector（spec §10.6，已知模型）/ the direct path's CostVector (known model).

    成功 = 預告點擊且兩個探測器恰好一個點擊。源的每種光子數 (n, m)：n 個訊號光子各以 r_d = |S_d|²η_d
    到達探測器 d，P(只有一個點擊) = Σ_d (1 − r_{d'})ⁿ − 2(1 − r_0 − r_1)ⁿ。failure_prob = 1 − P(預告)
    （沒有預告探測器時為 0），photon_loss 是其餘；infidelity = r²/4（純態 Bloch 距離 r 的不忠實度）。
    Success = the herald clicks and exactly one of the two detectors does. Per source occupation (n, m)
    each of the n signal photons reaches detector d with r_d = |S_d|²η_d, so P(one click) =
    Σ_d (1 − r_{d'})ⁿ − 2(1 − r_0 − r_1)ⁿ. failure_prob = 1 − P(herald) (0 without herald detectors) and
    photon_loss is the rest; infidelity = r²/4 (pure states at Bloch distance r).
    """
    port = layout.source_port if layout.source_port in emission.modes_out else emission.modes_out[0]
    k = emission.modes_out.index(port)
    col = [i for i, m in enumerate(net.modes_in) if m.startswith(f"{layout.source}.{port}")]
    reach = []
    for det in layout.detectors:
        resp = nb.action(det)
        assert isinstance(resp, DetectorPOVM)
        rows = [i for i, m in enumerate(net.modes_out) if m.split(":", 1)[0] == det]
        reach.append(resp.efficiency * sum(float(abs(net.S[r, c]) ** 2) for r in rows for c in col[:1]))
    r0, r1 = reach
    click = herald_click(nb, net.modes_in, net.modes_out, net.S, layout.source, layout.heralds)
    heralded = sum(p * click[occ] for occ, p in emission.distribution.items())
    accepted = sum(
        p * click[occ] * ((1.0 - r0) ** occ[k] + (1.0 - r1) ** occ[k] - 2.0 * (1.0 - r0 - r1) ** occ[k])
        for occ, p in emission.distribution.items()
    )
    failure = 1.0 - heralded if layout.heralds else 0.0
    return CostVector.of(
        syn.residual**2 / 4.0,
        min(max(1.0 - accepted / (1.0 - failure), 0.0), 1.0) if failure < 1.0 else 0.0,
        failure,
        0.0,
        duration_s,
        {"sources": 1, "detectors": len(layout.detectors) + len(layout.heralds)},
        False,
    )


#: 單 qubit 直接路徑的 pass 序列（P3／P4 只屬於 MBQC 路線）/ the single-qubit direct-path passes
#: (P3 / P4 belong to the MBQC route only).
DIRECT_PASSES: tuple[CompilerPass, ...] = (
    FrontendPass(),
    DecomposePass(),
    LayoutPass(),
    SynthesisPass(),
    SchedulePass(),
)


def compile_circuit(
    circuit: QuantumCircuit | LogicalIR, device: RealizedDevice, options: CompileOptions | None = None
) -> CompiledProgram:
    """編譯單 qubit 電路（依序執行 :data:`DIRECT_PASSES`）/ compile a single-qubit circuit.

    Args:
        circuit: 電路 / circuit.
        device: 實際裝置；編譯器只使用它的已知部分（``device.known()``）/ the device; the compiler
            uses only its known part.

    Raises:
        CompileError: COMP-E001、E010、E020、E030、E041、E050。
    """
    ctx = CompileContext.create(device, options or CompileOptions())
    prog, _stages = run_passes(circuit, ctx, DIRECT_PASSES)
    assert isinstance(prog, CompiledProgram)
    return prog


def compile_measurement(
    device: RealizedDevice, theta: float, phi: float, options: CompileOptions | None = None
) -> CompiledProgram:
    """量測基元 dr_measure / pol_measure(θ, φ)：bit 0 對應輸入態 |ψ(θ, φ)⟩（spec §9.4）。
    Measurement primitive: bit 0 corresponds to the input state |ψ(θ, φ)⟩.

    合成的是完整的 W†|0⟩ = |ψ⟩（而非只有 W|0⟩），因此可萃取量測 instrument；作為電路執行時等同
    ``u(θ, φ, 0)†`` 後量測。P2 的目標由呼叫者給定，其餘 pass 與電路相同。
    Synthesizes W†|0⟩ = |ψ⟩ (not only W|0⟩), so the measurement instrument can be extracted; run as a
    circuit it equals ``u(θ, φ, 0)†`` followed by a measurement. The P2 target is given by the caller;
    the other passes are the circuit ones.
    """
    ir = LogicalIR(
        1,
        1,
        (LogicalOp("u", (0,), (-theta, 0.0, -phi)), LogicalOp("measure", (0,), (), (0,))),
        "measure_basis",
    )
    ctx = CompileContext.create(device, options or CompileOptions())
    dec = Decomposed(ir, _decompose(ir), theta, phi, "measure")
    prog, _stages = run_passes(dec, ctx, DIRECT_PASSES[2:])
    assert isinstance(prog, CompiledProgram)
    return prog


def compile_readout(
    circuit: QuantumCircuit | LogicalIR, device: RealizedDevice, options: CompileOptions | None = None
) -> CompiledProgram:
    """編譯單 qubit 電路，使結果機率對「任何」輸入態都正確：bit 0 對應輸入態 R†|0⟩。
    Compile a single-qubit circuit so that its outcome probabilities are right for *any* input state: bit 0
    corresponds to the input state R†|0⟩.

    :func:`compile_circuit` 只保證 |0⟩ 輸入的輸出態 R|0⟩；過程斷層掃描的輸入另由參考光學準備。
    :func:`compile_circuit` guarantees the output R|0⟩ of the input |0⟩ only; in a process tomography the
    inputs are prepared by separate reference optics.
    """
    ir = _frontend(circuit)
    rot = _decompose(ir)
    ctx = CompileContext.create(device, options or CompileOptions())
    dec = Decomposed(ir, rot, *rot.inverse().bloch_of_zero(), "measure")
    prog, _stages = run_passes(dec, ctx, DIRECT_PASSES[2:])
    assert isinstance(prog, CompiledProgram)
    return prog
