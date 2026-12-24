"""PHYS-01、04、05、20：SPDC 的極化週期、JSA 網格與相位匹配類型 / poling period, JSA grid and types (bug.md)."""

from __future__ import annotations

import math

import numpy as np
import pytest
from phys_helpers import params

from qcsope.errors import PhysicsError
from qcsope.physics.sources import spdc
from qcsope.physics.sources.spdc import SPDCSource, joint_spectral_amplitude, phase_matching

T_K = 303.15
BASE = {
    "pump_wavelength": 775e-9,
    "crystal_length": 10e-3,
    "pump_bandwidth": 0.22e12,
    "pump_power": 10e-3,
    "filter_bandwidth": 100e9,
}


def _source(level: str) -> SPDCSource:
    return SPDCSource("s", level, {"crystal": "ppktp", "phase_matching": "type_ii"})


def _natural_mismatch(lam_p: float) -> float:
    """由 KTP 折射率直接計算 k_p − k_s − k_i / k_p − k_s − k_i straight from the KTP indices."""
    n = spdc.get_material("KTP").n
    lam = 2 * lam_p
    return 2 * math.pi * (n(lam_p, T_K, "y") / lam_p - (n(lam, T_K, "y") + n(lam, T_K, "z")) / lam)


@pytest.mark.parametrize("level", ["L1", "L2"])
def test_bug_phys_01_poling_compensates_a_negative_mismatch(level: str) -> None:
    dk = _natural_mismatch(775e-9)
    assert dk < 0
    period = 2 * math.pi / abs(dk)
    assert period == pytest.approx(46e-6, rel=0.05)  # 標準電信波段 PPKTP / the standard telecom source
    src = _source(level)
    matched = src.mean_pairs(params(**BASE, temperature=T_K))
    assert src.mean_pairs(params(**BASE, temperature=T_K, poling_period=period)) == pytest.approx(matched)
    # 失配 1/L 時窄頻效率 sinc²(1/2) / a mismatch of 1/L gives the narrowband sinc²(1/2)
    off = 2 * math.pi / (abs(dk) + 1 / BASE["crystal_length"])
    eta = _source("L1").phase_matching_efficiency(params(**BASE, temperature=T_K, poling_period=off))
    assert eta == pytest.approx(float(np.sinc(0.5 / math.pi)) ** 2, rel=1e-6)


def test_bug_phys_01_poling_without_a_temperature_is_not_ignored() -> None:
    wrong = params(**BASE, poling_period=30e-6)
    assert _source("L1").phase_matching_efficiency(wrong) < 1e-3
    p = params(**BASE, poling_period=45e-6)
    at_default = _source("L1").phase_matching_efficiency(
        params(**BASE, poling_period=45e-6, temperature=293.15)
    )
    assert _source("L1").phase_matching_efficiency(p) == pytest.approx(at_default, rel=1e-12)
    l2 = _source("L2")
    assert l2.phase_matching_efficiency(p) == l2.spectrum(p).phase_matching_efficiency


def _gaussian_purity(sp: float, length: float, a: float, b: float) -> float:
    """全高斯 JSA e^{−αs²−βi²−2γsi} 的解析純度 √(1 − γ²/αβ) / closed form for an all-Gaussian JSA."""
    c = 0.193 * (length / 2) ** 2
    p = 1 / (4 * sp * sp)
    return math.sqrt(1 - (p + c * a * b) ** 2 / ((p + c * a * a) * (p + c * b * b)))


def _sinc_purity(sp: float, length: float, a: float, b: float, n: int = 60) -> float:
    """sinc JSA 在無限頻率範圍的純度，於晶體座標 z 積分（與頻率網格無關）/ purity of the sinc JSA over an
    infinite band, integrated over the crystal coordinates z instead of a frequency grid."""
    z = (np.arange(n) + 0.5) / n * length
    z1, z2, z3 = (x.ravel() for x in np.meshgrid(z, z, z, indexing="ij"))
    z4 = z1 - z2 + z3  # Ω_s − Ω_i 方向的平移不變性 / translation invariance along Ω_s − Ω_i
    ok = (z4 > 0) & (z4 < length)
    z1, z2, z3, z4 = z1[ok], z2[ok], z3[ok], z4[ok]
    j = np.stack([a * (z1 - z4), a * (z3 - z2), b * (z1 - z2)], -1)
    m = np.array([[2.0, 0.0, 1.0], [0.0, 2.0, 1.0], [1.0, 1.0, 2.0]]) / (4 * sp * sp)
    q = np.einsum("ni,ij,nj->n", j, np.linalg.inv(m), j) / 4
    val = np.exp(-q).sum() * (length / n) ** 3 * math.pi**1.5 / math.sqrt(np.linalg.det(m))
    val *= 2 * math.pi / abs(a - b) / length**4
    norm = sp * math.sqrt(2 * math.pi) * (2 * math.pi / length) / abs(a - b)
    return float(val / norm**2)


@pytest.mark.parametrize(
    ("crystal", "lam_p", "bandwidth", "length"),
    [
        ("ppktp", 775e-9, 0.22e12, 1e-3),
        ("ppln", 775e-9, 0.22e12, 1e-3),
        ("bbo", 405e-9, 0.22e12, 1e-3),
        ("ppktp", 775e-9, 10e9, 1e-2),
        ("ppktp", 775e-9, 0.22e12, 1e-2),
    ],
)
def test_bug_phys_04_default_grid_is_converged(
    crystal: str, lam_p: float, bandwidth: float, length: float
) -> None:
    a, b, _, _ = phase_matching(crystal, "type_ii", lam_p, 293.15, 293.15)
    sp = spdc._fwhm_hz_to_sigma(bandwidth)
    gauss = joint_spectral_amplitude(sp, length, a, b, apodization="gaussian")
    assert gauss.purity == pytest.approx(_gaussian_purity(sp, length, a, b), rel=1e-6)
    # sinc 只保留 8 瓣，純度偏高 2 × 1.27 % / only 8 sinc lobes are kept: 2 × 1.27 % high
    sinc = joint_spectral_amplitude(sp, length, a, b)
    assert sinc.purity == pytest.approx(_sinc_purity(sp, length, a, b), rel=0.03)


def test_bug_phys_04_unresolvable_spectrum_is_refused() -> None:
    a, b, _, _ = phase_matching("ppktp", "type_ii", 775e-9, 293.15, 293.15)
    with pytest.raises(PhysicsError) as ei:
        joint_spectral_amplitude(spdc._fwhm_hz_to_sigma(1e8), 1e-3, a, b)
    assert ei.value.code == "PHYS-E004"


@pytest.mark.parametrize(("a", "b"), [(3e-10, 3e-11), (3e-11, 3e-10), (3e-10, -3e-11)])
def test_bug_phys_05_both_axes_cover_the_support(a: float, b: float) -> None:
    js = joint_spectral_amplitude(1e13, 1e-2, a, b, apodization="gaussian")
    assert js.purity == pytest.approx(_gaussian_purity(1e13, 1e-2, a, b), rel=1e-6)
    f = np.abs(js.jsa)
    assert max(f[0].max(), f[-1].max(), f[:, 0].max(), f[:, -1].max()) < 1e-3 * f.max()
    assert js.jsa.shape == (len(js.omega_s), len(js.omega_i))


def test_bug_phys_04_shifted_spectrum_stays_on_the_grid() -> None:
    a, b = 3e-10, -1e-10
    ref = joint_spectral_amplitude(1e12, 1e-2, a, b)
    far = joint_spectral_amplitude(1e12, 1e-2, a, b, dk0=5e4)
    assert far.purity == pytest.approx(ref.purity, rel=1e-9)
    assert far.phase_matching_efficiency == 1.0
    peak = np.unravel_index(np.argmax(np.abs(far.jsa)), far.jsa.shape)
    assert far.omega_s[peak[0]] == pytest.approx(-5e4 / (a - b), rel=0.02)


@pytest.mark.parametrize(("crystal", "kind"), [("bbo", "type_0"), ("bbo", "typo"), ("ppktp", "II")])
def test_bug_phys_20_unsupported_phase_matching_type(crystal: str, kind: str) -> None:
    with pytest.raises(PhysicsError) as ei:
        phase_matching(crystal, kind, 405e-9, 293.15, 293.15)
    assert ei.value.code == "PHYS-E002"
    assert "type_ii" in str(ei.value)
