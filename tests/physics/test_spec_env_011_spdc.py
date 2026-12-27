"""SPEC-ENV-011：SPDC 的 BBO 晶體、晶體溫度的相位失配與高斯時間波包（spec §7.11）。

SPEC-ENV-011: SPDC with a BBO crystal, crystal-temperature phase mismatch and Gaussian wavepackets.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from phys_helpers import params

from qcsope.backends.executor import _packet
from qcsope.engines.t0.wavepacket import ExponentialWavepacket, GaussianWavepacket, overlap
from qcsope.errors import PhysicsError
from qcsope.experiment.presets import device_path
from qcsope.hardware import load_device
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.materials.sellmeier import get_material
from qcsope.physics.models import build_component, component_params
from qcsope.physics.sources.spdc import SPDCSource, phase_matching

PPKTP_1550 = {"pump_wavelength": 775e-9, "crystal_length": 10e-3, "pump_bandwidth": 0.44 / 2e-12}
BBO_810 = {"pump_wavelength": 405e-9, "crystal_length": 2e-3, "pump_bandwidth": 0.44 / 200e-15}


def _spdc(level: str, crystal: str = "ppktp", pm: str = "type_ii") -> SPDCSource:
    return SPDCSource("spdc0", level, {"crystal": crystal, "phase_matching": pm, "apodization": "none"})


def test_spec_env_011_bbo_indices_eimerl() -> None:
    """BBO 的 Sellmeier（Eimerl 1987）：n_o(1064) ≈ 1.6545，n_e ≈ 1.5392 / BBO Sellmeier check."""
    bbo = get_material("BBO")
    assert bbo.n(1064e-9, axis="o") == pytest.approx(1.6545, abs=2e-4)
    assert bbo.n(1064e-9, axis="e") == pytest.approx(1.5392, abs=2e-4)


@pytest.mark.parametrize("pm", ["type_i", "type_ii"])
def test_spec_env_011_bbo_cut_angle_matches(pm: str) -> None:
    """解出的切角使匹配溫度下 Δk₀ = 0，且落在已知範圍（405→810 nm：type-I ≈ 29°，type-II ≈ 41°）。
    The solved cut angle zeroes Δk₀ and lies near the known 29° / 41° for 405 → 810 nm."""
    _, _, dk0, theta = phase_matching("bbo", pm, 405e-9, 293.15, 293.15)
    assert theta is not None
    assert abs(dk0) < 1e-3  # rad/m
    expect = 29.0 if pm == "type_i" else 41.0
    assert math.degrees(theta) == pytest.approx(expect, abs=1.5)


def test_spec_env_011_bbo_unmatchable_raises() -> None:
    """泵浦低於 BBO type-I 的截止（倍頻截止 ≈ 205 nm）→ PHYS-E004 / below BBO's type-I cutoff."""
    with pytest.raises(PhysicsError) as ei:
        phase_matching("bbo", "type_i", 200e-9, 293.15, 293.15)
    assert ei.value.code == "PHYS-E004"


@pytest.mark.parametrize("level", ["L1", "L2"])
def test_spec_env_011_temperature_detuning_lowers_pairs(level: str) -> None:
    """濾波後，晶體溫度偏離匹配點 → η_pm < 1 且隨 ΔT 下降；在匹配點 η = 1。
    With a filter, detuning the crystal temperature lowers the pair rate; η = 1 at the matched point."""
    src = _spdc(level)
    p = params(
        **PPKTP_1550,
        filter_bandwidth=100e9,
        pump_power=1e-3,
        temperature=303.15,
        phase_matching_temperature=303.15,
    )
    assert src.phase_matching_efficiency(p) == pytest.approx(1.0, abs=1e-9)
    eta = [
        src.phase_matching_efficiency(p, EnvironmentSample.of({"spdc0.temperature": 303.15 + dt}))
        for dt in (0.5, 2.0, 5.0)
    ]
    assert eta[0] < 1.0
    assert eta[0] > eta[1] > eta[2]
    mu0 = src.mean_pairs(p)
    mu1 = src.mean_pairs(p, EnvironmentSample.of({"spdc0.temperature": 305.15}))
    assert mu1 == pytest.approx(mu0 * eta[1], rel=1e-12)


def test_spec_env_011_l1_sinc_matches_l2_narrowband() -> None:
    """長脈衝（窄頻泵浦）時 L2 的 JSA 比值趨近 L1 的 sinc² / L2 tends to L1's sinc² for a narrow pump."""
    narrow = dict(PPKTP_1550, pump_bandwidth=0.44 / 50e-12)
    p = params(
        **narrow,
        filter_bandwidth=20e9,
        pump_power=1e-3,
        temperature=303.15,
        phase_matching_temperature=303.15,
    )
    env = EnvironmentSample.of({"spdc0.temperature": 306.15})
    l1 = _spdc("L1").phase_matching_efficiency(p, env)
    l2 = _spdc("L2").phase_matching_efficiency(p, env)
    assert 0.0 < l1 < 0.999
    assert l2 == pytest.approx(l1, abs=0.005)


@pytest.mark.parametrize("level", ["L1", "L2"])
def test_spec_env_011_unfiltered_mismatch_retunes_signal(level: str) -> None:
    """未濾波：溫度失配不改變對產生率（一階），而是使信號頻移 ω_s = −Δk₀/(Δk'_s − Δk'_i)；
    兩個溫度不同的光源因此可區分。有濾波器時沒有頻移。
    Unfiltered, a temperature mismatch keeps the rate and shifts the signal; filtered, no shift."""
    src = _spdc(level)
    p = params(**PPKTP_1550, pump_power=1e-3, temperature=303.15, phase_matching_temperature=303.15)
    env = EnvironmentSample.of({"spdc0.temperature": 305.15})
    dks, dki, dk0, _ = phase_matching("ppktp", "type_ii", 775e-9, 305.15, 303.15)
    off = src.frequency_offset_hz(p, env)
    assert off == pytest.approx(-dk0 / (dks - dki) / (2 * math.pi), rel=1e-12)
    assert abs(off) > 1e9
    assert src.phase_matching_efficiency(p, env) == pytest.approx(1.0, abs=2e-3)
    em = src.derive_dynamics(p, env, 1550e-9)
    assert em.internal["frequency_offset_hz"] == off
    assert src.frequency_offset_hz(p) == 0.0
    filtered = params(
        **PPKTP_1550, filter_bandwidth=100e9, temperature=303.15, phase_matching_temperature=303.15
    )
    assert src.frequency_offset_hz(filtered, env) == 0.0


def test_spec_env_011_bbo_l2_spectrum() -> None:
    """BBO type-II L2：K ≥ 1、Σλ = 1 / BBO L2 Schmidt decomposition is well formed."""
    js = _spdc("L2", "bbo").spectrum(params(**BBO_810, pump_power=1e-3, temperature=293.15))
    assert js.schmidt_number >= 1.0 - 1e-12
    assert float(np.sum(js.schmidt)) == pytest.approx(1.0, abs=1e-12)
    assert js.phase_matching_efficiency == pytest.approx(1.0, abs=1e-9)


def test_spec_env_011_spdc_gaussian_wavepacket_overlap() -> None:
    """兩個不同濾波頻寬的 SPDC 光子：|⟨ξa|ξb⟩| = √(2σaσb/(σa²+σb²))；量子點仍為指數波包。
    Two SPDC photons with different filters overlap by √(2σaσb/(σa²+σb²)); QDs stay exponential."""
    ems = []
    for bw in (100e9, 300e9):
        src = _spdc("L1")
        p = params(**PPKTP_1550, pump_power=1e-3, filter_bandwidth=bw)
        ems.append(src.derive_dynamics(p, EnvironmentSample(), 1550e-9))
    pa, pb = (_packet(em, 0.0, 0.0, 0.0) for em in ems)
    assert isinstance(pa, GaussianWavepacket)
    assert isinstance(pb, GaussianWavepacket)
    sa, sb = pa.sigma_t_s, pb.sigma_t_s
    assert sa / sb == pytest.approx(3.0, rel=1e-12)
    assert abs(overlap(pa, pb)) == pytest.approx(math.sqrt(2 * sa * sb / (sa * sa + sb * sb)), rel=1e-12)
    # 到達時間差 Δt 使重疊依 exp(−Δt²/(8σa²)) 下降 / an arrival delay reduces the overlap
    pc = GaussianWavepacket(sa, 2 * sa, 0.0)
    assert abs(overlap(pa, pc)) == pytest.approx(math.exp(-4 * sa * sa / (8 * sa * sa)), rel=1e-12)


def test_spec_env_011_mixed_wavepacket_overlap() -> None:
    """量子點（指數）與 SPDC（高斯）光子的重疊：數值求積與格點積分一致，且 ⟨a|b⟩ = ⟨b|a⟩*。
    QD–SPDC overlap: the quadrature matches a grid integral and is Hermitian."""
    e = ExponentialWavepacket(1 / 1e-10, 1e-11, 2e10)
    g = GaussianWavepacket(3e-11, 5e-11, 0.0)
    t = np.linspace(-1e-9, 3e-9, 2_000_001)
    dt = t[1] - t[0]
    ea = np.where(t >= e.t0_s, np.sqrt(e.gamma) * np.exp(-0.5 * e.gamma * (t - e.t0_s)), 0) * np.exp(
        -1j * e.omega * t
    )
    ga = (2 * np.pi * g.sigma_t_s**2) ** -0.25 * np.exp(-((t - g.t0_s) ** 2) / (4 * g.sigma_t_s**2))
    grid = complex(np.sum(np.conj(ea) * ga) * dt)
    v = overlap(e, g)
    assert v == pytest.approx(grid, abs=1e-4)
    assert overlap(g, e) == pytest.approx(v.conjugate(), abs=1e-15)
    assert abs(v) < 1.0


def test_spec_env_011_poling_period_sets_the_mismatch() -> None:
    """極化週期 Λ 決定 QPM 失配：Δk₀ = k_p − k_s − k_i − 2π/Λ；Λ 等於自然週期時 η = 1，偏 1 % 時濾波後
    η = sinc²(Δk₀L/2) ≪ 1，未濾波時改為頻移。
    The poling period sets the QPM mismatch: matched Λ gives η = 1; a 1 % error collapses the filtered
    rate to sinc²(Δk₀L/2) and, unfiltered, retunes the signal instead."""
    _, _, dk_nat, _ = phase_matching("ppktp", "type_ii", 405e-9, 303.15, 303.15)
    assert dk_nat == 0.0  # 無 Λ：視為在匹配溫度完全匹配 / no Λ: matched at the matched temperature
    _, _, k_raw, _ = phase_matching("ppktp", "type_ii", 405e-9, 303.15, 303.15, None, 1e9)
    k_raw += 2.0 * math.pi / 1e9  # 去掉極長週期的光柵向量 / remove the grating of the huge period
    lam_nat = 2.0 * math.pi / k_raw  # 自然週期 / the natural period (≈ 10.12 µm, Kato 2002)
    assert lam_nat == pytest.approx(10.12e-6, rel=2e-3)
    src = _spdc("L1")
    base = {"pump_wavelength": 405e-9, "crystal_length": 10e-3, "pump_power": 1e-3, "temperature": 303.15}
    matched = params(**base, poling_period=lam_nat, filter_bandwidth=100e9)
    assert src.phase_matching_efficiency(matched) == pytest.approx(1.0, abs=1e-9)
    off = 0.99 * lam_nat
    _, _, dk0, _ = phase_matching("ppktp", "type_ii", 405e-9, 303.15, 0.0, None, off)
    assert dk0 == pytest.approx(k_raw - 2.0 * math.pi / off, rel=1e-12)
    eta = src.phase_matching_efficiency(params(**base, poling_period=off, filter_bandwidth=100e9))
    assert eta == pytest.approx(float(np.sinc(0.5 * dk0 * 10e-3 / math.pi) ** 2), rel=1e-9)
    assert eta < 1e-3
    shift = src.frequency_offset_hz(params(**base, poling_period=off))
    assert abs(shift) > 1e12  # THz 級的非簡併 / THz-scale non-degeneracy
    assert src.mean_pairs(params(**base, poling_period=off)) == pytest.approx(
        src.mean_pairs(params(**base, poling_period=lam_nat))
    )


def test_spec_env_011_poling_period_must_be_positive() -> None:
    """Λ ≤ 0 → PHYS-E004 / a non-positive poling period is rejected."""
    with pytest.raises(PhysicsError) as ei:
        phase_matching("ppktp", "type_ii", 405e-9, 303.15, 303.15, None, 0.0)
    assert ei.value.code == "PHYS-E004"


@pytest.mark.platform_b1
def test_spec_env_011_b1_device_is_quasi_phase_matched() -> None:
    """B1 裝置的 Λ 在其 30 °C 設定點相位匹配（η ≥ 0.999）/ the B1 crystal is matched at its setpoint."""
    rd = load_device(device_path("b1_polarization")).realize(seed=0)
    src = build_component(rd, "spdc0")
    assert isinstance(src, SPDCSource)
    p = component_params(rd, "spdc0")
    assert p["poling_period"].value_si == pytest.approx(10.121e-6)
    assert src.phase_matching_efficiency(p) > 0.999


def test_ppln_type_ii_uses_an_ordinary_pump() -> None:
    """鈮酸鋰 type-II 是 o → o + e：6.4 K、1559.3 nm 的極化週期 8.81 µm（Lange 2023，PRA 108, 023701）/ LiNbO3
    type-II is o → o + e: the working crystal of that paper is poled at 8.81 µm."""
    lam_p = 1559.3e-9 / 2
    _, _, dk0, _ = phase_matching("ppln", "type_ii", lam_p, 6.4, 6.4, None, 1e3)  # Λ = 1 km
    assert 2.0 * math.pi / abs(dk0) == pytest.approx(8.81e-6, rel=0.01)
