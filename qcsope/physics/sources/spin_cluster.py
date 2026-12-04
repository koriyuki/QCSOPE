"""量子點自旋–光子線性 cluster 源（Lindner & Rudolph 2009；spec §5.1 選配、CP14 AC-14.3）。

Quantum-dot spin–photon linear cluster source (Lindner & Rudolph 2009; spec §5.1 optional, AC-14.3).

物理過程（每個光子一輪）/ physical protocol (one round per photon)::

    自旋初始 |↑⟩ → 橫向磁場中 Larmor 進動 π/2（H = ħω_L σ_y / 2，持續 T_L / 4）
    重複 n 次 / repeat n times:
        光激發 + 發射：光學選擇定則把自旋態對應到光子的軌（|↑⟩ → rail 0，|↓⟩ → rail 1）
        Larmor 進動 π/2（角度誤差 δ ~ N(0, σ_θ²)；期間的非均勻去相位 T2*）
    以 Z 基底量測自旋，使光子與自旋解耦 / measure the spin in Z to decouple it from the photons

* L0：完美選擇定則、精確 π/2、無去相位、無損耗 → n 光子線性 cluster（至局部 Pauli 框架）。
* L1：選擇定則錯誤 ε（光子以機率 ε 落在錯誤的軌，非相干）、進動角度的高斯抖動（Gauss–Hermite 節點
  平均）、T2* 的高斯去相位 p = (1 − exp(−(t/T2*)²))/2、每個光子的收集效率 η（遺失 → 預告失敗）。
  L1: selection-rule error ε, Gaussian precession-angle jitter, Gaussian T2* dephasing during each
  precession, and a per-photon collection efficiency η (loss → herald failure).

自旋算符與進動 exp(−iHt) 是物理哈密頓量的時間演化，不是理想閘定義（不匯入 ``qcsope.gatedefs``）。
The spin operators and exp(−iHt) are Hamiltonian time evolution, not ideal gate definitions.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy.linalg import expm

__all__ = ["SpinClusterParams", "spin_cluster_state"]

ComplexArray = NDArray[np.complex128]
_SY = np.array([[0.0, -1j], [1j, 0.0]], dtype=np.complex128)
_SZ = np.array([[1.0, 0.0], [0.0, -1.0]], dtype=np.complex128)


@dataclass(frozen=True, slots=True)
class SpinClusterParams:
    """自旋 cluster 源的參數 / parameters of the spin cluster source.

    Attributes:
        n_photons: 光子數 / photons per cluster.
        larmor_period_s: Larmor 週期 T_L（π/2 進動耗時 T_L/4）/ Larmor period.
        t2_star_s: 非均勻去相位時間（inf = 無）/ inhomogeneous dephasing time.
        rotation_angle_std: 進動角度的標準差（rad）/ precession-angle std.
        branching_error: 光子落在錯誤軌的機率 / wrong-rail emission probability.
        efficiency: 每個光子的收集效率 / per-photon collection efficiency.
        fidelity: ``L0`` 或 ``L1``。
    """

    n_photons: int = 3
    larmor_period_s: float = 1e-9
    t2_star_s: float = math.inf
    rotation_angle_std: float = 0.0
    branching_error: float = 0.0
    efficiency: float = 1.0
    fidelity: str = "L1"

    def effects(self) -> tuple[str, ...]:
        if self.fidelity == "L0":
            return ()
        out = []
        if self.branching_error > 0:
            out.append("selection_rule_error")
        if self.rotation_angle_std > 0:
            out.append("spin_rotation_jitter")
        if math.isfinite(self.t2_star_s):
            out.append("spin_dephasing")
        if self.efficiency < 1:
            out.append("source_inefficiency")  # §27.H 詞彙 / controlled term
        return tuple(out)


def _apply(rho: ComplexArray, kraus: list[ComplexArray]) -> ComplexArray:
    return np.asarray(sum(k @ rho @ k.conj().T for k in kraus), dtype=np.complex128)


def _on_spin(op: ComplexArray, n_rest: int) -> ComplexArray:
    """自旋是第 0 個子系統 / the spin is subsystem 0."""
    return np.asarray(np.kron(op, np.eye(2**n_rest, dtype=np.complex128)), dtype=np.complex128)


def _precession(rho: ComplexArray, n_rest: int, p: SpinClusterParams) -> ComplexArray:
    """π/2 Larmor 進動（含角度抖動與 T2* 去相位）/ π/2 precession with jitter and dephasing."""
    ideal = p.fidelity == "L0"
    if ideal or p.rotation_angle_std <= 0:
        nodes, weights = np.array([0.0]), np.array([1.0])
    else:
        x, w = np.polynomial.hermite_e.hermegauss(7)
        nodes, weights = x * p.rotation_angle_std, w / w.sum()
    out = np.zeros_like(rho)
    for d, wt in zip(nodes, weights, strict=True):
        u = _on_spin(expm(-1j * (math.pi / 2 + float(d)) / 2 * _SY), n_rest)
        out += float(wt) * (u @ rho @ u.conj().T)
    if not ideal and math.isfinite(p.t2_star_s):
        t = p.larmor_period_s / 4.0
        pz = 0.5 * (1.0 - math.exp(-((t / p.t2_star_s) ** 2)))
        z = _on_spin(_SZ, n_rest)
        out = (1.0 - pz) * out + pz * (z @ out @ z.conj().T)
    return out


def _emit(rho: ComplexArray, n_rest: int, p: SpinClusterParams) -> ComplexArray:
    """光學選擇定則：自旋 ⊗ 光子（新光子附加在最後）/ selection rule; the new photon is appended.

    K_ok = |↑⟩⟨↑| ⊗ |0⟩ + |↓⟩⟨↓| ⊗ |1⟩（乘 √(1−ε)），K_err = 交換軌（乘 √ε）。
    """
    eps = 0.0 if p.fidelity == "L0" else p.branching_error
    d_rest = 2**n_rest
    # 作用在 (spin, rest) → (spin, rest, photon) / map (spin, rest) to (spin, rest, photon)
    k_ok = np.zeros((2 * d_rest * 2, 2 * d_rest), dtype=np.complex128)
    k_err = np.zeros_like(k_ok)
    for s in (0, 1):
        for r in range(d_rest):
            col = s * d_rest + r
            k_ok[(s * d_rest + r) * 2 + s, col] = math.sqrt(1.0 - eps)
            k_err[(s * d_rest + r) * 2 + (1 - s), col] = math.sqrt(eps)
    return _apply(rho, [k_ok, k_err] if eps > 0 else [k_ok])


def spin_cluster_state(
    p: SpinClusterParams,
) -> tuple[tuple[ComplexArray, ComplexArray], tuple[float, float], float]:
    """模擬協定 / simulate the protocol.

    Returns:
        ((ρ_photons | 自旋 = ↑, ρ_photons | 自旋 = ↓), (P(↑), P(↓)), P(全部光子被收集))；ρ 已正規化。
        ((photon states given each spin outcome), (outcome probabilities), P(all photons collected)).
    """
    if p.n_photons < 1:
        raise ValueError("n_photons must be ≥ 1 / 光子數須 ≥ 1")
    rho = np.array([[1.0, 0.0], [0.0, 0.0]], dtype=np.complex128)  # |↑⟩⟨↑|
    rho = _precession(rho, 0, p)
    for k in range(p.n_photons):
        rho = _emit(rho, k, p)
        rho = _precession(rho, k + 1, p)
    d = 2**p.n_photons
    blocks = rho.reshape(2, d, 2, d)
    states = []
    probs = []
    for s in (0, 1):
        r = blocks[s, :, s, :]
        pr = float(np.trace(r).real)
        probs.append(pr)
        states.append(np.asarray(r / pr if pr > 0 else r, dtype=np.complex128))
    eta = 1.0 if p.fidelity == "L0" else p.efficiency
    return (states[0], states[1]), (probs[0], probs[1]), eta**p.n_photons
