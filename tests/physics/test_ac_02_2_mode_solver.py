"""AC-02.2：有限差分模式求解器對解析 slab 的精度與網格收斂（spec §7.2）。
Finite-difference mode-solver accuracy against the analytic slab, and grid convergence."""

from __future__ import annotations

import math

import numpy as np
import pytest

from qcsope.errors import PhysicsError
from qcsope.physics.em.geometry import ChannelGeometry, coupler_supermodes, eim_neff, fd_neff
from qcsope.physics.em.mode_solver_fd import cell_grid, overlap, solve_modes_1d, solve_modes_2d
from qcsope.physics.em.slab import slab_mode_count, slab_neff

LAM = 1550e-9
N_CORE, N_CLAD, D = 1.9963, 1.4440, 400e-9  # SiN 核心、SiO₂ 包覆 / SiN core in SiO₂
WINDOW = 4e-6


def _slab_profile(n: int) -> tuple[np.ndarray, np.ndarray]:
    x, _ = cell_grid(-WINDOW / 2, WINDOW / 2, n)
    return x, np.where(np.abs(x) < D / 2, N_CORE, N_CLAD)


def _fd_error(pol: str, n: int) -> float:
    x, prof = _slab_profile(n)
    fd = solve_modes_1d(LAM, x, prof, pol=pol)[0].n_eff  # type: ignore[arg-type]
    return abs(fd - slab_neff(LAM, N_CORE, D, N_CLAD, pol=pol))  # type: ignore[arg-type]


def test_ac_02_2_analytic_slab_symmetry_and_cutoff() -> None:
    """解析解：TE > TM，薄 slab 只有一個模式，對稱 slab 基模無截止。
    Analytic: TE above TM, a thin slab is single-mode, the symmetric fundamental has no cutoff."""
    te = slab_neff(LAM, N_CORE, D, N_CLAD, pol="TE")
    tm = slab_neff(LAM, N_CORE, D, N_CLAD, pol="TM")
    assert N_CLAD < tm < te < N_CORE
    assert slab_mode_count(LAM, N_CORE, D, N_CLAD) == 1
    assert slab_mode_count(LAM, N_CORE, 2e-6, N_CLAD) > 2
    assert slab_neff(LAM, N_CORE, 20e-9, N_CLAD) > N_CLAD  # 對稱無截止 / no cutoff


def test_ac_02_2_analytic_slab_dispersion_relation() -> None:
    """直接代回 TE 色散關係 tan(κd/2) = γ/κ / plug back into the TE dispersion relation."""
    k0 = 2 * math.pi / LAM
    n = slab_neff(LAM, N_CORE, D, N_CLAD, pol="TE")
    kappa = k0 * math.sqrt(N_CORE**2 - n**2)
    gamma = k0 * math.sqrt(n**2 - N_CLAD**2)
    assert math.tan(kappa * D / 2) == pytest.approx(gamma / kappa, rel=1e-10)


def test_ac_02_2_asymmetric_slab_cutoff_raises() -> None:
    """非對稱 slab（SiN on SiO₂, 空氣覆蓋）太薄時截止 / thin asymmetric slab is below cutoff."""
    with pytest.raises(PhysicsError) as exc:
        slab_neff(LAM, N_CORE, 20e-9, N_CLAD, n_cover=1.0)
    assert exc.value.code == "PHYS-E003"
    with pytest.raises(PhysicsError):
        slab_neff(LAM, 1.4, D, N_CLAD)


@pytest.mark.parametrize("pol", ["TE", "TM"])
def test_ac_02_2_fd_slab_matches_analytic(pol: str) -> None:
    """L3 求解器與解析解相差 < 1e-4 / FD agrees with the analytic slab to < 1e-4."""
    assert _fd_error(pol, 800) < 1e-4


@pytest.mark.parametrize("pol", ["TE", "TM"])
def test_ac_02_2_fd_grid_convergence(pol: str) -> None:
    """網格加密兩倍誤差下降約四倍（二階）/ halving h reduces the error ~4× (second order)."""
    e1, e2, e3 = _fd_error(pol, 200), _fd_error(pol, 400), _fd_error(pol, 800)
    assert e1 > e2 > e3
    order = math.log2(e2 / e3)
    assert 1.6 < order < 2.6


def test_ac_02_2_fd_higher_modes() -> None:
    """厚 slab 的高階模式也與解析解一致 / higher modes of a thick slab match."""
    d = 1.5e-6
    x, _ = cell_grid(-4e-6, 4e-6, 1600)
    prof = np.where(np.abs(x) < d / 2, N_CORE, N_CLAD)
    modes = solve_modes_1d(LAM, x, prof, pol="TE", n_modes=3)
    assert len(modes) == 3
    for m, sol in enumerate(modes):
        assert sol.n_eff == pytest.approx(slab_neff(LAM, N_CORE, d, N_CLAD, pol="TE", mode=m), abs=2e-4)
    # 正交 / orthogonal
    assert overlap(modes[0], modes[1]) < 1e-10


def test_ac_02_2_fd_no_guided_mode() -> None:
    x, _ = cell_grid(-1e-6, 1e-6, 100)
    with pytest.raises(PhysicsError) as exc:
        solve_modes_1d(LAM, x, np.full_like(x, 1.444))
    assert exc.value.code == "PHYS-E003"


def test_ac_02_2_fd_2d_reduces_to_1d() -> None:
    """x 方向均勻 + Neumann 邊界時 2D 求解等於 1D / a laterally uniform 2D problem equals 1D."""
    y, _ = cell_grid(-WINDOW / 2, WINDOW / 2, 200)
    x, _ = cell_grid(-0.5e-6, 0.5e-6, 6)
    prof_y = np.where(np.abs(y) < D / 2, N_CORE, N_CLAD)
    grid = np.repeat(prof_y[:, None], x.size, axis=1)
    for pol_2d, pol_1d in (("TE", "TE"), ("TM", "TM")):
        two = solve_modes_2d(LAM, x, y, grid, pol=pol_2d, boundary_x="neumann")[0]  # type: ignore[arg-type]
        one = solve_modes_1d(LAM, y, prof_y, pol=pol_1d)[0]  # type: ignore[arg-type]
        assert two.n_eff == pytest.approx(one.n_eff, abs=1e-10)


def test_ac_02_2_channel_fd_converges_and_agrees_with_eim() -> None:
    """2D 通道波導：網格收斂且與 EIM 接近（EIM 系統性偏高）。
    2D channel: grid convergence, close to the EIM (which over-estimates)."""
    geom = ChannelGeometry(700e-9, 300e-9, "Si3N4", "SiO2")
    lam = 925e-9
    coarse = fd_neff(geom, lam, resolution_m=40e-9, padding_m=1.0e-6)
    mid = fd_neff(geom, lam, resolution_m=20e-9, padding_m=1.0e-6)
    fine = fd_neff(geom, lam, resolution_m=10e-9, padding_m=1.0e-6)
    assert abs(fine - mid) < abs(mid - coarse)
    assert abs(fine - mid) < 2e-3
    eim = eim_neff(geom, lam)
    assert eim > fine
    assert eim - fine < 0.02


def test_ac_02_2_supermodes_split_and_decay_with_gap() -> None:
    geom = ChannelGeometry(700e-9, 300e-9, "Si3N4", "SiO2")
    splits = []
    for gap in (200e-9, 300e-9, 400e-9):
        ne, no = coupler_supermodes(geom, gap, 925e-9)
        assert ne > no
        splits.append(ne - no)
    assert splits[0] > splits[1] > splits[2]
    # 近似指數衰減：相鄰比值接近 / roughly exponential decay
    r1, r2 = splits[0] / splits[1], splits[1] / splits[2]
    assert r1 == pytest.approx(r2, rel=0.15)
    with pytest.raises(PhysicsError):
        coupler_supermodes(geom, 0.0, 925e-9)
