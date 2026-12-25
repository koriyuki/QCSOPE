"""兩個（或更多）transmon 的系統模型與脈衝的分段常數 Hamiltonian（spec §5.5 ``qcsope.physics_models``）。

System model of transmons plus a tunable coupler, and the piecewise-constant Hamiltonians of the
pulses (spec §5.5 ``qcsope.physics_models``).

框架：qubit i 的框架以控制線的參考頻率 F_i 旋轉（PIR 的 ``frame_frequencies_hz``，即編譯器假設的閒置頻率；
沒給時為實際閒置頻率），微波脈衝在此框架中描述。實際閒置頻率 f_i 與 F_i 的差是一直存在的失諧
(f_i − F_i) n_i；耦合項 g(t)(a_i†a_j e^{iΔt} + h.c.) 依絕對時間帶相位，Δ = F_i − F_j。磁通脈衝再加上
[f_i(Φ(t)) − f_i(Φ_idle)] n_i。
Frame: qubit i's frame rotates at its control line's reference frequency F_i (``frame_frequencies_hz`` of
the PIR, the idle frequency the compiler assumed; the actual idle frequency when not given), and the
microwave pulses are described in it. An actual idle frequency f_i ≠ F_i is a detuning (f_i − F_i) n_i
that is always on; the exchange term carries e^{iΔt} on the absolute clock with Δ = F_i − F_j, and a flux
pulse adds [f_i(Φ(t)) − f_i(Φ_idle)] n_i.

殘餘耦合 g_res 在閒置時也開啟，所以 qubit 態是閒置 Hamiltonian 的本徵態（綴飾態，Krantz2019 §IV），不是裸態：
控制線的頻率取綴飾頻率，初始態與色散讀出都在綴飾基底（:meth:`TransmonSystem.qubit_basis`）；沒有殘餘耦合時兩者
相同。剩下的 ZZ 位移 ζ = E11 − E10 − E01 + E00 由 CZ 校正吸收它在閘內的部分，閘外的部分是真實誤差。
The residual coupling g_res stays on while idle, so the qubit states are the eigenstates of the idle
Hamiltonian (dressed states, Krantz2019 §IV), not the bare ones: the control lines run at the dressed
frequencies, and the initial state and the dispersive readout are in the dressed basis
(:meth:`TransmonSystem.qubit_basis`). Without residual coupling the two agree. Of the remaining ZZ shift
ζ = E11 − E10 − E01 + E00 the CZ calibration absorbs what builds up during the gate; the rest is a real error.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import linear_sum_assignment

from qcsope.engines.lindblad import evolve_density, evolve_unitary
from qcsope.hardware import RealizedDevice
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.models import build_component, component_params
from qcsope_superconducting.models import ReadoutResonator, Transmon, TunableCoupler, ladder

__all__ = [
    "DRAG_STEP_S",
    "EXCHANGE_STEP_S",
    "TransmonSystem",
    "build_system",
    "pair_hamiltonian",
]

ComplexArray = NDArray[np.complex128]
TWO_PI = 2.0 * math.pi
#: DRAG 脈衝的時間步 / time step for DRAG pulses
DRAG_STEP_S = 0.1e-9
#: 交換耦合（e^{iΔt}）作用時的時間步 / time step while the exchange coupling is on
EXCHANGE_STEP_S = 0.05e-9


@dataclass(frozen=True)
class QubitInfo:
    """一個 transmon 的已解析參數 / resolved parameters of one transmon."""

    id: str
    levels: int
    idle_hz: float
    anharmonicity_hz: float
    gamma1: float
    gamma_phi: float
    t1_s: float
    flux_line: str | None
    max_flux: float
    control_line: str | None
    max_rabi_hz: float
    resonator: str | None
    assignment: tuple[float, float]
    model: Transmon
    params: Mapping[str, Any]
    #: L2 熱占據數 n_th 與初始能階分布 / L2 thermal occupation and initial level populations
    n_thermal: float = 0.0
    populations: tuple[float, ...] = ()


@dataclass(frozen=True)
class TransmonSystem:
    """裝置上的 transmon、耦合器與讀出 / the device's transmons, couplers and readout.

    Attributes:
        qubits: 依 QHDL 文件順序 / in QHDL document order.
        couplers: (耦合器 id, qubit 索引 i, j, g_max Hz, g_res Hz)。
        frames_hz: 每個 qubit 框架的參考頻率；空 = 實際閒置頻率 / reference frequency of each qubit's
            frame; empty means the actual idle frequencies.
    """

    qubits: tuple[QubitInfo, ...]
    couplers: tuple[tuple[str, int, int, float, float], ...]
    frames_hz: tuple[float, ...] = ()

    def in_frames(self, frames_hz: Mapping[str, float]) -> TransmonSystem:
        """以給定的參考頻率（qubit id → Hz）描述的同一個系統 / the same system seen in the frames of the
        given reference frequencies (qubit id → Hz); qubits not named keep their idle frequency."""
        return replace(self, frames_hz=tuple(float(frames_hz.get(q.id, q.idle_hz)) for q in self.qubits))

    @cached_property
    def _dressed(self) -> tuple[NDArray[np.float64], ComplexArray] | None:
        """閒置 Hamiltonian（實驗室框架，含殘餘耦合）的本徵值（Hz）與本徵向量，依最大重疊對應到裸態；沒有殘餘
        耦合時為 None / eigenvalues (Hz) and eigenvectors of the idle Hamiltonian (lab frame, residual
        coupling included), matched to the bare states by overlap; None without residual coupling."""
        if all(c[4] == 0.0 for c in self.couplers):
            return None
        h = np.zeros((self.dim, self.dim), dtype=np.complex128)
        for q, n in zip(self.qubits, self.number, strict=True):
            h += q.idle_hz * n + 0.5 * q.anharmonicity_hz * (n @ n - n)
        for _, i, j, _, g_res in self.couplers:
            h += g_res * self.exchange_ops(i, j)[0]
        energy, vec = np.linalg.eigh(h)
        _, column = linear_sum_assignment(-(np.abs(vec) ** 2))
        vec = vec[:, column]
        diag = np.diag(vec)
        return energy[column], np.asarray(vec * (np.abs(diag) / diag), dtype=np.complex128)

    @cached_property
    def qubit_hz(self) -> tuple[float, ...]:
        """每個 qubit 的閒置躍遷頻率（其他 qubit 在 |0⟩），含殘餘耦合的位移 / every qubit's idle transition
        frequency with the others in |0⟩, shifted by the residual coupling."""
        if self._dressed is None:
            return tuple(q.idle_hz for q in self.qubits)
        energy = self._dressed[0]
        steps = [self.dim // int(np.prod(self.dims[: k + 1])) for k in range(len(self.dims))]
        return tuple(float(energy[step] - energy[0]) for step in steps)

    def qubit_basis(self, t: float) -> ComplexArray | None:
        """時刻 t 的 qubit 態（欄，框架座標）；沒有殘餘耦合時為 None（裸態）/ the qubit states at time t as
        columns, in frame coordinates; None (the bare states) without residual coupling.

        框架以 R(t) = exp(i 2πt Σ F_i n_i) 旋轉，欄 k 另乘 exp(−i 2πt Σ F_i n_i(k))，使單一激發的態在 F 等於
        :attr:`qubit_hz` 時不累積相位 / the frame turns with R(t) = exp(i 2πt Σ F_i n_i); column k carries
        exp(−i 2πt Σ F_i n_i(k)), so single-excitation states gather no phase when F is :attr:`qubit_hz`.
        """
        if self._dressed is None:
            return None
        phase = np.zeros(self.dim)
        for k, n in enumerate(self.number):
            phase += TWO_PI * self.frame_hz(k) * t * np.real(np.diag(n))
        turn = np.exp(1j * phase)
        return np.asarray(turn[:, None] * self._dressed[1] * turn.conj()[None, :], dtype=np.complex128)

    def level_populations(self, rho: ComplexArray, t: float) -> NDArray[np.float64]:
        """時刻 t 的 ρ 在 qubit 態（色散讀出量測的本徵態）上的機率 / populations of ρ at time t in the qubit
        states, i.e. the eigenstates that a dispersive readout measures."""
        b = self.qubit_basis(t)
        return np.real(np.diag(rho if b is None else b.conj().T @ rho @ b))

    def frame_hz(self, k: int) -> float:
        return self.frames_hz[k] if self.frames_hz else self.qubits[k].idle_hz

    @property
    def dims(self) -> tuple[int, ...]:
        return tuple(q.levels for q in self.qubits)

    @property
    def dim(self) -> int:
        return int(np.prod(self.dims))

    def index(self, qid: str) -> int:
        for k, q in enumerate(self.qubits):
            if q.id == qid:
                return k
        raise KeyError(qid)

    def coupler(self, cid: str) -> tuple[str, int, int, float, float]:
        for c in self.couplers:
            if c[0] == cid:
                return c
        raise KeyError(cid)

    def _embed(self, op: ComplexArray, k: int) -> ComplexArray:
        out: ComplexArray = np.ones((1, 1), dtype=np.complex128)
        for j, d in enumerate(self.dims):
            out = np.asarray(
                np.kron(out, op if j == k else np.eye(d, dtype=np.complex128)), dtype=np.complex128
            )
        return out

    @cached_property
    def lowering(self) -> tuple[ComplexArray, ...]:
        return tuple(self._embed(ladder(d), k) for k, d in enumerate(self.dims))

    @cached_property
    def number(self) -> tuple[ComplexArray, ...]:
        return tuple(a.conj().T @ a for a in self.lowering)

    @cached_property
    def h_static(self) -> ComplexArray:
        out = np.zeros((self.dim, self.dim), dtype=np.complex128)
        for k, q in enumerate(self.qubits):
            n = self.number[k]
            out += TWO_PI * 0.5 * q.anharmonicity_hz * (n @ n - n)
            out += TWO_PI * (q.idle_hz - self.frame_hz(k)) * n
        return out

    def collapse(self) -> tuple[ComplexArray, ...]:
        out: list[ComplexArray] = []
        for k, q in enumerate(self.qubits):
            if q.gamma1 > 0:
                out.append(math.sqrt(q.gamma1 * (1.0 + q.n_thermal)) * self.lowering[k])
                if q.n_thermal > 0:
                    out.append(math.sqrt(q.gamma1 * q.n_thermal) * self.lowering[k].conj().T)
            if q.gamma_phi > 0:
                out.append(math.sqrt(2.0 * q.gamma_phi) * self.number[k])
        return tuple(out)

    def initial_state(self) -> ComplexArray:
        """各 transmon 的初始能階分布之張量積（L0/L1：|0…0⟩；L2：Boltzmann）/ initial density matrix."""
        rho: ComplexArray = np.ones((1, 1), dtype=np.complex128)
        for q in self.qubits:
            pops = q.populations or (1.0,) + (0.0,) * (q.levels - 1)
            rho = np.asarray(
                np.kron(rho, np.diag(np.asarray(pops, dtype=np.complex128))), dtype=np.complex128
            )
        b = self.qubit_basis(0.0)
        return rho if b is None else np.asarray(b @ rho @ b.conj().T, dtype=np.complex128)

    def drive_ops(self, k: int) -> tuple[ComplexArray, ComplexArray]:
        """(a + a†, i(a† − a)) 於 qubit k / the two drive quadratures on qubit k."""
        a = self.lowering[k]
        return a + a.conj().T, 1j * (a.conj().T - a)

    def exchange_ops(self, i: int, j: int) -> tuple[ComplexArray, ComplexArray]:
        """(a_i†a_j + h.c., i(a_i†a_j − h.c.)) / exchange quadratures."""
        x = self.lowering[i].conj().T @ self.lowering[j]
        return x + x.conj().T, 1j * (x - x.conj().T)

    def frequency_hz(self, k: int, flux: float) -> float:
        q = self.qubits[k]
        return q.model.frequency_hz(q.params, flux)

    def idle_flux(self, k: int) -> float:
        q = self.qubits[k]
        return float(q.params["idle_flux"].value_si) if "idle_flux" in q.params else 0.0

    def computational_indices(self) -> list[int]:
        """各 qubit 皆在 {0, 1} 的基底索引 / basis indices with every qubit in {0, 1}."""
        out = []
        for idx in range(self.dim):
            rem, ok = idx, True
            for d in reversed(self.dims):
                if rem % d > 1:
                    ok = False
                rem //= d
            if ok:
                out.append(idx)
        return out

    def levels_of(self, idx: int) -> tuple[int, ...]:
        out = []
        for d in reversed(self.dims):
            out.append(idx % d)
            idx //= d
        return tuple(reversed(out))


def _ports_to(rd: RealizedDevice, port: str) -> list[str]:
    return [c.src.split(".", 1)[0] for c in rd.device.connections if c.dst == port]


def _ports_from(rd: RealizedDevice, port: str) -> list[str]:
    return [c.dst.split(".", 1)[0] for c in rd.device.connections if c.src == port]


def build_system(
    rd: RealizedDevice,
    env: EnvironmentSample | None = None,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
) -> TransmonSystem:
    """由裝置與環境樣本建立系統模型 / build the system model from a device and an environment sample.

    ``env`` 為 None 時用裝置環境的名義值 / ``env`` None means the device environment's nominal values.
    """
    if env is None:
        env = EnvironmentModel.from_device(rd).nominal()
    comps = rd.device.components
    qubits: list[QubitInfo] = []
    for cid, comp in comps.items():
        if comp.type != "transmon":
            continue
        model = build_component(rd, cid)
        assert isinstance(model, Transmon)
        p = component_params(rd, cid, overrides=overrides)
        g1, gphi = model.rates(p)
        flux = _ports_to(rd, f"{cid}.flux")
        ctrl = _ports_to(rd, f"{cid}.drive")
        res = [r for r in _ports_from(rd, f"{cid}.readout") if comps[r].type == "readout_resonator"]
        max_flux = (
            float(component_params(rd, flux[0], overrides=overrides)["max_flux"].value_si) if flux else 0.0
        )
        max_rabi = (
            float(component_params(rd, ctrl[0], overrides=overrides)["max_rabi_frequency"].value_si)
            if ctrl
            else 0.0
        )
        t1 = 1.0 / g1 if g1 > 0 else math.inf
        assign = (0.0, 0.0)
        if res:
            rm = build_component(rd, res[0])
            assert isinstance(rm, ReadoutResonator)
            assign = rm.assignment(component_params(rd, res[0], overrides=overrides), t1)
        qubits.append(
            QubitInfo(
                cid,
                model.levels(p),
                model.frequency_hz(p),
                model.anharmonicity_hz(p),
                g1,
                gphi,
                t1,
                flux[0] if flux else None,
                max_flux,
                ctrl[0] if ctrl else None,
                max_rabi,
                res[0] if res else None,
                assign,
                model,
                p,
                model.thermal_occupation(p, env),
                model.thermal_populations(p, env),
            )
        )
    sys_ = TransmonSystem(tuple(qubits), ())
    couplers = []
    for cid, comp in comps.items():
        if comp.type != "tunable_coupler":
            continue
        cm = build_component(rd, cid)
        assert isinstance(cm, TunableCoupler)
        cp = component_params(rd, cid, overrides=overrides)
        design = comp.layer("design")
        i, j = sys_.index(str(design["qubit_a"].text)), sys_.index(str(design["qubit_b"].text))
        couplers.append(
            (cid, i, j, cm.coupling_hz(cp, 1.0) - cm.coupling_hz(cp, 0.0), cm.coupling_hz(cp, 0.0))
        )
    return TransmonSystem(tuple(qubits), tuple(couplers))


# ------------------------------------------------------------------------------- pulse shapes
def gaussian(t: float, duration: float, sigma: float) -> tuple[float, float]:
    """截斷且端點歸零的高斯（峰值 1）與其導數 / truncated zero-ended Gaussian (peak 1) and derivative."""
    c = 0.5 * duration
    edge = math.exp(-(c**2) / (2 * sigma**2))
    g = math.exp(-((t - c) ** 2) / (2 * sigma**2))
    norm = 1.0 - edge
    return (g - edge) / norm, -(t - c) / sigma**2 * g / norm


def ramp(t: float, duration: float, rise: float) -> float:
    """餘弦上升／下降的平台（0..1）/ cosine-ramped plateau."""
    if t <= 0.0 or t >= duration:
        return 0.0
    if rise <= 0.0:
        return 1.0
    if t < rise:
        return 0.5 * (1.0 - math.cos(math.pi * t / rise))
    if t > duration - rise:
        return 0.5 * (1.0 - math.cos(math.pi * (duration - t) / rise))
    return 1.0


@dataclass(frozen=True)
class Pulse:
    """一條 PIR 指令的時間範圍 / the time span of one PIR instruction."""

    start: float
    duration: float
    op: Mapping[str, Any]

    @property
    def end(self) -> float:
        return self.start + self.duration


def hamiltonian_at(system: TransmonSystem, t: float, pulses: Sequence[Pulse]) -> ComplexArray:
    """時刻 t 的 H（rad/s）/ H at time t."""
    h = system.h_static.copy()
    coupling: dict[tuple[int, int], float] = {}
    for c in system.couplers:
        if c[4] != 0.0:
            coupling[(c[1], c[2])] = c[4]
    for p in pulses:
        if not (p.start <= t < p.end):
            continue
        tau = t - p.start
        op = p.op
        kind = op["op"]
        if kind == "drag_pulse":
            k = system.index(op["target"])
            env, denv = gaussian(tau, p.duration, float(op["sigma_s"]))
            amp = float(op["amplitude_hz"])
            alpha = system.qubits[k].anharmonicity_hz
            om = amp * env
            om_q = -float(op["drag"]) * amp * denv / (TWO_PI * alpha)
            ph = float(op["phase_rad"])
            xi, yq = system.drive_ops(k)
            h += (
                TWO_PI
                * 0.5
                * (
                    (om * math.cos(ph) - om_q * math.sin(ph)) * xi
                    + (om * math.sin(ph) + om_q * math.cos(ph)) * yq
                )
            )
            h += TWO_PI * float(op.get("detuning_hz", 0.0)) * env * system.number[k]
        elif kind == "flux_pulse":
            k = system.index(op["target"])
            f0 = system.idle_flux(k)
            phi = f0 + (float(op["flux"]) - f0) * ramp(tau, p.duration, float(op["rise_s"]))
            h += TWO_PI * (system.frequency_hz(k, phi) - system.qubits[k].idle_hz) * system.number[k]
        elif kind == "coupler_pulse":
            _cid, i, j, g_max, g_res = system.coupler(op["target"])
            env, _ = gaussian(tau, p.duration, float(op["sigma_s"]))
            coupling[(i, j)] = g_res + float(op["amplitude"]) * g_max * env
    for (i, j), g in coupling.items():
        delta = TWO_PI * (system.frame_hz(i) - system.frame_hz(j))
        xr, xi = system.exchange_ops(i, j)
        h += TWO_PI * g * (math.cos(delta * t) * xr + math.sin(delta * t) * xi)
    return h


def _step_for(system: TransmonSystem, active: Sequence[Pulse]) -> float | None:
    exchange = any(c[4] != 0.0 for c in system.couplers) or any(p.op["op"] == "coupler_pulse" for p in active)
    if exchange:
        return EXCHANGE_STEP_S
    if any(p.op["op"] in ("drag_pulse", "flux_pulse") for p in active):
        return DRAG_STEP_S
    return None


def steps(
    system: TransmonSystem, pulses: Sequence[Pulse], t0: float, t1: float
) -> Iterator[tuple[ComplexArray, float]]:
    """[t0, t1] 的分段常數 (H, Δt)（中點取樣）/ piecewise-constant steps on [t0, t1]."""
    marks = sorted({t0, t1, *(p.start for p in pulses), *(p.end for p in pulses)})
    marks = [m for m in marks if t0 <= m <= t1]
    for a, b in itertools.pairwise(marks):
        if b - a <= 0:
            continue
        mid = 0.5 * (a + b)
        active = [p for p in pulses if p.start <= mid < p.end]
        dt_max = _step_for(system, active)
        n = 1 if dt_max is None else max(1, math.ceil((b - a) / dt_max - 1e-9))
        dt = (b - a) / n
        for k in range(n):
            yield hamiltonian_at(system, a + (k + 0.5) * dt, pulses), dt


def evolve(
    system: TransmonSystem,
    rho: ComplexArray,
    pulses: Sequence[Pulse],
    t0: float,
    t1: float,
    open_system: bool = True,
) -> ComplexArray:
    """沿 PIR 時間軸演化 ρ / evolve ρ along the PIR timeline."""
    return evolve_density(rho, steps(system, pulses, t0, t1), system.collapse() if open_system else ())


def propagator(system: TransmonSystem, pulses: Sequence[Pulse], t0: float, t1: float) -> ComplexArray:
    """封閉系統的 U（編譯器的已知模型用）/ closed-system propagator (for the compiler's known model)."""
    return evolve_unitary(steps(system, pulses, t0, t1), system.dim)


def pair_hamiltonian(
    rd: RealizedDevice,
    env: EnvironmentSample | None = None,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
) -> TransmonSystem:
    """``qcsope.physics_models`` entry point：裝置在環境樣本下的 transmon 系統模型。

    The device's transmon system model under an environment sample (the compiler and the channel
    extractor both obtain the system through this entry point). ``overrides`` are the per-run parameter
    overrides of the plug-in override channel (spec §5.5).
    """
    return build_system(rd, env, overrides)
