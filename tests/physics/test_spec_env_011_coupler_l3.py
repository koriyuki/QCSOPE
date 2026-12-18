"""SPEC-ENV-011：L3 定向耦合器以雙核心截面的 2D 半向量有限差分超模求 κ（spec §7.3）。

SPEC-ENV-011: the L3 directional coupler takes κ from 2D semi-vectorial FD supermodes of the
two-core cross-section (spec §7.3), instead of the L2 effective-index method.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from qcsope.errors import PhysicsError
from qcsope.physics.em.coupler import coupler_theta
from qcsope.physics.em.geometry import (
    ChannelGeometry,
    _fill_fraction,
    coupler_supermodes,
    coupler_supermodes_fd,
    fd_neff,
)
from qcsope.physics.em.mode_solver_fd import cell_grid, solve_modes_2d

LAM = 925e-9
GEOM = ChannelGeometry(700e-9, 300e-9, "Si3N4", "SiO2")  # p1 的 wg_sin_925 截面 / p1's cross-section


def _full_domain(gap: float, h: float, pad: float) -> tuple[float, float]:
    """全域（兩核心）2D 求解的前兩個模式，作為對稱面半域的獨立參考 / full two-core reference."""
    n_core, n_clad = GEOM.indices(LAM, None)
    half = gap / 2 + GEOM.width + pad
    nx = round(2 * half / h)
    ny = round((GEOM.height + 2 * pad) / h)
    x, hx = cell_grid(-half, half, nx)
    y, hy = cell_grid(-(GEOM.height / 2 + pad), GEOM.height / 2 + pad, ny)
    ex = np.concatenate([x - hx / 2, [x[-1] + hx / 2]])
    fx = _fill_fraction(ex, -gap / 2 - GEOM.width, -gap / 2) + _fill_fraction(
        ex, gap / 2, gap / 2 + GEOM.width
    )
    fy = _fill_fraction(np.concatenate([y - hy / 2, [y[-1] + hy / 2]]), -GEOM.height / 2, GEOM.height / 2)
    n_grid = np.sqrt(n_clad**2 + (n_core**2 - n_clad**2) * np.outer(fy, fx))
    modes = solve_modes_2d(LAM, x, y, n_grid, pol="TE", n_modes=2)
    # 偶模 E_x 對 x = 0 對稱 / the even mode is symmetric in x
    f0 = modes[0].field
    assert np.allclose(f0, f0[:, ::-1], atol=1e-6 * np.abs(f0).max())
    return modes[0].n_eff, modes[1].n_eff


def test_spec_env_011_half_domain_matches_full_domain() -> None:
    """對稱面（偶 = Neumann、奇 = Dirichlet）的半域解等於全域兩核心 2D 解 / the symmetry-plane half
    domain reproduces the full two-core 2D solve."""
    h, pad = 25e-9, 1.0e-6
    even, odd = coupler_supermodes_fd(GEOM, 300e-9, LAM, resolution_m=h, padding_m=pad)
    ref_even, ref_odd = _full_domain(300e-9, h, pad)
    assert even == pytest.approx(ref_even, abs=1e-9)
    assert odd == pytest.approx(ref_odd, abs=1e-9)


def test_spec_env_011_supermodes_bracket_single_core_and_decay() -> None:
    """n_odd < n_single < n_even；κ 隨 gap 指數下降；大 gap 時兩超模收斂到單核心 n_eff。
    n_odd < n_single < n_even, κ decays with the gap, and both tend to the single-core index."""
    single = fd_neff(GEOM, LAM)
    kappas = []
    for gap in (200e-9, 300e-9, 400e-9):
        even, odd = coupler_supermodes_fd(GEOM, gap, LAM)
        assert odd < single + 2e-4
        assert even > single
        kappas.append(math.pi / LAM * (even - odd))
    assert kappas[0] > kappas[1] > kappas[2] > 0
    # 指數衰減：相鄰比例相近 / exponential: neighbouring ratios agree
    assert kappas[0] / kappas[1] == pytest.approx(kappas[1] / kappas[2], rel=0.25)
    even, odd = coupler_supermodes_fd(GEOM, 2.0e-6, LAM)
    assert even - odd < 1e-6
    assert even == pytest.approx(single, abs=5e-4)


def test_spec_env_011_l3_grid_convergence() -> None:
    """κ 在 20 nm 與 10 nm 網格之間相差 < 5 % / κ changes < 5 % from a 20 nm to a 10 nm grid."""
    k20 = np.subtract(*coupler_supermodes_fd(GEOM, 300e-9, LAM, resolution_m=20e-9))
    k10 = np.subtract(*coupler_supermodes_fd(GEOM, 300e-9, LAM, resolution_m=10e-9))
    assert float(k20) == pytest.approx(float(k10), rel=0.05)


def test_spec_env_011_coupler_theta_l3_uses_2d() -> None:
    """``coupler_theta`` 的 L3 走 2D 超模、L2 走 EIM；EIM 高估弱導 SiN 的 κ（約 30 %）。
    L3 uses the 2D supermodes, L2 the EIM; the EIM overestimates κ in weakly guiding SiN."""
    kw = {"gap_m": 300e-9, "length_m": 27.78e-6, "wavelength_m": LAM, "geometry": GEOM}
    th3 = coupler_theta("L3", **kw)
    th2 = coupler_theta("L2", **kw)
    even, odd = coupler_supermodes_fd(GEOM, 300e-9, LAM)
    assert th3 == pytest.approx(math.pi / LAM * (even - odd) * 27.78e-6, rel=1e-12)
    e2, o2 = coupler_supermodes(GEOM, 300e-9, LAM)
    assert th2 == pytest.approx(math.pi / LAM * (e2 - o2) * 27.78e-6, rel=1e-12)
    assert 1.1 < th2 / th3 < 1.6


def test_spec_env_011_l3_gap_must_be_positive() -> None:
    with pytest.raises(PhysicsError) as ei:
        coupler_supermodes_fd(GEOM, 0.0, LAM)
    assert ei.value.code == "PHYS-E004"
