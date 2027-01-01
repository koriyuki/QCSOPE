"""閘模型線性光學路線：Ralph postselected CZ（spec §10.1 ``entangling_route = "postselected_cz"``，CP14）。

Gate-model linear-optics route with Ralph post-selected CZs (spec §10.1, CP14).

這是對照組，不是主要路線（spec D6）：每個 CZ 只在「每個 qubit 剛好一個光子」的符合計數下成功
（理論 1/9），失敗不會被預告，所以無法擴展；它和 FBQC 用相同的元件參數，以比較兩種架構。
This is a comparison baseline, not the primary route (spec D6): each CZ succeeds only in coincidence
(exactly one photon per qubit, ideally 1/9) and failures are not heralded, so it does not scale.

裝置以 ``gate_model`` 區塊描述一個固定的光路：旋轉層（MZI + rail 1 輸出相移器）與 CZ 層交錯，最後
每軌一個探測器。編譯步驟 / compilation:

1. 降階（P1–P2）：電路展開為 {單 qubit 旋轉, cz, 末端量測}（:func:`~qcsope.compiler.native.expand_macros`），
   旋轉以四元數合併，依 CZ 切成層；CZ 數不得超過裝置的 CZ 層數。
2. 控制合成（P5，只用控制系統的已知模型 ``known()``）：
   * CZ 格的三個 MZI 以內部相位功率設定 bar 透射 1/3（使用中）或 1（直通）；以已知模型的元件轉換矩陣
     計算該層在符合子空間的對角 Kraus D，取出局部相位並併入下一個旋轉層。
   * 旋轉格：rail 1 輸入相移器 + MZI；以已知模型的 MZI 轉換矩陣 M(P_int, P_ext) 最大化與目標 U 的
     過程保真度；相移 β 有閉式解（見 :func:`_synth_rotation`）。
3. 排程（P6）：觸發光源、每個探測器的偵測視窗、邏輯位元 = 每個 qubit 的兩軌探測器；SPDC 的預告
   探測器列為 heralds。

目標旋轉以 :class:`~qcsope.compiler.angles.Rotation` 表示，只在編譯器中與已知模型的預測比較；
物理引擎（T0）只看到元件控制量。
Target rotations are quaternions compared against the known model's predictions inside the
compiler only; the physics engine (T0) sees component controls only.
"""

from __future__ import annotations

import itertools
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import minimize, minimize_scalar

from qcsope.compiler.angles import Rotation
from qcsope.compiler.gate_model import lower_rotation_cz
from qcsope.compiler.paths import CostVector, program_violations
from qcsope.compiler.pir import (
    Instruction,
    LogicalBit,
    PhysicalIR,
    StaticSetting,
    photon_sequence,
    sequence_duration,
)
from qcsope.compiler.synthesis import _param
from qcsope.engines.t0.network import NetworkBuilder, PortMode
from qcsope.errors import CompileError, choices, coded_warning
from qcsope.frontend import LogicalIR, QuantumCircuit, prepare_circuit
from qcsope.hardware import RealizedDevice
from qcsope.jsontypes import JSONObject, JSONValue, as_int
from qcsope.kernels import kernel
from qcsope.physics import build_component, component_params
from qcsope.physics.base import DetectorPOVM, ModeTransfer, SourceEmission
from qcsope.physics.electronics import detection_window
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.environment import EnvironmentSample
from qcsope.provenance.trace import ProvenanceTrace

__all__ = [
    "CZ_BAR_FRACTION",
    "GateModelLayout",
    "LayerPlan",
    "PostselectedProgram",
    "actuator_power",
    "compile_postselected",
    "gate_model_layout",
    "herald_click",
    "lower_gate_model",
]

#: Ralph CZ 的 bar 透射（1/3）/ bar transmission of the Ralph CZ couplers
CZ_BAR_FRACTION = 1.0 / 3.0
COMPILER_ROUTE = "postselected_cz"
_MAX_ROTATION_INFIDELITY = 1e-6
ComplexArray = NDArray[np.complex128]

if TYPE_CHECKING:
    from qcsope.compiler.compile import CompileOptions


# ------------------------------------------------------------------------------------- layout
@dataclass(frozen=True, slots=True)
class GateModelLayout:
    """``gate_model`` 區塊 / the device's ``gate_model`` block.

    Attributes:
        sources: 每個 qubit 的光源 / source per qubit.
        heralds: 預告探測器（SPDC；QD 為空）/ herald detectors.
        detectors: 每個 qubit 的 (rail 0, rail 1) 探測器 / rail detectors per qubit.
        layers: ``(kind, cells)``；旋轉格 ``{mzi, ps}``，CZ 格 ``{control, target, coupler, attenuator_c,
            attenuator_t}`` / layers of cells.
    """

    sources: tuple[str, ...]
    heralds: tuple[str, ...]
    detectors: tuple[tuple[str, str], ...]
    layers: tuple[tuple[str, tuple[JSONObject, ...]], ...]

    @property
    def n_qubits(self) -> int:
        return len(self.sources)

    @property
    def n_cz_layers(self) -> int:
        return sum(1 for k, _ in self.layers if k == "cz")

    def components(self) -> tuple[str, ...]:
        """所有可程式元件 / every programmable component."""
        out: list[str] = []
        for _, cells in self.layers:
            for c in cells:
                out.extend(str(v) for k, v in c.items() if k not in ("control", "target"))
        return tuple(out)


def gate_model_layout(rd: RealizedDevice) -> GateModelLayout:
    """讀取並檢查 ``gate_model`` 區塊 / read and check the ``gate_model`` block.

    Raises:
        CompileError: COMP-E020（沒有區塊或格式錯誤，無可行物理路徑）/ missing or malformed
            block (no feasible physical path).
    """
    raw = rd.device.raw.get("gate_model")
    if not isinstance(raw, Mapping):
        raise CompileError(
            "COMP-E020",
            "裝置沒有 gate_model 區塊，無法走 postselected CZ 路線",
            "the device has no gate_model block, so the post-selected CZ route is unavailable",
            "使用 devices/photonic/p1_postselected_cz.qhdl.yaml",
            "use devices/photonic/p1_postselected_cz.qhdl.yaml",
        )
    comps = rd.device.components
    qubits = list(raw.get("qubits") or [])
    sources = tuple(str(q["source"]) for q in qubits)
    heralds = tuple(str(q["herald"]) for q in qubits if q.get("herald"))
    dets = tuple((str(q["detectors"][0]), str(q["detectors"][1])) for q in qubits)
    layers = tuple(
        (str(layer["kind"]), tuple(dict(c) for c in layer["cells"])) for layer in raw.get("layers") or []
    )
    lay = GateModelLayout(sources, heralds, dets, layers)
    missing = [
        c for c in (*sources, *heralds, *(d for p in dets for d in p), *lay.components()) if c not in comps
    ]
    if missing:
        raise CompileError(
            "COMP-E020",
            f"gate_model 參照不存在的元件：{', '.join(sorted(set(missing)))}",
            f"gate_model refers to missing components: {', '.join(sorted(set(missing)))}",
            "在 components 加入這些元件，或把 gate_model 中的名稱改成現有的 id；最接近的名稱："
            f"{choices(comps, sorted(set(missing))[0])}",
            "add these components, or change the names in gate_model to existing ids; closest names: "
            f"{choices(comps, sorted(set(missing))[0])}",
        )
    if not layers or layers[0][0] != "rotation" or layers[-1][0] != "rotation":
        raise CompileError(
            "COMP-E020",
            "gate_model 的第一層與最後一層必須是旋轉層",
            "the first and last gate_model layers must be rotation layers",
            "在 gate_model.layers 的最前與最後各放一個 kind: rotation 的層；目前的順序為 "
            f"{', '.join(k for k, _ in layers) or '-'}",
            "put a layer of kind: rotation first and last in gate_model.layers; the order is now "
            f"{', '.join(k for k, _ in layers) or '-'}",
        )
    return lay


# ------------------------------------------------------------------------------------- lowering
@dataclass(frozen=True, slots=True)
class LayerPlan:
    """一層的編譯結果 / the compiled plan of one layer.

    Attributes:
        kind: ``rotation`` 或 ``cz``。
        rotations: 旋轉層：每個 qubit 的目標旋轉（不含併入的局部相位）/ target rotation per qubit.
        active: CZ 層：是否使用（否則直通）/ whether the CZ cell is used (else pass-through).
        local_phases: CZ 層：已知模型預測的局部相位（併入下一層）/ local phases folded into the next layer.
        predicted_success: CZ 層：已知模型預測的每個基底態符合機率 / predicted coincidence probability per
            basis input.
        cz_phase_error: CZ 層：arg(D₁₁D₀₀ / D₀₁D₁₀) 與目標（π 或 0）的差 / CZ phase error.
        infidelity: 旋轉層：每個 qubit 的合成過程不保真度 / synthesis process infidelity per qubit.
    """

    kind: str
    rotations: tuple[Rotation, ...] = ()
    active: bool = False
    local_phases: tuple[float, ...] = ()
    predicted_success: tuple[float, ...] = ()
    cz_phase_error: float = 0.0
    infidelity: tuple[float, ...] = ()


def lower_gate_model(
    circuit: QuantumCircuit | LogicalIR,
) -> tuple[LogicalIR, list[tuple[Rotation, ...]], list[tuple[int, int]], dict[int, int]]:
    """P1–P2：旋轉段、CZ 序列與量測對應（:func:`~qcsope.compiler.gate_model.lower_rotation_cz`）。
    Rotation segments, CZ list and measurement map for the post-selected CZ route.

    Raises:
        CompileError: COMP-E001（未知閘）、COMP-E020（量測後還有操作、reset、古典控制）/ unknown gate;
            operations after measurement, reset or classical control.
    """
    g = lower_rotation_cz(circuit, route="postselected CZ")
    return g.ir, list(g.segments), list(g.czs), dict(g.measured)


# ----------------------------------------------------------------------------------- matrices
def _su2(r: Rotation) -> ComplexArray:
    """四元數 → 2×2（編譯器內部的目標，物理引擎不使用）/ quaternion → 2×2 target (compiler only)."""
    w, x, y, z = r.w, r.x, r.y, r.z
    return np.array([[w - 1j * z, -y - 1j * x], [y - 1j * x, w + 1j * z]], dtype=np.complex128)


def _transfer(
    known: RealizedDevice, cid: str, values: Mapping[str, float], env: EnvironmentSample, lam: float
) -> ComplexArray:
    """已知模型下元件的模式轉換矩陣 / the component's transfer matrix in the known model."""
    params = component_params(known, cid)
    for name, v in values.items():
        base = params.get(name)
        params[name] = (
            replace(base, value_si=float(v), source_layer="runtime")
            if base is not None
            else _param(cid, name, float(v))
        )
        if name.endswith(".power"):
            params.pop(name.replace(".power", ".target"), None)  # 以功率驅動 / driven by power
    act = build_component(known, cid).derive_dynamics(params, env, lam)
    if not isinstance(act, ModeTransfer):
        raise CompileError(
            "COMP-E020",
            f"{cid} 不是被動光學元件",
            f"{cid} is not a passive optical component",
            f"把 gate_model 的 cells 中 {cid} 的位置改成 mzi 或相移器元件的 id",
            f"replace {cid} in the cells of gate_model by the id of an mzi or a phase shifter",
        )
    return np.asarray(act.matrix, dtype=np.complex128)


def _power_range(known: RealizedDevice, mzi: str) -> tuple[float, float]:
    fv = known.device.components[mzi].layer("design").get("control.internal_phase")
    return fv.range_si if fv is not None and fv.range_si is not None else (0.0, 0.1)


def _mzi(
    known: RealizedDevice, mzi: str, p_int: float, p_ext: float, env: EnvironmentSample, lam: float
) -> ComplexArray:
    return _transfer(known, mzi, {"internal_phase.power": p_int, "external_phase.power": p_ext}, env, lam)


def _synth_bar(
    known: RealizedDevice, mzi: str, fraction: float, env: EnvironmentSample, lam: float
) -> tuple[float, ComplexArray, float]:
    """內部相位功率使 bar 透射比 = fraction（外部相位 0）/ internal power giving the bar fraction.

    Returns:
        (功率, 轉換矩陣, |殘差|) / (power, transfer matrix, residual).
    """
    lo, hi = _power_range(known, mzi)

    def ratio(p: float) -> float:
        m = _mzi(known, mzi, p, 0.0, env, lam)
        a, b = abs(m[0, 0]) ** 2, abs(m[1, 0]) ** 2
        return float(a / (a + b)) if a + b > 0 else 0.0

    grid = np.linspace(lo, hi, 241)
    vals = np.array([ratio(float(p)) for p in grid])
    i = int(np.argmin(np.abs(vals - fraction) + 1e-3 * grid / max(hi, 1e-12)))

    def cost(x: NDArray[np.float64]) -> float:
        return (ratio(float(np.clip(x[0], lo, hi))) - fraction) ** 2

    res = minimize(cost, np.array([grid[i]]), method="Nelder-Mead", options={"xatol": 1e-9, "fatol": 1e-16})
    p = float(np.clip(res.x[0], lo, hi))
    return p, _mzi(known, mzi, p, 0.0, env, lam), abs(ratio(p) - fraction)


def _static_phase(known: RealizedDevice, ps: str, env: EnvironmentSample, lam: float) -> float:
    return float(np.angle(_transfer(known, ps, {"target_phase": 0.0}, env, lam)[0, 0]))


#: actuator_power 細化的網格局部極小數 / grid-local minima refined by actuator_power
_ACTUATOR_REFINE = 8
#: 視為同樣好的相位殘差差距 / phase-residual gap treated as equally good
_ACTUATOR_EQUIV_RAD = 1e-7


def actuator_power(
    known: RealizedDevice, ps: str, command: float, env: EnvironmentSample, lam: float
) -> tuple[float, float]:
    """相位指令 → 加熱器功率（控制系統的校正表；真實驅動只接受致動器量）。
    Phase command → heater power (the control system's lookup; real drivers take actuator quantities).

    在已知模型下找功率 P，使 ``power = P`` 的相位等於 ``target_phase = command`` 的相位（mod 2π）。
    Finds the power whose known-model phase equals that of ``target_phase = command`` (mod 2π).

    Returns:
        (功率, |相位殘差|) / (power, |phase residual|).
    """
    want = float(np.angle(_transfer(known, ps, {"target_phase": command}, env, lam)[0, 0]))
    params0 = component_params(known, ps)
    params0.pop("target_phase", None)
    comp = build_component(known, ps)

    def phase(pw: float) -> float:
        params = dict(params0)
        base = params.get("power")
        params["power"] = (
            replace(base, value_si=float(pw), source_layer="runtime")
            if base is not None
            else _param(ps, "power", float(pw))
        )
        act = comp.derive_dynamics(params, env, lam)
        assert isinstance(act, ModeTransfer)
        return float(np.angle(np.asarray(act.matrix)[0, 0]))

    def err(pw: float) -> float:
        return abs(math.remainder(phase(pw) - want, 2.0 * math.pi))

    fv = known.device.components[ps].layer("design").get("power")
    lo, hi = fv.range_si if fv is not None and fv.range_si is not None else (0.0, 0.1)
    grid = np.linspace(lo, hi, 801)
    errs = np.array([err(float(x)) for x in grid])
    # 每個網格局部極小都要細化：相位差的零點可能落在兩格之間，而另一個盆地的網格點（例如範圍邊界）
    # 誤差較小卻不是零 / refine every grid-local minimum: the zero can fall between grid points while a
    # point of another basin (e.g. the range end) has a smaller but non-zero error
    n = len(grid)
    minima = [i for i in range(n) if errs[i] <= errs[max(i - 1, 0)] and errs[i] <= errs[min(i + 1, n - 1)]]
    cands = [(float(grid[int(np.argmin(errs))]), float(errs.min()))]
    for i in sorted(minima, key=lambda k: errs[k])[:_ACTUATOR_REFINE]:
        a, b = float(grid[max(i - 1, 0)]), float(grid[min(i + 1, n - 1)])
        res = minimize_scalar(err, bounds=(a, b), method="bounded", options={"xatol": 1e-13})
        cands.append((float(res.x), err(float(res.x))))
    # 等效的解中取最小功率（最少加熱、最少串擾）/ among equivalent solutions take the lowest power
    best = min(e for _p, e in cands)
    return min((p, e) for p, e in cands if e <= best + _ACTUATOR_EQUIV_RAD)


def _fidelity(u: ComplexArray, m: ComplexArray) -> float:
    """過程保真度 |tr(U†M)|² / (2 tr(M†M))（對損耗正規化）/ loss-normalized process fidelity."""
    norm = float(np.real(np.trace(m.conj().T @ m)))
    return float(abs(np.trace(u.conj().T @ m)) ** 2 / (2.0 * norm)) if norm > 0 else 0.0


def _synth_rotation(
    known: RealizedDevice, mzi: str, ps: str, u: ComplexArray, env: EnvironmentSample, lam: float
) -> tuple[dict[str, float], float]:
    """旋轉格：rail 1 輸入相移 β，再經 MZI（外部相位在 rail 0 輸出）/ rotation cell: phase β on the
    rail-1 input, then the MZI (external phase on the rail-0 output).

    C = M(P_int, P_ext) · diag(1, e^{iβ})；tr(U†C) = A + e^{iβ} B，A = Σ_i conj(U_i0) M_i0、
    B = Σ_i conj(U_i1) M_i1，最佳 β = arg A − arg B，F = (|A| + |B|)² / (2 tr M†M)。對兩個功率最小化
    1 − F，加上極小的功率正則項使退化的解（例如 Rz）唯一且取低功率分支。
    The optimal β is closed-form; 1 − F is minimized over the two powers with a tiny power
    regularizer so that degenerate solutions (e.g. Rz) are unique and on the low-power branch.

    Returns:
        (控制量, 過程不保真度) / (controls, process infidelity).
    """
    lo, hi = _power_range(known, mzi)
    span = max(hi - lo, 1e-12)

    def best(m: ComplexArray) -> tuple[float, float]:
        a = complex(np.sum(np.conj(u[:, 0]) * m[:, 0]))
        b = complex(np.sum(np.conj(u[:, 1]) * m[:, 1]))
        norm = float(np.real(np.trace(m.conj().T @ m)))
        f = (abs(a) + abs(b)) ** 2 / (2.0 * norm) if norm > 0 else 0.0
        return f, float(np.angle(a) - np.angle(b))

    def cost(x: NDArray[np.float64]) -> float:
        xi = np.clip(x, lo, hi)
        f = best(_mzi(known, mzi, float(xi[0]), float(xi[1]), env, lam))[0]
        return 1.0 - f + 1e-9 * float(xi.sum() - 2 * lo) / span

    g_int = np.linspace(lo, hi, 25)
    g_ext = np.linspace(lo, hi, 13)
    trials = sorted((round(cost(np.array([a, b])), 12), a, b) for a in g_int for b in g_ext)[:4]
    best_x, best_c = np.array([trials[0][1], trials[0][2]]), math.inf
    for _, a, b in trials:
        r = minimize(
            cost, [a, b], method="Nelder-Mead", options={"xatol": 1e-11, "fatol": 1e-15, "maxiter": 4000}
        )
        c = round(float(r.fun), 12)
        if c < best_c:
            best_c, best_x = c, np.clip(r.x, lo, hi)
    m = _mzi(known, mzi, float(best_x[0]), float(best_x[1]), env, lam)
    _, beta = best(m)
    off = _static_phase(known, ps, env, lam)
    cmd = (beta - off) % (2.0 * math.pi)
    # 以已知模型驗證（含相移器的實際響應）/ verify with the phase shifter's actual known response
    p = _transfer(known, ps, {"target_phase": cmd}, env, lam)[0, 0]
    cell = m @ np.diag([1.0, p]).astype(np.complex128)
    inf = 1.0 - _fidelity(u, cell)
    return {
        f"{mzi}.internal_phase.power": float(best_x[0]),
        f"{mzi}.external_phase.power": float(best_x[1]),
        f"{ps}.target_phase": float(cmd),
    }, max(inf, 0.0)


def _cz_diagonal(a: ComplexArray, b: ComplexArray, m: ComplexArray) -> ComplexArray:
    """CZ 格在符合子空間的對角 Kraus（|c t⟩ = 00, 01, 10, 11）/ coincidence-subspace diagonal.

    c、t 的 rail 0 經衰減器 a、b 的 in0 → out0；兩個 rail 1 進 m（in0 = c1、in1 = t1）。|11⟩ 的振幅為
    m 的 2×2 permanent（兩光子各自留在一軌）。/ rails 0 pass the attenuators; both rails 1 meet in m, and
    the |11⟩ amplitude is the permanent of m.
    """
    return np.array(
        [a[0, 0] * b[0, 0], a[0, 0] * m[1, 1], m[0, 0] * b[0, 0], m[0, 0] * m[1, 1] + m[0, 1] * m[1, 0]],
        dtype=np.complex128,
    )


# ------------------------------------------------------------------------------------- program
@dataclass(frozen=True, slots=True)
class PostselectedProgram:
    """編譯後的 postselected CZ 程式 / a compiled post-selected CZ program.

    Attributes:
        logical_ir: 輸入電路 / the input circuit.
        physical_ir: 供 T0 執行器使用的 PIR / the PIR for the T0 executor.
        layout: 裝置的 gate_model / the device's gate_model.
        layers: 每層的編譯結果 / per-layer plans.
        n_cz: 電路使用的 CZ 數 / CZs used by the circuit.
        diagnostics: 警告 / warnings.
    """

    logical_ir: LogicalIR
    physical_ir: PhysicalIR
    layout: GateModelLayout
    layers: tuple[LayerPlan, ...]
    n_cz: int
    diagnostics: tuple[str, ...] = ()
    metadata: JSONObject = field(default_factory=dict)
    #: 編譯時使用的控制系統模型（:meth:`trace` 用）/ the control model the program was compiled
    #: against (used by :meth:`trace`).
    model: RealizedDevice | None = field(default=None, repr=False, compare=False)
    #: 編譯選項（RunManifest ``compile_options``）/ the compile options (RunManifest).
    options: CompileOptions | None = field(default=None, compare=False)
    #: 已知模型的 CostVector（spec §10.6）/ the known model's CostVector.
    cost: CostVector | None = field(default=None, compare=False)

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

    @property
    def ideal_success_probability(self) -> float:
        """理想 CZ 的符合機率 (1/9)^n_CZ / ideal coincidence probability."""
        return float(CZ_BAR_FRACTION ** (2 * self.n_cz))

    def resources(self) -> dict[str, int | float]:
        """硬體用量 / hardware resources."""
        return {
            **_hardware(self.layout, self.n_cz),
            "ideal_success_probability": self.ideal_success_probability,
        }


def compile_postselected(
    circuit: QuantumCircuit | LogicalIR,
    device: RealizedDevice,
    options: Any = None,
) -> PostselectedProgram:
    """編譯到 postselected CZ 晶片（只用控制系統的已知模型）/ compile onto the post-selected CZ chip.

    Raises:
        CompileError: COMP-E020（裝置不支援或 CZ 位置不符）、COMP-E030（CZ 層或 qubit 不足）、
            COMP-E001（降階）、COMP-E060（使用者的硬限制）/ unsupported device or CZ placement, too few CZ
            layers or qubits, lowering, the user's hard constraints.
    """
    known = device.known()
    lay = gate_model_layout(known)
    ir, segments, czs, measured = lower_gate_model(prepare_circuit(circuit))
    n = ir.n_qubits
    if n > lay.n_qubits:
        raise CompileError(
            "COMP-E030",
            f"電路有 {n} 個 qubit，晶片只有 {lay.n_qubits} 個",
            f"the circuit has {n} qubits, the chip has {lay.n_qubits}",
            "減少電路的 qubit，或使用 qubit 足夠的晶片或 FBQC 路線（entangling_route='fbqc'）",
            "use fewer qubits, a chip with enough of them, or the FBQC route (entangling_route='fbqc')",
        )
    cz_cells = [cells[0] for k, cells in lay.layers if k == "cz"]
    if len(czs) > len(cz_cells):
        raise CompileError(
            "COMP-E030",
            f"電路需要 {len(czs)} 個 CZ，晶片只有 {len(cz_cells)} 個 CZ 層",
            f"the circuit needs {len(czs)} CZs, the chip has {len(cz_cells)} CZ layers",
            "簡化電路或使用 FBQC 路線",
            "simplify the circuit or use the FBQC route",
        )
    for (a, b), cell in zip(czs, cz_cells, strict=False):
        if (a, b) != (as_int(cell["control"]), as_int(cell["target"])):
            raise CompileError(
                "COMP-E020",
                f"CZ({a},{b}) 不在晶片的 CZ 格 ({cell['control']},{cell['target']})",
                f"CZ({a},{b}) does not match the chip's CZ cell ({cell['control']},{cell['target']})",
                f"把這個 CZ 改作用在 qubit {cell['control']} 與 {cell['target']}，或重新編號電路的 qubit",
                f"let this CZ act on qubits {cell['control']} and {cell['target']}, or renumber the qubits "
                "of the circuit",
            )
    env = EnvironmentModel.from_device(known).nominal()
    lam = _wavelength(known, lay.sources[0], env)
    # 旋轉段對應到旋轉層：未用的 CZ 層直通，其後的旋轉段為恆等 / map segments onto rotation layers
    n_rot = sum(1 for k, _ in lay.layers if k == "rotation")
    ident = tuple(Rotation() for _ in range(lay.n_qubits))
    pad = [tuple(list(s) + [Rotation()] * (lay.n_qubits - n)) for s in segments]
    rot_targets: list[tuple[Rotation, ...]] = [*pad[:-1], *([ident] * (n_rot - len(pad))), pad[-1]]
    controls: dict[str, float] = {}
    plans: list[LayerPlan] = []
    diags: list[str] = []
    frame = [0.0] * lay.n_qubits  # 待併入的 rail 1 局部相位 / pending rail-1 local phase per qubit
    i_rot = i_cz = 0
    for kind, cells in lay.layers:
        if kind == "rotation":
            targets = rot_targets[i_rot]
            infs = []
            for q, cell in enumerate(cells):
                u = _su2(targets[q]) @ np.diag([1.0, np.exp(-1j * frame[q])]).astype(np.complex128)
                ctrl, inf = _synth_rotation(known, str(cell["mzi"]), str(cell["ps"]), u, env, lam)
                if inf > _MAX_ROTATION_INFIDELITY:
                    diags.append(
                        coded_warning(
                            "COMP-W060",
                            f"{cell['mzi']} 旋轉只能近似（不保真度 {inf:.2e}）",
                            f"rotation only approximately reachable (infidelity {inf:.2e})",
                            f"使 {cell['mzi']} 的兩個耦合器更接近 50:50，或加大加熱功率的 range；誤差含在結果中",
                            f"bring the two couplers of {cell['mzi']} closer to 50:50 or widen the range of its "
                            "heater power; the results contain the error",
                        )
                    )
                controls.update(ctrl)
                infs.append(inf)
            frame = [0.0] * lay.n_qubits
            plans.append(LayerPlan("rotation", targets, infidelity=tuple(infs)))
            i_rot += 1
        else:
            cell = cells[0]
            active = i_cz < len(czs)
            frac = CZ_BAR_FRACTION if active else 1.0
            mats = {}
            for role in ("attenuator_c", "attenuator_t", "coupler"):
                cid = str(cell[role])
                p, m, resid = _synth_bar(known, cid, frac, env, lam)
                if resid > 1e-6:
                    diags.append(
                        coded_warning(
                            "COMP-W061",
                            f"{cid} 的分光比殘差 {resid:.2e}",
                            f"split-ratio residual {resid:.2e}",
                            f"使 {cid} 的兩個耦合器更接近 50:50，或加大加熱功率的 range；誤差含在結果中",
                            f"bring the two couplers of {cid} closer to 50:50 or widen the range of its heater "
                            "power; the results contain the error",
                        )
                    )
                controls[f"{cid}.internal_phase.power"] = p
                controls[f"{cid}.external_phase.power"] = 0.0
                mats[role] = m
            d = _cz_diagonal(mats["attenuator_c"], mats["attenuator_t"], mats["coupler"])
            c, t = as_int(cell["control"]), as_int(cell["target"])
            frame[c] += float(np.angle(d[2] / d[0]))
            frame[t] += float(np.angle(d[1] / d[0]))
            chi = float(np.angle(d[3] * d[0] / (d[1] * d[2])))
            err = abs(math.remainder(chi - (math.pi if active else 0.0), 2 * math.pi))
            plans.append(
                LayerPlan(
                    "cz",
                    active=active,
                    local_phases=(frame[c], frame[t]),
                    predicted_success=tuple(float(abs(x) ** 2) for x in d),
                    cz_phase_error=err,
                )
            )
            i_cz += 1
    if len(czs) >= 2:
        diags.append(
            coded_warning(
                "COMP-W062",
                "串接的 postselected CZ：前一個 CZ 的失敗事件（光子聚束）可在後一個 CZ 回到符合子空間，"
                "符合計數不再保證閘成功",
                "cascaded post-selected CZs: failure events (photon bunching) of an "
                "earlier CZ can re-enter the coincidence subspace at a later CZ, so a coincidence no longer "
                "guarantees the gates succeeded",
                f"把電路化簡為一個 CZ（目前 {len(czs)} 個），或使用 entangling_route='fbqc'；結果含這些事件",
                f"simplify the circuit to one CZ (now {len(czs)}), or use entangling_route='fbqc'; the results "
                "contain these events",
            )
        )
    pir, accepted, heralded = _schedule(known, lay, controls, measured, czs, ir, env, lam, options)
    prog_cost = _program_cost(
        lay, plans, czs, accepted, heralded, sequence_duration(pir.instructions, pir.slot_s)
    )
    why = program_violations(prog_cost, options)
    if why:
        detail = "; ".join(why)
        raise CompileError(
            "COMP-E060",
            f"postselected CZ 路線不滿足限制（{detail}）",
            f"the post-selected CZ route violates the constraints ({detail})",
            "放寬限制，或改用 FBQC 路線",
            "relax the constraints, or use the FBQC route",
        )
    meta: dict[str, JSONValue] = {
        "route": COMPILER_ROUTE,
        "n_cz": len(czs),
        "rotation_infidelity_max": max((x for p in plans for x in p.infidelity), default=0.0),
        "cz_phase_error_max": max((p.cz_phase_error for p in plans if p.kind == "cz"), default=0.0),
    }
    return PostselectedProgram(
        ir, pir, lay, tuple(plans), len(czs), tuple(diags), meta, device, options, prog_cost
    )


def _program_cost(
    lay: GateModelLayout,
    plans: Sequence[LayerPlan],
    czs: Sequence[tuple[int, int]],
    accepted: float,
    heralded: float,
    duration_s: float,
) -> CostVector:
    """已知模型的 CostVector（spec §10.6）/ the known model's CostVector.

    success = 預告與符合的聯合機率（``_accepted``）；failure_prob = 1 − (1/9)^{n_CZ}·P(預告) 是 CZ 的固有
    失敗與缺少的預告，photon_loss 是其餘；infidelity 由旋轉合成的不保真度與 CZ 相位誤差 χ（過程保真度
    1 − 3/8·(1 − cos χ)）合成。
    The success is the joint probability of the heralds and the coincidence (``_accepted``):
    failure_prob = 1 − (1/9)^{n_CZ}·P(heralds) holds the CZs' intrinsic failures and the missing heralds,
    photon_loss the rest. The infidelity combines the rotations' synthesis infidelity with each CZ's
    phase error χ (process fidelity 1 − 3/8·(1 − cos χ)).
    """
    fid = 1.0
    for p in plans:
        for x in p.infidelity:
            fid *= 1.0 - x
        if p.active:
            fid *= 1.0 - 0.375 * (1.0 - math.cos(p.cz_phase_error))
    intrinsic = CZ_BAR_FRACTION ** (2 * len(czs)) * heralded
    return CostVector.of(
        1.0 - fid, min(max(1.0 - accepted / intrinsic, 0.0), 1.0) if intrinsic else 0.0, 1.0 - intrinsic,
        0.0, duration_s,
        {k: int(v) for k, v in _hardware(lay, len(czs)).items()}, False,
    )  # fmt: skip


def _efficiency(nb: NetworkBuilder, detector: str) -> float:
    resp = nb.action(detector)
    assert isinstance(resp, DetectorPOVM)
    return float(resp.efficiency)


def _hardware(lay: GateModelLayout, n_cz: int) -> dict[str, int]:
    """硬體用量 / hardware use."""
    return {
        "photons": lay.n_qubits,
        "sources": lay.n_qubits,
        "detectors": 2 * lay.n_qubits + len(lay.heralds),
        "mzis": sum(len(cells) * (1 if k == "rotation" else 3) for k, cells in lay.layers),
        "phase_shifters": sum(len(cells) for k, cells in lay.layers if k == "rotation"),
        "cz_cells_used": n_cz,
        "fusions": 0,
        "feedforward": 0,
    }


def _wavelength(known: RealizedDevice, source: str, env: EnvironmentSample) -> float:
    act = build_component(known, source).derive_dynamics(component_params(known, source), env, 925e-9)
    assert isinstance(act, SourceEmission)
    return float(act.wavelength_m)


def _schedule(
    known: RealizedDevice,
    lay: GateModelLayout,
    controls: Mapping[str, float],
    measured: Mapping[int, int],
    czs: Sequence[tuple[int, int]],
    ir: LogicalIR,
    env: EnvironmentSample,
    lam: float,
    options: CompileOptions | None,
) -> tuple[PhysicalIR, float, float]:
    """P6：觸發、偵測視窗與解碼 / triggers, detection windows and decoding.

    CZ 只在「每個 qubit 剛好一個光子」的符合下成功，所以經過 CZ 的每個 qubit 都要符合，即使電路沒有
    量測它（``metadata["coincidences"]``）/ a CZ works only in coincidence (one photon per qubit), so every
    qubit a CZ touched must coincide even if the circuit does not measure it.

    Returns:
        (PIR, 已知模型預測的接受機率, 其中預告的機率) / (the PIR, the acceptance probability the known
        model predicts, the heralds' probability).
    """
    from qcsope.compiler.compile import COMPILER_VERSION, CompileOptions

    settings: list[StaticSetting] = []
    runtime = known.device.runtime_state()
    for key, v in sorted(controls.items()):
        cid, fld = key.split(".", 1)
        unit = "rad" if fld.endswith("target_phase") else "W"
        settings.append(StaticSetting(cid, fld, float(v), unit))
        runtime.set(key, float(v), 0.0)
    nb = NetworkBuilder(known, runtime, env, lam)
    start = [Instruction(0, 0.0, "trigger_source", s) for s in lay.sources]
    starts: list[PortMode] = []
    emit = 0.0
    for s in lay.sources:
        em = nb.action(s)
        assert isinstance(em, SourceEmission)
        emit = max(emit, em.emission_delay_s)
        starts.extend(PortMode(f"{s}.{m}", em.polarization.get(m, "")) for m in em.modes_out)
    net = nb.network(starts)
    arrival: dict[str, float] = {}
    for label, d in zip(net.modes_out, net.delays_s, strict=True):
        arrival.setdefault(label.split(":", 1)[0], float(d))
    # 此設定下振幅為 0 的探測器，也在光會到達的時間開窗 / a detector with zero amplitude at these
    # settings opens its window when light would arrive, too
    for det, d in nb.path_delays(starts).items():
        arrival.setdefault(det, d)
    slot_s = 1.0 / known.device.f_rep_hz if known.device.f_rep_hz else 12.5e-9
    width_min = (options or CompileOptions()).detection_window_s
    windows: dict[str, tuple[float, float]] = {}
    for det in (*(d for pair in lay.detectors for d in pair), *lay.heralds):
        resp = nb.action(det)
        assert isinstance(resp, DetectorPOVM)
        windows[det] = (
            emit + arrival.get(det, 0.0),
            detection_window(known, det, resp.jitter_sigma_s, width_min),
        )
    # 同一 clbit 寫兩次時最後寫入者有效；被蓋掉的量測仍須是一個光子（符合條件）/ the last writer of a
    # clbit wins; an overwritten measurement still has to find its photon (a coincidence condition)
    last = {c: q for q, c in measured.items()}  # measured 依程式順序 / measured is in program order
    bits = tuple(LogicalBit(c, "dual_rail", lay.detectors[q]) for c, q in last.items())
    needed = {q for pair in czs for q in pair} | set(measured)
    coincidences = [list(lay.detectors[q]) for q in sorted(needed - set(last.values()))]
    accepted, heralded = _accepted(nb, net.modes_in, net.modes_out, np.asarray(net.S), lay, sorted(needed))
    pir = PhysicalIR(
        device_hash=known.device.hash(),
        clock_source=str((known.device.raw.get("timing") or {}).get("clock_source", "pump_laser")),
        slot_s=slot_s,
        static_settings=tuple(settings),
        instructions=photon_sequence(start, windows, slot_s),
        logical_bits=tuple(sorted(bits, key=lambda b: b.clbit)),
        heralds=lay.heralds,
        metadata={
            "compiler_version": COMPILER_VERSION,
            "route": COMPILER_ROUTE,
            "encoding": "dual_rail",
            "circuit": ir.name,
            "logical_ops": len(ir.ops),
            "wavelength_m": lam,
            "compiled_with_known_answer": bool(ir.metadata.get("compiled_with_known_answer", False)),
            **({"coincidences": json.dumps(coincidences)} if coincidences else {}),
        },
    )
    return pir, accepted, heralded


def herald_click(
    nb: NetworkBuilder,
    modes_in: Sequence[str],
    modes_out: Sequence[str],
    s: NDArray[np.complex128],
    source: str,
    heralds: Sequence[str],
) -> dict[tuple[int, ...], float]:
    """``source`` 每種光子數下，它的預告探測器全部點擊的機率（沒有預告時為 1）。
    Per occupation of ``source``: the probability that all its herald detectors click (1 without one).

    n 個光子各自以 h = |S|²·η 到達並被測得：P(點擊) = 1 − Π(1 − h)^n；暗計數忽略。
    Each of n photons arrives and is detected with h = |S|²·η: P(click) = 1 − Π(1 − h)^n; dark counts
    are ignored.
    """
    em = nb.action(source)
    assert isinstance(em, SourceEmission)
    cols = [
        [i for i, m in enumerate(modes_in) if m.split(":", 1)[0] == f"{source}.{p}"] for p in em.modes_out
    ]
    at = [m.split(":", 1)[0] for m in modes_out]
    hits: list[list[float]] = []  # 每個由此光源供光的預告探測器、每個輸出埠 / per herald, per source port
    for det in heralds:
        rows = [r for r, d in enumerate(at) if d == det]
        eta = _efficiency(nb, det) if rows else 0.0
        h = [eta * float((np.abs(s[np.ix_(rows, c[:1])]) ** 2).sum()) for c in cols]
        if any(h):
            hits.append(h)
    return {
        occ: math.prod(1.0 - math.prod((1.0 - x) ** n for x, n in zip(h, occ, strict=True)) for h in hits)
        for occ in em.distribution
    }


def _accepted(
    nb: NetworkBuilder,
    modes_in: Sequence[str],
    modes_out: Sequence[str],
    s: NDArray[np.complex128],
    lay: GateModelLayout,
    qubits: Sequence[int],
) -> tuple[float, float]:
    """已知模型下被接受的機率：``qubits`` 全部符合且所有預告都點擊；以及預告單獨的機率。
    The known model's acceptance probability (all ``qubits`` coincide and every herald clicks), and the
    heralds' probability alone.

    單光子發射 × 探測效率 × Σ_軌 |perm(S)|²（每個 qubit 的一個軌各一個光子；CZ 的 1/9 與光路損耗都在
    S 內）；PIR 要求晶片上每個光源的預告，包括電路沒用到的 qubit。訊號的多光子項與暗計數忽略。
    Single-photon emission × detection × Σ over rails of |perm(S)|² (one photon on one rail of every
    qubit; the CZs' 1/9 and the optical loss are both in S). The PIR asks for the herald of every source
    on the chip, also of qubits the circuit does not use. The signals' multi-photon terms and dark counts
    are ignored.
    """
    at = [m.split(":", 1)[0] for m in modes_out]
    power = np.abs(s) ** 2
    signal = np.array([d not in lay.heralds for d in at])
    total = heralded = 1.0
    cols: list[int] = []
    for q, src in enumerate(lay.sources):
        em = nb.action(src)
        assert isinstance(em, SourceEmission)
        click = herald_click(nb, modes_in, modes_out, s, src, lay.heralds)
        p_herald = sum(p * click[occ] for occ, p in em.distribution.items()) if lay.heralds else 1.0
        heralded *= p_herald
        if q not in qubits:
            total *= p_herald
            continue
        total *= sum(p * click[occ] for occ, p in em.distribution.items() if max(occ, default=0) >= 1)
        own = [i for i, m in enumerate(modes_in) if m.split(":", 1)[0].startswith(f"{src}.")]
        cols.append(max(own, key=lambda i: float(power[signal, i].sum())))
    rows = [[[r for r, d in enumerate(at) if d == det] for det in lay.detectors[q]] for q in qubits]
    eta = [[_efficiency(nb, det) for det in lay.detectors[q]] for q in qubits]
    prob = 0.0
    for rails in itertools.product((0, 1), repeat=len(qubits)):
        weight = math.prod(eta[k][r] for k, r in enumerate(rails))
        for pick in itertools.product(*(rows[k][r] for k, r in enumerate(rails))):
            prob += weight * abs(kernel("permanent_glynn")(s[np.ix_(pick, cols)])) ** 2
    return total * prob, heralded
