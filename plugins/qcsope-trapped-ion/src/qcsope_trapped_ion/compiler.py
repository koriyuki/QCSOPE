"""離子阱路徑產生器（spec §5.5 ``qcsope.path_generators``、§10.6）。

Trapped-ion path generator (spec §5.5 ``qcsope.path_generators``, §10.6).

* 旋轉：W = Rz(α) Ry(β) Rz(γ) = Rz(α+γ) · R_{π/2−γ}(β)。R_φ(β) 是一個 Raman 載波脈衝（時間
  β/(2πΩ)），Rz 以框架追蹤實現：理想態 = Rz(F) · 物理態，脈衝相位取 φ − F，之後 F += α + γ。
  Rotations: one Raman carrier pulse plus a virtual-Z frame update.
* CZ：由一個 Mølmer–Sørensen 閘 MS = exp(i s π/4 X⊗X) 加上局部基底變換 B 得到（B† X B = Z、
  第二個離子在 s = −1 時取 −Z），CZ ∝ (Rz(π/2) ⊗ Rz(π/2)) · B† · MS · B；B 與 B†、Rz(π/2) 併入前後的
  旋轉段。MS 的每個離子自旋相位取 −F_k，使它在理想框架中正是 X⊗X 耦合。
  CZ from one MS gate plus local basis changes folded into the neighbouring rotation segments.
* 校正：δ、τ（Ω 固定）以控制系統的已知模型（封閉系統、聲子基態）做最小平方，使迴路閉合且條件相位為 π/4；
  L1 已知模型含 Debye–Waller 修正。Calibration uses the known closed model only.
* 光頻移（L2）：每個脈衝的雷射拍頻偏移已知的 κΩ，使雷射與被移動的 qubit 保持共振；脈衝後 qubit 多出的
  Rz(2πκΩτ) 併入框架。Light shift (L2): every pulse offsets the laser beat note by the known κΩ, which
  keeps it resonant with the shifted qubit; the extra Rz(2πκΩτ) goes into the frame.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import least_squares

from qcsope.compiler.angles import Rotation
from qcsope.compiler.dialects import ArchitecturePathGenerator, ArchitectureProgram, DialectPIR
from qcsope.compiler.gate_model import lower_rotation_cz
from qcsope.compiler.paths import ArchitectureChoice, CandidatePath, CostVector, OpPath, select_path
from qcsope.errors import CompileError, coded_warning
from qcsope.frontend import LogicalIR
from qcsope.hardware import RealizedDevice
from qcsope.jsontypes import JSONValue
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.models import physics_model
from qcsope_trapped_ion.physics import IonSystem, Pulse, propagator

__all__ = [
    "CompileSettings",
    "IonCompileContext",
    "MSCalibration",
    "NativeOp",
    "TrappedIonPathGenerator",
    "calibrate_ms",
    "cz_basis_change",
]

ComplexArray = NDArray[np.complex128]
TWO_PI = 2.0 * math.pi
#: MS 校正收斂時可接受的最大梯度（殘差平方和對無因次的 δ、τ）/ largest gradient of a converged MS fit
#: (sum of squared residuals against the dimensionless δ and τ)
_MAX_GRADIENT = 1e-6
_R2 = 1.0 / math.sqrt(2.0)
#: Hadamard 的旋轉（至全域相位）/ Hadamard as a rotation (up to global phase)
_H = Rotation(0.0, _R2, 0.0, _R2)
_X = Rotation(0.0, 1.0, 0.0, 0.0)
_S = Rotation.axis_angle(0.0, 0.0, 1.0, math.pi / 2.0)


@dataclass(frozen=True)
class CompileSettings:
    """脈衝排程選項 / scheduling options."""

    carrier_fraction: float = 1.0
    ms_fraction: float = 0.9
    gap_s: float = 0.5e-6


@dataclass(frozen=True)
class MSCalibration(ArchitectureChoice):
    """MS 閘的已知模型校正 / known-model MS calibration."""

    pair: tuple[str, str]
    rabi_frequency_hz: float
    detuning_hz: float
    duration_s: float
    sign: int
    infidelity: float


def _dagger(r: Rotation) -> Rotation:
    return Rotation(r.w, -r.x, -r.y, -r.z)


def cz_basis_change(sign: int) -> tuple[tuple[Rotation, Rotation], tuple[Rotation, Rotation]]:
    """CZ = post · MS · pre 的局部旋轉 (pre_i, pre_j), (post_i, post_j) / local rotations around the MS."""
    b_i = _H
    b_j = _H if sign > 0 else _X.then(_H)
    return (b_i, b_j), (_dagger(b_i).then(_S), _dagger(b_j).then(_S))


def _pair_system(system: IonSystem, pair: tuple[str, str]) -> IonSystem:
    """兩離子子系統、聲子基態、封閉（已知模型）/ the two-ion closed subsystem with phonons in |0⟩."""
    idx = [system.index(q) for q in pair]
    return replace(
        system,
        ions=tuple(pair),
        dephasing=(0.0, 0.0),
        assignment=tuple(system.assignment[k] for k in idx),
        detectors=tuple(system.detectors[k] for k in idx),
        phonon_p=(1.0,) + (0.0,) * (system.cutoff - 1),
        heating=0.0,
        scattering_per_cycle=0.0,
        scatter_on=False,
        detect_time_s=tuple(system.detect_time_s[k] for k in idx) if system.detect_time_s else (),
    )


def _light_shift_hz(system: IonSystem, rabi_hz: float) -> float:
    """已知模型的光頻移 κΩ，即補償它的拍頻偏移 / the known light shift κΩ = the offset that cancels it."""
    return system.light_shift_per_rabi * rabi_hz


def _xx_target(sign: int) -> ComplexArray:
    """exp(i s π/4 X⊗X)（只用於校正比較，不進入物理層）/ calibration target only."""
    xx = np.zeros((4, 4), dtype=np.complex128)
    for a, b in ((0, 3), (1, 2), (2, 1), (3, 0)):
        xx[a, b] = 1.0
    return np.asarray(
        math.cos(math.pi / 4) * np.eye(4) + 1j * sign * math.sin(math.pi / 4) * xx, dtype=np.complex128
    )


def calibrate_ms(
    system: IonSystem, pair: tuple[str, str], settings: CompileSettings, detuning_sign: int = 1
) -> MSCalibration:
    """以已知模型校正 MS 閘的失諧 δ 與閘時間 τ（Ω 固定）/ calibrate the MS detuning and duration.

    起點：ηΩ = |δ|/2、τ = 1/|δ|（一個相空間迴路，條件相位 π/4）。``detuning_sign`` 選擇雙色光場對
    邊帶的失諧方向（δ > 0 或 δ < 0）。在此模型中 U(−δ) = σ_z⊗σ_z · U(δ)* · σ_z⊗σ_z，兩側是彼此的鏡像
    （XX 相位相反），所以只擬合 δ > 0，另一側取鏡像：不保真度完全相同，不受捨入影響。
    Start from ηΩ = |δ|/2, τ = 1/|δ|. ``detuning_sign`` picks the side of the sidebands the
    bichromatic field is detuned to. In this model U(−δ) = σ_z⊗σ_z · U(δ)* · σ_z⊗σ_z: the sides are mirror
    images with opposite XX phase. Only δ > 0 is fitted and the other side is its mirror, so the two
    infidelities are equal exactly, whatever the rounding.

    Raises:
        CompileError: COMP-E020，Lamb–Dicke 參數為 0 / zero Lamb–Dicke parameter; COMP-E050，最小平方未收斂
            / the fit did not converge.
    """
    if system.eta <= 0:
        raise CompileError(
            "COMP-E020",
            "Lamb–Dicke 參數為 0，MS 閘無法耦合",
            "zero Lamb–Dicke parameter: the MS gate cannot couple",
            "把 raman_laser 的 beam_angle 改成大於 0（反向光束為 180 deg），並確認 ion_trap 的 "
            "axial_frequency 大於 0；同向光束不耦合聲子",
            "set beam_angle of the raman_laser above 0 (180 deg for counter-propagating beams) and "
            "axial_frequency of the ion_trap above 0; co-propagating beams do not couple to the phonons",
        )
    sub = _pair_system(system, pair)
    om0 = settings.ms_fraction * system.max_rabi_hz
    delta0 = 2.0 * system.eta * om0  # Hz：ηΩ = δ/2（角頻率比相同）/ ηΩ = δ/2
    offset = _light_shift_hz(system, om0)
    cut = sub.cutoff
    rows = [k * cut for k in range(4)]  # 自旋 ⊗ 聲子 |0⟩ / spin ⊗ phonon |0⟩
    zz = np.array([1.0, 0.0, 0.0, -1.0])  # (σ_z1 + σ_z2)/2 的對角線 / its diagonal

    def block(x: NDArray[np.float64]) -> ComplexArray:
        d = float(x[0]) * delta0
        dur = float(x[1]) / d
        op = {
            "op": "ms_gate",
            "targets": list(pair),
            "laser": sub.laser,
            "rabi_frequency_hz": om0,
            "phases_rad": [0.0, 0.0],
            "detuning_hz": d,
            "mode_frequency_hz": sub.mode_hz,
            "frequency_offset_hz": offset,
        }
        u = propagator(sub, [Pulse(0.0, dur, op)], 0.0, dur)
        # 併入框架的已知 Z 相位 / undo the known Z phase that goes into the frames
        undo = np.exp(1j * TWO_PI * offset * dur * zz)
        return np.asarray(undo[:, None] * u[np.ix_(rows, rows)], dtype=np.complex128)

    def resid_for(sign: int) -> Any:
        target = _xx_target(sign)

        def resid(x: NDArray[np.float64]) -> NDArray[np.float64]:
            blk = block(x)
            ph = np.trace(target.conj().T @ blk)
            ph = ph / abs(ph) if abs(ph) > 0 else 1.0
            r = (blk - ph * target).ravel()
            return np.concatenate([r.real, r.imag])

        return resid

    x0 = np.array([1.0, 1.0])
    blk0 = block(x0)
    sign = max((1, -1), key=lambda s: abs(np.trace(_xx_target(s).conj().T @ blk0)))
    # 中央差分的步長（~6e-6）遠大於傳播子的捨入誤差（~1e-15）；預設的前向差分（1.5e-8）會讓捨入誤差主導梯度，
    # 使擬合在離最小值很遠處停下 / central differences step ~6e-6, far above the propagator's round-off
    # (~1e-15); with the default forward step (1.5e-8) round-off dominates the gradient and the fit stops
    # well away from the minimum
    sol = least_squares(resid_for(sign), x0, jac="3-point", xtol=1e-10, ftol=1e-13, gtol=1e-10, max_nfev=100)
    if not sol.success or sol.optimality > _MAX_GRADIENT:
        raise CompileError(
            "COMP-E050",
            f"{pair[0]}–{pair[1]} 的 MS 閘校正未收斂（梯度 {sol.optimality:.1e}）",
            f"the MS calibration of {pair[0]}–{pair[1]} did not converge (gradient {sol.optimality:.1e})",
            f"提高 {system.trap or 'ion_trap'} 的 phonon_cutoff（目前 {system.cutoff}）；仍未收斂時，以 "
            f"beam_angle 與 axial_frequency 使 Lamb–Dicke 參數（目前 {system.eta:.3g}）更接近 0.1",
            f"raise phonon_cutoff of {system.trap or 'the ion_trap'} (now {system.cutoff}); if it still "
            "does not converge, bring the Lamb–Dicke parameter (now "
            f"{system.eta:.3g}) closer to 0.1 with beam_angle and axial_frequency",
        )
    blk = block(sol.x)
    target = _xx_target(sign)
    fid = (abs(np.trace(target.conj().T @ blk)) ** 2 + float(np.trace(blk.conj().T @ blk).real)) / 20.0
    d = float(sol.x[0]) * delta0
    side = 1 if detuning_sign > 0 else -1
    return MSCalibration(pair, om0, side * d, float(sol.x[1]) / d, side * int(sign), float(1.0 - fid))


_CACHE: dict[tuple[Any, ...], Any] = {}


@dataclass(frozen=True)
class NativeOp:
    """離子阱的原生邏輯操作 / a native logical op of the ion trap.

    Attributes:
        index: 在原生操作序列中的位置 / position in the native-op sequence.
        kind: ``rotation``（一個 qubit 的旋轉段）或 ``cz`` / a rotation segment or a CZ.
        qubits: 邏輯 qubit / logical qubits.
        rotation: ``rotation`` 的目標旋轉 / the target rotation.
    """

    index: int
    kind: str
    qubits: tuple[int, ...]
    rotation: Rotation | None = None


@dataclass(frozen=True)
class IonCompileContext:
    """編譯上下文（已知模型）/ compile context (known model)."""

    system: IonSystem
    qids: tuple[str, ...]
    settings: CompileSettings
    device_hash: str


class TrappedIonPathGenerator(ArchitecturePathGenerator):
    """``qcsope.path_generators`` entry point：離子阱路徑產生器（spec §5.5、§10.6）。

    候選路徑 / candidate paths:

    * 旋轉：一個 Raman 載波脈衝；β = 0 時只更新虛擬 Z 框架 / one Raman carrier pulse, or a virtual-Z
      frame update when β = 0.
    * CZ：MS 閘的雙色光場失諧在藍側（δ > 0）或紅側（δ < 0）；各自以已知模型校正，依
      ``CompileOptions.optimization_objective`` 選擇 / the MS bichromatic detuning on either side,
      each calibrated with the known model, chosen by the compile objective.
    """

    architecture = "trapped_ion"

    def candidates(self, op: NativeOp, ctx: IonCompileContext) -> Iterator[CandidatePath]:
        system = ctx.system
        if op.kind == "rotation":
            assert op.rotation is not None
            (k,) = op.qubits
            _, be, _ = op.rotation.normalized().euler_zyz()
            if abs(be) < 1e-12:
                cost = CostVector.of(0.0, 0.0, 0.0, 0.0, 0.0, {}, False)
                yield CandidatePath(f"virtual_z:{ctx.qids[k]}", op.index, ("virtual_z",), (), (), cost)
                return
            rabi = ctx.settings.carrier_fraction * system.max_rabi_hz
            dur = be / (TWO_PI * rabi)
            cost = CostVector.of(0.0, 0.0, 0.0, 0.0, dur, {"raman_pulses": 1}, False)
            yield CandidatePath(
                f"raman:{ctx.qids[k]}", op.index, ("raman_pulse",), (ctx.qids[k], system.laser), (), cost
            )
            return
        i, j = op.qubits
        pair = (ctx.qids[i], ctx.qids[j])
        # 兩側在已知模型中是鏡像，不保真度完全相同；固定以 1e-9 偏好紅側，使選擇在每台電腦上都一樣
        # The two sides are mirror images with equal infidelity in the known model; a fixed 1e-9 preference
        # for the red side makes the choice the same on every machine.
        key = ("ms", ctx.device_hash, pair)
        if key not in _CACHE:
            _CACHE[key] = calibrate_ms(system, pair, ctx.settings, detuning_sign=1)
        blue: MSCalibration = _CACHE[key]
        red = replace(blue, detuning_hz=-blue.detuning_hz, sign=-blue.sign)
        for sign, cal in ((-1, red), (1, blue)):
            infidelity = float(cal.infidelity) + (1e-9 if sign > 0 else 0.0)
            cost = CostVector.of(infidelity, 0.0, 0.0, 0.0, cal.duration_s, {"ms_gates": 1}, False)
            side = "blue" if sign > 0 else "red"
            yield CandidatePath(
                f"ms_{side}:{pair[0]}-{pair[1]}",
                op.index,
                ("ms_gate",),
                (*pair, system.laser, system.trap),
                (),
                cost,
                cal,
            )

    def compile(self, ir: LogicalIR, known: RealizedDevice, options: Any = None) -> ArchitectureProgram:
        """以已知模型編譯 / compile against the known model.

        Raises:
            CompileError: COMP-E030（離子不足）、COMP-E020（MS 無法實現、沒有偵測器）、COMP-E060（沒有
                滿足 ``options`` 限制的路徑）。
        """
        return _compile(self, ir, known, options)


def _compile(
    gen: TrappedIonPathGenerator, ir: LogicalIR, known: RealizedDevice, options: Any
) -> ArchitectureProgram:
    settings = CompileSettings()
    env = EnvironmentModel.from_device(known).nominal()
    system = physics_model("trapped_ion")(known, env)
    if ir.n_qubits > system.n:
        raise CompileError(
            "COMP-E030",
            f"電路需要 {ir.n_qubits} 個 qubit，裝置只有 {system.n} 個離子",
            f"the circuit needs {ir.n_qubits} qubits, the device has {system.n} ions",
            f"減少電路的 qubit，或在 QHDL 加入 {ir.n_qubits - system.n} 個 trapped_ion，並把雷射接到它們的 "
            "beam",
            f"use fewer qubits, or add {ir.n_qubits - system.n} trapped_ion component(s) to the QHDL and "
            "connect the laser to their beam",
        )
    g = lower_rotation_cz(ir, route="trapped-ion gate-model")
    lir, czs, measured = g.ir, g.czs, g.measured
    qids = tuple(system.ions[: ir.n_qubits])
    ctx = IonCompileContext(system, qids, settings, known.simulation_hash())
    paths: list[dict[str, Any]] = []
    n_op = 0

    def choose(op: NativeOp) -> CandidatePath:
        chosen, rejected = select_path(list(gen.candidates(op, ctx)), options)
        paths.append(
            {"kind": op.kind, "op": op.index, "path": chosen.id, "rejected": [[p.id, r] for p, r in rejected]}
        )
        return chosen

    chosen_1q: dict[tuple[int, int], CandidatePath] = {}
    chosen_cz: dict[int, CandidatePath] = {}
    cals: list[MSCalibration] = []
    for s, (i, j) in enumerate(czs):
        chosen_cz[s] = choose(NativeOp(s, "cz", (i, j)))
        ms = chosen_cz[s].choice
        assert isinstance(ms, MSCalibration)
        cals.append(ms)
    # 把 MS 前後的基底變換併入旋轉段（op_paths 只把它們記在旋轉的路徑上；元件相同）/ fold the basis changes
    # into the rotation segments (op_paths names them with the rotations only; the components are the same)
    segs = [list(seg) for seg in g.segments]
    for s, ((i, j), cal) in enumerate(zip(czs, cals, strict=True)):
        (pre_i, pre_j), (post_i, post_j) = cz_basis_change(cal.sign)
        segs[s][i] = segs[s][i].then(pre_i)
        segs[s][j] = segs[s][j].then(pre_j)
        segs[s + 1][i] = post_i.then(segs[s + 1][i])
        segs[s + 1][j] = post_j.then(segs[s + 1][j])
    frames = [0.0] * ir.n_qubits
    rabi = settings.carrier_fraction * system.max_rabi_hz
    raman_offset = _light_shift_hz(system, rabi)
    t = 0.0
    instr: list[dict[str, Any]] = []

    def emit_segment(s: int, seg: list[Rotation]) -> None:
        nonlocal t, n_op
        longest = 0.0
        for k, w in enumerate(seg):
            path = chosen_1q[s, k] = choose(NativeOp(n_op, "rotation", (k,), w))
            n_op += 1
            al, _be, ga = w.normalized().euler_zyz()
            if path.primitives == ("virtual_z",):
                frames[k] += al + ga
                continue
            dur = path.cost.duration_s
            instr.append(
                {
                    "t_s": t,
                    "duration_s": dur,
                    "op": "raman_pulse",
                    "target": qids[k],
                    "laser": system.laser,
                    "rabi_frequency_hz": rabi,
                    "phase_rad": (math.pi / 2.0 - ga - frames[k]) % TWO_PI,
                    "frequency_offset_hz": raman_offset,
                }
            )
            frames[k] += al + ga - TWO_PI * raman_offset * dur
            longest = max(longest, dur)
        if longest > 0:
            t += longest + settings.gap_s

    worst = 0.0
    for s, seg in enumerate(segs):
        emit_segment(s, seg)
        if s < len(czs):
            i, j = czs[s]
            cal = cals[s]
            instr.append(
                {
                    "t_s": t,
                    "duration_s": cal.duration_s,
                    "op": "ms_gate",
                    "targets": [qids[i], qids[j]],
                    "laser": system.laser,
                    "rabi_frequency_hz": cal.rabi_frequency_hz,
                    "phases_rad": [(-frames[i]) % TWO_PI, (-frames[j]) % TWO_PI],
                    "detuning_hz": cal.detuning_hz,
                    "mode_frequency_hz": system.mode_hz,
                    "frequency_offset_hz": _light_shift_hz(system, cal.rabi_frequency_hz),
                }
            )
            for k in (i, j):
                frames[k] -= TWO_PI * _light_shift_hz(system, cal.rabi_frequency_hz) * cal.duration_s
            worst = max(worst, cal.infidelity)
            t += cal.duration_s + settings.gap_s
    readout = []
    t_det = 0.0
    for qk, cb in sorted(measured.items(), key=lambda x: x[1]):
        k = system.index(qids[qk])
        det = system.detectors[k]
        if det is None:
            raise CompileError(
                "COMP-E020",
                f"{qids[qk]} 沒有螢光偵測器",
                f"{qids[qk]} has no fluorescence detector",
                f"在 QHDL 加入 fluorescence_detector，並把 {qids[qk]}.fluorescence 接到它的 in；或改量測有偵"
                "測器的離子",
                f"add a fluorescence_detector to the QHDL and connect {qids[qk]}.fluorescence to its in, "
                "or measure an ion that has one",
            )
        dur = system.detect_time_s[k]
        instr.append(
            {
                "t_s": t,
                "duration_s": dur,
                "op": "detect",
                "target": qids[qk],
                "detector": det,
                "clbit": int(cb),
            }
        )
        readout.append({"clbit": int(cb), "qubit": qids[qk]})
        t_det = max(t_det, dur)
    diags: list[str] = []
    if worst > 1e-4:
        diags.append(
            coded_warning(
                "COMP-W070",
                f"已知模型的 MS 殘餘不保真度 {worst:.2e}",
                f"known-model MS residual infidelity {worst:.2e}",
                f"提高 {system.trap or 'ion_trap'} 的 phonon_cutoff（目前 {system.cutoff}）：MS 閘的相空間迴路"
                "被截斷的聲子空間切到；此誤差含在結果中",
                f"raise phonon_cutoff of {system.trap or 'the ion_trap'} (now {system.cutoff}): the "
                "truncated phonon space clips the phase-space loop of the MS gate; the results contain "
                "this error",
            )
        )
    doc: dict[str, JSONValue] = {
        "schema": "qcsope.pir.trapped_ion/0.2",
        "dialect": "trapped_ion",
        "device_hash": known.device.hash(),
        "instructions": instr,
        "readout": readout,
        "metadata": {
            "circuit": lir.name,
            "n_ms": len(czs),
            "duration_s": t + t_det,
            "lamb_dicke": system.eta,
            "known_model_worst_ms_infidelity": worst,
        },
    }

    def readout_path(qk: int) -> OpPath:
        return OpPath(f"detect:{qids[qk]}", (qids[qk], str(system.detectors[system.index(qids[qk])])))

    return ArchitectureProgram(
        "trapped_ion",
        lir,
        DialectPIR("trapped_ion", doc),
        tuple(diags),
        {"n_ms": len(czs), "frames": ",".join(f"{f:.6f}" for f in frames)},
        {"paths": paths},
        g.op_paths(chosen_1q, chosen_cz, readout_path),
    )
