"""T0 一次量子化光子引擎：相同光子、永久式、Sz.-Nagy 損耗（spec §8.1）。

T0 first-quantized photon engine: identical photons, permanents, Sz.-Nagy loss (spec §8.1).

每個光子以「輸入模式上的振幅向量」表示；n 個光子的態 ∝ Π_k a†(v_k)|0⟩。有損 S 以 §7.9 擴張為
么正 U，環境模式在輸出時 trace out。輸出佔據 t 的振幅為 perm(W[t]) / √(Π t_j! · perm(V†V))。
Each photon is an amplitude vector over input modes; n photons form Π_k a†(v_k)|0⟩. The lossy S is
dilated to a unitary U (§7.9) and environment modes are traced out at the output.

CP3 的限制：所有光子共享同一內部（頻譜／時間）模式；部分可區分性由 CP5 以 Gram–Schmidt 內部模式加入。
CP3 limitation: all photons share one internal (spectral/temporal) mode; partial distinguishability
arrives in CP5 via Gram–Schmidt internal modes.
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

__all__ = ["FockEngine", "LinearOpticalNetwork", "MixedInput", "occupation_inputs"]

ComplexArray = NDArray[np.complex128]


@dataclass(frozen=True)
class LinearOpticalNetwork:
    """有損線性光路 / lossy linear optical network.

    Attributes:
        S: complex128[m_out, m_in]，σ_max ≤ 1。
        modes_in / modes_out: 模式標籤 / mode labels.
        delays_s: 每個輸出模式的群延遲 / group delay per output mode.
    """

    S: ComplexArray
    modes_in: tuple[str, ...]
    modes_out: tuple[str, ...]
    delays_s: NDArray[np.float64] = field(default_factory=lambda: np.zeros(0))

    def __post_init__(self) -> None:
        if self.S.shape != (len(self.modes_out), len(self.modes_in)):
            raise ValueError("S shape does not match mode labels / S 形狀與模式標籤不符")


@dataclass(frozen=True)
class MixedInput:
    """一個輸入組態：權重與光子（每個光子是輸入模式上的振幅向量）。
    One input configuration: a weight and its photons (each an amplitude vector over input modes)."""

    weight: float
    photons: tuple[ComplexArray, ...]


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
        self, net: LinearOpticalNetwork, photons: Sequence[ComplexArray]
    ) -> dict[tuple[int, ...], float]:
        """固定光子輸入的系統輸出佔據分布（遺失的光子已 trace out）。
        System output occupation distribution for a fixed photon input (lost photons traced out)."""
        n = len(photons)
        m_out, m_in = net.S.shape
        if n == 0:
            return {(0,) * m_out: 1.0}
        if n > self.max_photons:
            raise SimulationError(
                "SIM-E001",
                f"{n} 個光子超過 T0 上限 max_photons={self.max_photons}",
                f"{n} photons exceed the T0 limit max_photons={self.max_photons}",
                "提高 max_photons 或降低光源多光子機率",
                "raise max_photons or lower the source multi-photon probability",
            )
        v = np.stack([np.asarray(p, dtype=np.complex128).reshape(m_in) for p in photons], axis=1)
        norm = permanent_glynn(v.conj().T @ v).real
        if norm <= 0.0:
            raise ValueError("photon state has zero norm / 光子態範數為 0")
        u = dilate(net.S)
        m = max(m_out, m_in)
        w = u[:, :m_in] @ v  # (2m × n)
        out: dict[tuple[int, ...], float] = {}
        for rows in itertools.combinations_with_replacement(range(2 * m), n):
            amp = permanent_glynn(w[list(rows), :])
            if amp == 0:
                continue
            counts = np.bincount(np.asarray(rows), minlength=2 * m)
            denom = math.prod(math.factorial(int(c)) for c in counts) * norm
            p = abs(amp) ** 2 / denom
            if p < 1e-300:
                continue
            key = tuple(int(c) for c in counts[:m_out])
            out[key] = out.get(key, 0.0) + p
        return out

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
            for occ, p in self.output_distribution(net, inp.photons).items():
                total[occ] = total.get(occ, 0.0) + inp.weight * p
        return total, truncated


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
