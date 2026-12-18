"""SPEC-ENV-008：T0 的光譜相位 φ(ω)。光路在頻率格點上重新推導（``LinearOpticalNetwork.spectral``），
路徑相依的延遲與色散改變干涉；結果與逐頻率的解析和一致。

SPEC-ENV-008: the T0 spectral phase φ(ω). The network is re-derived on a frequency grid
(``LinearOpticalNetwork.spectral``); path-dependent delays and dispersion change the interference, and
the engine agrees with the per-frequency analytic sums.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from qcsope.backends.executor import ExecutionSettings
from qcsope.engines.t0.fock import FockEngine, LinearOpticalNetwork, MixedInput

BS = np.array([[1, 1j], [1j, 1]], dtype=np.complex128) / math.sqrt(2.0)


def _gauss(nu: np.ndarray, sigma: float) -> np.ndarray:
    a = np.exp(-0.25 * (nu / sigma) ** 2).astype(np.complex128)
    return np.asarray(a / np.linalg.norm(a), dtype=np.complex128)


def _grid(k: int = 81, sigma: float = 1e12) -> tuple[np.ndarray, np.ndarray]:
    nu = np.linspace(-5.0, 5.0, k) * sigma
    return nu, _gauss(nu, sigma)


def _mzi(nu: np.ndarray, tau: float, nu0: float) -> np.ndarray:
    """不等臂 MZI：S(ν) = BS · diag(1, e^{i2π(ν0+ν)τ}) · BS / unbalanced MZI."""
    return np.stack([BS @ np.diag([1.0, np.exp(2j * math.pi * (nu0 + v) * tau)]) @ BS for v in nu])


def test_spec_env_008_unbalanced_mzi_single_photon_fringe_washes_out() -> None:
    nu, xi = _grid()
    nu0, tau = 3.24e14, 0.6e-12
    sp = _mzi(nu, tau, nu0)
    net = LinearOpticalNetwork(sp[len(nu) // 2], ("a", "b"), ("c", "d"), spectral=sp)
    e = np.eye(2, dtype=np.complex128)
    p = FockEngine().output_distribution(net, [e[0]], internal=xi[:, None])
    exact = float(np.sum(np.abs(xi) ** 2 * np.abs(sp[:, 0, 0]) ** 2))
    assert p[(1, 0)] == pytest.approx(exact, abs=1e-12)
    # 單色（中心頻率）會給出完整條紋；頻寬使條紋對比下降 / monochromatic gives full fringes
    mono = abs(sp[len(nu) // 2][0, 0]) ** 2
    assert abs(p[(1, 0)] - 0.5) < abs(mono - 0.5) - 0.05
    assert sum(p.values()) == pytest.approx(1.0, abs=1e-12)


def test_spec_env_008_hom_dip_from_path_delay() -> None:
    """一臂延遲 τ 後在 50:50 干涉：P(1,1) = (1 − |Σ_k |ξ_k|² e^{i2πν_k τ}|²)/2。
    A delay τ on one input before a 50:50: P(1,1) = (1 − |Σ |ξ|² e^{i2πντ}|²)/2."""
    nu, xi = _grid()
    for tau in (0.0, 0.2e-12, 0.5e-12, 2e-12):
        sp = np.stack([BS @ np.diag([1.0, np.exp(2j * math.pi * v * tau)]) for v in nu])
        net = LinearOpticalNetwork(sp[len(nu) // 2], ("a", "b"), ("c", "d"), spectral=sp)
        e = np.eye(2, dtype=np.complex128)
        p = FockEngine().output_distribution(net, [e[0], e[1]], internal=np.stack([xi, xi], axis=1))
        ov = abs(np.sum(np.abs(xi) ** 2 * np.exp(2j * math.pi * nu * tau))) ** 2
        assert p.get((1, 1), 0.0) == pytest.approx((1.0 - ov) / 2.0, abs=1e-12), tau


def test_spec_env_008_single_bin_equals_monochromatic() -> None:
    rng = np.random.default_rng(2)
    a = rng.normal(size=(3, 3)) + 1j * rng.normal(size=(3, 3))
    u, _ = np.linalg.qr(a)
    s = 0.95 * u
    mono = LinearOpticalNetwork(s, ("a", "b", "c"), ("x", "y", "z"))
    spec = LinearOpticalNetwork(s, ("a", "b", "c"), ("x", "y", "z"), spectral=s[None])
    e = np.eye(3, dtype=np.complex128)
    ph = [e[0], e[1], e[1]]
    p0 = FockEngine().output_distribution(mono, ph)
    p1 = FockEngine().output_distribution(spec, ph, internal=np.ones((1, 3), dtype=np.complex128))
    assert p0.keys() == p1.keys()
    for k, v in p0.items():
        assert p1[k] == pytest.approx(v, abs=1e-12)
    # 混合輸入的條件態也接受頻譜光路 / mixed inputs (shared basis) accept spectral networks too
    mix = [MixedInput(1.0, (e[0],), internal=np.ones((1, 1), dtype=np.complex128))]
    assert FockEngine().mixed_output_distribution(spec, mix)


@pytest.mark.platform_b1  # 使用 B1 驗證平台（spec §5.3.1）/ uses the B1 bench
def test_spec_env_008_spectral_network_rederives_components() -> None:
    from qcsope.engines.t0.network import NetworkBuilder, PortMode
    from qcsope.experiment.presets import _backend

    b = _backend("b1_polarization")
    rd = b.realized
    nb = NetworkBuilder(rd, rd.device.runtime_state(), wavelength_m=810e-9)
    starts = [PortMode("spdc0.signal", "H"), PortMode("spdc0.signal", "V")]
    lams = [790e-9, 810e-9, 830e-9]
    net = nb.spectral_network(starts, lams)
    assert net.spectral is not None
    assert net.spectral.shape[0] == 3
    for lam, mat in zip(lams, net.spectral, strict=True):
        ref = NetworkBuilder(rd, rd.device.runtime_state(), wavelength_m=lam).network(starts, None).S
        assert np.allclose(mat, ref, atol=1e-14)
    assert not np.allclose(net.spectral[0], net.spectral[2])  # 波片延遲色散 / retardance dispersion


@pytest.mark.platform_b1  # 使用 B1 驗證平台（spec §5.3.1）/ uses the B1 bench
def test_spec_env_008_executor_spectral_bins() -> None:
    from qcsope.experiment.presets import _backend, _h_circuit

    b = _backend("b1_polarization")
    qc = _h_circuit()
    p0 = b.exact(qc)
    p1 = b.exact(qc, ExecutionSettings(spectral_bins=1))
    for k, v in p0.items():
        assert p1[k] == pytest.approx(v, abs=1e-9)
    p31 = b.exact(qc, ExecutionSettings(spectral_bins=31))
    assert abs(sum(p31.values()) - sum(p0.values())) < 1e-9


def test_spec_env_008_waveguide_phase_gives_group_delay_and_gvd() -> None:
    """波導在各波長重新推導的傳播相位 φ(ω)：dφ/dω = τ_g（元件回報的群延遲），且有二階項（GVD）。
    The waveguide's propagation phase re-derived per wavelength: dφ/dω = τ_g, with a second-order term."""
    from qcsope.experiment.presets import _backend
    from qcsope.physics import NOMINAL_ENVIRONMENT, build_component, component_params
    from qcsope.physics.base import C_LIGHT

    rd = _backend("p1_single_qubit").realized
    wg = build_component(rd, "rail0")
    params = component_params(rd, "rail0")
    lam0 = 925e-9
    nu0 = C_LIGHT / lam0
    dnu = np.linspace(-0.2e12, 0.2e12, 161)  # 步距 2.5 GHz：τΔν ≪ 1 / fine enough to unwrap
    ph = np.unwrap(
        [
            np.angle(wg.derive_dynamics(params, NOMINAL_ENVIRONMENT, C_LIGHT / (nu0 + d)).matrix[0, 0])
            for d in dnu
        ]
    )
    c2, c1, _ = np.polyfit(2 * math.pi * dnu, ph, 2)
    tau = wg.derive_dynamics(params, NOMINAL_ENVIRONMENT, lam0).group_delay_s[0]
    assert abs(c1) == pytest.approx(tau, rel=1e-3)
    assert abs(c2) > 0.0
