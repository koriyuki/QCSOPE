"""T0 一次量子化光子引擎：相同光子、永久式、Sz.-Nagy 損耗（spec §8.1）。

T0 first-quantized photon engine: identical photons, permanents, Sz.-Nagy loss (spec §8.1).

每個光子以「輸入模式上的振幅向量」表示；n 個光子的態 ∝ Π_k a†(v_k)|0⟩。有損 S 以 §7.9 擴張為
么正 U，環境模式在輸出時 trace out。輸出佔據 t 的振幅為 perm(W[t]) / √(Π t_j! · perm(V†V))。
Each photon is an amplitude vector over input modes; n photons form Π_k a†(v_k)|0⟩. The lossy S is
dilated to a unitary U (§7.9) and environment modes are traced out at the output.

部分可區分性（CP5）：光子的內部態（頻率／時間波包）以 Gram 矩陣 G_ij = ⟨ξ_i|ξ_j⟩ 給出。
G = A†A（特徵分解，即 Gram–Schmidt）得到 K_eff 個正交內部模式，光子 j 的內部座標為 A[:, j]；
擴展模式數 = m × K_eff，光子 = v_j ⊗ c_j，么正 = U ⊗ I_K。偵測時對內部模式求和（探測器不解析）。
Partial distinguishability (CP5): the photons' internal states enter as the Gram matrix
G_ij = ⟨ξ_i|ξ_j⟩. G = A†A (eigendecomposition, i.e. Gram–Schmidt) gives K_eff orthonormal
internal modes; photon j is v_j ⊗ A[:, j] on m × K_eff modes, the unitary is U ⊗ I_K, and
detection sums over the internal modes.

混合內部態（例如去相位）以「正交雜質」模型處理：光子以機率 x 處於給定波包、以 1 − x 處於與
所有其他光子正交的私有模式，使 |⟨ξ_a|ξ_b⟩|² 的有效值為 x_a x_b |G_ab|²（Sparrow 2018、
Shchesnovich 2015）。見 :func:`distinguishability_branches`。
Mixed internal states (e.g. dephasing) use the orthogonal-impurity model: with probability x a
photon is in its wavepacket, otherwise in a private mode orthogonal to every other photon.

無損（S 為么正）時不做擴張，只列舉 m 個輸出模式。
A lossless (unitary) S skips the dilation and enumerates only the m output modes.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from qcsope.errors import SimulationError
from qcsope.kernels import kernel
from qcsope.physics.base import DetectorPOVM
from qcsope.physics.linear import dilate
from qcsope.results.events import CAUSE_DARK, CAUSE_MULTI, CAUSE_PHOTON, EventBatch

__all__ = [
    "DensityMatrixFock",
    "FockEngine",
    "LinearOpticalNetwork",
    "MixedInput",
    "PhotonInput",
    "distinguishability_branches",
    "internal_coordinates",
    "occupation_inputs",
]

ComplexArray = NDArray[np.complex128]
#: 一次計算的輸出數（限制記憶體）/ outputs computed at a time, which bounds the memory
_CHUNK = 8192


def output_occupations(n_modes: int, n: int) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """n 個光子在 ``n_modes`` 個模式的所有輸出：每個光子所在的模式 int64[T, n]，與佔據數 int64[T, n_modes]。
    Every output of n photons on ``n_modes`` modes: the mode of each photon and the occupations."""
    count = math.comb(n_modes + n - 1, n)
    photons = itertools.combinations_with_replacement(range(n_modes), n)
    rows = np.fromiter(itertools.chain.from_iterable(photons), np.int64, count * n).reshape(count, n)
    at = np.arange(count)[:, None] * n_modes + rows
    occ: NDArray[np.int64] = np.bincount(at.reshape(-1), minlength=count * n_modes).reshape(count, n_modes)
    return rows, occ


def factorial_weights(counts: NDArray[np.int64]) -> NDArray[np.float64]:
    """Π_r t_r!（逐列）/ product of factorials per row."""
    fac = np.array([math.factorial(k) for k in range(int(np.max(counts, initial=0)) + 1)], dtype=np.float64)
    out: NDArray[np.float64] = np.prod(fac[counts], axis=-1)
    return out


@dataclass(frozen=True, slots=True)
class LinearOpticalNetwork:
    """有損線性光路 / lossy linear optical network.

    Attributes:
        S: complex128[m_out, m_in]，σ_max ≤ 1。
        modes_in / modes_out: 模式標籤 / mode labels.
        delays_s: 每個輸出模式的群延遲 / group delay per output mode.
        input_delays_s: 每個輸入模式到輸出的平均群延遲（|S|² 加權）/ mean group delay from each input
            mode to the outputs (|S|²-weighted); 決定不同光源光子到達干涉點的時間差 / sets the
            arrival-time difference of photons from different sources.
        internal_phase: complex128[m_in, K] 或 None：輸入模式 c 在干涉前對內部基底 k 累積的光譜相位
            e^{iφ_c(ω_k)}（例如延遲 τ_c 給 e^{iω_k τ_c}），只作用於帶有明確內部態的光子
            （:class:`PhotonInput`）/ spectral phase e^{iφ_c(ω_k)} that input mode c picks up before
            the interference (a delay τ_c gives e^{iω_k τ_c}); acts on photons with explicit
            internal states only. 輸出端的相位與光子計數對易、不影響統計，所以放在輸入端 /
            an output-side phase commutes with photon counting, hence the input side.
        spectral: complex128[K, m_out, m_in] 或 None：內部基底為頻率格點 ω_k 時，每個頻率的轉換矩陣
            S(ω_k)（由 :meth:`NetworkBuilder.spectral_network` 在每個波長重新推導元件作用；含路徑相依
            的群延遲、GVD 與波片延遲色散，spec §7.2、§7.8、§8.1）。給定時 ``S`` 是中心頻率的矩陣，
            光子須帶同一格點上的明確內部態 / per-frequency transfer matrices S(ω_k) when the internal
            basis is a frequency grid (each component re-derived at every wavelength by
            :meth:`NetworkBuilder.spectral_network`: path-dependent group delay, GVD and waveplate
            retardance dispersion). ``S`` is then the centre-frequency matrix and photons must carry
            explicit internal states on the same grid.
    """

    S: ComplexArray
    modes_in: tuple[str, ...]
    modes_out: tuple[str, ...]
    delays_s: NDArray[np.float64] = field(default_factory=lambda: np.zeros(0))
    input_delays_s: NDArray[np.float64] = field(default_factory=lambda: np.zeros(0))
    internal_phase: ComplexArray | None = None
    spectral: ComplexArray | None = None

    def __post_init__(self) -> None:
        if self.S.shape != (len(self.modes_out), len(self.modes_in)):
            raise ValueError("S shape does not match mode labels / S 形狀與模式標籤不符")
        if self.spectral is not None:
            sp = np.asarray(self.spectral)
            if sp.ndim != 3 or sp.shape[1:] != self.S.shape:
                raise ValueError("spectral must be [K, m_out, m_in] / spectral 形狀須為 [K, m_out, m_in]")
            if self.internal_phase is not None:
                raise ValueError(
                    "give either spectral or internal_phase / spectral 與 internal_phase 只能擇一"
                )
        if self.internal_phase is not None:
            ph = np.asarray(self.internal_phase)
            if ph.ndim != 2 or ph.shape[0] != len(self.modes_in):
                raise ValueError("internal_phase must be [m_in, K] / internal_phase 形狀須為 [m_in, K]")
            if not np.allclose(np.abs(ph), 1.0, atol=1e-12):
                raise ValueError("internal_phase entries must be unit-modulus / internal_phase 須為單位模")


@dataclass(frozen=True, slots=True)
class PhotonInput:
    """一個光子：空間模式、K 維離散基底上的內部態（已正規化）與發射時間（spec §8.1）。
    One photon: spatial mode, internal state on a K-dimensional discrete basis (normalized) and
    emission time (spec §8.1).

    內部基底由呼叫者固定（例如頻率格點 ω_k）；發射時間造成的可區分性須已包含在 ``internal``
    中（時間位移 t 在頻率基底上是 e^{−iω_k t}）。``t_emit_s`` 只用於 :meth:`FockEngine.sample`
    的點擊時間。
    The caller fixes the internal basis (e.g. a frequency grid ω_k); distinguishability from the
    emission time must already be in ``internal`` (a shift t is e^{−iω_k t} on a frequency basis).
    ``t_emit_s`` only sets click times in :meth:`FockEngine.sample`.
    """

    spatial_mode: int
    internal: ComplexArray
    t_emit_s: float = 0.0

    def __post_init__(self) -> None:
        v = np.asarray(self.internal)
        if v.ndim != 1 or v.size == 0:
            raise ValueError("internal must be a 1-D vector / internal 須為一維向量")
        if abs(float(np.vdot(v, v).real) - 1.0) > 1e-9:
            raise ValueError("internal state must be normalized / 內部態須已正規化")
        if self.spatial_mode < 0:
            raise ValueError("spatial_mode must be ≥ 0 / spatial_mode 須 ≥ 0")


@dataclass(frozen=True, slots=True)
class MixedInput:
    """一個輸入組態：權重、光子（輸入模式上的振幅向量）與內部態。
    One input configuration: a weight, its photons (amplitude vectors over input modes) and their
    internal states.

    內部態有兩種給法 / two ways to give the internal states:
    ``gram``：Gram 矩陣 ⟨ξ_i|ξ_j⟩（None 且 ``internal`` 也是 None = 全部相同）/ the Gram matrix;
    ``internal``：complex128[K, n]，第 j 欄為光子 j 在共同正交基底上的內部態；此時會套用
    ``LinearOpticalNetwork.internal_phase``，且 :meth:`FockEngine.conditional_state` 可以混合不同
    組態 / column j is photon j's internal state on a shared orthonormal basis; the network's
    ``internal_phase`` applies and configurations can be mixed in ``conditional_state``.

    求輸出分布時 ``weight`` 可以為負：交換重疊 E < 0 的光子對是「可區分」與「相同」以 1 − E 與 E 為權重的組合，
    總和仍是合法的機率分布 / for an output distribution ``weight`` may be negative: a pair whose exchange
    overlap E is negative is the combination of "distinguishable" and "identical" with weights 1 − E and E,
    which still sums to a probability distribution.
    """

    weight: float
    photons: tuple[ComplexArray, ...]
    gram: ComplexArray | None = None
    internal: ComplexArray | None = None
    t_emit_s: tuple[float, ...] = ()

    def __post_init__(self) -> None:
        # E ∈ [−1, 1] 與 1 − E；負權重組合是否合法由 finish_mixture 檢查 / E in [-1, 1] and 1 - E;
        # finish_mixture checks that a combination with negative weights is a distribution
        if not -1.0 - 1e-9 <= self.weight <= 2.0 + 1e-9:
            raise ValueError(
                f"組態權重必須在 [-1, 2]：{self.weight!r} / a configuration's weight must be in [-1, 2]"
            )
        if self.internal is not None:
            if self.gram is not None:
                raise ValueError("give gram or internal, not both / gram 與 internal 只能擇一")
            if np.asarray(self.internal).shape[1:] != (len(self.photons),):
                raise ValueError("internal must be [K, n_photons] / internal 形狀須為 [K, n]")

    @classmethod
    def from_photons(cls, weight: float, photons: Sequence[PhotonInput], m_in: int) -> MixedInput:
        """由 :class:`PhotonInput` 建立（空間模式 → 單位向量）/ build from ``PhotonInput``s."""
        ks = {np.asarray(p.internal).size for p in photons}
        if len(ks) > 1:
            raise ValueError("photons must share one internal basis / 光子須共用同一內部基底")
        vecs = []
        for p in photons:
            if p.spatial_mode >= m_in:
                raise ValueError(f"spatial_mode {p.spatial_mode} ≥ m_in={m_in}")
            e = np.zeros(m_in, dtype=np.complex128)
            e[p.spatial_mode] = 1.0
            vecs.append(e)
        internal = (
            np.stack([np.asarray(p.internal, dtype=np.complex128) for p in photons], axis=1)
            if photons
            else None
        )
        return cls(weight, tuple(vecs), None, internal, tuple(float(p.t_emit_s) for p in photons))


@dataclass(frozen=True, slots=True)
class DensityMatrixFock:
    """輸出模式 × 內部模式上的 Fock 密度矩陣（spec §8.1 ``conditional_state``）。
    Fock density matrix over output modes × internal modes.

    Attributes:
        modes: 輸出模式標籤 / output mode labels.
        n_internal: 內部模式數 K_eff（1 = 不可區分的單一內部模式）/ number of internal modes.
        basis: 每個基底態在 (模式 r, 內部 k) 上的佔據數，索引 r·K + k / occupations, index r·K + k.
        rho: complex128[len(basis), len(basis)]，trace = 1。
        internal_basis: complex128[K, K_eff]：明確內部態時，內部模式 k 在呼叫者基底上的向量；
            None = 只給 Gram 矩陣或光子全相同 / with explicit internal states, column k is internal
            mode k on the caller's basis; None for Gram-only or identical photons.
    """

    modes: tuple[str, ...]
    n_internal: int
    basis: tuple[tuple[int, ...], ...]
    rho: ComplexArray
    internal_basis: ComplexArray | None = None

    def spatial_populations(self) -> dict[tuple[int, ...], float]:
        """對內部模式求和的空間佔據機率（探測器看到的）/ spatial occupation probabilities."""
        out: dict[tuple[int, ...], float] = {}
        diag = np.real(np.diag(self.rho))
        for occ, p in zip(self.basis, diag, strict=True):
            key = tuple(int(x) for x in np.asarray(occ).reshape(len(self.modes), self.n_internal).sum(axis=1))
            out[key] = out.get(key, 0.0) + float(p)
        return out


def check_mixture(inputs: Sequence[MixedInput]) -> None:
    """組態權重是機率：總和不得超過 1（不足的部分是截斷權重）/ configuration weights are probabilities: they
    sum to at most 1 (the rest is truncated weight)."""
    total = math.fsum(inp.weight for inp in inputs)
    if total > 1.0 + 1e-6:
        raise ValueError(f"組態權重總和 {total:.6g} > 1 / the configuration weights sum to {total:.6g} > 1")


def finish_mixture(total: dict[tuple[int, ...], float]) -> dict[tuple[int, ...], float]:
    """加權和的捨入誤差設為 0；真正的負機率代表輸入不是任何物理狀態 / rounding left by a cancellation is set
    to 0; a truly negative probability means that the inputs describe no physical state."""
    low = min(total.values(), default=0.0)
    if low < -1e-9:
        raise ValueError(
            f"組態權重給出負機率 {low:.3g} / the configuration weights give a negative probability {low:.3g}"
        )
    return {occ: max(p, 0.0) for occ, p in total.items()}


#: Gram 矩陣檢查的數值容差（重疊積分的數值誤差）/ tolerance of the Gram-matrix checks (quadrature errors)
_GRAM_TOL = 1e-8


def internal_coordinates(gram: ComplexArray, tol: float = 1e-12) -> ComplexArray:
    """G = A†A 的 A（K_eff × n）：正交化後的內部座標 / internal coordinates after orthonormalization.

    Raises:
        ValueError: ``gram`` 不是任何光子內部態的重疊矩陣（須為 Hermitian、對角為 1、半正定）/ ``gram`` is
            not the overlap matrix of any photon states (it must be Hermitian, unit-diagonal and PSD).
    """
    g = np.asarray(gram, dtype=np.complex128)
    if g.ndim != 2 or g.shape[0] != g.shape[1] or not np.isfinite(g).all():
        raise ValueError(
            f"Gram 矩陣必須是有限的方陣，形狀為 {g.shape} / the Gram matrix must be finite and square"
        )
    if np.any(np.abs(g - g.conj().T) > _GRAM_TOL) or np.any(np.abs(np.diag(g) - 1.0) > _GRAM_TOL):
        raise ValueError(
            "Gram 矩陣 ⟨ξ_i|ξ_j⟩ 必須是 Hermitian 且對角為 1 / the Gram matrix ⟨ξ_i|ξ_j⟩ must be Hermitian with a "
            "unit diagonal"
        )
    g = 0.5 * (g + g.conj().T)
    lam, q = np.linalg.eigh(g)
    if np.any(lam < -_GRAM_TOL):
        low = float(np.min(lam))
        raise ValueError(
            f"Gram 矩陣不是半正定（特徵值 {low:.4g}）：沒有光子態有這些重疊 / the Gram matrix is not positive "
            f"semidefinite (eigenvalue {low:.4g}): no photon states have these overlaps"
        )
    lam_max = float(np.max(lam))
    keep = lam > tol * max(lam_max, 1.0)
    a: ComplexArray = (np.sqrt(lam[keep])[:, None] * q[:, keep].conj().T).astype(np.complex128)
    return a


def distinguishability_branches(inp: MixedInput, purities: Sequence[float]) -> list[MixedInput]:
    """正交雜質模型：每個光子以機率 x_j 處於其波包、1 − x_j 處於私有正交模式。
    Orthogonal-impurity model: photon j is in its wavepacket with probability x_j, otherwise in a
    private mode orthogonal to all other photons. Returns 2^(#impure) weighted configurations."""
    n = len(inp.photons)
    base = (
        np.ones((n, n), dtype=np.complex128)
        if inp.gram is None
        else np.asarray(inp.gram, dtype=np.complex128)
    )
    impure = [j for j in range(n) if purities[j] < 1.0]
    out: list[MixedInput] = []
    for mask in itertools.product((True, False), repeat=len(impure)):
        w = inp.weight
        g = base.copy()
        for j, good in zip(impure, mask, strict=True):
            if good:
                w *= purities[j]
            else:
                w *= 1.0 - purities[j]
                g[j, :] = 0.0
                g[:, j] = 0.0
                g[j, j] = 1.0
        if w > 0.0:
            out.append(MixedInput(w, inp.photons, g))
    return out


class FockEngine:
    """T0 引擎（spec §8.1）/ T0 engine (spec §8.1).

    Args:
        max_photons: 每個組態的光子上限 / photon cap per configuration.
        max_modes: 擴展模式數上限 m_spatial × K_eff（SIM-E001）/ cap on m_spatial × K_eff.
        w_min: 低於此權重的輸入組態被截斷並回報 / configurations below this weight are truncated.
    """

    def __init__(self, max_photons: int = 8, max_modes: int = 64, w_min: float = 1e-7) -> None:
        self.max_photons = max_photons
        self.max_modes = max_modes
        self.w_min = w_min

    def output_distribution(
        self,
        net: LinearOpticalNetwork,
        inputs: Sequence[MixedInput] | Sequence[ComplexArray],
        gram: ComplexArray | None = None,
        internal: ComplexArray | None = None,
    ) -> dict[tuple[int, ...], float]:
        """系統輸出佔據分布（遺失的光子已 trace out，內部模式已求和）；spec §8.1 的簽章。
        System output occupation distribution (lost photons traced out, internal modes summed); the
        spec §8.1 signature.

        Args:
            net: 光路 / network.
            inputs: ``Sequence[MixedInput]``（加權組態的混合，spec §8.1；權重低於 ``w_min`` 的組態
                截斷，機率總和 = 1 − 截斷權重），或每個光子在輸入模式上的振幅向量（單一純組態）/
                weighted configurations (configurations below ``w_min`` are truncated, so the
                probabilities sum to 1 − the truncated weight), or each photon's amplitude vector
                (one pure configuration).
            gram: 內部態 Gram 矩陣 ⟨ξ_i|ξ_j⟩；None = 全部相同（只用於振幅向量輸入）/ internal Gram
                matrix (amplitude-vector input only).
            internal: complex128[K, n] 明確內部態（與 ``gram`` 擇一）/ explicit internal states.
        """
        items = list(inputs)
        if items and all(isinstance(x, MixedInput) for x in items):
            if gram is not None or internal is not None:
                raise ValueError("MixedInput carries its own internal states / MixedInput 自帶內部態")
            mixed = [x for x in items if isinstance(x, MixedInput)]
            dist, _ = self.mixed_output_distribution(net, mixed)
            return dist
        if any(isinstance(x, MixedInput) for x in items):
            raise ValueError("do not mix MixedInput and amplitude vectors / 不可混用 MixedInput 與振幅向量")
        photons = [np.asarray(x, dtype=np.complex128) for x in items if not isinstance(x, MixedInput)]
        return self._configuration_output(net, photons, gram, internal)

    def _configuration_output(
        self,
        net: LinearOpticalNetwork,
        photons: Sequence[ComplexArray],
        gram: ComplexArray | None = None,
        internal: ComplexArray | None = None,
    ) -> dict[tuple[int, ...], float]:
        """單一純組態的輸出分布 / the output distribution of one pure configuration."""
        n = len(photons)
        m_out = net.S.shape[0]
        if n == 0:
            return {(0,) * m_out: 1.0}
        # 上限對整個光路檢查，分塊之前（SPEC-ENG-011：分塊不可繞過 SIM-E001）/ limits are checked on
        # the whole network before splitting (SPEC-ENG-011: blocks never bypass SIM-E001)
        self._check_limits(net, photons, gram, internal)
        blocks = _blocks(net.S if net.spectral is None else np.abs(net.spectral).max(axis=0), photons)
        if len(blocks) > 1:
            return self._product(net, photons, gram, internal, blocks)
        counts, amps, n_rows, k = self._pure_output(net, photons, gram, internal)
        spatial = counts.reshape(len(amps), n_rows, k).sum(axis=2)[:, :m_out]
        out: dict[tuple[int, ...], float] = {}
        for row, a in zip(spatial, amps, strict=True):
            p = abs(a) ** 2
            if p < 1e-300:
                continue
            key = tuple(int(x) for x in row)
            out[key] = out.get(key, 0.0) + p
        return out

    def _check_limits(
        self,
        net: LinearOpticalNetwork,
        photons: Sequence[ComplexArray],
        gram: ComplexArray | None,
        internal: ComplexArray | None,
        basis: ComplexArray | None = None,
    ) -> tuple[ComplexArray, int]:
        """§8.1 的 ``max_photons``／``max_modes`` 上限（SIM-E001）/ the §8.1 limits.

        Returns:
            (擴張輸入向量, 內部模式數 K) / extended input vectors and K.
        """
        n = len(photons)
        m_out, m_in = net.S.shape
        if n > self.max_photons:
            raise SimulationError(
                "SIM-E001",
                f"{n} 個光子超過 T0 上限 max_photons={self.max_photons}",
                f"{n} photons exceed the T0 limit max_photons={self.max_photons}",
                "提高 max_photons 或降低光源多光子機率",
                "raise max_photons or lower the source multi-photon probability",
            )
        if net.spectral is not None:
            q = _internal_span(net, [(photons, _require_internal(internal))]) if basis is None else basis
            vx, k = np.zeros((0, n), dtype=np.complex128), int(q.shape[1])
        else:
            vx, k = _extended_inputs(net, photons, gram, internal, basis)
        modes = max(m_in, m_out) * k
        if modes > self.max_modes:
            raise SimulationError(
                "SIM-E001",
                f"{max(m_in, m_out)} 個空間模式 × {k} 個內部模式 = {modes} 超過 T0 上限 max_modes={self.max_modes}",
                f"{max(m_in, m_out)} spatial × {k} internal = {modes} modes exceed the T0 limit "
                f"max_modes={self.max_modes}",
                "提高 max_modes、縮小內部基底或拆分光路",
                "raise max_modes, shrink the internal basis or split the network",
            )
        return vx, k

    def _pure_output(
        self,
        net: LinearOpticalNetwork,
        photons: Sequence[ComplexArray],
        gram: ComplexArray | None,
        internal: ComplexArray | None,
        basis: ComplexArray | None = None,
    ) -> tuple[NDArray[np.int64], ComplexArray, int, int]:
        """擴張後全部模式（系統 + 環境）× 內部模式上的純態輸出。
        Pure output state on all dilated modes (system + environment) × internal modes.

        Returns:
            (佔據 int64[N, n_rows·K]、正規化振幅 complex[N]、n_rows、K) / occupations (index r·K + k),
            normalized amplitudes, number of dilated rows and K.
        """
        n = len(photons)
        m_out, m_in = net.S.shape
        vx, k = self._check_limits(net, photons, gram, internal, basis)
        fock_in: NDArray[np.int64] | None = None
        if net.spectral is not None:
            xi = _require_internal(internal)
            q = _internal_span(net, [(photons, xi)]) if basis is None else basis
            w, n_rows, norm = _spectral_outputs(net, photons, xi, q)
        else:
            norm = kernel("permanent_glynn")(vx.conj().T @ vx).real
            lossless = m_out == m_in and np.allclose(net.S.conj().T @ net.S, np.eye(m_in), atol=1e-12)
            u = net.S if lossless else dilate(net.S)
            n_rows = u.shape[0]
            # (U ⊗ I_K) 作用於擴展光子向量 / (U ⊗ I_K) on the extended photon vectors
            w = np.einsum("rc,ckj->rkj", u[:, :m_in], vx.reshape(m_in, k, n)).reshape(n_rows * k, n)
            fock_in = _fock_occupation(vx, m_in) if k == 1 else None
        if norm <= 0.0:
            raise ValueError("photon state has zero norm / 光子態範數為 0")
        rows, occ = output_occupations(n_rows * k, n)
        if fock_in is not None:
            # 純 Fock 輸入（每顆光子恰在一個輸入模式）：fock_amplitudes kernel / pure Fock input
            # (every photon exactly in one input mode): the fock_amplitudes kernel
            u_full = np.zeros((n_rows, n_rows), dtype=np.complex128)
            u_full[:, :m_in] = u[:, :m_in]
            s_full = np.zeros(n_rows, dtype=np.int64)
            s_full[:m_in] = fock_in
            amp = np.asarray(kernel("fock_amplitudes")(u_full, s_full, occ), dtype=np.complex128)
        else:
            perm = kernel("permanent_glynn_batch")
            parts = np.array_split(rows, len(rows) // _CHUNK + 1)
            amp = np.concatenate([perm(w[x]) for x in parts]) / np.sqrt(factorial_weights(occ) * norm)
        keep = amp != 0
        return occ[keep], amp[keep], n_rows, k

    def _product(
        self,
        net: LinearOpticalNetwork,
        photons: Sequence[ComplexArray],
        gram: ComplexArray | None,
        internal: ComplexArray | None,
        blocks: list[tuple[list[int], list[int], list[int]]],
    ) -> dict[tuple[int, ...], float]:
        """互不相連的子光路各自計算再取乘積（不同區塊的光子不干涉，與內部態無關）。
        Disconnected sub-networks are solved separately and multiplied: photons in different blocks
        never interfere, whatever their internal states."""
        m_out = net.S.shape[0]
        total: dict[tuple[int, ...], float] = {(0,) * m_out: 1.0}
        for rows, cols, ph in blocks:
            sub = LinearOpticalNetwork(
                net.S[np.ix_(rows, cols)],
                tuple(net.modes_in[c] for c in cols),
                tuple(net.modes_out[r] for r in rows),
                internal_phase=None if net.internal_phase is None else np.asarray(net.internal_phase)[cols],
                spectral=None if net.spectral is None else np.asarray(net.spectral)[:, rows][:, :, cols],
            )
            vecs = [np.asarray(photons[k], dtype=np.complex128).reshape(-1)[cols] for k in ph]
            g = None if gram is None else np.asarray(gram)[np.ix_(ph, ph)]
            xi = None if internal is None else np.asarray(internal)[:, ph]
            part = self._configuration_output(sub, vecs, g, xi)
            nxt: dict[tuple[int, ...], float] = {}
            for occ, p in total.items():
                for socc, sp in part.items():
                    key = list(occ)
                    for r, n_r in zip(rows, socc, strict=True):
                        key[r] += n_r
                    t = tuple(key)
                    nxt[t] = nxt.get(t, 0.0) + p * sp
            total = nxt
        return total

    def mixed_output_distribution(
        self, net: LinearOpticalNetwork, inputs: Sequence[MixedInput]
    ) -> tuple[dict[tuple[int, ...], float], float]:
        """加權組態的輸出分布與截斷權重 / output distribution over weighted configurations, truncated weight."""
        check_mixture(inputs)
        total: dict[tuple[int, ...], float] = {}
        truncated = 0.0
        for inp in inputs:
            if abs(inp.weight) < self.w_min:
                truncated += inp.weight
                continue
            for occ, p in self._configuration_output(net, inp.photons, inp.gram, inp.internal).items():
                total[occ] = total.get(occ, 0.0) + inp.weight * p
        return finish_mixture(total), truncated

    def conditional_state(
        self,
        net: LinearOpticalNetwork,
        inputs: Sequence[MixedInput],
        herald_modes: Sequence[int],
        herald_pattern: Sequence[int],
        output_modes: Sequence[int],
        detector_povms: Mapping[int, DetectorPOVM],
        window_s: float = 0.0,
    ) -> tuple[float, DensityMatrixFock]:
        """預示（herald）後輸出模式的條件態 / state of the output modes conditioned on a herald.

        ρ_out ∝ Σ_config w · Tr_{其餘}[(Π_pattern ⊗ I) |ψ⟩⟨ψ|]，Π 為各預示模式的 POVM（對內部模式
        的光子數求和；探測器不解析內部模式）；環境與未列出的輸出模式被 trace out。
        Π is each herald mode's POVM on its total photon number (internal modes summed); the
        environment and unlisted output modes are traced out.

        Args:
            net: 光路 / network.
            inputs: 加權輸入組態；低於 ``w_min`` 的被截斷 / weighted inputs, truncated below w_min.
            herald_modes: 預示的輸出模式索引 / herald output-mode indices.
            herald_pattern: 各預示模式的讀數：threshold 探測器 0/1，PNR 為等級 k；未給 POVM 的模式為
                理想光子數投影 / reading per herald mode: 0/1 for threshold detectors, level k for
                PNR; modes without a POVM use the ideal photon-number projector.
            output_modes: 保留的輸出模式索引 / kept output-mode indices.
            detector_povms: 預示模式 → POVM / herald mode → POVM.
            window_s: 暗計數視窗 / dark-count window.

        Returns:
            (預示機率（不含截斷權重）, 正規化的 :class:`DensityMatrixFock`) / herald probability
            (truncated weight excluded) and the normalized state.

        Raises:
            ValueError: 模式重疊、讀數不合法、組態沒有共同內部基底，或預示機率為 0 / overlapping
                modes, bad readings, no shared internal basis, or zero herald probability.
            SimulationError: SIM-E001（光子或模式超過上限 / photon or mode limit）.
        """
        m_out = net.S.shape[0]
        herald = [int(h) for h in herald_modes]
        outs = [int(o) for o in output_modes]
        pattern = [int(p) for p in herald_pattern]
        if len(herald) != len(pattern):
            raise ValueError("herald_modes and herald_pattern differ in length / 預示模式與讀數長度不符")
        if len(set(herald) | set(outs)) != len(herald) + len(outs):
            raise ValueError("herald and output modes must be distinct / 預示與輸出模式須互不重疊")
        if any(not 0 <= x < m_out for x in herald + outs):
            raise ValueError("mode index out of range / 模式索引超出範圍")
        check_mixture(inputs)
        if any(inp.weight < 0.0 for inp in inputs):
            raise ValueError("a conditional state needs non-negative weights / 條件態的權重不可為負")
        kept = [inp for inp in inputs if inp.weight >= self.w_min]
        k_common, q = _common_internal_basis(net, kept)
        dim_cache: dict[tuple[int, ...], int] = {}
        basis: list[tuple[int, ...]] = []
        blocks: list[tuple[float, dict[tuple[int, ...], dict[int, complex]]]] = []
        for inp in kept:
            if not inp.photons:
                counts = np.zeros((1, m_out * k_common), dtype=np.int64)
                amps = np.ones(1, dtype=np.complex128)
                n_rows = m_out
            else:
                counts, amps, n_rows, k = self._pure_output(net, inp.photons, inp.gram, inp.internal, q)
                if k != k_common:
                    raise ValueError("inputs do not share an internal basis / 輸入組態沒有共同內部基底")
            occ = counts.reshape(len(amps), n_rows, k_common)
            groups: dict[tuple[int, ...], dict[int, complex]] = {}
            for o, a in zip(occ, amps, strict=True):
                f = _herald_weight(o[herald].sum(axis=1), pattern, herald, detector_povms, window_s)
                if f == 0.0:
                    continue
                out_key = tuple(int(x) for x in o[outs].reshape(-1))
                idx = dim_cache.get(out_key)
                if idx is None:
                    idx = dim_cache[out_key] = len(basis)
                    basis.append(out_key)
                mask = np.ones(n_rows, dtype=bool)
                mask[outs] = False
                rest = tuple(int(x) for x in o[mask].reshape(-1))
                groups.setdefault(rest, {})
                groups[rest][idx] = groups[rest].get(idx, 0j) + complex(math.sqrt(f) * a)
            blocks.append((inp.weight, groups))
        order = sorted(range(len(basis)), key=lambda i: (sum(basis[i]), basis[i]))
        pos = {old: new for new, old in enumerate(order)}
        rho = np.zeros((len(basis), len(basis)), dtype=np.complex128)
        for w, groups in blocks:
            for vec in groups.values():
                psi = np.zeros(len(basis), dtype=np.complex128)
                psi[[pos[i] for i in vec]] = np.fromiter(vec.values(), dtype=np.complex128, count=len(vec))
                rho += w * np.outer(psi, psi.conj())
        p_herald = float(np.trace(rho).real)
        if p_herald <= 0.0:
            raise ValueError("herald pattern has zero probability / 預示樣式機率為 0")
        rho /= p_herald
        state = DensityMatrixFock(
            tuple(net.modes_out[o] for o in outs), k_common, tuple(basis[i] for i in order), rho, q
        )
        return p_herald, state

    def sample(
        self,
        net: LinearOpticalNetwork,
        inputs: Sequence[MixedInput],
        detectors: Mapping[int, DetectorPOVM],
        shots: int,
        rng: np.random.Generator,
        window_s: float = 0.0,
        slot_s: float = 0.0,
    ) -> EventBatch:
        """逐 shot 抽樣點擊事件 / sample click events shot by shot.

        每個 shot 從（截斷後重新正規化的）輸出分布抽一個佔據，各探測器以二項分布 Binomial(n, η)
        偵測光子，加上視窗內的暗計數；點擊時間 = shot·slot + 發射時間 + 輸出模式延遲 + 抖動。
        每個 shot 獨立：探測器的恢復時間、afterpulse 等跨 shot 記憶不在此處模擬（由執行器的
        事件模擬處理）。
        Each shot draws one occupation from the output distribution (renormalized after
        truncation); each detector detects Binomial(n, η) photons plus window dark counts; click
        time = shot·slot + emission time + output-mode delay + jitter. Shots are independent:
        cross-shot detector memory (recovery, afterpulsing) is not modelled here (the executor's
        event simulation does that).

        Args:
            detectors: 輸出模式索引 → POVM；未列出的模式不偵測 / output mode → POVM.
            window_s: 暗計數視窗 / dark-count window.
            slot_s: shot 間距；0 = 時間相對於各自 shot / shot spacing; 0 = per-shot relative times.

        Returns:
            :class:`EventBatch`，``detector_table`` 為所列模式的標籤 / labels of the listed modes.
        """
        det_modes = sorted(int(d) for d in detectors)
        table = tuple(net.modes_out[d] for d in det_modes)
        dist, _ = self.mixed_output_distribution(net, inputs)
        keys = list(dist)
        probs = np.array([dist[k] for k in keys], dtype=np.float64)
        if probs.sum() <= 0.0:
            raise ValueError("network output has zero probability / 光路輸出機率為 0")
        idx = rng.choice(len(keys), size=int(shots), p=probs / probs.sum())
        occ = np.array(keys, dtype=np.int64).reshape(len(keys), -1)[idx]
        delays = np.asarray(net.delays_s, dtype=np.float64)
        t_emit = _emission_time(inputs, self.w_min)
        shot_l, det_l, t_l, cause_l = [], [], [], []
        for j, d in enumerate(det_modes):
            povm = detectors[d]
            n = occ[:, d]
            hits = rng.binomial(n, povm.efficiency)
            dark = rng.random(int(shots)) < povm.dark_probability(window_s)
            click = (hits > 0) | dark
            sel = np.flatnonzero(click)
            cause = np.where(hits[sel] > 1, CAUSE_MULTI, np.where(hits[sel] == 1, CAUSE_PHOTON, CAUSE_DARK))
            arrival = t_emit + (float(delays[d]) if delays.size == net.S.shape[0] else 0.0)
            t = sel * slot_s + arrival + povm.sample_jitter(rng, sel.size)
            shot_l.append(sel)
            det_l.append(np.full(sel.size, j))
            t_l.append(t)
            cause_l.append(cause)
        if shot_l:
            shot = np.concatenate(shot_l)
            order = np.lexsort((np.concatenate(t_l), shot))
            return EventBatch(
                shot[order].astype(np.int64),
                np.concatenate(det_l)[order].astype(np.int32),
                np.concatenate(t_l)[order].astype(np.float64),
                np.concatenate(cause_l)[order].astype(np.int8),
                table,
                int(shots),
                float(slot_s),
            )
        empty = np.zeros(0)
        return EventBatch(
            empty.astype(np.int64),
            empty.astype(np.int32),
            empty,
            empty.astype(np.int8),
            table,
            int(shots),
            float(slot_s),
        )


def _require_internal(internal: ComplexArray | None) -> ComplexArray:
    if internal is None:
        raise ValueError(
            "a spectral network needs explicit internal states on its frequency grid (PhotonInput) / "
            "頻譜光路需要同一頻率格點上的明確內部態"
        )
    return np.asarray(internal, dtype=np.complex128)


def _spectral_unitaries(net: LinearOpticalNetwork) -> ComplexArray:
    """每個頻率的（擴張後）么正的輸入欄 U_k[:, :m_in]，[K, n_rows, m_in] / per-frequency (dilated) columns."""
    sp = np.asarray(net.spectral, dtype=np.complex128)
    m_out, m_in = net.S.shape
    eye = np.eye(m_in)
    lossless = m_out == m_in and all(np.allclose(s.conj().T @ s, eye, atol=1e-12) for s in sp)
    us = [s if lossless else dilate(s) for s in sp]
    return np.stack([u[:, :m_in] for u in us])


def _spectral_rows(
    net: LinearOpticalNetwork, photons: Sequence[ComplexArray], internal: ComplexArray
) -> ComplexArray:
    """W[j, r, k] = Σ_c U_k[r, c] v_j[c] ξ_j[k]：光子 j 在輸出列 r 的頻譜振幅 / output spectra."""
    m_in = net.S.shape[1]
    xi = np.asarray(internal, dtype=np.complex128)
    if xi.shape[0] != np.asarray(net.spectral).shape[0]:
        raise ValueError(
            "internal states must live on the network's frequency grid / 內部態須在光路的頻率格點上"
        )
    v = np.stack([np.asarray(p, dtype=np.complex128).reshape(m_in) for p in photons], axis=1)
    out: ComplexArray = np.einsum("krc,cj,kj->jrk", _spectral_unitaries(net), v, xi)
    return out


def _spectral_outputs(
    net: LinearOpticalNetwork, photons: Sequence[ComplexArray], internal: ComplexArray, q: ComplexArray
) -> tuple[ComplexArray, int, float]:
    """頻譜光路的擴展輸出向量（索引 r·K_eff + q）、輸出列數與輸入態範數 Perm(G)。
    Extended output vectors of a spectral network (index r·K_eff + q), row count and Perm(G).

    每個頻率分量經各自的 S(ω_k) 傳播；輸出頻譜投影到其張成子空間的正交基底 ``q``（K × K_eff）。
    Every frequency component propagates through its own S(ω_k); output spectra are expressed on an
    orthonormal basis ``q`` of their span. G_ij = ⟨v_i|v_j⟩⟨ξ_i|ξ_j⟩.
    """
    m_in = net.S.shape[1]
    n = len(photons)
    wj = _spectral_rows(net, photons, internal)  # (n, R, K)
    n_rows = wj.shape[1]
    w = np.einsum("jrk,kq->rqj", wj, q.conj()).reshape(n_rows * q.shape[1], n)
    v = np.stack([np.asarray(p, dtype=np.complex128).reshape(m_in) for p in photons], axis=1)
    g = (v.conj().T @ v) * (internal.conj().T @ internal)
    norm = float(kernel("permanent_glynn")(g).real)
    return np.asarray(w, dtype=np.complex128), int(n_rows), norm


def _fock_occupation(vx: ComplexArray, m_in: int) -> NDArray[np.int64] | None:
    """每欄恰為一個標準基底向量時回傳輸入佔據數，否則 None / input occupations when every photon
    vector is exactly a standard basis vector, else None."""
    if vx.shape[0] != m_in:
        return None
    occ = np.zeros(m_in, dtype=np.int64)
    for col in vx.T:
        nz = np.flatnonzero(col)
        if nz.size != 1 or col[nz[0]] != 1.0:
            return None
        occ[nz[0]] += 1
    return occ


def _extended_inputs(
    net: LinearOpticalNetwork,
    photons: Sequence[ComplexArray],
    gram: ComplexArray | None,
    internal: ComplexArray | None,
    basis: ComplexArray | None = None,
) -> tuple[ComplexArray, int]:
    """擴展光子向量 v_j ⊗ c_j（m_in·K_eff × n，索引 c·K_eff + k）與 K_eff。
    Extended photon vectors (index c·K_eff + k) and K_eff.

    明確內部態：輸入模式 c 上的光子內部態為 φ_c ⊙ ξ_j；這些向量張成的子空間以正交基底 ``basis``
    （預設由 :func:`_internal_span` 求得）表示，K_eff = 子空間維度（spec §8.1 Gram–Schmidt）。
    Explicit internal states: on input mode c photon j's internal state is φ_c ⊙ ξ_j; they are
    expressed on an orthonormal basis of their span (K_eff = its dimension, the §8.1 Gram–Schmidt).
    """
    m_in = net.S.shape[1]
    n = len(photons)
    v = np.stack([np.asarray(p, dtype=np.complex128).reshape(m_in) for p in photons], axis=1)
    if internal is not None:
        q = _internal_span(net, [(photons, internal)]) if basis is None else basis
        xi = _phased_internal(net, internal)  # (m_in, K, n)
        coords = np.einsum("kq,ckj->cqj", q.conj(), xi)  # (m_in, K_eff, n)
        k = q.shape[1]
        return (v[:, None, :] * coords).reshape(m_in * k, n), k
    if net.internal_phase is not None:
        raise ValueError(
            "internal_phase needs explicit internal states (PhotonInput) / internal_phase 需要明確內部態"
        )
    if gram is not None and np.shape(gram) != (n, n):
        raise ValueError(
            f"Gram 矩陣形狀 {np.shape(gram)} 不符 {n} 個光子 / the Gram matrix has shape {np.shape(gram)} for {n} photons"
        )
    if gram is None or np.allclose(gram, 1.0, atol=1e-14):
        c = np.ones((1, n), dtype=np.complex128)
    else:
        c = internal_coordinates(gram)
    k = c.shape[0]
    return (v[:, None, :] * c[None, :, :]).reshape(m_in * k, n), k


def _phased_internal(net: LinearOpticalNetwork, internal: ComplexArray) -> ComplexArray:
    """每個輸入模式上的內部態 φ_c ⊙ ξ_j，形狀 (m_in, K, n) / internal states per input mode."""
    xi = np.asarray(internal, dtype=np.complex128)
    m_in = net.S.shape[1]
    if net.internal_phase is None:
        return np.broadcast_to(xi, (m_in, *xi.shape))
    ph = np.asarray(net.internal_phase, dtype=np.complex128)
    if ph.shape[1] != xi.shape[0]:
        raise ValueError("internal_phase K does not match the photons / internal_phase 的 K 與光子不符")
    return ph[:, :, None] * xi[None, :, :]


def _internal_span(
    net: LinearOpticalNetwork, configs: Sequence[tuple[Sequence[ComplexArray], ComplexArray]]
) -> ComplexArray:
    """光子實際佔據的 (輸入模式, 光子) 上 φ_c ⊙ ξ_j 張成子空間的正交基底 K × K_eff（SVD）。
    Orthonormal basis (K × K_eff, by SVD) of the span of φ_c ⊙ ξ_j over the input modes each
    photon actually occupies."""
    m_in = net.S.shape[1]
    cols: list[ComplexArray] = []
    if net.spectral is not None:
        # 輸出端：每個 (輸出列 r, 光子 j) 的頻譜向量 W_j[r, :] / output side: spectra W_j[r, :]
        for photons, internal in configs:
            wj = _spectral_rows(net, photons, internal)
            cols.extend(wj.reshape(-1, wj.shape[-1]))
        mat0 = np.stack(cols, axis=1)
        u0, sv0, _ = np.linalg.svd(mat0, full_matrices=False)
        keep0 = sv0 > 1e-12 * max(float(sv0[0]), 1.0)
        return np.ascontiguousarray(u0[:, keep0])
    for photons, internal in configs:
        xi = _phased_internal(net, internal)
        for j, p in enumerate(photons):
            for c in np.flatnonzero(np.abs(np.asarray(p).reshape(m_in)) > 0.0):
                cols.append(xi[c, :, j])
    mat = np.stack(cols, axis=1)
    u, sv, _ = np.linalg.svd(mat, full_matrices=False)
    keep = sv > 1e-12 * max(float(sv[0]), 1.0)
    q: ComplexArray = np.ascontiguousarray(u[:, keep])
    return q


def _common_internal_basis(
    net: LinearOpticalNetwork, inputs: Sequence[MixedInput]
) -> tuple[int, ComplexArray | None]:
    """條件態需要所有組態共用一組內部基底 / conditional states need one shared internal basis.

    共用的情形：全部光子相同（K = 1）、全部給明確 ``internal``（同一 K，基底取聯集張成的子空間），
    或只有一個組態。
    Shared when every photon is identical (K = 1), every input gives explicit ``internal`` (same
    K; the basis spans their union), or there is a single configuration.

    Returns:
        (K_eff, 明確內部態時的基底 K × K_eff，否則 None) / K_eff and the basis for explicit states.
    """
    with_photons = [inp for inp in inputs if inp.photons]
    if not with_photons:
        return 1, None
    explicit = [inp for inp in with_photons if inp.internal is not None]
    if len(explicit) == len(with_photons):
        ks = {int(np.asarray(inp.internal).shape[0]) for inp in explicit}
        if len(ks) != 1:
            raise ValueError("inputs use different internal bases / 輸入組態的內部基底維度不同")
        q = _internal_span(net, [(inp.photons, np.asarray(inp.internal)) for inp in explicit])
        return int(q.shape[1]), q
    identical = all(
        inp.internal is None and (inp.gram is None or np.allclose(inp.gram, 1.0, atol=1e-14))
        for inp in with_photons
    )
    if identical:
        return 1, None
    if len(with_photons) == 1:
        inp = with_photons[0]
        return (int(internal_coordinates(np.asarray(inp.gram)).shape[0]) if inp.gram is not None else 1), None
    raise ValueError(
        "Gram-only inputs have no shared internal basis; give explicit internal states (PhotonInput) / "
        "只給 Gram 矩陣的多個組態沒有共同內部基底，請以 PhotonInput 給出內部態"
    )


def _herald_weight(
    n_h: NDArray[np.int64],
    pattern: Sequence[int],
    modes: Sequence[int],
    povms: Mapping[int, DetectorPOVM],
    window_s: float,
) -> float:
    """預示 POVM 元素在光子數 n_h 上的值之積 / product of the herald POVM elements at n_h."""
    f = 1.0
    for n, p, mode in zip(n_h, pattern, modes, strict=True):
        povm = povms.get(mode)
        n = int(n)
        if povm is None:
            f *= 1.0 if n == p else 0.0
        elif povm.pnr:
            table = povm.pnr_povm(n, window_s)
            f *= float(table[p, n]) if 0 <= p < table.shape[0] else 0.0
        elif p in (0, 1):
            click = povm.click_probability(n, window_s)
            f *= click if p == 1 else 1.0 - click
        else:
            raise ValueError(
                f"threshold detector reading must be 0 or 1, got {p} / threshold 探測器讀數須為 0 或 1"
            )
        if f == 0.0:
            return 0.0
    return f


def _emission_time(inputs: Sequence[MixedInput], w_min: float) -> float:
    """保留組態共同的發射時間（沒有給時為 0）/ the shared emission time of the kept inputs (0 if none).

    佔據數不記錄哪個光子到哪個探測器，所以發射時間不同的光子無法給出點擊時間；此時拒絕而不猜測。
    Occupations do not record which photon reached which detector, so photons with different
    emission times have no well-defined click time; refuse rather than guess.
    """
    times = {float(t) for inp in inputs if inp.weight >= w_min for t in inp.t_emit_s}
    if len(times) > 1:
        raise ValueError(
            "sample() needs one shared emission time; encode time offsets in the internal states "
            "and use the executor for time-resolved events / sample() 需要共同發射時間"
        )
    return times.pop() if times else 0.0


def _blocks(s: ComplexArray, photons: Sequence[ComplexArray]) -> list[tuple[list[int], list[int], list[int]]]:
    """S 的連通區塊（輸入、輸出模式經非零元素相連）與各區塊的光子 / connected blocks of S.

    Returns:
        [(輸出列, 輸入欄, 光子索引)]，只含有光子的區塊 / (rows, cols, photon indices) of the blocks
        that hold photons.
    """
    m_out, m_in = s.shape
    parent = list(range(m_in + m_out))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    nz = np.abs(s) > 0.0
    for r, c in zip(*np.nonzero(nz), strict=True):
        union(int(c), m_in + int(r))
    supports = []
    for v in photons:
        cols = np.flatnonzero(np.abs(np.asarray(v).reshape(-1)) > 0.0)
        for c in cols[1:]:
            union(int(cols[0]), int(c))
        supports.append(int(cols[0]) if cols.size else -1)
    groups: dict[int, tuple[list[int], list[int], list[int]]] = {}
    for k, c0 in enumerate(supports):
        if c0 < 0:
            continue
        root = find(c0)
        groups.setdefault(root, ([], [], []))[2].append(k)
    for c in range(m_in):
        if find(c) in groups:
            groups[find(c)][1].append(c)
    for r in range(m_out):
        if find(m_in + r) in groups:
            groups[find(m_in + r)][0].append(r)
    return list(groups.values())


def occupation_inputs(
    distribution: Mapping[tuple[int, ...], float], mode_vectors: Sequence[ComplexArray]
) -> list[MixedInput]:
    """把光源的光子數分布（每個輸出埠一個模式向量）轉為 ``MixedInput`` 清單。
    Convert a source photon-number distribution (one mode vector per output port) to inputs."""
    out = []
    for occ, p in sorted(distribution.items()):
        photons: list[ComplexArray] = []
        for k, n_k in enumerate(occ):
            photons.extend([mode_vectors[k]] * n_k)
        out.append(MixedInput(p, tuple(photons)))
    return out
