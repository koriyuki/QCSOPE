"""超導路徑產生器（spec §5.5 ``qcsope.path_generators``、§10.6）。

Superconducting path generator (spec §5.5 ``qcsope.path_generators``, §10.6).

* 旋轉：W = Rz(α) Ry(β) Rz(γ) = Rz(α+γ) · R_{π/2−γ}(β)。R_φ(β) 是一個 DRAG 脈衝，Rz 以虛擬 Z（框架
  追蹤）實現：理想態 = Rz(F) · 物理態，脈衝相位取 φ − F，之後 F += α + γ。
  Rotations: one DRAG pulse plus a virtual-Z frame update.
* CZ：可調 qubit 以磁通脈衝調到 |11⟩ ↔ |20⟩ 共振，耦合器以高斯脈衝開啟，完成一個 2π 循環得到 −1 的
  條件相位（DiCarlo 2009 類型）。局部 Z 相位併入框架：F_i −= z_i。
  CZ: flux to the |11⟩ ↔ |20⟩ resonance, a Gaussian coupler pulse completing one 2π cycle; local Z
  phases go into the frames.
* 校正（脈衝振幅、DRAG 係數、失諧、磁通偏移、耦合器振幅）只用控制系統的已知模型（封閉系統）。
  Calibration uses the control system's known model only (closed system).
* 殘餘耦合：控制線取綴飾頻率、CZ 在綴飾基底校正，所以已知的殘餘耦合在 CZ 內已補償；閘外的 ZZ 相位與對鄰居的
  非共振驅動沒有補償，含在 ``known_model_circuit_infidelity`` 與 COMP-W070 中。
  Residual coupling: the control lines use the dressed frequencies and the CZ is calibrated in the dressed
  basis, so a known residual coupling is compensated inside the CZ. The ZZ phase outside it and the
  off-resonant drive of the neighbour are not; ``known_model_circuit_infidelity`` and COMP-W070 include them.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import least_squares

from qcsope.compiler.angles import Rotation
from qcsope.compiler.dialects import ArchitecturePathGenerator, ArchitectureProgram, DialectPIR
from qcsope.compiler.gate_model import lower_rotation_cz
from qcsope.compiler.paths import (
    ZERO_COST,
    ArchitectureChoice,
    CandidatePath,
    CostVector,
    OpPath,
    select_path,
)
from qcsope.errors import CompileError, choices, coded_warning
from qcsope.frontend import LogicalIR
from qcsope.hardware import RealizedDevice
from qcsope.jsontypes import JSONValue
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.models import physics_model
from qcsope_superconducting.physics import Pulse, TransmonSystem, _ports_to, gaussian, propagator

__all__ = [
    "CZCalibration",
    "CompileSettings",
    "NativeOp",
    "PulseCalibration",
    "SCCompileContext",
    "SuperconductingPathGenerator",
    "calibrate_cz",
    "calibrate_pulse",
]

ComplexArray = NDArray[np.complex128]
TWO_PI = 2.0 * math.pi
_EPS = 1e-12


@dataclass(frozen=True)
class CompileSettings:
    """脈衝形狀選項 / pulse-shape options."""

    drag_sigma_s: float = 5e-9
    drag_sigmas: float = 4.0
    coupler_sigma_s: float = 12e-9
    coupler_sigmas: float = 6.0
    flux_rise_s: float = 5e-9
    gap_s: float = 2e-9
    measure_s: float = 1e-6


@dataclass(frozen=True)
class PulseCalibration(ArchitectureChoice):
    """θ 角 DRAG 脈衝的已知模型校正 / known-model calibration of a θ DRAG pulse."""

    theta: float
    amplitude_hz: float
    drag: float
    detuning_hz: float
    sigma_s: float
    duration_s: float
    infidelity: float
    leakage: float


@dataclass(frozen=True)
class CZCalibration(ArchitectureChoice):
    """CZ 的已知模型校正 / known-model CZ calibration."""

    tunable: str
    other: str
    coupler: str
    flux: float
    amplitude: float
    sigma_s: float
    coupler_duration_s: float
    rise_s: float
    z_tunable: float
    z_other: float
    infidelity: float
    leakage: float
    resonance: str = "20"

    @property
    def duration_s(self) -> float:
        return self.coupler_duration_s + 2.0 * self.rise_s


def _subsystem(system: TransmonSystem, qids: tuple[str, ...]) -> TransmonSystem:
    qs = tuple(system.qubits[system.index(q)] for q in qids)
    idx = {q: k for k, q in enumerate(qids)}
    couplers = tuple(
        (c[0], idx[system.qubits[c[1]].id], idx[system.qubits[c[2]].id], c[3], c[4])
        for c in system.couplers
        if system.qubits[c[1]].id in idx and system.qubits[c[2]].id in idx
    )
    sub = TransmonSystem(qs, couplers)
    # 控制線以 qubit 的（綴飾）頻率為參考 / the control lines run at the (dressed) qubit frequencies
    return sub.in_frames({q.id: f for q, f in zip(qs, sub.qubit_hz, strict=True)})


def _in_qubit_basis(system: TransmonSystem, u: ComplexArray, t: float) -> ComplexArray:
    """[0, t] 的傳播子在 qubit 態（殘餘耦合下的綴飾態）上的矩陣元素 / the propagator over [0, t] in the qubit
    states (dressed by the residual coupling)."""
    b0, b1 = system.qubit_basis(0.0), system.qubit_basis(t)
    return u if b0 is None or b1 is None else np.asarray(b1.conj().T @ u @ b0, dtype=np.complex128)


def _su2(r: Rotation) -> ComplexArray:
    """旋轉的 SU(2) 矩陣，由四元數寫出（只用於校正與殘餘誤差的比較目標）/ the SU(2) matrix of a rotation, from
    the quaternion (a comparison target for calibration and residual errors only)."""
    return np.array(
        [[r.w - 1j * r.z, -r.y - 1j * r.x], [r.y - 1j * r.x, r.w + 1j * r.z]], dtype=np.complex128
    )


def _on_all(ops: Iterable[ComplexArray]) -> ComplexArray:
    out: ComplexArray = np.ones((1, 1), dtype=np.complex128)
    for op in ops:
        out = np.asarray(np.kron(out, op), dtype=np.complex128)
    return out


def _circuit_infidelity(system: TransmonSystem, pulses: list[Pulse], target: ComplexArray) -> float:
    """已知模型（封閉系統，含殘餘耦合與閒置時間）跑完整個脈衝序列後，與 ``target``（計算子空間）的平均閘不保真度
    / average gate infidelity between the whole pulse sequence in the closed known model (residual coupling
    and idle times included) and ``target`` on the computational subspace."""
    end = max((p.end for p in pulses), default=0.0)
    comp = system.computational_indices()
    m = _in_qubit_basis(system, propagator(system, pulses, 0.0, end), end)[np.ix_(comp, comp)]
    d = len(comp)
    overlap = abs(np.trace(target.conj().T @ m)) ** 2 + float(np.trace(m.conj().T @ m).real)
    return max(1.0 - float(overlap) / (d * (d + 1)), 0.0)


def calibrate_pulse(
    system: TransmonSystem, qid: str, theta: float, settings: CompileSettings
) -> PulseCalibration:
    """以已知模型（單一 transmon、封閉系統）校正 R_x(θ) 脈衝 / calibrate an R_x(θ) pulse."""
    sub = _subsystem(system, (qid,))
    sigma = settings.drag_sigma_s
    dur = settings.drag_sigmas * sigma
    area = sum(gaussian((k + 0.5) * dur / 2000, dur, sigma)[0] for k in range(2000)) * dur / 2000
    amp0 = theta / (TWO_PI * area)
    target = _su2(Rotation.axis_angle(1.0, 0.0, 0.0, theta))

    def unitary(x: NDArray[np.float64]) -> ComplexArray:
        op = {
            "op": "drag_pulse",
            "target": qid,
            "amplitude_hz": float(x[0]) * amp0,
            "phase_rad": 0.0,
            "sigma_s": sigma,
            "drag": float(x[1]),
            "detuning_hz": float(x[2]) * 1e6,
        }
        return propagator(sub, [Pulse(0.0, dur, op)], 0.0, dur)

    def resid(x: NDArray[np.float64]) -> NDArray[np.float64]:
        u = unitary(x)
        blk = u[:2, :2]
        ph = np.trace(target.conj().T @ blk)
        ph = ph / abs(ph) if abs(ph) > 0 else 1.0
        r = (blk - ph * target).ravel()
        leak = u[2:, :2].ravel()
        return np.concatenate([r.real, r.imag, leak.real, leak.imag])

    if abs(theta) < _EPS:
        return PulseCalibration(theta, 0.0, 0.0, 0.0, sigma, dur, 0.0, 0.0)
    sol = least_squares(resid, np.array([1.0, 0.5, 0.0]), xtol=1e-14, ftol=1e-14, gtol=1e-14, max_nfev=400)
    u = unitary(sol.x)
    blk = u[:2, :2]
    fid = (abs(np.trace(target.conj().T @ blk)) ** 2 + float(np.trace(blk.conj().T @ blk).real)) / 6.0
    leak = float(np.sum(np.abs(u[2:, :2]) ** 2) / 2.0)
    return PulseCalibration(
        theta, float(sol.x[0]) * amp0, float(sol.x[1]), float(sol.x[2]) * 1e6, sigma, dur, 1.0 - fid, leak
    )


def _pair_comp(sub: TransmonSystem) -> list[int]:
    d1 = sub.dims[1]
    return [0, 1, d1, d1 + 1]


def calibrate_cz(
    system: TransmonSystem,
    pair: tuple[str, str],
    settings: CompileSettings,
    tunable: str | None = None,
    resonance: str = "20",
) -> CZCalibration:
    """以已知模型校正 flux-pulse CZ / calibrate the flux-pulse CZ with the known model.

    Args:
        tunable: 以磁通調頻的 qubit；None = 第一個有磁通線的 / the flux-tuned qubit.
        resonance: ``"20"``：|11⟩ ↔ |20⟩（f_t + α_t = f_o）；``"02"``：|11⟩ ↔ |02⟩（f_t = f_o + α_o）。
            兩者是不同的物理路徑（磁通振幅不同、漏能到不同的 qubit）/ two different physical paths.

    Raises:
        CompileError: COMP-E020，沒有可調 qubit、耦合器或共振點超出調頻範圍 / no tunable qubit, no
            coupler, or the resonance is outside the tuning range.
    """
    a, b = pair
    cands = [q for q in (a, b) if system.qubits[system.index(q)].flux_line is not None]
    if not cands:
        raise CompileError(
            "COMP-E020",
            f"{a}、{b} 都沒有磁通線",
            f"neither {a} nor {b} has a flux line",
            f"在 QHDL 加入 flux_line，並把它的 out 接到 {a}.flux 或 {b}.flux；CZ 需要至少一個可調頻的 "
            "transmon",
            f"add a flux_line to the QHDL and connect its out to {a}.flux or {b}.flux; a CZ needs at least "
            "one tunable transmon",
        )
    if tunable is not None and tunable not in cands:
        raise CompileError(
            "COMP-E020",
            f"{tunable} 沒有磁通線",
            f"{tunable} has no flux line",
            f"以 tunable= 指定有磁通線的 qubit（{'、'.join(cands)}），或把一條 flux_line 接到 {tunable}.flux",
            f"pass a qubit that has a flux line as tunable= ({', '.join(cands)}), or connect a flux_line "
            f"to {tunable}.flux",
        )
    tun = tunable if tunable is not None else cands[0]
    other = b if tun == a else a
    sub = _subsystem(system, (tun, other))
    if not sub.couplers:
        raise CompileError(
            "COMP-E020",
            f"{a} 與 {b} 之間沒有耦合器",
            f"no coupler between {a} and {b}",
            f"在 QHDL 加入連接 {a} 與 {b} 的 tunable_coupler（qubit_a、qubit_b 與 bus 連線），或只在有耦合器"
            "的 qubit 對之間使用兩 qubit 閘",
            f"add a tunable_coupler between {a} and {b} to the QHDL (qubit_a, qubit_b and the bus "
            "connections), or use two-qubit gates only between coupled qubits",
        )
    cid, _, _, g_max, _ = sub.couplers[0]
    if g_max <= 0.0:
        raise CompileError(
            "COMP-E020",
            f"{cid} 的 max_coupling 為 0，耦合器無法開啟",
            f"max_coupling of {cid} is 0: the coupler cannot be turned on",
            f"把 {cid}.max_coupling 設為大於 0 的頻率，例如 30 MHz",
            f"set {cid}.max_coupling to a frequency above 0, e.g. 30 MHz",
        )
    qt, qo = sub.qubits
    # |11⟩ ↔ |20⟩：f_t + α_t = f_o；|11⟩ ↔ |02⟩：f_t = f_o + α_o
    f_target = qo.idle_hz - qt.anharmonicity_hz if resonance == "20" else qo.idle_hz + qo.anharmonicity_hz
    try:
        flux0 = qt.model.flux_for_frequency(qt.params, f_target)
    except ValueError as exc:
        raise CompileError(
            "COMP-E020",
            f"{tun} 無法調到 {f_target:.6g} Hz 的 |11⟩–|{resonance}⟩ 共振",
            f"{tun} cannot reach the |11⟩–|{resonance}⟩ resonance at {f_target:.6g} Hz",
            f"改變 {tun} 或 {other} 的 max_frequency 或 idle_flux，使 {f_target / 1e9:.4g} GHz 落在 {tun} 的"
            f"磁通調頻範圍內，或把磁通線改接到 {other}",
            f"change max_frequency or idle_flux of {tun} or {other} so that {f_target / 1e9:.4g} GHz lies "
            f"in the flux tuning range of {tun}, or put the flux line on {other} instead",
        ) from exc
    if abs(flux0) > qt.max_flux + 1e-12:
        raise CompileError(
            "COMP-E020",
            f"{tun} 的磁通 {flux0:.4f} 超出上限",
            f"flux {flux0:.4f} on {tun} exceeds the line limit",
            f"把 {tun} 的 flux_line 的 max_flux（目前 {qt.max_flux:g}）提高到至少 {abs(flux0) + 5e-5:.4f}，或使兩"
            "個 qubit 的閒置頻率更接近共振",
            f"raise max_flux of the flux_line of {tun} (now {qt.max_flux:g}) to at least {abs(flux0) + 5e-5:.4f}, "
            "or bring the idle frequencies of the two qubits closer to the resonance",
        )
    sigma = settings.coupler_sigma_s
    cdur = settings.coupler_sigmas * sigma
    rise = settings.flux_rise_s
    area = sum(gaussian((k + 0.5) * cdur / 2000, cdur, sigma)[0] for k in range(2000)) * cdur / 2000
    u0 = 1.0 / (2.0 * math.sqrt(2.0) * g_max * area)
    comp = _pair_comp(sub)
    cz = np.diag([1.0, 1.0, 1.0, -1.0]).astype(np.complex128)

    def block(x: NDArray[np.float64]) -> tuple[ComplexArray, ComplexArray]:
        fx = flux0 + float(x[0]) * 1e-3
        amp = float(x[1]) * u0
        pulses = [
            Pulse(0.0, cdur + 2 * rise, {"op": "flux_pulse", "target": tun, "flux": fx, "rise_s": rise}),
            Pulse(rise, cdur, {"op": "coupler_pulse", "target": cid, "amplitude": amp, "sigma_s": sigma}),
        ]
        u = _in_qubit_basis(sub, propagator(sub, pulses, 0.0, cdur + 2 * rise), cdur + 2 * rise)
        return u[np.ix_(comp, comp)], u

    def corrected(blk: ComplexArray) -> tuple[ComplexArray, float, float]:
        ph = np.angle(np.diag(blk))
        z_t, z_o = ph[2] - ph[0], ph[1] - ph[0]
        corr = np.diag(np.exp(-1j * np.array([0.0, z_o, z_t, z_t + z_o]))) * np.exp(-1j * ph[0])
        return corr @ blk, float(z_t), float(z_o)

    def resid(x: NDArray[np.float64]) -> NDArray[np.float64]:
        v, _, _ = corrected(block(x)[0])
        r = (v - cz).ravel()
        return np.concatenate([r.real, r.imag])

    sol = least_squares(resid, np.array([0.0, 1.0]), xtol=1e-13, ftol=1e-13, gtol=1e-13, max_nfev=200)
    blk, _full = block(sol.x)
    v, z_t, z_o = corrected(blk)
    fid = (abs(np.trace(cz.conj().T @ v)) ** 2 + float(np.trace(v.conj().T @ v).real)) / 20.0
    leak = 1.0 - float(np.sum(np.abs(blk) ** 2) / 4.0)
    amp = float(sol.x[1]) * u0
    if amp > 1.0:
        raise CompileError(
            "COMP-E020",
            "耦合器振幅超過 1",
            "the coupler amplitude exceeds 1",
            f"提高 {cid}.max_coupling（目前 {g_max / 1e6:.4g} MHz）；閘長固定，需要的峰值約為 "
            f"{amp * g_max / 1e6:.4g} MHz",
            f"raise {cid}.max_coupling (now {g_max / 1e6:.4g} MHz); the gate length is fixed and the pulse "
            f"needs a peak of about {amp * g_max / 1e6:.4g} MHz",
        )
    return CZCalibration(
        tun,
        other,
        cid,
        flux0 + float(sol.x[0]) * 1e-3,
        amp,
        sigma,
        cdur,
        rise,
        z_t,
        z_o,
        1.0 - fid,
        max(leak, 0.0),
        resonance,
    )


_CACHE: dict[tuple[Any, ...], Any] = {}


def _cached(key: tuple[Any, ...], fn: Any) -> Any:
    if key not in _CACHE:
        _CACHE[key] = fn()
    return _CACHE[key]


@dataclass(frozen=True)
class NativeOp:
    """超導的原生邏輯操作 / a native logical op of the transmon device.

    Attributes:
        index: 同種操作中的序號 / position among ops of its kind.
        kind: ``rotation``（一個 qubit 的旋轉段）或 ``cz`` / a rotation segment or a CZ.
        qubits: 邏輯 qubit / logical qubits.
        rotation: ``rotation`` 的目標旋轉 / the target rotation.
    """

    index: int
    kind: str
    qubits: tuple[int, ...]
    rotation: Rotation | None = None


@dataclass(frozen=True)
class SCCompileContext:
    """編譯上下文（已知模型）/ compile context (known model)."""

    system: TransmonSystem
    qids: tuple[str, ...]
    settings: CompileSettings
    device_hash: str
    #: 可調耦合器 → 它的磁通線 / tunable coupler → its flux line
    coupler_lines: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


class SuperconductingPathGenerator(ArchitecturePathGenerator):
    """``qcsope.path_generators`` entry point：超導路徑產生器（spec §5.5、§10.6）。

    候選路徑 / candidate paths:

    * 旋轉：一個 DRAG 脈衝；β = 0 時只更新虛擬 Z 框架 / one DRAG pulse, or a virtual-Z update.
    * CZ：每個有磁通線的 qubit × 兩種共振（|11⟩ ↔ |20⟩ 或 |11⟩ ↔ |02⟩）；各自以已知模型校正
      （殘餘不保真度、漏能、時長），依 ``CompileOptions.optimization_objective`` 選擇；調不到的共振
      不列為候選 / every flux-tunable qubit × both resonances, each calibrated with the known model
      and chosen by the compile objective; unreachable resonances are not candidates.
    """

    architecture = "superconducting"

    def candidates(self, op: NativeOp, ctx: SCCompileContext) -> Iterator[CandidatePath]:
        system = ctx.system
        h = ctx.device_hash
        if op.kind == "rotation":
            assert op.rotation is not None
            (k,) = op.qubits
            qid = ctx.qids[k]
            _, be, _ = op.rotation.normalized().euler_zyz()
            if abs(be) < 1e-12:
                yield CandidatePath(f"virtual_z:{qid}", op.index, ("virtual_z",), (), (), ZERO_COST)
                return
            cal = _cached(
                ("1q", h, qid, round(be, 12)), lambda: calibrate_pulse(system, qid, be, ctx.settings)
            )
            q = system.qubits[k]
            used = (qid, q.control_line) if q.control_line else (qid,)
            if cal.amplitude_hz > q.max_rabi_hz + 1e-6:
                raise CompileError(
                    "COMP-E020",
                    f"{q.id} 需要 {cal.amplitude_hz:.4g} Hz 的 Rabi 頻率，超過控制線上限",
                    f"{q.id} needs a {cal.amplitude_hz:.4g} Hz Rabi frequency, above the control-line limit",
                    f"把控制線 {q.control_line or '-'} 的 max_rabi_frequency（目前 "
                    f"{q.max_rabi_hz / 1e6:.4g} MHz）提高到 {1.001 * cal.amplitude_hz / 1e6:.4g} MHz 以上；脈衝長度"
                    "固定",
                    f"raise max_rabi_frequency of the control line {q.control_line or '-'} (now "
                    f"{q.max_rabi_hz / 1e6:.4g} MHz) to at least {1.001 * cal.amplitude_hz / 1e6:.4g} MHz; the "
                    "pulse length is fixed",
                )
            cost = CostVector.of(cal.infidelity, 0.0, 0.0, 0.0, cal.duration_s, {"drag_pulses": 1}, False)
            yield CandidatePath(f"drag:{qid}", op.index, ("drag_pulse",), used, (), cost, cal)
            return
        i, j = op.qubits
        pair = (ctx.qids[i], ctx.qids[j])
        tunables = [q for q in pair if system.qubits[system.index(q)].flux_line is not None]
        errors: list[CompileError] = []
        found = False
        for tun in tunables:
            for res in ("20", "02"):
                try:
                    cz = _cached(
                        ("cz", h, pair, tun, res),
                        lambda t=tun, r=res: calibrate_cz(system, pair, ctx.settings, tunable=t, resonance=r),
                    )
                except CompileError as exc:
                    errors.append(exc)
                    continue
                found = True
                cost = CostVector.of(cz.infidelity, 0.0, 0.0, 0.0, cz.duration_s, {"cz_gates": 1}, False)
                line = system.qubits[system.index(tun)].flux_line
                assert line is not None
                yield CandidatePath(
                    f"cz_{res}:{tun}",
                    op.index,
                    ("flux_pulse", "coupler_pulse"),
                    (*pair, line, cz.coupler, *ctx.coupler_lines.get(cz.coupler, ())),
                    (),
                    cost,
                    cz,
                )
        if not found:
            if errors:
                raise errors[0]
            # 沒有磁通線：讓 calibrate_cz 報出原因 / no flux line: let calibrate_cz report why
            calibrate_cz(system, pair, ctx.settings)

    def compile(self, ir: LogicalIR, known: RealizedDevice, options: Any = None) -> ArchitectureProgram:
        """以已知模型編譯 / compile against the known model.

        Raises:
            CompileError: COMP-E030（qubit 不足）、COMP-E020（CZ 無法實現、量測後的操作等）、COMP-E060
                （沒有滿足 ``options`` 限制的路徑）。
        """
        return _compile(self, ir, known, options)


def _compile(
    gen: SuperconductingPathGenerator, ir: LogicalIR, known: RealizedDevice, options: Any
) -> ArchitectureProgram:
    settings = CompileSettings()
    env = EnvironmentModel.from_device(known).nominal()
    system = physics_model("superconducting")(known, env)
    system = system.in_frames({q.id: f for q, f in zip(system.qubits, system.qubit_hz, strict=True)})
    nq = len(system.qubits)
    if ir.n_qubits > nq:
        raise CompileError(
            "COMP-E030",
            f"電路需要 {ir.n_qubits} 個 qubit，裝置只有 {nq} 個",
            f"the circuit needs {ir.n_qubits} qubits, the device has {nq}",
            f"減少電路的 qubit，或在 QHDL 加入 {ir.n_qubits - nq} 個 transmon 與連接它們的耦合器",
            f"use fewer qubits, or add {ir.n_qubits - nq} transmon(s) and their couplers to the QHDL",
        )
    g = lower_rotation_cz(ir, route="superconducting gate-model")
    lir, segments, czs, measured = g.ir, g.segments, g.czs, g.measured
    qids = tuple(system.qubits[k].id for k in range(ir.n_qubits))
    lines = {cid: tuple(_ports_to(known, f"{cid}.flux")) for cid, *_ in system.couplers}
    ctx = SCCompileContext(system, qids, settings, known.simulation_hash(), lines)
    chosen_1q: dict[tuple[int, int], CandidatePath] = {}
    chosen_cz: dict[int, CandidatePath] = {}
    frames = [0.0] * ir.n_qubits
    t = 0.0
    instr: list[dict[str, Any]] = []
    diags: list[str] = []
    paths: list[dict[str, Any]] = []
    worst_1q, worst_cz = 0.0, 0.0
    n_rot = 0
    # 理想目標，用來計算整個電路的殘餘誤差 / the target the whole circuit is compared with
    n_all = len(system.qubits)
    spare = [np.eye(2, dtype=np.complex128)] * (n_all - ir.n_qubits)
    target = np.eye(2**n_all, dtype=np.complex128)

    def choose(op: NativeOp) -> CandidatePath:
        chosen, rejected = select_path(list(gen.candidates(op, ctx)), options)
        paths.append(
            {"kind": op.kind, "op": op.index, "path": chosen.id, "rejected": [[p.id, r] for p, r in rejected]}
        )
        return chosen

    def emit_segment(s: int, seg: tuple[Rotation, ...]) -> None:
        nonlocal t, worst_1q, n_rot
        longest = 0.0
        for k, w in enumerate(seg):
            path = chosen_1q[s, k] = choose(NativeOp(n_rot, "rotation", (k,), w))
            n_rot += 1
            al, _, ga = w.normalized().euler_zyz()
            if path.choice is None:
                frames[k] += al + ga
                continue
            cal = path.choice
            assert isinstance(cal, PulseCalibration)
            phase = (math.pi / 2.0 - ga - frames[k]) % TWO_PI
            frames[k] += al + ga
            instr.append(
                {
                    "t_s": t,
                    "duration_s": cal.duration_s,
                    "op": "drag_pulse",
                    "target": qids[k],
                    "amplitude_hz": cal.amplitude_hz,
                    "phase_rad": phase,
                    "sigma_s": cal.sigma_s,
                    "drag": cal.drag,
                    "detuning_hz": cal.detuning_hz,
                }
            )
            worst_1q = max(worst_1q, cal.infidelity)
            longest = max(longest, cal.duration_s)
        if longest > 0:
            t += longest + settings.gap_s

    for s, seg in enumerate(segments):
        emit_segment(s, seg)
        target = _on_all([*(_su2(w.normalized()) for w in seg), *spare]) @ target
        if s < len(czs):
            i, j = czs[s]
            both = np.array([(b >> (n_all - 1 - i)) & (b >> (n_all - 1 - j)) & 1 for b in range(2**n_all)])
            target = (1.0 - 2.0 * both)[:, None] * target
            chosen_cz[s] = choose(NativeOp(s, "cz", (i, j)))
            cal_cz = chosen_cz[s].choice
            assert isinstance(cal_cz, CZCalibration)
            cal = cal_cz
            ti, tj = (i, j) if cal.tunable == qids[i] else (j, i)
            instr.append(
                {
                    "t_s": t,
                    "duration_s": cal.duration_s,
                    "op": "flux_pulse",
                    "target": cal.tunable,
                    "flux": cal.flux,
                    "rise_s": cal.rise_s,
                }
            )
            instr.append(
                {
                    "t_s": t + cal.rise_s,
                    "duration_s": cal.coupler_duration_s,
                    "op": "coupler_pulse",
                    "target": cal.coupler,
                    "amplitude": cal.amplitude,
                    "sigma_s": cal.sigma_s,
                }
            )
            frames[ti] -= cal.z_tunable
            frames[tj] -= cal.z_other
            worst_cz = max(worst_cz, cal.infidelity)
            t += cal.duration_s + settings.gap_s
    readout = []
    for qk, cb in sorted(measured.items(), key=lambda x: x[1]):
        q = system.qubits[qk]
        if q.resonator is None:
            raise CompileError(
                "COMP-E020",
                f"{q.id} 沒有讀出共振腔",
                f"{q.id} has no readout resonator",
                f"在 QHDL 加入 readout_resonator，並把 {q.id}.readout 接到它的 in；或改量測有共振腔的 qubit",
                f"add a readout_resonator to the QHDL and connect {q.id}.readout to its in, or measure a "
                "qubit that has one",
            )
        instr.append(
            {
                "t_s": t,
                "duration_s": settings.measure_s,
                "op": "measure",
                "target": q.id,
                "resonator": q.resonator,
                "clbit": int(cb),
            }
        )
        readout.append({"clbit": int(cb), "qubit": q.id})
    # 物理態 = Rz(−F) · 理想態 / physical state = Rz(−F) · ideal state
    undo = _on_all([*(_su2(Rotation.axis_angle(0.0, 0.0, 1.0, -f)) for f in frames), *spare])
    pulses = [Pulse(float(i["t_s"]), float(i["duration_s"]), i) for i in instr if i["op"] != "measure"]
    whole = _circuit_infidelity(system, pulses, undo @ target)
    if max(worst_cz, whole) > 1e-4:
        residual = choices(c[0] for c in system.couplers if c[4])
        diags.append(
            coded_warning(
                "COMP-W070",
                f"已知模型的殘餘不保真度：整個電路 {whole:.2e}，最差的 CZ {worst_cz:.2e}",
                f"known-model residual infidelity: whole circuit {whole:.2e}, worst CZ {worst_cz:.2e}",
                f"降低 residual_coupling（不為零的耦合器：{residual}）、拉開相鄰 qubit 的閒置頻率"
                "（max_frequency、idle_flux），或縮短電路；此誤差含在結果中",
                f"lower residual_coupling (couplers where it is not zero: {residual}), move the idle "
                "frequencies of neighbouring qubits further apart (max_frequency, idle_flux) or shorten the "
                "circuit; the results contain this error",
            )
        )
    doc: dict[str, JSONValue] = {
        "schema": "qcsope.pir.superconducting/0.2",
        "dialect": "superconducting",
        "device_hash": known.device.hash(),
        "frame_frequencies_hz": {q.id: system.frame_hz(k) for k, q in enumerate(system.qubits)},
        "instructions": instr,
        "readout": readout,
        "metadata": {
            "circuit": lir.name,
            "n_cz": len(czs),
            "duration_s": t + (settings.measure_s if readout else 0.0),
            "known_model_worst_1q_infidelity": worst_1q,
            "known_model_worst_cz_infidelity": worst_cz,
            "known_model_circuit_infidelity": whole,
        },
    }

    def readout_path(qk: int) -> OpPath:
        q = system.qubits[qk]
        return OpPath(f"measure:{q.id}", (q.id, str(q.resonator)))

    return ArchitectureProgram(
        "superconducting",
        lir,
        DialectPIR("superconducting", doc),
        tuple(diags),
        {"n_cz": len(czs), "frames": ",".join(f"{f:.6f}" for f in frames)},
        {"paths": paths},
        g.op_paths(chosen_1q, chosen_cz, readout_path),
    )
