"""AC-02.4 / AC-02.6 與 §7.3：測試 A（MZI、HWP）、消光比與定向耦合器 MUST 測試。
Test A (MZI, HWP), the extinction-ratio formula and the directional-coupler MUST tests."""

from __future__ import annotations

import math

import numpy as np
import pytest
from phys_helpers import DC_SETTINGS, LAM, MZI_SETTINGS, merge, params

from qcsope.physics import NOMINAL_ENVIRONMENT, unitarity_error
from qcsope.physics.components.mzi import MZI, extinction_ratio_from_theta, mzi_matrix
from qcsope.physics.components.waveplate import HalfWavePlate, QuarterWavePlate
from qcsope.physics.em.coupler import DirectionalCoupler, coupler_matrix
from qcsope.physics.materials import get_material

L_C = 27.78e-6


# ------------------------------------------------------------------------------------------ MZI
def _mzi_values(**extra: float) -> dict[str, float]:
    """以 L1 擬合讓兩個耦合器恰為 50:50（κ0 L = π/4）/ an L1 fit making both couplers exactly 50:50."""
    base: dict[str, float] = {}
    for c in ("coupler_a", "coupler_b"):
        base |= {
            f"{c}.gap": 300e-9,
            f"{c}.length": L_C,
            f"{c}.kappa0": math.pi / 4 / L_C,
            f"{c}.kappa_gap0": 300e-9,
            f"{c}.decay_length": 80e-9,
        }
    base |= {
        "waveguide.width": 700e-9,
        "waveguide.height": 300e-9,
        "arm_length": 500e-6,
        "control.internal_phase.length": 200e-6,
        "control.internal_phase.thermal_resistance": 1.0e4,
        "control.internal_phase.dn_dT": 2.45e-5,
        "control.external_phase.length": 200e-6,
        "control.external_phase.thermal_resistance": 1.0e4,
        "external_phase.power": 0.0,
    }
    return base | extra


def _p_out(values: dict[str, float], fidelity: str = "L1") -> tuple[float, float]:
    """in0 入射時兩個輸出埠的功率 / output powers for light in in0."""
    s = MZI("mzi", fidelity, MZI_SETTINGS).derive_dynamics(params(**values), NOMINAL_ENVIRONMENT, LAM).matrix
    return float(abs(s[0, 0]) ** 2), float(abs(s[1, 0]) ** 2)


def test_ac_02_4_mzi_cos2_fringe_with_balanced_couplers() -> None:
    """(1) 50:50 下掃描 φ_int：P_out1 = cos²(φ/2)，φ = 2π (dn/dT) R_th L P / λ。
    With 50:50 couplers the internal-phase sweep gives P_out1 = cos²(φ/2)."""
    dndt, r_th, length = 2.45e-5, 1.0e4, 200e-6
    p_pi = LAM / (2 * dndt * r_th * length)
    for power in np.linspace(0.0, 2 * p_pi, 17):
        phi = 2 * math.pi * dndt * r_th * length * power / LAM
        p0, p1 = _p_out(_mzi_values(**{"internal_phase.power": float(power)}))
        assert p1 == pytest.approx(math.cos(phi / 2) ** 2, abs=1e-12)
        assert p0 + p1 == pytest.approx(1.0, abs=1e-12)


def test_ac_02_4_mzi_l0_follows_command() -> None:
    for target in (0.0, 0.5, math.pi / 2, math.pi):
        vals = {"internal_phase.target": target, "external_phase.target": 0.0}
        _p0, p1 = _p_out(vals, "L0")
        assert p1 == pytest.approx(math.cos(target / 2) ** 2, abs=1e-14)


@pytest.mark.parametrize(
    ("name", "change"),
    [
        ("dn_dT", {"control.internal_phase.dn_dT": 2.0e-5}),
        ("arm_length_mismatch", {"arm_length_mismatch": 50e-9}),
        ("gap", {"coupler_a.gap": 320e-9, "coupler_b.gap": 320e-9}),
        ("thermal_resistance", {"control.internal_phase.thermal_resistance": 1.2e4}),
    ],
)
def test_ac_02_4_mzi_parameters_change_output(name: str, change: dict[str, float]) -> None:
    """(2) 改變 dn/dT、臂長、gap 使輸出依模型改變 / dn/dT, arm length and gap change the output."""
    ref = _mzi_values(**{"internal_phase.power": 3e-3})
    p_ref = _p_out(ref)[1]
    p_new = _p_out(ref | change)[1]
    assert abs(p_new - p_ref) > 1e-4, name


def test_ac_02_4_mzi_arm_mismatch_phase_is_physical() -> None:
    """Δ_arm 造成 Δφ = 2π n_eff Δ / λ（n_eff 由 EIM 求得）/ arm mismatch phase uses the EIM n_eff."""
    from qcsope.physics.em.geometry import ChannelGeometry, eim_neff

    neff = eim_neff(ChannelGeometry(700e-9, 300e-9, "Si3N4", "SiO2"), LAM)
    delta = LAM / neff / 2  # Δφ = π
    _p0, p1 = _p_out(_mzi_values(**{"internal_phase.power": 0.0, "arm_length_mismatch": delta}))
    assert p1 == pytest.approx(0.0, abs=1e-10)


def test_ac_02_4_mzi_l2_uses_supermodes() -> None:
    """L2 由超模求 θ：27.78 µm 在 925 nm 時接近 50:50 / L2 coupling from supermodes ≈ 50:50."""
    vals = {k: v for k, v in _mzi_values().items() if "kappa" not in k and "decay" not in k}
    th = MZI("mzi", "L2", MZI_SETTINGS).coupler_thetas(params(**vals), NOMINAL_ENVIRONMENT, LAM)
    assert th[0] == pytest.approx(math.pi / 4, abs=2e-3)


def _er_numeric(delta_theta: float) -> float:
    """數值掃描 φ_int 找最大 P_out1/P_out0（消光設定）/ numeric sweep for the extinction setting."""
    th = math.pi / 4 + delta_theta
    phis = np.linspace(-0.2, 0.2, 4001)
    ratios = []
    for phi in phis:
        s = mzi_matrix(th, th, float(phi), 0.0)
        ratios.append(abs(s[1, 0]) ** 2 / abs(s[0, 0]) ** 2)
    return float(max(ratios))


@pytest.mark.parametrize("delta_theta", [0.005, 0.01, 0.02, 0.05, -0.03])
def test_ac_02_6_extinction_ratio_formula(delta_theta: float) -> None:
    """(3) ER = 1/tan²(2δθ)，與數值結果相差 < 1 % / ER agrees with the numeric sweep to < 1 %."""
    er = extinction_ratio_from_theta(delta_theta)
    assert _er_numeric(delta_theta) == pytest.approx(er, rel=1e-2)


def test_ac_02_6_extinction_ratio_from_physical_gap_error() -> None:
    """gap 偏移 → δθ（L1 物理）→ ER 有限且符合解析式 / a gap error gives a finite ER per the formula."""
    vals = _mzi_values(**{"coupler_gap_deviation": -8e-9})
    mzi = MZI("mzi", "L1", MZI_SETTINGS)
    th_a, th_b = mzi.coupler_thetas(params(**vals), NOMINAL_ENVIRONMENT, LAM)
    assert th_a == pytest.approx(th_b)
    dtheta = th_a - math.pi / 4
    assert dtheta > 0.0  # 較小 gap → 較強耦合 / smaller gap → stronger coupling
    er = extinction_ratio_from_theta(dtheta)
    assert math.isfinite(er)
    assert _er_numeric(dtheta) == pytest.approx(er, rel=1e-2)
    assert extinction_ratio_from_theta(0.0) == math.inf


# ----------------------------------------------------------------------------------- HWP (Test A)
LAM_B = 810e-9
QUARTZ = get_material("alpha_quartz")
D_HWP = 45.57e-6


def _jones_closed_form(theta: float, gamma: float) -> np.ndarray:
    """獨立推導的 Jones 矩陣 / independently written closed-form Jones matrix."""
    c, s = math.cos(gamma / 2), math.sin(gamma / 2)
    return np.array(
        [
            [c - 1j * s * math.cos(2 * theta), -1j * s * math.sin(2 * theta)],
            [-1j * s * math.sin(2 * theta), c + 1j * s * math.cos(2 * theta)],
        ]
    )


def _gamma(d: float, dn: float | None = None) -> float:
    dn = dn if dn is not None else QUARTZ.n(LAM_B, None, "e") - QUARTZ.n(LAM_B, None, "o")
    return 2 * math.pi * dn * d / LAM_B


def _hwp(theta_deg: float, **extra: float) -> np.ndarray:
    vals = {"thickness": D_HWP, "fast_axis_angle": math.radians(theta_deg)} | extra
    plate = HalfWavePlate("hwp", "L1", {"material": "alpha_quartz"})
    return plate.derive_dynamics(params(**vals), NOMINAL_ENVIRONMENT, LAM_B).matrix


def _p_plus(j: np.ndarray) -> float:
    out = j @ np.array([1.0, 0.0])
    plus = np.array([1.0, 1.0]) / math.sqrt(2)
    return float(abs(np.vdot(plus, out)) ** 2)


def test_ac_02_4_hwp_retardance_is_half_wave() -> None:
    """45.57 µm 石英在 810 nm 為零階半波片 / 45.57 µm quartz is a zero-order HWP at 810 nm."""
    assert _gamma(D_HWP) == pytest.approx(math.pi, abs=2e-2)


def test_ac_02_4_hwp_22_5_maps_h_to_plus() -> None:
    assert _p_plus(_hwp(22.5)) > 0.9999


@pytest.mark.parametrize("theta_deg", [20.0, 25.0])
def test_ac_02_4_hwp_off_angle_deviates(theta_deg: float) -> None:
    p = _p_plus(_hwp(theta_deg))
    assert 0.9 < p < 0.995
    assert p == pytest.approx(_p_plus(_jones_closed_form(math.radians(theta_deg), _gamma(D_HWP))), abs=1e-12)


@pytest.mark.parametrize("theta_deg", [0.0, 10.0, 20.0, 22.5, 25.0, 45.0, 67.5])
@pytest.mark.parametrize("thickness", [D_HWP, 0.98 * D_HWP, 1.03 * D_HWP])
def test_ac_02_4_hwp_matches_analytic_jones(theta_deg: float, thickness: float) -> None:
    """所有輸出與解析 Jones 計算相差 < 1e-12 / all outputs agree with analytic Jones to < 1e-12."""
    j = _hwp(theta_deg, thickness=thickness)
    ref = _jones_closed_form(math.radians(theta_deg), _gamma(thickness))
    assert float(np.max(np.abs(j - ref))) < 1e-12
    assert unitarity_error(j) < 1e-12


def test_ac_02_4_hwp_thickness_and_index_change_result() -> None:
    """改變厚度或折射率（雙折射）使結果依模型改變 / thickness or index changes alter the result."""
    p_ref = _p_plus(_hwp(22.5))
    p_thick = _p_plus(_hwp(22.5, thickness=1.05 * D_HWP))
    dn_alt = 0.0095
    p_index = _p_plus(_hwp(22.5, birefringence=dn_alt))
    assert p_thick < p_ref - 1e-4
    assert p_index < p_ref - 1e-4
    ref = _jones_closed_form(math.radians(22.5), _gamma(D_HWP, dn_alt))
    assert p_index == pytest.approx(_p_plus(ref), abs=1e-12)


def test_ac_02_4_hwp_l2_angle_error_and_temperature() -> None:
    """L2：旋轉台誤差與溫度改變 Jones 矩陣 / L2: stage error and temperature change the matrix."""
    from qcsope.physics import EnvironmentSample

    vals = params(thickness=D_HWP, fast_axis_angle=math.radians(22.5))
    plate = HalfWavePlate("hwp", "L2", {"material": "alpha_quartz"})
    j0 = plate.derive_dynamics(vals, NOMINAL_ENVIRONMENT, LAM_B).matrix
    err = math.radians(0.5)
    j1 = plate.derive_dynamics(vals, EnvironmentSample.of({"hwp.angle_error": err}), LAM_B).matrix
    ref = _jones_closed_form(math.radians(22.5) + err, _gamma(D_HWP))
    assert float(np.max(np.abs(j1 - ref))) < 1e-12
    j2 = plate.derive_dynamics(vals, EnvironmentSample.of({"hwp.temperature": 330.0}), LAM_B).matrix
    assert float(np.max(np.abs(j2 - j0))) > 1e-8


def test_ac_02_4_qwp_makes_circular() -> None:
    """QWP 45°：|H⟩ → 圓偏振 / QWP at 45° maps |H⟩ to circular."""
    plate = QuarterWavePlate("qwp", "L1", {"material": "alpha_quartz"})
    j = plate.derive_dynamics(
        params(thickness=22.78e-6, fast_axis_angle=math.radians(45)), NOMINAL_ENVIRONMENT, LAM_B
    ).matrix
    out = j @ np.array([1.0, 0.0])
    assert abs(out[0]) ** 2 == pytest.approx(0.5, abs=1e-3)
    assert abs(abs(np.angle(out[1] / out[0])) - math.pi / 2) < 2e-2


def test_ac_02_4_calibrated_retardance_scales_with_dispersion() -> None:
    """校正的 Γ（設計波長下量測）依色散縮放到其他波長 / calibrated Γ scales with dispersion."""
    plate = HalfWavePlate("hwp", "L1", {"material": "alpha_quartz"})
    vals = merge(
        params(thickness=D_HWP, fast_axis_angle=0.0, design_wavelength=LAM_B),
        params("calibration", retardance=3.10),
    )
    assert plate.retardance(vals, NOMINAL_ENVIRONMENT, LAM_B) == pytest.approx(3.10, abs=1e-12)
    g_model = plate.retardance(params(thickness=D_HWP), NOMINAL_ENVIRONMENT, 830e-9)
    g_model_d = plate.retardance(params(thickness=D_HWP), NOMINAL_ENVIRONMENT, LAM_B)
    assert plate.retardance(vals, NOMINAL_ENVIRONMENT, 830e-9) == pytest.approx(
        3.10 * g_model / g_model_d, rel=1e-12
    )


# ----------------------------------------------------------------------- directional coupler §7.3
DC_GEOM = {"waveguide.width": 700e-9, "waveguide.height": 300e-9}


def _dc_cross(fidelity: str, gap: float, length: float = L_C, **extra: float) -> float:
    vals = params(**({"gap": gap, "length": length} | DC_GEOM | extra))
    s = DirectionalCoupler("dc", fidelity, DC_SETTINGS).derive_dynamics(vals, NOMINAL_ENVIRONMENT, LAM).matrix
    return float(abs(s[1, 0]) ** 2)


@pytest.mark.parametrize("fidelity", ["L1", "L2"])
def test_7_3_coupler_unitary_and_gap_dependent(fidelity: str) -> None:
    vals = params(**({"gap": 300e-9, "length": L_C} | DC_GEOM))
    s = DirectionalCoupler("dc", fidelity, DC_SETTINGS).derive_dynamics(vals, NOMINAL_ENVIRONMENT, LAM).matrix
    assert unitarity_error(s) < 1e-12
    assert abs(s[1, 0]) ** 2 == pytest.approx(0.5, abs=5e-3)
    assert _dc_cross(fidelity, 280e-9) > _dc_cross(fidelity, 300e-9) > _dc_cross(fidelity, 320e-9)


def test_7_3_coupler_l1_fit_tracks_l2() -> None:
    """L1 自動擬合在 ±20 nm 內與 L2 超模一致 / the automatic L1 fit tracks L2 within ±20 nm."""
    for gap in (290e-9, 300e-9, 310e-9):
        assert _dc_cross("L1", gap) == pytest.approx(_dc_cross("L2", gap), abs=5e-3)


def test_7_3_coupler_calibration_and_loss() -> None:
    vals = merge(params(gap=300e-9, length=L_C, excess_loss=0.1), params("calibration", coupling_angle=0.7))
    s = DirectionalCoupler("dc", "L1").derive_dynamics(vals, NOMINAL_ENVIRONMENT, LAM).matrix
    np.testing.assert_allclose(s, coupler_matrix(0.7, 10 ** (-0.1 / 20)), atol=1e-15)


def test_7_3_gap_sampling_matches_linearization() -> None:
    """σ_gap = 5 nm 抽樣：分光比的均值與標準差符合解析線性化。
    Sampling σ_gap = 5 nm: mean and std of the splitting match the analytic linearization."""
    kappa0, gap0, d_decay = math.pi / 4 / L_C, 300e-9, 80e-9
    fit = {"kappa0": kappa0, "kappa_gap0": gap0, "decay_length": d_decay}
    rng = np.random.default_rng(20271)
    sigma = 5e-9
    gaps = gap0 + sigma * rng.standard_normal(4000)
    samples = np.array([_dc_cross("L1", float(g), **fit) for g in gaps])
    theta0 = kappa0 * L_C
    # P = sin²θ，θ(g) = θ0 e^{−(g−g0)/d} → dP/dg = sin 2θ0 · (−θ0/d)
    slope = math.sin(2 * theta0) * (-theta0 / d_decay)
    std_lin = abs(slope) * sigma
    assert float(samples.std()) == pytest.approx(std_lin, rel=0.05)
    assert float(samples.mean()) == pytest.approx(
        math.sin(theta0) ** 2, abs=4 * std_lin / math.sqrt(gaps.size) + 2e-3
    )
