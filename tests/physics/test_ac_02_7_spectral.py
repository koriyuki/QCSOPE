"""AC-02.7：寬頻光子的偏振相干 ρ_HV ∝ ∫|f(ω)|² e^{iΔφ(ω)} dω（spec §7.8）。
Polarization coherence of a broadband photon through a dispersive wave plate."""

from __future__ import annotations

import math

import numpy as np
import pytest
from phys_helpers import params

from qcsope.errors import PhysicsError
from qcsope.physics import NOMINAL_ENVIRONMENT
from qcsope.physics.components.waveplate import HalfWavePlate, polarization_density
from qcsope.physics.materials import get_material

C = 299_792_458.0
LAM0 = 810e-9
W0 = 2 * math.pi * C / LAM0
QUARTZ = get_material("alpha_quartz")
PLUS = np.array([1.0, 1.0]) / math.sqrt(2)


def _plate(thickness: float) -> tuple[HalfWavePlate, dict]:
    return HalfWavePlate("hwp", "L1", {"material": "alpha_quartz"}), params(
        thickness=thickness, fast_axis_angle=0.0
    )


def _gamma(omega: np.ndarray, d: float) -> np.ndarray:
    lam = 2 * math.pi * C / omega
    dn = np.array([QUARTZ.n(float(x), None, "e") - QUARTZ.n(float(x), None, "o") for x in lam])
    return 2 * math.pi * dn * d / lam


def _model_rho_hv(d: float, sigma_w: float, n: int = 241) -> complex:
    plate, vals = _plate(d)
    w = W0 + np.linspace(-6, 6, n) * sigma_w
    weights = np.exp(-((w - W0) ** 2) / (2 * sigma_w**2))  # |f(ω)|²，等間距 Δω / uniform Δω
    rho = polarization_density(plate, vals, NOMINAL_ENVIRONMENT, 2 * math.pi * C / w, weights, PLUS)
    return complex(rho[0, 1])


def _reference_rho_hv(d: float, sigma_w: float, n: int = 6001) -> complex:
    """獨立的梯形積分：ρ_HV = ½ ∫|f|² e^{−iΓ(ω)} dω / ∫|f|² dω（快軸 0、輸入 |+⟩）。
    Independent trapezoid integral (fast axis 0, input |+⟩)."""
    w = W0 + np.linspace(-8, 8, n) * sigma_w
    f2 = np.exp(-((w - W0) ** 2) / (2 * sigma_w**2))
    integrand = f2 * np.exp(-1j * _gamma(w, d))
    return complex(0.5 * np.trapezoid(integrand, w) / np.trapezoid(f2, w))


@pytest.mark.parametrize("sigma_w", [2e12, 1e13, 3e13])
def test_ac_02_7_coherence_matches_numeric_integral(sigma_w: float) -> None:
    d = 2e-3  # 多階石英片 / multi-order quartz plate
    assert abs(_model_rho_hv(d, sigma_w) - _reference_rho_hv(d, sigma_w)) < 1e-6


def test_ac_02_7_coherence_matches_group_delay_gaussian() -> None:
    """線性化 Γ(ω) ≈ Γ0 + τ (ω − ω0)：|ρ_HV| = ½ exp(−τ² σ_ω² / 2)。
    Linearised: |ρ_HV| = ½ exp(−τ²σ²/2) with τ = dΓ/dω the differential group delay."""
    d, sigma_w = 2e-3, 1.5e13
    h = 1e-4 * W0
    tau = float((_gamma(np.array([W0 + h]), d) - _gamma(np.array([W0 - h]), d))[0] / (2 * h))
    # τ ≈ Δn_g d / c / τ is the group-index difference times d / c
    dng = QUARTZ.group_index(LAM0, None, "e") - QUARTZ.group_index(LAM0, None, "o")
    assert tau == pytest.approx(dng * d / C, rel=1e-3)
    expected = 0.5 * math.exp(-((tau * sigma_w) ** 2) / 2)
    assert abs(_model_rho_hv(d, sigma_w)) == pytest.approx(expected, rel=1e-2)


def test_ac_02_7_coherence_decreases_with_bandwidth_and_thickness() -> None:
    narrow = abs(_model_rho_hv(2e-3, 1e11))
    assert narrow == pytest.approx(0.5, abs=1e-4)
    vals = [abs(_model_rho_hv(2e-3, s)) for s in (5e12, 1.5e13, 3e13)]
    assert vals[0] > vals[1] > vals[2]
    assert abs(_model_rho_hv(4e-3, 1.5e13)) < abs(_model_rho_hv(2e-3, 1.5e13))


def test_ac_02_7_density_matrix_is_physical() -> None:
    plate, vals = _plate(2e-3)
    w = W0 + np.linspace(-5, 5, 101) * 2e13
    rho = polarization_density(
        plate,
        vals,
        NOMINAL_ENVIRONMENT,
        2 * math.pi * C / w,
        np.exp(-(np.linspace(-5, 5, 101) ** 2) / 2),
        PLUS,
    )
    np.testing.assert_allclose(rho, rho.conj().T, atol=1e-15)
    assert np.trace(rho).real == pytest.approx(1.0, abs=1e-12)
    assert np.linalg.eigvalsh(rho).min() > -1e-12
    assert float(np.trace(rho @ rho).real) < 1.0  # 混態 / mixed


def test_ac_02_7_bad_inputs() -> None:
    plate, vals = _plate(2e-3)
    with pytest.raises(PhysicsError):
        polarization_density(plate, vals, NOMINAL_ENVIRONMENT, np.array([LAM0]), np.array([1.0, 2.0]), PLUS)
    with pytest.raises(PhysicsError):
        polarization_density(plate, vals, NOMINAL_ENVIRONMENT, np.array([LAM0]), np.array([0.0]), PLUS)
