"""PHYS-02、09、13、14、18：L3 色散、MZI 吸收與相位指令、PBS 消光比 / L3 dispersion, MZI absorption and
phase commands, PBS extinction ratio (bug.md)."""

from __future__ import annotations

import math

import numpy as np
import pytest
from phys_helpers import MZI_SETTINGS, WG_SETTINGS, _mzi_base, params

from qcsope.physics.em.geometry import ChannelGeometry, coupler_supermodes_fd, fd_neff
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.models import MODEL_REGISTRY

C = 299_792_458.0
ENV = EnvironmentSample()
GEOM = ChannelGeometry(700e-9, 300e-9, "Si3N4", "SiO2")


def _mzi(level: str, **changes: float) -> tuple[object, dict[str, object]]:
    base = {k.replace(".", "__"): v for k, v in _mzi_base().items()}
    base.update(changes)
    keep = {k: v for k, v in base.items() if v is not None}
    return MODEL_REGISTRY["mzi"]("x", level, MZI_SETTINGS), params(**keep)


def _beta(lams: np.ndarray, n: np.ndarray, lam0: float) -> tuple[float, float]:
    """由寬範圍多項式擬合 β(ω) = nω/c 求 (n_g, β₂)，不用有限差分模板 / n_g and β₂ from a polynomial fit of
    β(ω) = nω/c over a wide band instead of a finite-difference stencil."""
    w = 2 * math.pi * C / lams
    w0 = 2 * math.pi * C / lam0
    x = (w - w0) / (0.05 * w0)
    c = np.polynomial.polynomial.polyfit(x, n * w / C, 5)
    return float(c[1] / (0.05 * w0) * C), float(2 * c[2] / (0.05 * w0) ** 2)


@pytest.mark.parametrize("lam", [935e-9, 950e-9])
def test_bug_phys_02_l3_dispersion(lam: float) -> None:
    lams = lam * np.linspace(0.96, 1.04, 8)
    ng, b2 = _beta(
        lams, np.array([fd_neff(GEOM, x, resolution_m=20e-9, padding_m=1.6e-6) for x in lams]), lam
    )
    wg = params(length=1e-3, cross_section__width=700e-9, cross_section__height=300e-9)
    got = MODEL_REGISTRY["waveguide"]("x", "L3", WG_SETTINGS).derive_dynamics(wg, ENV, lam)
    assert got.group_delay_s[0] * C / 1e-3 == pytest.approx(ng, rel=1e-3)
    assert got.group_delay_dispersion_s2[0] / 1e-3 == pytest.approx(b2, rel=0.03)
    assert 0.3e-24 < b2 < 0.45e-24
    mzi, p = _mzi("L3")
    ref, p_ref = _mzi("L2")
    delay = mzi.derive_dynamics(p, ENV, lam).group_delay_s[0]
    assert delay == pytest.approx(ref.derive_dynamics(p_ref, ENV, lam).group_delay_s[0], rel=0.02)


def test_bug_phys_02_l3_index_is_smooth_in_wavelength() -> None:
    """不同波長各自取預設網格時 n_eff 也不跳動（多頻格點的相位需要）/ no jumps between wavelengths on their own
    default grids either (the multi-frequency phases need it)."""
    lams = np.linspace(915e-9, 955e-9, 13)
    for f in (lambda x: fd_neff(GEOM, x), lambda x: coupler_supermodes_fd(GEOM, 300e-9, x)[0]):
        n = np.array([f(float(x)) for x in lams])
        resid = n - np.polynomial.Polynomial.fit(lams, n, 3)(lams)
        assert np.abs(resid).max() < 2e-6


@pytest.mark.parametrize("level", ["L1", "L2"])
def test_bug_phys_09_mzi_absorption(level: str) -> None:
    mzi, p = _mzi(level, arm_length=1e-2, waveguide__loss=20.0, waveguide__absorption=30.0)
    t = np.abs(mzi.derive_dynamics(p, ENV, 925e-9).matrix) ** 2
    bare, p0 = _mzi(level, arm_length=1e-2, waveguide__loss=0.0)
    t0 = np.abs(bare.derive_dynamics(p0, ENV, 925e-9).matrix) ** 2
    np.testing.assert_allclose(t, math.exp(-0.5) * t0, rtol=1e-12)
    assert "material_absorption" in mzi.effects_included()


def test_bug_phys_13_drive_power_wins_at_every_level() -> None:
    phi = []
    for level in ("L0", "L1"):
        mzi, p = _mzi(level, internal_phase__power=5e-3, internal_phase__target=0.0)
        phi.append(mzi.phases(p, ENV, 925e-9)[0])
    assert phi[0] == pytest.approx(phi[1], abs=1e-12)
    assert phi[0] > 1.0
    # 沒有功率：用相位指令；0 W 在 L1 是「關閉」，在 L0 視為沒有驅動 / no power: the phase command; 0 W is
    # "off" at L1 and counts as undriven at L0
    for level, power, want in (("L0", None, 0.7), ("L1", None, 0.7), ("L0", 0.0, 0.7), ("L1", 0.0, 0.0)):
        mzi, p = _mzi(level, internal_phase__power=power, internal_phase__target=0.7)
        assert mzi.phases(p, ENV, 925e-9)[0] == pytest.approx(want, abs=1e-12)


@pytest.mark.parametrize("level", ["L0", "L1", "L2"])
@pytest.mark.parametrize("target", [-1.0, -7.0, 2.0, -1e-15])
def test_bug_phys_14_negative_targets_wrap(level: str, target: float) -> None:
    mzi, p = _mzi(level, internal_phase__power=None, internal_phase__target=target)
    phi = mzi.phases(p, ENV, 925e-9)[0]
    assert np.exp(1j * phi) == pytest.approx(np.exp(1j * target), abs=1e-9)
    assert abs(phi) < 2 * math.pi + 1e-9 or level == "L0"
    ps = MODEL_REGISTRY["thermo_optic_phase_shifter"]("p", level, {})
    q = params(length=1e-3, thermal_resistance=1e4, dn_dT=2.45e-5, target_phase=target)
    assert np.exp(1j * ps.phase(q, ENV, 925e-9)) == pytest.approx(np.exp(1j * target), abs=1e-9)


def test_bug_phys_18_zero_db_extinction_ratio() -> None:
    pbs = MODEL_REGISTRY["polarizing_beam_splitter"]("x", "L1", {})

    def split(er_t: float, er_r: float) -> np.ndarray:
        p = params(extinction_ratio_t=er_t, extinction_ratio_r=er_r)
        return np.abs(pbs.derive_dynamics(p, ENV, 925e-9).matrix) ** 2

    for er_r in (20.0, 0.0):
        np.testing.assert_allclose(split(0.0, er_r), split(1e-6, max(er_r, 1e-6)), atol=1e-5)
    np.testing.assert_allclose(split(0.0, 0.0)[[0, 1, 2, 3], [0, 1, 0, 1]], 0.5)
