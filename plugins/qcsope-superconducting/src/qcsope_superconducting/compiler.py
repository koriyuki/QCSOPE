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
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import least_squares

from qcsope.compiler.angles import Rotation
from qcsope.compiler.dialects import ArchitectureProgram, DialectPIR
from qcsope.compiler.linear_optics import lower_gate_model
from qcsope.errors import CompileError
from qcsope.frontend import LogicalIR
from qcsope.hardware import RealizedDevice
from qcsope_superconducting.physics import Pulse, TransmonSystem, build_system, gaussian, propagator

__all__ = ["CZCalibration", "PulseCalibration", "calibrate_cz", "calibrate_pulse", "compile_program"]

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
class PulseCalibration:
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
class CZCalibration:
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
    return TransmonSystem(qs, couplers)


def _rx_target(theta: float) -> ComplexArray:
    """R_x(θ) = exp(−iθX/2)，以四元數寫成矩陣（只用於校正比較）/ from the quaternion (calibration only)."""
    r = Rotation.axis_angle(1.0, 0.0, 0.0, theta)
    return np.array(
        [[r.w - 1j * r.z, -r.y - 1j * r.x], [r.y - 1j * r.x, r.w + 1j * r.z]], dtype=np.complex128
    )


def calibrate_pulse(
    system: TransmonSystem, qid: str, theta: float, settings: CompileSettings
) -> PulseCalibration:
    """以已知模型（單一 transmon、封閉系統）校正 R_x(θ) 脈衝 / calibrate an R_x(θ) pulse."""
    sub = _subsystem(system, (qid,))
    sigma = settings.drag_sigma_s
    dur = settings.drag_sigmas * sigma
    area = sum(gaussian((k + 0.5) * dur / 2000, dur, sigma)[0] for k in range(2000)) * dur / 2000
    amp0 = theta / (TWO_PI * area)
    target = _rx_target(theta)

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


def calibrate_cz(system: TransmonSystem, pair: tuple[str, str], settings: CompileSettings) -> CZCalibration:
    """以已知模型校正 flux-pulse CZ / calibrate the flux-pulse CZ with the known model.

    Raises:
        CompileError: COMP-E072，沒有可調 qubit、耦合器或共振點超出調頻範圍 / no tunable qubit, no
            coupler, or the resonance is outside the tuning range.
    """
    a, b = pair
    cands = [q for q in (a, b) if system.qubits[system.index(q)].flux_line is not None]
    if not cands:
        raise CompileError("COMP-E072", f"{a}、{b} 都沒有磁通線", f"neither {a} nor {b} has a flux line")
    tun = cands[0]
    other = b if tun == a else a
    sub = _subsystem(system, (tun, other))
    if not sub.couplers:
        raise CompileError("COMP-E072", f"{a} 與 {b} 之間沒有耦合器", f"no coupler between {a} and {b}")
    cid, _, _, g_max, _ = sub.couplers[0]
    qt, qo = sub.qubits
    f_target = qo.idle_hz - qt.anharmonicity_hz  # |11⟩ ↔ |20⟩：f_t + α_t = f_o
    try:
        flux0 = qt.model.flux_for_frequency(qt.params, f_target)
    except ValueError as exc:
        raise CompileError(
            "COMP-E072",
            f"{tun} 無法調到 {f_target:.6g} Hz 的 |11⟩–|20⟩ 共振",
            f"{tun} cannot reach the |11⟩–|20⟩ resonance at {f_target:.6g} Hz",
        ) from exc
    if abs(flux0) > qt.max_flux + 1e-12:
        raise CompileError(
            "COMP-E072",
            f"{tun} 的磁通 {flux0:.4f} 超出上限",
            f"flux {flux0:.4f} on {tun} exceeds the line limit",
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
        u = propagator(sub, pulses, 0.0, cdur + 2 * rise)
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
        raise CompileError("COMP-E072", "耦合器振幅超過 1", "the coupler amplitude exceeds 1")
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
    )


_CACHE: dict[tuple[Any, ...], Any] = {}


def _cached(key: tuple[Any, ...], fn: Any) -> Any:
    if key not in _CACHE:
        _CACHE[key] = fn()
    return _CACHE[key]


def compile_program(ir: LogicalIR, known: RealizedDevice, options: Any = None) -> ArchitectureProgram:
    """``qcsope.path_generators`` entry point / the superconducting path generator.

    Raises:
        CompileError: COMP-E061（qubit 不足）、COMP-E072（CZ 無法實現）、COMP-E020（量測後的操作等）。
    """
    del options
    settings = CompileSettings()
    system = build_system(known)
    nq = len(system.qubits)
    if ir.n_qubits > nq:
        raise CompileError(
            "COMP-E061",
            f"電路需要 {ir.n_qubits} 個 qubit，裝置只有 {nq} 個",
            f"the circuit needs {ir.n_qubits} qubits, the device has {nq}",
        )
    lir, segments, czs, measured = lower_gate_model(ir)
    qids = [system.qubits[k].id for k in range(ir.n_qubits)]
    frames = [0.0] * ir.n_qubits
    t = 0.0
    instr: list[dict[str, Any]] = []
    diags: list[str] = []
    h = known.hash()
    worst_1q, worst_cz = 0.0, 0.0

    def emit_segment(seg: tuple[Rotation, ...]) -> None:
        nonlocal t, worst_1q
        longest = 0.0
        for k, w in enumerate(seg):
            al, be, ga = w.normalized().euler_zyz()
            if abs(be) < 1e-12:
                frames[k] += al + ga
                continue
            cal = _cached(
                ("1q", h, qids[k], round(be, 12)),
                lambda q=qids[k], b=be: calibrate_pulse(system, q, b, settings),
            )
            q = system.qubits[k]
            if cal.amplitude_hz > q.max_rabi_hz + 1e-6:
                raise CompileError(
                    "COMP-E072",
                    f"{q.id} 需要 {cal.amplitude_hz:.4g} Hz 的 Rabi 頻率，超過控制線上限",
                    f"{q.id} needs a {cal.amplitude_hz:.4g} Hz Rabi frequency, above the control-line limit",
                )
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
        emit_segment(seg)
        if s < len(czs):
            i, j = czs[s]
            pair = (qids[i], qids[j])
            cal = _cached(("cz", h, pair), lambda p=pair: calibrate_cz(system, p, settings))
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
            raise CompileError("COMP-E072", f"{q.id} 沒有讀出共振腔", f"{q.id} has no readout resonator")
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
    if worst_cz > 1e-4:
        diags.append(
            f"COMP-W070: 已知模型的 CZ 殘餘不保真度 {worst_cz:.2e} / known-model CZ residual infidelity {worst_cz:.2e}"
        )
    doc = {
        "schema": "qcsope.pir.superconducting/0.1",
        "dialect": "superconducting",
        "device_hash": known.device.hash(),
        "instructions": instr,
        "readout": readout,
        "metadata": {
            "circuit": lir.name,
            "n_cz": len(czs),
            "duration_s": t + (settings.measure_s if readout else 0.0),
            "known_model_worst_1q_infidelity": worst_1q,
            "known_model_worst_cz_infidelity": worst_cz,
        },
    }
    return ArchitectureProgram(
        "superconducting",
        lir,
        DialectPIR("superconducting", doc),
        tuple(diags),
        {"n_cz": len(czs), "frames": ",".join(f"{f:.6f}" for f in frames)},
    )
