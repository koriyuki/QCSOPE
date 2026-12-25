"""三層 slab 波導的解析模式（超越方程式）（spec §7.2）。

Analytic modes of a three-layer slab waveguide (transcendental equation) (spec §7.2).

核心折射率 n1、厚度 d，基板 n_s、覆蓋層 n_c。第 m 個模式滿足
Core index n1 and thickness d, substrate n_s, cover n_c. Mode m satisfies::

    κ d = m π + atan(p_s γ_s / κ) + atan(p_c γ_c / κ)
    κ = k0 √(n1² − n_eff²),  γ_j = k0 √(n_eff² − n_j²)
    TE: p_j = 1;  TM: p_j = n1² / n_j²

此式供 L2 有效折射率法使用，並作為 L3 有限差分求解器的驗證基準（AC-02.2）。
Used by the L2 effective-index method and as the reference for the L3 finite-difference solver.
"""

from __future__ import annotations

import math
from typing import Literal

from scipy.optimize import brentq

from qcsope.errors import PhysicsError

__all__ = ["Polarization", "slab_mode_count", "slab_neff"]

Polarization = Literal["TE", "TM"]


def _dispersion(
    neff: float, k0: float, n1: float, ns: float, nc: float, d: float, pol: Polarization, m: int
) -> float:
    kappa = k0 * math.sqrt(max(n1 * n1 - neff * neff, 0.0))
    gs = k0 * math.sqrt(max(neff * neff - ns * ns, 0.0))
    gc = k0 * math.sqrt(max(neff * neff - nc * nc, 0.0))
    ps = (n1 * n1) / (ns * ns) if pol == "TM" else 1.0
    pc = (n1 * n1) / (nc * nc) if pol == "TM" else 1.0
    if kappa == 0.0:
        return -m * math.pi - math.pi
    return kappa * d - m * math.pi - math.atan(ps * gs / kappa) - math.atan(pc * gc / kappa)


def slab_neff(
    wavelength_m: float,
    n_core: float,
    thickness_m: float,
    n_sub: float,
    n_cover: float | None = None,
    pol: Polarization = "TE",
    mode: int = 0,
) -> float:
    """第 ``mode`` 個導模的有效折射率 / effective index of guided mode ``mode``.

    Raises:
        PhysicsError: PHYS-E003，該模式不被導引 / the mode is not guided.
    """
    nc = n_sub if n_cover is None else n_cover
    if not (n_core > max(n_sub, nc)):
        raise PhysicsError(
            "PHYS-E003",
            "核心折射率必須大於包覆層才有導模",
            "the core index must exceed the cladding indices for a guided mode",
            f"核心為 {n_core:.6g}、包覆層為 {max(n_sub, nc):.6g}；確認 core 與 cladding 的材料沒有對調",
            f"the core has {n_core:.6g} and the cladding {max(n_sub, nc):.6g}; see that the core and "
            "cladding materials are not swapped",
        )
    k0 = 2.0 * math.pi / wavelength_m
    lo = max(n_sub, nc) * (1.0 + 1e-15) + 1e-15
    hi = n_core * (1.0 - 1e-15)
    f_lo = _dispersion(lo, k0, n_core, n_sub, nc, thickness_m, pol, mode)
    if f_lo <= 0.0:
        raise PhysicsError(
            "PHYS-E003",
            f"slab 不支援第 {mode} 個 {pol} 模式（截止）",
            f"the slab does not guide {pol} mode {mode} (below cutoff)",
            f"厚度為 {thickness_m * 1e9:.4g} nm；加厚核心、縮短波長，或要求較低階的模式",
            f"the thickness is {thickness_m * 1e9:.4g} nm; use a thicker core, a shorter wavelength or a "
            "lower mode order",
        )
    root: float = brentq(
        _dispersion, lo, hi, args=(k0, n_core, n_sub, nc, thickness_m, pol, mode), xtol=1e-15, rtol=1e-15
    )
    return root


def slab_mode_count(
    wavelength_m: float,
    n_core: float,
    thickness_m: float,
    n_sub: float,
    n_cover: float | None = None,
    pol: Polarization = "TE",
) -> int:
    """導模數目 / number of guided modes."""
    count = 0
    while True:
        try:
            slab_neff(wavelength_m, n_core, thickness_m, n_sub, n_cover, pol, count)
        except PhysicsError:
            return count
        count += 1
