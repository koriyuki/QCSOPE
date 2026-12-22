"""AC-02.7：寬頻光子的偏振相干 ρ_HV ∝ ∫|f(ω)|² e^{iΔφ(ω)} dω（spec §7.8）。
Polarization coherence of a broadband photon through a dispersive wave plate."""

from __future__ import annotations

import math

import numpy as np
import pytest
from phys_helpers import params

from qcsope.engines.t0.fock import FockEngine, LinearOpticalNetwork, MixedInput
from qcsope.errors import PhysicsError
from qcsope.physics import NOMINAL_ENVIRONMENT
from qcsope.physics.components.waveplate import HalfWavePlate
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


def polarization_density(
    plate: HalfWavePlate,
    vals: dict,
    env: object,
    wavelengths_m: np.ndarray,
    spectral_weights: np.ndarray,
    jones_in: np.ndarray,
) -> np.ndarray:
    """參考式：ρ = Σ_k w_k J(λ_k)|ψ⟩⟨ψ|J(λ_k)† / Σ_k w_k（每個頻率分量用該波長推導的 Jones 矩陣）。
    Reference: the frequency-traced polarization state, each component with its own Jones matrix."""
    lam = np.asarray(wavelengths_m, dtype=float)
    w = np.asarray(spectral_weights, dtype=float)
    if lam.shape != w.shape or lam.ndim != 1 or (w < 0).any() or w.sum() <= 0.0:
        raise PhysicsError("PHYS-E004", "波長與頻譜權重不符", "wavelengths and spectral weights do not match")
    psi = np.asarray(jones_in, dtype=np.complex128).reshape(2)
    rho = np.zeros((2, 2), dtype=np.complex128)
    for lam_k, w_k in zip(lam, w, strict=True):
        out = plate.derive_dynamics(vals, env, float(lam_k)).matrix @ psi  # type: ignore[arg-type]
        rho += w_k * np.outer(out, out.conj())
    return rho / w.sum()


# 分析器：|+⟩ / |+i⟩ 投影到輸出模式 0 / analysers sending |+⟩ / |+i⟩ to output mode 0
_ANALYSE_X = np.array([[1, 1], [1, -1]], dtype=np.complex128) / math.sqrt(2)
_ANALYSE_Y = np.array([[1, -1j], [1, 1j]], dtype=np.complex128) / math.sqrt(2)


def _model_rho_hv(d: float, sigma_w: float, n: int = 241) -> complex:
    """T0 引擎的 ρ_HV：光子帶頻譜內部態，光路在每個頻率格點用該波長推導的波片 Jones 矩陣（spec §7.8：
    偏振退相干由內部模式自動得到）/ ρ_HV from the T0 engine: the photon carries its spectrum as internal
    state and the network uses the plate's Jones matrix derived at each grid frequency."""
    plate, vals = _plate(d)
    w = W0 + np.linspace(-6, 6, n) * sigma_w
    xi = np.exp(-((w - W0) ** 2) / (4 * sigma_w**2)).astype(np.complex128)  # f(ω)，|f|² 高斯 / Gaussian
    xi /= np.linalg.norm(xi)
    jones = np.stack(
        [plate.derive_dynamics(vals, NOMINAL_ENVIRONMENT, 2 * math.pi * C / x).matrix for x in w]
    )
    photon = MixedInput(1.0, (PLUS.astype(np.complex128),), internal=xi[:, None])
    p0 = []
    for analyser in (_ANALYSE_X, _ANALYSE_Y):
        sp = np.einsum("ab,kbc->kac", analyser, jones)
        net = LinearOpticalNetwork(sp[n // 2], ("H", "V"), ("a", "b"), spectral=sp)
        p0.append(FockEngine(2).output_distribution(net, [photon]).get((1, 0), 0.0))
    # ⟨+|ρ|+⟩ = ½ + Re ρ_HV，⟨+i|ρ|+i⟩ = ½ + Im ρ_HV / the two analysers give Re and Im of ρ_HV
    return complex(p0[0] - 0.5, -(p0[1] - 0.5))


def test_ac_02_7_engine_matches_frequency_traced_reference() -> None:
    """T0 引擎與逐頻率 Jones 參考式一致 / the engine agrees with the per-frequency Jones reference."""
    d, sigma_w, n = 2e-3, 1.5e13, 241
    plate, vals = _plate(d)
    w = W0 + np.linspace(-6, 6, n) * sigma_w
    rho = polarization_density(
        plate,
        vals,
        NOMINAL_ENVIRONMENT,
        2 * math.pi * C / w,
        np.exp(-((w - W0) ** 2) / (2 * sigma_w**2)),
        PLUS,
    )
    assert abs(_model_rho_hv(d, sigma_w, n) - complex(rho[0, 1])) < 1e-12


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
