"""通道波導幾何與有效折射率計算（spec §7.2、§7.3）。

Channel-waveguide geometry and effective-index calculations (spec §7.2, §7.3).

* L2：有效折射率法（EIM）——先解垂直 slab（TE），再以其有效折射率解水平 slab（TM，對應 quasi-TE）。
  Effective-index method: vertical slab (TE) first, then the lateral slab (TM, for quasi-TE).
* L3：2D 半向量有限差分（``mode_solver_fd.solve_modes_2d``），格點以子像素平均處理界面。
  2D semi-vectorial finite differences with sub-pixel averaging at interfaces.
* 耦合器超模：兩條相同核心，取最低兩個（偶、奇）模式，κ = (π/λ)(n_even − n_odd)。L2 以 EIM 加水平
  1D 有限差分；L3（``coupler_supermodes_fd``）直接解雙核心截面的 2D 半向量模式，以 x = 0 的對稱面
  分成半域：偶模為 Neumann、奇模為 Dirichlet。
  Coupler supermodes: two identical cores, lowest two (even, odd) modes, κ = (π/λ)(n_even − n_odd).
  L2 uses EIM plus a lateral 1D FD; L3 (``coupler_supermodes_fd``) solves the 2D semi-vectorial modes
  of the two-core cross-section on the half domain x > 0: even = Neumann, odd = Dirichlet at x = 0.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from numpy.typing import NDArray

from qcsope.errors import PhysicsError
from qcsope.physics.em.mode_solver_fd import cell_grid, solve_modes_1d, solve_modes_2d
from qcsope.physics.em.slab import slab_neff
from qcsope.physics.materials import get_material

__all__ = [
    "ChannelGeometry",
    "coupler_supermodes",
    "coupler_supermodes_fd",
    "dispersion_numeric",
    "eim_neff",
    "fd_neff",
    "fd_padding",
    "group_index_numeric",
]


@dataclass(frozen=True, slots=True)
class ChannelGeometry:
    """矩形核心通道波導（完全蝕刻，四周為包覆層）/ rectangular fully-etched channel waveguide.

    Attributes:
        width / height: 核心寬與高（m）/ core width and height (m).
        core / cladding: 材料名稱（``qcsope.physics.materials``）/ material names.
    """

    width: float
    height: float
    core: str
    cladding: str

    def indices(self, wavelength_m: float, temperature_k: float | None) -> tuple[float, float]:
        """(n_core, n_clad) at λ, T."""
        return (
            get_material(self.core).n(wavelength_m, temperature_k),
            get_material(self.cladding).n(wavelength_m, temperature_k),
        )


def _r(x: float) -> float:
    """快取鍵用的四捨五入（12 位有效數字）/ rounding for cache keys (12 significant digits)."""
    return float(f"{x:.12g}")


@lru_cache(maxsize=4096)
def _eim(width: float, height: float, n_core: float, n_clad: float, lam: float) -> float:
    n_slab = slab_neff(lam, n_core, height, n_clad, pol="TE")
    return slab_neff(lam, n_slab, width, n_clad, pol="TM")


def eim_neff(geom: ChannelGeometry, wavelength_m: float, temperature_k: float | None = None) -> float:
    """L2：quasi-TE 基模的有效折射率法 n_eff / effective-index-method n_eff of the quasi-TE mode."""
    n_core, n_clad = geom.indices(wavelength_m, temperature_k)
    return _eim(_r(geom.width), _r(geom.height), _r(n_core), _r(n_clad), _r(wavelength_m))


def _fill_fraction(edges: NDArray[np.float64], lo: float, hi: float) -> NDArray[np.float64]:
    """每個格子與 [lo, hi] 重疊的比例 / overlap fraction of each cell with [lo, hi]."""
    left, right = edges[:-1], edges[1:]
    out: NDArray[np.float64] = np.clip(np.minimum(right, hi) - np.maximum(left, lo), 0.0, None) / (
        right - left
    )
    return out


def _core_grid(size: float, h: float, pad: float) -> tuple[NDArray[np.float64], float]:
    """以核心為中心、格子邊界落在核心邊界上的 1D 網格 / 1D grid centred on the core with cell edges on the
    core edges."""
    n_core = max(2, round(size / h))
    n_pad = max(3, math.ceil(pad * n_core / size))
    half = size * (0.5 + n_pad / n_core)
    return cell_grid(-half, half, n_core + 2 * n_pad)


def fd_padding(wavelength_m: float) -> float:
    """L3 有限差分網格在核心外的預設留白（m）。對 λ 差分時，所有點應共用中心波長的值。
    Default FD padding outside the core (m). When differentiating in λ, use the centre wavelength's value
    for every stencil point."""
    return 1.5 * wavelength_m


@lru_cache(maxsize=256)
def _fd(width: float, height: float, n_core: float, n_clad: float, lam: float, h: float, pad: float) -> float:
    # 格子對齊核心邊界，尺寸只由幾何決定：改變 λ（因而改變 padding）只在場幾乎為零的外側增減格子，
    # n_eff(λ) 才能平滑地微分 / cells align with the core edges and their size depends on the geometry
    # only: a change of λ (hence of the padding) merely adds cells far out, so n_eff(λ) stays smooth
    x, hx = _core_grid(width, h, pad)
    y, hy = _core_grid(height, h, pad)
    fx = _fill_fraction(np.concatenate([x - hx / 2, [x[-1] + hx / 2]]), -width / 2, width / 2)
    fy = _fill_fraction(np.concatenate([y - hy / 2, [y[-1] + hy / 2]]), -height / 2, height / 2)
    frac = np.outer(fy, fx)
    eps = n_clad**2 + (n_core**2 - n_clad**2) * frac
    mode = solve_modes_2d(lam, x, y, np.sqrt(eps), pol="TE")[0]
    return mode.n_eff


def fd_neff(
    geom: ChannelGeometry,
    wavelength_m: float,
    temperature_k: float | None = None,
    resolution_m: float = 20e-9,
    padding_m: float | None = None,
) -> float:
    """L3：2D 有限差分 quasi-TE 基模 n_eff / 2D finite-difference quasi-TE fundamental n_eff."""
    n_core, n_clad = geom.indices(wavelength_m, temperature_k)
    pad = padding_m if padding_m is not None else fd_padding(wavelength_m)
    return _fd(
        _r(geom.width), _r(geom.height), _r(n_core), _r(n_clad), _r(wavelength_m), _r(resolution_m), _r(pad)
    )


@lru_cache(maxsize=4096)
def _supermodes_eim(
    width: float, height: float, gap: float, n_core: float, n_clad: float, lam: float, h: float
) -> tuple[float, float]:
    n_slab = slab_neff(lam, n_core, height, n_clad, pol="TE")
    half = gap / 2 + width + 2.0 * lam
    n = max(64, round(2 * half / h))
    x, hx = cell_grid(-half, half, n)
    edges = np.concatenate([x - hx / 2, [x[-1] + hx / 2]])
    frac = _fill_fraction(edges, -gap / 2 - width, -gap / 2) + _fill_fraction(edges, gap / 2, gap / 2 + width)
    # TM（E 垂直於側壁）：以 1/ε 的加權平均做子像素平滑 / sub-pixel smoothing with averaged 1/ε
    inv_eps = (1.0 - frac) / n_clad**2 + frac / n_slab**2
    profile = 1.0 / np.sqrt(inv_eps)
    modes = solve_modes_1d(lam, x, profile, pol="TM", n_modes=2)
    if len(modes) < 2:
        raise PhysicsError(
            "PHYS-E003",
            "耦合器沒有奇超模",
            "the coupler has no odd supermode",
            f"gap {gap * 1e9:.4g} nm、核心寬 {width * 1e9:.4g} nm 時奇超模已截止；加寬核心、加大 gap 或縮短"
            "波長",
            f"it is cut off at a gap of {gap * 1e9:.4g} nm and a core width of {width * 1e9:.4g} nm; widen "
            "the core or the gap, or shorten the wavelength",
        )
    return modes[0].n_eff, modes[1].n_eff


def coupler_supermodes(
    geom: ChannelGeometry,
    gap_m: float,
    wavelength_m: float,
    temperature_k: float | None = None,
    resolution_m: float = 2e-9,
) -> tuple[float, float]:
    """L2：EIM 加水平 1D 有限差分的偶、奇超模 n_eff / even and odd supermode indices (EIM + lateral FD)."""
    if gap_m <= 0.0:
        raise PhysicsError(
            "PHYS-E004",
            f"耦合器 gap 必須為正（{gap_m}）",
            f"coupler gap must be positive ({gap_m})",
            "給大於 0 的 gap，例如 200 nm（2e-7 m）",
            "give a gap above 0, e.g. 200 nm (2e-7 m)",
        )
    n_core, n_clad = geom.indices(wavelength_m, temperature_k)
    return _supermodes_eim(
        _r(geom.width), _r(geom.height), _r(gap_m), _r(n_core), _r(n_clad), _r(wavelength_m), _r(resolution_m)
    )


@lru_cache(maxsize=256)
def _supermodes_fd(
    width: float, height: float, gap: float, n_core: float, n_clad: float, lam: float, h: float, pad: float
) -> tuple[float, float]:
    # 半域 x ∈ [0, gap/2 + width + pad]：核心佔 [gap/2, gap/2 + width] / half domain, core at x ∈ [g/2, g/2+w]
    # 格子大小不隨 λ 改變（同 _fd）/ the cell size does not depend on λ (as in _fd)
    cell = width / max(2, round(width / h))
    nx = max(16, math.ceil((gap / 2 + width + pad) / cell))
    x, hx = cell_grid(0.0, nx * cell, nx)
    y, hy = _core_grid(height, h, pad)
    fx = _fill_fraction(np.concatenate([x - hx / 2, [x[-1] + hx / 2]]), gap / 2, gap / 2 + width)
    fy = _fill_fraction(np.concatenate([y - hy / 2, [y[-1] + hy / 2]]), -height / 2, height / 2)
    n_grid = np.sqrt(n_clad**2 + (n_core**2 - n_clad**2) * np.outer(fy, fx))
    out = []
    for sym in ("neumann", "dirichlet"):  # 偶、奇（主分量 E_x 對 x = 0）/ even, odd in E_x about x = 0
        try:
            out.append(solve_modes_2d(lam, x, y, n_grid, pol="TE", boundary_x_low=sym)[0].n_eff)
        except PhysicsError as exc:
            if sym == "dirichlet":
                raise PhysicsError(
                    "PHYS-E003",
                    "耦合器沒有奇超模",
                    "the coupler has no odd supermode",
                    f"gap {gap * 1e9:.4g} nm、核心 {width * 1e9:.4g} × {height * 1e9:.4g} nm 時奇超模已截"
                    "止；加大核心或 gap，或縮短波長",
                    f"it is cut off at a gap of {gap * 1e9:.4g} nm and a core of {width * 1e9:.4g} × "
                    f"{height * 1e9:.4g} nm; enlarge the core or the gap, or shorten the wavelength",
                ) from exc
            raise
    return out[0], out[1]


def coupler_supermodes_fd(
    geom: ChannelGeometry,
    gap_m: float,
    wavelength_m: float,
    temperature_k: float | None = None,
    resolution_m: float = 20e-9,
    padding_m: float | None = None,
) -> tuple[float, float]:
    """L3：雙核心截面的 2D 半向量有限差分偶、奇超模 n_eff / even and odd supermode indices from the
    2D semi-vectorial FD solve of the two-core cross-section (half domain with a symmetry plane).

    Raises:
        PhysicsError: PHYS-E004（gap ≤ 0）、PHYS-E003（沒有奇超模）。
    """
    if gap_m <= 0.0:
        raise PhysicsError(
            "PHYS-E004",
            f"耦合器 gap 必須為正（{gap_m}）",
            f"coupler gap must be positive ({gap_m})",
            "給大於 0 的 gap，例如 200 nm（2e-7 m）",
            "give a gap above 0, e.g. 200 nm (2e-7 m)",
        )
    n_core, n_clad = geom.indices(wavelength_m, temperature_k)
    pad = padding_m if padding_m is not None else fd_padding(wavelength_m)
    return _supermodes_fd(
        _r(geom.width),
        _r(geom.height),
        _r(gap_m),
        _r(n_core),
        _r(n_clad),
        _r(wavelength_m),
        _r(resolution_m),
        _r(pad),
    )


def group_index_numeric(neff_of_lambda: object, wavelength_m: float, rel_step: float = 1e-3) -> float:
    """n_g = n − λ dn/dλ，以中央差分 / group index by central difference.

    Args:
        neff_of_lambda: callable λ → n_eff。
    """
    f = neff_of_lambda
    assert callable(f)
    d = wavelength_m * rel_step
    n0 = float(f(wavelength_m))
    dn = (float(f(wavelength_m + d)) - float(f(wavelength_m - d))) / (2 * d)
    return n0 - wavelength_m * dn


def dispersion_numeric(
    neff_of_lambda: Callable[[float], float], wavelength_m: float, rel_step: float = 1e-3
) -> tuple[float, float]:
    """(n_g, β₂)，以三點中央差分：n_g = n − λ n′，β₂ = λ³ n″ / (2π c²)（s²/m）。
    Group index and group-velocity dispersion β₂ = λ³ n″/(2πc²) from a three-point central difference;
    a length L then has group-delay dispersion GDD = dτ_g/dω = β₂ L."""
    d = wavelength_m * rel_step
    n0 = float(neff_of_lambda(wavelength_m))
    n_p, n_m = float(neff_of_lambda(wavelength_m + d)), float(neff_of_lambda(wavelength_m - d))
    dn = (n_p - n_m) / (2 * d)
    d2n = (n_p - 2.0 * n0 + n_m) / (d * d)
    c = 299_792_458.0
    return n0 - wavelength_m * dn, wavelength_m**3 * d2n / (2.0 * math.pi * c * c)
