"""離子鏈 + 質心聲子模的系統模型與 Raman／Mølmer–Sørensen Hamiltonian（spec §5.5 ``qcsope.physics_models``）。

System model of an ion chain plus its centre-of-mass phonon mode, and the Raman / Mølmer–Sørensen
Hamiltonians (spec §5.5 ``qcsope.physics_models``).

交互作用表象（qubit 頻率與聲子頻率皆轉出）、解析邊帶的旋轉波近似 / interaction picture with
resolved-sideband RWA:

* Raman 載波（同向光束，Δk ≈ 0）：H = 2π(Ω/2)(cos φ σ_x + sin φ σ_y)。
* Mølmer–Sørensen（反向光束，紅藍邊帶失諧 ∓δ）：H = 2π(Ω/2) Σ_j σ_{φ_j}^{(j)} (B e^{−iδt} + B† e^{iδt})，
  L0（Lamb–Dicke 極限）B = η a；L1 B 取 e^{iη(a+a†)} 中 Δn = −1 的矩陣元素（Debye–Waller 修正，
  ⟨n|e^{iη(a+a†)}|n+1⟩ = iη e^{−η²/2} L_n^1(η²)/√(n+1)），使不同聲子數的閘不同步。
* 控制系統只知道它假設的模頻率 ν_c：拍頻 ±(ν_c − δ) 是實驗室設定的量，所以真實失諧是
  δ + (ν − ν_c)，ν 為裝置的實際頻率。The lab sets the beat notes ±(ν_c − δ) from the mode frequency
  ν_c it assumes, so on a device whose mode is at ν the actual detuning is δ + (ν − ν_c).
* 雷射拍頻偏移 Δ（``frequency_offset_hz``）使脈衝相位以 φ + 2πΔt 前進；L2 的光頻移 κΩ 由 Δ = κΩ 抵銷，
  只剩已知的 Z 相位。A beat-note offset Δ advances the pulse phase as φ + 2πΔt; Δ = κΩ cancels the L2
  light shift κΩ (Ozeri2007) up to a known Z phase.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.linalg import expm

from qcsope.engines.lindblad import evolve_density, evolve_unitary
from qcsope.hardware import RealizedDevice
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.models import build_component, component_params
from qcsope_trapped_ion.models import FluorescenceDetector, IonTrap, RamanLaser, TrappedIon

__all__ = ["IonSystem", "Pulse", "build_system", "chain_hamiltonian", "evolve", "propagator"]

ComplexArray = NDArray[np.complex128]
TWO_PI = 2.0 * math.pi
#: MS 閘每個時間步佔閘時間的比例 / MS steps per gate
MS_STEPS = 600


@dataclass(frozen=True)
class Pulse:
    """一條 PIR 指令的時間範圍 / the time span of one PIR instruction."""

    start: float
    duration: float
    op: Mapping[str, Any]

    @property
    def end(self) -> float:
        return self.start + self.duration


@dataclass(frozen=True)
class IonSystem:
    """裝置上的離子、阱、雷射與偵測器 / ions, trap, laser and detectors of the device."""

    ions: tuple[str, ...]
    dephasing: tuple[float, ...]
    assignment: tuple[tuple[float, float], ...]
    detectors: tuple[str | None, ...]
    cutoff: int
    phonon_p: tuple[float, ...]
    heating: float
    eta: float
    debye_waller: bool
    max_rabi_hz: float
    scattering_per_cycle: float
    scatter_on: bool
    laser: str = ""
    detect_time_s: tuple[float, ...] = ()
    #: L2 差分 AC Stark 位移 δ_AC / Ω / L2 differential AC Stark shift per Rabi frequency
    light_shift_per_rabi: float = 0.0
    #: 質心模的實際頻率 / the actual centre-of-mass mode frequency
    mode_hz: float = 0.0
    #: ion_trap 元件 id / id of the ion_trap component
    trap: str = ""

    @property
    def n(self) -> int:
        return len(self.ions)

    @property
    def dims(self) -> tuple[int, ...]:
        return (2,) * self.n + (self.cutoff,)

    @property
    def dim(self) -> int:
        return int(2**self.n * self.cutoff)

    def index(self, ion: str) -> int:
        return self.ions.index(ion)

    def _embed(self, op: ComplexArray, k: int) -> ComplexArray:
        out: ComplexArray = np.ones((1, 1), dtype=np.complex128)
        for j, d in enumerate(self.dims):
            out = np.asarray(
                np.kron(out, op if j == k else np.eye(d, dtype=np.complex128)), dtype=np.complex128
            )
        return out

    @cached_property
    def spin_ops(self) -> tuple[tuple[ComplexArray, ComplexArray, ComplexArray], ...]:
        """每個離子的 (σ_x, σ_y, σ_z)（自旋算符，用於 Hamiltonian）/ spin operators for the Hamiltonian."""
        sx = np.array([[0, 1], [1, 0]], dtype=np.complex128)
        sy = np.array([[0, -1j], [1j, 0]], dtype=np.complex128)
        sz = np.array([[1, 0], [0, -1]], dtype=np.complex128)
        return tuple((self._embed(sx, k), self._embed(sy, k), self._embed(sz, k)) for k in range(self.n))

    @cached_property
    def lowering(self) -> ComplexArray:
        d = self.cutoff
        return self._embed(
            np.diag(np.sqrt(np.arange(1, d, dtype=np.float64)), 1).astype(np.complex128), self.n
        )

    @cached_property
    def sideband(self) -> ComplexArray:
        """B：L0 為 η a；L1 為 Debye–Waller 修正的降算符 / the motional lowering operator in H_MS."""
        d = self.cutoff
        if not self.debye_waller:
            return self.eta * self.lowering
        big = d + 8
        a = np.diag(np.sqrt(np.arange(1, big, dtype=np.float64)), 1).astype(np.complex128)
        disp = expm(1j * self.eta * (a + a.conj().T))
        b = np.zeros((d, d), dtype=np.complex128)
        for m in range(d - 1):
            b[m, m + 1] = -1j * disp[m, m + 1]
        return self._embed(b, self.n)

    def base_collapse(self) -> list[ComplexArray]:
        out: list[ComplexArray] = []
        for k, g in enumerate(self.dephasing):
            if g > 0:
                out.append(math.sqrt(0.5 * g) * self.spin_ops[k][2])
        if self.heating > 0:
            out.append(math.sqrt(self.heating) * self.lowering)
            out.append(math.sqrt(self.heating) * self.lowering.conj().T)
        return out

    def scatter_collapse(self, k: int, rabi_hz: float) -> list[ComplexArray]:
        """脈衝期間的自發 Raman 散射（σ± 各半）/ spontaneous Raman scattering during a pulse."""
        if not self.scatter_on or self.scattering_per_cycle <= 0:
            return []
        g = self.scattering_per_cycle * abs(rabi_hz)
        sx, sy, _ = self.spin_ops[k]
        sp, sm = 0.5 * (sx + 1j * sy), 0.5 * (sx - 1j * sy)
        return [math.sqrt(0.5 * g) * sp, math.sqrt(0.5 * g) * sm]

    def initial_state(self) -> ComplexArray:
        spins = np.zeros((2**self.n, 2**self.n), dtype=np.complex128)
        spins[0, 0] = 1.0
        return np.asarray(
            np.kron(spins, np.diag(np.asarray(self.phonon_p, dtype=np.complex128))), dtype=np.complex128
        )


def _connected_from(rd: RealizedDevice, port: str) -> list[str]:
    return [c.dst.split(".", 1)[0] for c in rd.device.connections if c.src == port]


def _connected_to(rd: RealizedDevice, port: str) -> list[str]:
    return [c.src.split(".", 1)[0] for c in rd.device.connections if c.dst == port]


def build_system(
    rd: RealizedDevice,
    env: EnvironmentSample | None = None,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
) -> IonSystem:
    """由裝置與環境樣本建立系統模型 / build the system model from a device and an environment sample.

    ``env`` 為 None 時用裝置環境的名義值 / ``env`` None means the device environment's nominal values.
    """
    if env is None:
        env = EnvironmentModel.from_device(rd).nominal()
    comps = rd.device.components
    ions = [cid for cid, c in comps.items() if c.type == "trapped_ion"]
    traps = [cid for cid, c in comps.items() if c.type == "ion_trap"]
    if not ions or len(traps) != 1:
        raise ValueError("an ion device needs ions and exactly one ion_trap / 需要離子與一個 ion_trap")
    trap = build_component(rd, traps[0])
    assert isinstance(trap, IonTrap)
    tp = component_params(rd, traps[0], overrides=overrides)
    lasers = sorted(
        {src for i in ions for src in _connected_to(rd, f"{i}.beam") if comps[src].type == "raman_laser"}
    )
    if not lasers:
        raise ValueError("no raman_laser drives the ions / 沒有 Raman 雷射")
    laser = build_component(rd, lasers[0])
    assert isinstance(laser, RamanLaser)
    lp = component_params(rd, lasers[0], overrides=overrides)
    deph: list[float] = []
    assign: list[tuple[float, float]] = []
    dets: list[str | None] = []
    tdet: list[float] = []
    mass = 0.0
    for i in ions:
        ion = build_component(rd, i)
        assert isinstance(ion, TrappedIon)
        ip = component_params(rd, i, overrides=overrides)
        mass = ion.mass_kg()
        deph.append(ion.dephasing_rate(ip))
        det = [
            d for d in _connected_from(rd, f"{i}.fluorescence") if comps[d].type == "fluorescence_detector"
        ]
        if det:
            dm = build_component(rd, det[0])
            assert isinstance(dm, FluorescenceDetector)
            rate = float(ip["scattering_rate"].value_si) if "scattering_rate" in ip else 1e7
            dp = component_params(rd, det[0], overrides=overrides)
            assign.append(dm.assignment(dp, rate))
            dets.append(det[0])
            tdet.append(float(dp["detection_time"].value_si))
        else:
            assign.append((0.0, 0.0))
            dets.append(None)
            tdet.append(0.0)
    mode_hz = float(tp["axial_frequency"].value_si)
    return IonSystem(
        tuple(ions),
        tuple(deph),
        tuple(assign),
        tuple(dets),
        trap.cutoff(tp),
        tuple(float(x) for x in trap.thermal_state(tp)),
        trap.heating_rate(tp, env),
        laser.eta(lp, mass, mode_hz, len(ions)),
        laser.fidelity != "L0",
        float(lp["max_rabi_frequency"].value_si),
        float(lp["scattering_per_rabi_cycle"].value_si) if "scattering_per_rabi_cycle" in lp else 0.0,
        laser.fidelity != "L0",
        lasers[0],
        tuple(tdet),
        laser.light_shift_ratio(lp),
        mode_hz,
        traps[0],
    )


def _offset_hz(p: Pulse) -> float:
    return float(p.op.get("frequency_offset_hz", 0.0))


def _targets(p: Pulse) -> list[str]:
    return [str(p.op["target"])] if p.op["op"] == "raman_pulse" else [str(i) for i in p.op["targets"]]


def hamiltonian_at(system: IonSystem, t: float, pulses: Sequence[Pulse], t_ref: float) -> ComplexArray:
    """時刻 t 的 H（rad/s），在從 ``t_ref`` 起隨各脈衝拍頻偏移 Δ 旋轉的自旋框架中 / H at time t, in the spin
    frame that follows every active pulse's beat-note offset Δ from ``t_ref`` on.

    在此框架中脈衝相位固定，位移剩下 κΩ − Δ；框架本身的旋轉見 :func:`_offset_rotation` / the pulse phase
    is constant there and the shift is κΩ − Δ; :func:`_offset_rotation` is the frame's own rotation.
    """
    h = np.zeros((system.dim, system.dim), dtype=np.complex128)
    for p in pulses:
        if not (p.start <= t < p.end):
            continue
        op = p.op
        om = float(op["rabi_frequency_hz"])
        shift = system.light_shift_per_rabi * om - _offset_hz(p)
        advance = TWO_PI * _offset_hz(p) * (t_ref - p.start)
        if shift:
            for i in _targets(p):
                h += TWO_PI * 0.5 * shift * system.spin_ops[system.index(i)][2]
        if op["op"] == "raman_pulse":
            ph = float(op["phase_rad"]) + advance
            sx, sy, _ = system.spin_ops[system.index(str(op["target"]))]
            h += TWO_PI * 0.5 * om * (math.cos(ph) * sx + math.sin(ph) * sy)
        elif op["op"] == "ms_gate":
            # 模頻率與控制系統假設的差，以絕對時間累積相位 / the mode's offset from the assumed frequency
            # accumulates phase on the absolute clock
            dnu = system.mode_hz - float(op.get("mode_frequency_hz", system.mode_hz))
            arg = TWO_PI * (float(op["detuning_hz"]) * (t - p.start) + dnu * t)
            s_phi = np.zeros((system.dim, system.dim), dtype=np.complex128)
            for i, ph0 in zip(op["targets"], op["phases_rad"], strict=True):
                sx, sy, _ = system.spin_ops[system.index(str(i))]
                ph = float(ph0) + advance
                s_phi += math.cos(ph) * sx + math.sin(ph) * sy
            b = system.sideband
            motion = b * np.exp(-1j * arg) + b.conj().T * np.exp(1j * arg)
            h += TWO_PI * 0.5 * om * (s_phi @ motion)
    return h


def _offset_rotation(system: IonSystem, active: Sequence[Pulse], dur: float) -> NDArray[np.complex128] | None:
    """:func:`hamiltonian_at` 的框架在 ``dur`` 內的旋轉 Π exp(−iπΔ·dur·σ_z)（對角線）；沒有偏移時為 None。
    Lindblad 算符 σ_z、σ_± 在此旋轉下不變，所以對開放系統也精確。

    The diagonal of the rotation Π exp(−iπΔ·dur·σ_z) of :func:`hamiltonian_at`'s frame over ``dur`` (None
    without offsets). The σ_z and σ_± jump operators are covariant under it, so it is exact for the open
    system too.
    """
    angle = np.zeros(system.dim)
    for p in active:
        if _offset_hz(p):
            for i in _targets(p):
                angle += math.pi * _offset_hz(p) * dur * np.real(np.diag(system.spin_ops[system.index(i)][2]))
    return np.asarray(np.exp(-1j * angle), dtype=np.complex128) if np.any(angle) else None


def _collapse_for(system: IonSystem, active: Sequence[Pulse]) -> list[ComplexArray]:
    out = system.base_collapse()
    for p in active:
        for i in _targets(p):
            out.extend(system.scatter_collapse(system.index(i), float(p.op["rabi_frequency_hz"])))
    return out


def intervals(pulses: Sequence[Pulse], t0: float, t1: float) -> Iterator[tuple[float, float, list[Pulse]]]:
    marks = sorted({t0, t1, *(p.start for p in pulses), *(p.end for p in pulses)})
    marks = [m for m in marks if t0 <= m <= t1]
    for a, b in itertools.pairwise(marks):
        if b > a:
            mid = 0.5 * (a + b)
            yield a, b, [p for p in pulses if p.start <= mid < p.end]


def _steps(
    system: IonSystem, a: float, b: float, active: Sequence[Pulse]
) -> Iterator[tuple[ComplexArray, float]]:
    ms = [p for p in active if p.op["op"] == "ms_gate"]
    n = max((math.ceil(MS_STEPS * (b - a) / p.duration) for p in ms), default=1)
    dt = (b - a) / n
    for k in range(n):
        yield hamiltonian_at(system, a + (k + 0.5) * dt, active, a), dt


def evolve(
    system: IonSystem, rho: ComplexArray, pulses: Sequence[Pulse], t0: float, t1: float
) -> ComplexArray:
    """沿 PIR 時間軸演化 ρ（Lindblad 算符依當時的脈衝）/ evolve ρ along the PIR timeline."""
    out = rho
    for a, b, active in intervals(pulses, t0, t1):
        out = evolve_density(out, _steps(system, a, b, active), _collapse_for(system, active))
        rot = _offset_rotation(system, active, b - a)
        if rot is not None:
            out = rot[:, None] * out * rot.conj()[None, :]
    return out


def propagator(system: IonSystem, pulses: Sequence[Pulse], t0: float, t1: float) -> ComplexArray:
    """封閉系統的 U（編譯器的已知模型用）/ closed-system propagator (compiler's known model)."""
    u = np.eye(system.dim, dtype=np.complex128)
    for a, b, active in intervals(pulses, t0, t1):
        u = evolve_unitary(_steps(system, a, b, active), system.dim) @ u
        rot = _offset_rotation(system, active, b - a)
        if rot is not None:
            u = rot[:, None] * u
    return u


def chain_hamiltonian(
    rd: RealizedDevice,
    env: EnvironmentSample | None = None,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
) -> IonSystem:
    """``qcsope.physics_models`` entry point：裝置在環境樣本下的離子鏈系統模型。

    The device's ion-chain system model under an environment sample (the compiler and the channel
    extractor both obtain the system through this entry point). ``overrides`` are the per-run parameter
    overrides of the plug-in override channel (spec §5.5).
    """
    return build_system(rd, env, overrides)
