"""T0 振幅層：每個正交輸出項對每個邏輯輸入的振幅，供通道萃取重建 Kraus 算符（spec §8.1、§9.3）。

T0 amplitude layer: the amplitude of every orthogonal output term for every logical input, from
which channel extraction builds Kraus operators (spec §8.1, §9.3).

::

    輸入 i：n 個光子，光子 k 在輸入模式 m_i(k)，內部座標 c_k（與 i 無關）
    input i: n photons, photon k in input mode m_i(k) with internal coordinates c_k (independent of i)
    |ψ_i⟩ = Π_k a†(U e_{m_i(k)} ⊗ c_k) |0⟩ / √N_i
    A[t, i] = ⟨t|ψ_i⟩ = perm(W_i[t]) / √(Π_r t_r! · N_i)

有損 S 以等距擴張 [S; E]（E†E = I − S†S，只保留非零秩）處理：E 的列是環境模式，與輸出一起
列舉，之後在萃取時成為 Kraus 指標。比 Sz.-Nagy 方陣擴張少列，結果相同。
A lossy S is extended to the isometry [S; E] with E†E = I − S†S (non-zero rank only): the rows of
E are environment modes, enumerated with the outputs and later turned into Kraus indices. Fewer
rows than the square Sz.-Nagy dilation, same result.

內部態兩種表示 / two internal-state representations:

* ``labels``：每個光子一個整數標籤；同標籤的光子內部態相同，不同標籤正交（正交雜質模型的分支）。
  依標籤分組後，各組獨立列舉再做笛卡兒積，避免擴展模式的組合爆炸。
  ``labels``: one integer per photon; equal labels mean identical internal states, different
  labels orthogonal (the orthogonal-impurity branches). Groups are enumerated separately and
  combined by a Cartesian product, avoiding the combinatorial blow-up of extended modes.
* ``coords``：一般 Gram 矩陣的內部座標 A（K × n，G = A†A），在 R × K 個擴展模式上列舉。
  ``coords``: internal coordinates of a general Gram matrix, enumerated over R × K extended modes.

輸出項 t 以 (R, L) 的佔據數表示（列 × 內部標籤）；不同 t 彼此正交。
Each output term t is an (R, L) occupation array (rows × internal labels); distinct terms are orthogonal.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from qcsope.kernels import kernel

__all__ = ["AmplitudeTerms", "amplitude_terms", "isometry_extension"]

ComplexArray = NDArray[np.complex128]
_AMP_TOL = 1e-14


@dataclass(frozen=True, slots=True)
class AmplitudeTerms:
    """正交輸出項與其振幅 / orthogonal output terms and their amplitudes.

    Attributes:
        occupations: int64[T, R, L]：列 × 內部標籤的光子數 / photons per row and internal label.
        amplitudes: complex128[T, n_inputs].
    """

    occupations: NDArray[np.int64]
    amplitudes: ComplexArray

    @property
    def spatial(self) -> NDArray[np.int64]:
        """對內部標籤求和的列佔據數 int64[T, R] / row occupations summed over internal labels."""
        out: NDArray[np.int64] = self.occupations.sum(axis=2)
        return out

    def norms(self) -> NDArray[np.float64]:
        """每個輸入的 Σ_t |A|²（等距時為 1）/ Σ_t |A|² per input (1 for an isometry)."""
        out: NDArray[np.float64] = np.sum(np.abs(self.amplitudes) ** 2, axis=0)
        return out


def isometry_extension(s: ComplexArray, tol: float = 1e-13) -> tuple[ComplexArray, int]:
    """[S; E]，E†E = I − S†S（只保留特徵值 > tol 的部分）/ isometric extension of a contraction.

    Returns:
        (u 形狀 (m_out + r, m_in), r = 環境模式數 / number of environment rows).
    """
    s = np.asarray(s, dtype=np.complex128)
    m_in = s.shape[1]
    g = np.eye(m_in, dtype=np.complex128) - s.conj().T @ s
    w, v = np.linalg.eigh(0.5 * (g + g.conj().T))
    if float(np.min(w)) < -1e-9:
        raise ValueError("transfer matrix is not a contraction / 轉換矩陣不是收縮")
    keep = w > tol
    e = (np.sqrt(w[keep])[:, None] * v[:, keep].conj().T).astype(np.complex128)
    return np.vstack([s, e]), int(np.count_nonzero(keep))


def _factorial_weights(counts: NDArray[np.int64]) -> NDArray[np.float64]:
    """Π_r t_r!（逐列）/ product of factorials per row."""
    fac = np.array([math.factorial(k) for k in range(int(np.max(counts, initial=0)) + 1)], dtype=np.float64)
    out: NDArray[np.float64] = np.prod(fac[counts], axis=-1)
    return out


def _input_norm(modes: Sequence[int]) -> float:
    """⟨ψ|ψ⟩ = Π_m (重數)! / product of factorials of the input-mode multiplicities."""
    _, mult = np.unique(np.asarray(modes, dtype=np.int64), return_counts=True)
    return float(math.prod(math.factorial(int(x)) for x in mult))


def _group_terms(
    u: ComplexArray, inputs: Sequence[Sequence[int]], photons: Sequence[int]
) -> tuple[NDArray[np.int64], ComplexArray]:
    """一組相同光子的輸出列舉 / enumerate the outputs of one group of identical photons."""
    n_rows = u.shape[0]
    g = len(photons)
    combos = np.array(list(itertools.combinations_with_replacement(range(n_rows), g)), dtype=np.int64)
    combos = combos.reshape(-1, g)
    occ = np.zeros((combos.shape[0], n_rows), dtype=np.int64)
    for k in range(g):
        np.add.at(occ, (np.arange(combos.shape[0]), combos[:, k]), 1)
    fact = _factorial_weights(occ)
    amps = np.empty((combos.shape[0], len(inputs)), dtype=np.complex128)
    for i, modes in enumerate(inputs):
        cols = [modes[k] for k in photons]
        sub = u[:, cols]  # (R, g)
        mats = sub[combos]  # (T, g, g)：列 = 輸出光子、欄 = 輸入光子 / rows = outputs, cols = photons
        amps[:, i] = kernel("permanent_glynn_batch")(mats) / np.sqrt(fact * _input_norm(cols))
    keep = np.max(np.abs(amps), axis=1) > _AMP_TOL
    return occ[keep], amps[keep]


def _merge_rows(
    occ: NDArray[np.int64], amps: ComplexArray, rows: Sequence[int], protect: Sequence[int]
) -> tuple[NDArray[np.int64], ComplexArray]:
    """合併與輸入無關、且在 ``protect`` 列（輸出 qubit）沒有光子的項在 ``rows`` 上的佔據。

    Collapse the ``rows`` occupations of terms that are input-independent and have no photon in the
    ``protect`` rows (output qubits) into the first of ``rows``; the merged amplitude is √Σ|a|².

    正確性：同一 Kraus 指標（含這些列的佔據）下與這些項相干的夥伴項，其本組光子數相同、``protect``
    列也必為空，因此跨 ``rows`` 的交叉項只剩 Σ|a|²。Correctness: partner terms sharing a Kraus index
    have the same group photon count and therefore also no photon in ``protect``, so the only
    surviving contraction over ``rows`` is Σ|a|².
    """
    rows = list(rows)
    if len(rows) < 2 or occ.shape[0] == 0:
        return occ, amps
    cand = np.all(np.isclose(amps, amps[:, :1], atol=1e-15, rtol=0.0), axis=1)
    if protect:
        cand &= occ[:, list(protect)].sum(axis=1) == 0
    cand &= occ[:, rows].sum(axis=1) > 0
    if not cand.any():
        return occ, amps
    sub = occ[cand].copy()
    sub[:, rows[0]] = sub[:, rows].sum(axis=1)
    sub[:, rows[1:]] = 0
    keys, inv = np.unique(sub, axis=0, return_inverse=True)
    w = np.zeros(keys.shape[0])
    np.add.at(w, inv.reshape(-1), np.abs(amps[cand, 0]) ** 2)
    merged = np.repeat(np.sqrt(w)[:, None], amps.shape[1], axis=1).astype(np.complex128)
    return np.vstack([occ[~cand], keys]), np.vstack([amps[~cand], merged])


def amplitude_terms(
    u: ComplexArray,
    inputs: Sequence[Sequence[int]],
    labels: Sequence[int] | None = None,
    coords: ComplexArray | None = None,
    merge_rows: Sequence[int] = (),
    protect_rows: Sequence[int] = (),
) -> AmplitudeTerms:
    """所有輸出項的振幅 / amplitudes of every output term.

    Args:
        u: 等距矩陣（列 = 輸出與環境模式，欄 = 輸入模式）/ isometry (rows = outputs and environment).
        inputs: 每個邏輯輸入：光子 k 所在的輸入模式 / per logical input, the input mode of photon k.
        labels: 光子的內部標籤（同標籤相同、不同標籤正交）/ internal labels of the photons.
        coords: 一般內部座標 (K, n)；與 ``labels`` 擇一 / general internal coordinates.
        merge_rows: 可合併的列（例如環境模式）：與輸入無關的組在這些列上的佔據合併，結果對任何
            不解析這些列的量都等價 / rows (e.g. environment modes) merged for input-independent
            groups; equivalent for every quantity that does not resolve those rows.
        protect_rows: 不得跨 ``merge_rows`` 合併的項所佔的列（輸出 qubit）/ rows whose occupied
            terms are never merged (output qubits).
    """
    u = np.asarray(u, dtype=np.complex128)
    n_rows = u.shape[0]
    n_in = len(inputs)
    n = len(inputs[0]) if inputs else 0
    if any(len(x) != n for x in inputs):
        raise ValueError("all logical inputs need the same photon count / 每個輸入的光子數必須相同")
    if n == 0:
        return AmplitudeTerms(
            np.zeros((1, n_rows, 1), dtype=np.int64), np.ones((1, n_in), dtype=np.complex128)
        )
    if coords is not None:
        return _coordinate_terms(u, inputs, np.asarray(coords, dtype=np.complex128))
    lab = list(labels) if labels is not None else [0] * n
    names = sorted(set(lab))
    occ_all = np.zeros((1, n_rows, len(names)), dtype=np.int64)
    amp_all = np.ones((1, n_in), dtype=np.complex128)
    for li, name in enumerate(names):
        photons = [k for k in range(n) if lab[k] == name]
        occ_g, amp_g = _group_terms(u, inputs, photons)
        occ_g, amp_g = _merge_rows(occ_g, amp_g, merge_rows, protect_rows)
        t_prev, t_g = occ_all.shape[0], occ_g.shape[0]
        new_occ = np.repeat(occ_all, t_g, axis=0)
        new_occ[:, :, li] = np.tile(occ_g, (t_prev, 1))
        new_amp = np.repeat(amp_all, t_g, axis=0) * np.tile(amp_g, (t_prev, 1))
        keep = np.max(np.abs(new_amp), axis=1) > _AMP_TOL
        occ_all, amp_all = new_occ[keep], new_amp[keep]
    return AmplitudeTerms(occ_all, amp_all)


def _coordinate_terms(u: ComplexArray, inputs: Sequence[Sequence[int]], c: ComplexArray) -> AmplitudeTerms:
    """一般內部座標：在 R × K 擴展模式上列舉 / general coordinates over R × K extended modes."""
    n_rows = u.shape[0]
    k_eff, n = c.shape
    ext = n_rows * k_eff
    combos = np.array(list(itertools.combinations_with_replacement(range(ext), n)), dtype=np.int64)
    combos = combos.reshape(-1, n)
    occ = np.zeros((combos.shape[0], ext), dtype=np.int64)
    for k in range(n):
        np.add.at(occ, (np.arange(combos.shape[0]), combos[:, k]), 1)
    fact = _factorial_weights(occ)
    amps = np.empty((combos.shape[0], len(inputs)), dtype=np.complex128)
    for i, modes in enumerate(inputs):
        v = np.zeros((u.shape[1], n), dtype=np.complex128)
        v[list(modes), np.arange(n)] = 1.0
        vx = (v[:, None, :] * c[None, :, :]).reshape(-1, n)
        norm = float(kernel("permanent_glynn_batch")((vx.conj().T @ vx)[None])[0].real)
        w = ((u @ v)[:, None, :] * c[None, :, :]).reshape(ext, n)
        amps[:, i] = kernel("permanent_glynn_batch")(w[combos]) / np.sqrt(fact * norm)
    keep = np.max(np.abs(amps), axis=1) > _AMP_TOL
    return AmplitudeTerms(occ[keep].reshape(-1, n_rows, k_eff), amps[keep])
