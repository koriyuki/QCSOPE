"""有限差分模式求解器（spec §7.2 L3）：1D slab 與 2D 半向量（semi-vectorial）。

Finite-difference mode solvers (spec §7.2 L3): 1D slab and 2D semi-vectorial.

網格節點位於格心（x_i = x0 + (i + ½) h），使材料界面落在節點之間；界面上以 1/n² 的調和平均
處理法向分量的不連續。以 ``scipy.sparse.linalg.eigs`` 做 shift-invert 求最大 β²。
Grid nodes sit at cell centres (x_i = x0 + (i + ½) h) so material interfaces fall between nodes;
the discontinuity of the normal component is handled by the harmonic mean of 1/n² across the
interface.
``scipy.sparse.linalg.eigs`` with shift-invert finds the largest β².

半向量方程式 / semi-vectorial equations (x horizontal, y vertical)::

    quasi-TE (E_x): ∂x[(1/n²) ∂x(n² E)] + ∂y² E + k0² n² E = β² E
    quasi-TM (E_y): ∂x² E + ∂y[(1/n²) ∂y(n² E)] + k0² n² E = β² E

邊界：``"dirichlet"``（場為 0）或 ``"neumann"``（零斜率，用於在該方向不變的結構）。
Boundaries: ``"dirichlet"`` (zero field) or ``"neumann"`` (zero slope, for structures invariant
along that axis).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import numpy as np
import scipy.sparse as sp
from numpy.typing import NDArray
from scipy.sparse.linalg import eigs

from qcsope.errors import PhysicsError

__all__ = [
    "Boundary",
    "ModeSolution",
    "cell_grid",
    "overlap",
    "solve_modes_1d",
    "solve_modes_2d",
]

Boundary = Literal["dirichlet", "neumann"]
FloatArray = NDArray[np.float64]


@dataclass(frozen=True, slots=True)
class ModeSolution:
    """一個模式 / one mode.

    Attributes:
        n_eff: 有效折射率 / effective index.
        field: 主場分量（1D 或 2D，實數、正規化 ∫|E|² dA = 1）/ major field component, normalized.
        x: x 網格（m）/ x grid. y: y 網格（2D 才有）/ y grid (2D only).
        polarization: ``"TE"`` 或 ``"TM"``（2D 為 quasi-TE / quasi-TM）。
    """

    n_eff: float
    field: FloatArray
    x: FloatArray
    y: FloatArray | None
    polarization: str


def cell_grid(x_min: float, x_max: float, n: int) -> tuple[FloatArray, float]:
    """格心網格 / cell-centred grid."""
    h = (x_max - x_min) / n
    grid: FloatArray = x_min + (np.arange(n, dtype=np.float64) + 0.5) * h
    return grid, h


def _second_diff(
    eps: FloatArray, h: float, weighted: bool, boundary: Boundary, boundary_low: Boundary | None = None
) -> sp.csr_matrix:
    """1D 二階差分；``weighted`` 時為 ε ∂(1/ε ∂(·))（作用於 ε E）。``boundary_low`` 另設低端邊界
    （對稱面）/ 1D second difference; with ``weighted`` it is the TM-type operator. ``boundary_low``
    overrides the low-end boundary (a symmetry plane)."""
    low = boundary if boundary_low is None else boundary_low
    n = eps.size
    if weighted:
        # 界面上 1/ε 的係數取調和平均（= 1/算術平均 ε），使通量 (1/ε)∂(εE) 連續且二階精確。
        # The face coefficient of 1/ε is its harmonic mean (= 1/arithmetic-mean ε), keeping the flux
        # continuous and the scheme second-order accurate.
        inv_half = 2.0 / (eps[1:] + eps[:-1])  # 1/ε at i+½
        # 作用於 E：(1/ε)∂(...) 以 ψ = εE 寫成，再除回 / operator on E: ∂x[(1/ε) ∂x(ε E)]
        upper = inv_half * eps[1:]  # coefficient of E_{i+1} in row i
        lower = inv_half * eps[:-1]  # coefficient of E_{i-1} in row i+1
        diag = np.zeros(n)
        diag[:-1] -= inv_half * eps[:-1]
        diag[1:] -= inv_half * eps[1:]
        # 外邊界：鬼點 E = 0 在一格外。對稱面（``boundary_low``，位於半格外的格面）：Dirichlet 為
        # 反對稱鬼點 E₋₁ = −E₀，Neumann 為對稱鬼點（零通量）。
        # Outer boundary: a zero ghost one cell out. Symmetry plane (``boundary_low``, on the cell
        # face): Dirichlet = antisymmetric ghost E₋₁ = −E₀, Neumann = symmetric ghost (zero flux).
        if low == "dirichlet":
            diag[0] -= 2.0 if boundary_low is not None else 1.0
        if boundary == "dirichlet":
            diag[-1] -= 1.0
        mat = _tridiag(lower, diag, upper)
    else:
        diag = np.full(n, -2.0)
        if low == "neumann":
            diag[0] = -1.0
        elif low == "dirichlet" and boundary_low is not None:
            diag[0] = -3.0
        if boundary == "neumann":
            diag[-1] = -1.0
        off = np.ones(n - 1)
        mat = _tridiag(off, diag, off)
    out: sp.csr_matrix = (mat / (h * h)).tocsr()
    return out


def _tridiag(lower: FloatArray, diag: FloatArray, upper: FloatArray) -> sp.csr_matrix:
    """三對角 CSR 矩陣 / tridiagonal CSR matrix."""
    n = diag.size
    idx = np.arange(n)
    rows = np.concatenate([idx[1:], idx, idx[:-1]])
    cols = np.concatenate([idx[:-1], idx, idx[1:]])
    data = np.concatenate([lower, diag, upper])
    return sp.csr_matrix((data, (rows, cols)), shape=(n, n))


def _solve(op: sp.csr_matrix, k0: float, n_max: float, n_modes: int) -> tuple[FloatArray, FloatArray]:
    sigma = (k0 * n_max) ** 2 * 1.0001
    k = min(n_modes, op.shape[0] - 2)
    # 固定的起始向量：ARPACK 預設的隨機起點會讓最後幾位數隨呼叫順序改變 / a fixed start vector keeps
    # the result bit-for-bit reproducible (ARPACK's default random start depends on call order)
    v0 = np.ones(op.shape[0], dtype=np.float64)
    vals, vecs = eigs(op, k=k, sigma=sigma, which="LM", v0=v0)
    order = np.argsort(-vals.real)
    return vals.real[order], vecs[:, order].real


def solve_modes_1d(
    wavelength_m: float,
    x: FloatArray,
    n_profile: FloatArray,
    pol: Literal["TE", "TM"] = "TE",
    n_modes: int = 1,
    boundary: Boundary = "dirichlet",
) -> list[ModeSolution]:
    """1D slab 模式（x 為垂直於層的方向）/ 1D slab modes (x normal to the layers).

    Args:
        x: 格心網格（等間距）/ uniform cell-centred grid.
        n_profile: 每個節點的折射率 / index at each node.
        pol: TE（E 平行於層）或 TM / TE (E parallel to layers) or TM.
    Raises:
        PhysicsError: PHYS-E003，沒有導模 / no guided mode.
    """
    h = float(x[1] - x[0])
    eps = np.asarray(n_profile, dtype=float) ** 2
    k0 = 2.0 * math.pi / wavelength_m
    op = _second_diff(eps, h, weighted=(pol == "TM"), boundary=boundary) + _tridiag(
        np.zeros(eps.size - 1), k0 * k0 * eps, np.zeros(eps.size - 1)
    )
    vals, vecs = _solve(op.tocsr(), k0, float(np.sqrt(eps.max())), n_modes + 1)
    n_clad = float(np.sqrt(min(eps[0], eps[-1])))
    out: list[ModeSolution] = []
    for i in range(min(n_modes, vals.size)):
        neff = math.sqrt(max(vals[i], 0.0)) / k0
        if neff <= n_clad:
            break
        f = vecs[:, i]
        f = f / math.sqrt(float(np.sum(f * f)) * h)
        if f[int(np.argmax(np.abs(f)))] < 0:
            f = -f
        out.append(ModeSolution(neff, f, np.asarray(x, dtype=float), None, pol))
    if not out:
        raise PhysicsError(
            "PHYS-E003",
            "找不到導模",
            "no guided mode found",
            f"加厚核心、提高核心與包覆層的折射率差，或縮短波長（目前 {wavelength_m * 1e9:.4g} nm）",
            "make the core thicker, raise its index above the cladding, or shorten the wavelength (now "
            f"{wavelength_m * 1e9:.4g} nm)",
        )
    return out


def solve_modes_2d(
    wavelength_m: float,
    x: FloatArray,
    y: FloatArray,
    n_grid: FloatArray,
    pol: Literal["TE", "TM"] = "TE",
    n_modes: int = 1,
    boundary_x: Boundary = "dirichlet",
    boundary_y: Boundary = "dirichlet",
    boundary_x_low: Boundary | None = None,
) -> list[ModeSolution]:
    """2D 半向量模式 / 2D semi-vectorial modes.

    Args:
        n_grid: 形狀 (len(y), len(x)) 的折射率 / index array of shape (len(y), len(x)).
        pol: ``"TE"`` = quasi-TE（主分量 E_x）、``"TM"`` = quasi-TM（主分量 E_y）。
        boundary_x_low: 低端 x 格面為對稱面：``"neumann"`` 偶、``"dirichlet"`` 奇 / the low-x cell
            face is a symmetry plane: Neumann = even, Dirichlet = odd.
    """
    ny, nx = n_grid.shape
    hx, hy = float(x[1] - x[0]), float(y[1] - y[0])
    eps = np.asarray(n_grid, dtype=float) ** 2
    k0 = 2.0 * math.pi / wavelength_m
    rows_x = []
    for j in range(ny):  # 每一列（固定 y）的 x 方向算子 / x operator on each row
        rows_x.append(
            _second_diff(
                eps[j, :], hx, weighted=(pol == "TE"), boundary=boundary_x, boundary_low=boundary_x_low
            )
        )
    dxx = sp.block_diag(rows_x, format="csr")
    # y 方向算子：對每一行（固定 x）建構，再重新排列到列優先索引 / y operator per column
    cols = []
    for i in range(nx):
        cols.append(_second_diff(eps[:, i], hy, weighted=(pol == "TM"), boundary=boundary_y))
    dyy_colmajor = sp.block_diag(cols, format="csr")
    perm = np.arange(nx * ny).reshape(ny, nx).T.ravel()  # col-major index → row-major index
    p_mat: sp.csr_matrix = sp.csr_matrix(
        (np.ones(nx * ny), (np.arange(nx * ny), perm)), shape=(nx * ny, nx * ny)
    )
    dyy = (p_mat.T @ dyy_colmajor @ p_mat).tocsr()
    flat = eps.ravel()
    op = (dxx + dyy + _tridiag(np.zeros(flat.size - 1), k0 * k0 * flat, np.zeros(flat.size - 1))).tocsr()
    vals, vecs = _solve(op, k0, float(np.sqrt(eps.max())), n_modes + 1)
    n_edge = float(np.sqrt(min(eps[0, :].min(), eps[-1, :].min(), eps[:, 0].min(), eps[:, -1].min())))
    out: list[ModeSolution] = []
    for k in range(min(n_modes, vals.size)):
        neff = math.sqrt(max(vals[k], 0.0)) / k0
        if neff <= n_edge:
            break
        f = vecs[:, k].reshape(ny, nx)
        f = f / math.sqrt(float(np.sum(f * f)) * hx * hy)
        if f.flat[int(np.argmax(np.abs(f)))] < 0:
            f = -f
        out.append(ModeSolution(neff, f, np.asarray(x, dtype=float), np.asarray(y, dtype=float), pol))
    if not out:
        raise PhysicsError(
            "PHYS-E003",
            "找不到導模",
            "no guided mode found",
            f"加大核心、提高核心與包覆層的折射率差，或縮短波長（目前 {wavelength_m * 1e9:.4g} nm）",
            "enlarge the core, raise its index above the cladding, or shorten the wavelength (now "
            f"{wavelength_m * 1e9:.4g} nm)",
        )
    return out


def overlap(a: ModeSolution, b: ModeSolution) -> float:
    """功率重疊積分 |∫E_a E_b|² / (∫|E_a|² ∫|E_b|²)（同網格）/ power overlap on the same grid."""
    if a.field.shape != b.field.shape:
        raise PhysicsError(
            "PHYS-E004",
            "模場網格不同",
            "mode fields are on different grids",
            f"形狀為 {a.field.shape} 與 {b.field.shape}；以相同的 x、y 網格求解兩個模式",
            f"the shapes are {a.field.shape} and {b.field.shape}; solve both modes on the same x and y grids",
        )
    num = float(np.sum(a.field * b.field)) ** 2
    den = float(np.sum(a.field**2)) * float(np.sum(b.field**2))
    return num / den
