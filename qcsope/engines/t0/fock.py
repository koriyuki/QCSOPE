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
from qcsope.kernels import permanent_glynn
from qcsope.physics.linear import dilate

__all__ = [
    "FockEngine",
    "LinearOpticalNetwork",
    "MixedInput",
    "distinguishability_branches",
    "internal_coordinates",
    "occupation_inputs",
]

ComplexArray = NDArray[np.complex128]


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
    """

    S: ComplexArray
    modes_in: tuple[str, ...]
    modes_out: tuple[str, ...]
    delays_s: NDArray[np.float64] = field(default_factory=lambda: np.zeros(0))
    input_delays_s: NDArray[np.float64] = field(default_factory=lambda: np.zeros(0))

    def __post_init__(self) -> None:
        if self.S.shape != (len(self.modes_out), len(self.modes_in)):
            raise ValueError("S shape does not match mode labels / S 形狀與模式標籤不符")


@dataclass(frozen=True, slots=True)
class MixedInput:
    """一個輸入組態：權重、光子（輸入模式上的振幅向量）與內部 Gram 矩陣（None = 全部相同）。
    One input configuration: a weight, its photons (amplitude vectors over input modes) and the
    internal Gram matrix (None = identical internal states)."""

    weight: float
    photons: tuple[ComplexArray, ...]
    gram: ComplexArray | None = None


def internal_coordinates(gram: ComplexArray, tol: float = 1e-12) -> ComplexArray:
    """G = A†A 的 A（K_eff × n）：正交化後的內部座標 / internal coordinates after orthonormalization."""
    g = np.asarray(gram, dtype=np.complex128)
    g = 0.5 * (g + g.conj().T)
    lam, q = np.linalg.eigh(g)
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
    """T0 引擎（CP3 子集）/ T0 engine (CP3 subset).

    Args:
        max_photons: 每個組態的光子上限 / photon cap per configuration.
        w_min: 低於此權重的輸入組態被截斷並回報 / configurations below this weight are truncated.
    """

    def __init__(self, max_photons: int = 8, w_min: float = 1e-12) -> None:
        self.max_photons = max_photons
        self.w_min = w_min

    def output_distribution(
        self,
        net: LinearOpticalNetwork,
        photons: Sequence[ComplexArray],
        gram: ComplexArray | None = None,
    ) -> dict[tuple[int, ...], float]:
        """固定光子輸入的系統輸出佔據分布（遺失的光子已 trace out，內部模式已求和）。
        System output occupation distribution for a fixed photon input (lost photons traced out,
        internal modes summed).

        Args:
            net: 光路 / network.
            photons: 每個光子在輸入模式上的振幅向量 / amplitude vector of each photon.
            gram: 內部態 Gram 矩陣 ⟨ξ_i|ξ_j⟩；None = 全部相同 / internal Gram matrix.
        """
        n = len(photons)
        m_out, m_in = net.S.shape
        if n == 0:
            return {(0,) * m_out: 1.0}
        blocks = _blocks(net.S, photons)
        if len(blocks) > 1:
            return self._product(net, photons, gram, blocks)
        if n > self.max_photons:
            raise SimulationError(
                "SIM-E001",
                f"{n} 個光子超過 T0 上限 max_photons={self.max_photons}",
                f"{n} photons exceed the T0 limit max_photons={self.max_photons}",
                "提高 max_photons 或降低光源多光子機率",
                "raise max_photons or lower the source multi-photon probability",
            )
        v = np.stack([np.asarray(p, dtype=np.complex128).reshape(m_in) for p in photons], axis=1)
        if gram is None or np.allclose(gram, 1.0, atol=1e-14):
            c = np.ones((1, n), dtype=np.complex128)
        else:
            c = internal_coordinates(gram)
        k_eff = c.shape[0]
        # 擴展光子向量 v_j ⊗ c_j / extended photon vectors
        vx = (v[:, None, :] * c[None, :, :]).reshape(m_in * k_eff, n)
        norm = permanent_glynn(vx.conj().T @ vx).real
        if norm <= 0.0:
            raise ValueError("photon state has zero norm / 光子態範數為 0")
        lossless = m_out == m_in and np.allclose(net.S.conj().T @ net.S, np.eye(m_in), atol=1e-12)
        u = net.S if lossless else dilate(net.S)
        n_rows = u.shape[0]
        w = (u[:, :m_in] @ v)[:, None, :] * c[None, :, :]  # (rows, K, n)
        w = w.reshape(n_rows * k_eff, n)
        out: dict[tuple[int, ...], float] = {}
        for rows in itertools.combinations_with_replacement(range(n_rows * k_eff), n):
            amp = permanent_glynn(w[list(rows), :])
            if amp == 0:
                continue
            counts = np.bincount(np.asarray(rows), minlength=n_rows * k_eff)
            denom = math.prod(math.factorial(int(x)) for x in counts if x > 1) * norm
            p = abs(amp) ** 2 / denom
            if p < 1e-300:
                continue
            spatial = counts.reshape(n_rows, k_eff).sum(axis=1)
            key = tuple(int(x) for x in spatial[:m_out])
            out[key] = out.get(key, 0.0) + p
        return out

    def _product(
        self,
        net: LinearOpticalNetwork,
        photons: Sequence[ComplexArray],
        gram: ComplexArray | None,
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
            )
            vecs = [np.asarray(photons[k], dtype=np.complex128).reshape(-1)[cols] for k in ph]
            g = None if gram is None else np.asarray(gram)[np.ix_(ph, ph)]
            part = self.output_distribution(sub, vecs, g)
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
        total: dict[tuple[int, ...], float] = {}
        truncated = 0.0
        for inp in inputs:
            if inp.weight < self.w_min:
                truncated += inp.weight
                continue
            for occ, p in self.output_distribution(net, inp.photons, inp.gram).items():
                total[occ] = total.get(occ, 0.0) + inp.weight * p
        return total, truncated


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
