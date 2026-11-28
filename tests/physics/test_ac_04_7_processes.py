"""AC-04.7：光源／探測器相關的共享隨機過程（spec §7.16）與解析比對。

AC-04.7: correlated source / detector processes implemented as shared processes, checked against
analytic results — spectral diffusion (test b), blinking, pump drift and dead-time memory.
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from cp3_helpers import P1

from qcsope.hardware import load_device
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.environment import OUProcess, TelegraphProcess, telegraph_correlation
from qcsope.physics.sources.qd import lorentzian_overlap, lorentzian_overlap_average


def test_ac_04_7_ou_covariance_matches_analytic() -> None:
    """OU：平穩變異數 σ²、相關係數 e^{−Δt/τ}（非等間距網格）/ OU stationary law and correlation."""
    proc = OUProcess("x", (), mean=2.0, std=0.3, correlation_time_s=1e-3)
    t = np.array([0.0, 0.2e-3, 1.0e-3, 3.0e-3])
    rng = np.random.default_rng(0)
    paths = np.array([proc.sample_path(t, rng) for _ in range(40_000)])
    assert float(np.mean(paths[:, 0])) == pytest.approx(2.0, abs=5 * 0.3 / 200)
    assert float(np.std(paths[:, 0])) == pytest.approx(0.3, rel=0.02)
    for k in (1, 2, 3):
        rho = float(np.corrcoef(paths[:, 0], paths[:, k])[0, 1])
        assert rho == pytest.approx(proc.correlation(t[k]), abs=5 / math.sqrt(40_000))


@pytest.mark.parametrize("delta_t", [1e-9, 1e-7, 1e-6, 1e-5])
def test_ac_04_7_spectral_diffusion_hom_vs_delay(delta_t: float) -> None:
    """(b) 頻譜擴散：相隔 Δt 的兩光子 HOM 可見度隨 Δt 下降，與 OU 解析式一致。
    Spectral diffusion lowers the HOM visibility of photons Δt apart per the OU formula::

        V(Δt) = E[γ²/(γ² + Δω²)],  Δω ~ N(0, 2σ_ω²(1 − e^{−Δt/τ}))
    """
    gamma = 1 / 150e-12
    sd = 2 * math.pi * 0.5e9  # σ_ω
    proc = OUProcess("qd0.frequency_offset", ("qd0",), 0.0, sd, 1e-6)
    rng = np.random.default_rng(int(delta_t * 1e12))
    n = 60_000
    pairs = np.array([proc.sample_path(np.array([0.0, delta_t]), rng) for _ in range(n)])
    overlap = lorentzian_overlap(gamma, pairs[:, 1] - pairs[:, 0])
    s = sd * math.sqrt(2 * (1 - math.exp(-delta_t / 1e-6)))
    expect = lorentzian_overlap_average(gamma, s)
    se = float(np.std(overlap)) / math.sqrt(n)
    assert abs(float(np.mean(overlap)) - expect) < 5 * se + 1e-12


def test_ac_04_7_hom_visibility_decreases_with_delay() -> None:
    """解析式本身：V(Δt) 隨 Δt 單調下降，Δt → 0 時為 1 / V(Δt) falls monotonically from 1."""
    gamma, sd, tau = 1 / 150e-12, 2 * math.pi * 0.5e9, 1e-6
    vals = [
        lorentzian_overlap_average(gamma, sd * math.sqrt(2 * (1 - math.exp(-dt / tau))))
        for dt in (0.0, 1e-8, 1e-7, 1e-6, 1e-5)
    ]
    assert vals[0] == 1.0
    assert all(a > b for a, b in itertools.pairwise(vals))


def test_ac_04_7_blinking_telegraph_statistics() -> None:
    """閃爍：亮態比例 k_on/(k_on + k_off)，自共變 π_on π_off e^{−kΔt} / telegraph statistics."""
    proc = TelegraphProcess("qd0.blink_state", ("qd0",), rate_on=2e5, rate_off=5e4)
    t = np.arange(0, 4000) * 1e-6
    rng = np.random.default_rng(5)
    x = np.array([proc.sample_path(t, rng) for _ in range(30)])
    assert float(np.mean(x)) == pytest.approx(proc.on_fraction, abs=0.02)
    for lag in (1, 3, 10):
        cov = float(np.mean((x[:, :-lag] - x.mean()) * (x[:, lag:] - x.mean())))
        assert cov == pytest.approx(telegraph_correlation(2e5, 5e4, lag * 1e-6), abs=0.012)


def test_ac_04_7_blinking_makes_photon_loss_bursty() -> None:
    """閃爍造成光子數群聚丟失：連續 shot 的「無光子」事件正相關 / bursty loss across shots."""
    proc = TelegraphProcess("qd0.blink_state", ("qd0",), rate_on=1e6, rate_off=1e5)
    t = np.arange(20_000) * 12.5e-9
    on = proc.sample_path(t, np.random.default_rng(8))
    off = 1.0 - on
    p_off = float(off.mean())
    joint = float(np.mean(off[:-1] * off[1:]))
    assert joint > 2 * p_off * p_off  # 群聚 / clustered


@pytest.mark.platform_p1
def test_ac_04_7_pump_drift_is_shared_by_every_qd() -> None:
    """泵浦漂移：同一條 OU 軌跡寫到每個量子點；批與批之間依 τ 相關 / one trajectory for all QDs."""
    rd = load_device(P1, preset=None).realize(seed=0)
    base = EnvironmentModel.from_device(rd)
    drift = OUProcess("pump_power_factor", ("qd0", "qd1"), 1.0, 0.05, 1.0)
    model = EnvironmentModel(base.means, base.stds, base.stages, base.aliases, (drift,))
    t = np.array([0.0, 0.1, 5.0])
    paths = model.sample_processes(t, np.random.default_rng(2))
    env = model.sample(np.random.default_rng(3), None, {k: float(v[0]) for k, v in paths.items()})
    assert env.scalar("qd0.pump_power_factor", 0.0) == env.scalar("qd1.pump_power_factor", -1.0)
    assert env.scalar("qd0.pump_power_factor", 0.0) == pytest.approx(paths["pump_power_factor"][0])


@pytest.mark.platform_p1
def test_ac_04_7_device_processes_from_qhdl() -> None:
    """QHDL 參數產生共享過程（頻譜擴散 OU、閃爍 telegraph、泵浦漂移）/ processes from QHDL."""
    ov = {
        "qd0.design.spectral_diffusion_correlation_time": {"value": 1, "unit": "us"},
        "qd0.design.blinking.on_rate": {"value": 1, "unit": "MHz"},
        "qd0.design.blinking.off_rate": {"value": 10, "unit": "kHz"},
    }
    rd = load_device(P1, preset=None, overrides=ov).realize(seed=0)
    model = EnvironmentModel.from_device(rd)
    names = {p.name for p in model.processes}
    assert {"qd0.frequency_offset", "qd0.blink_state"} <= names
    assert model.stochastic
    fo = next(p for p in model.processes if p.name == "qd0.frequency_offset")
    assert isinstance(fo, OUProcess)
    assert fo.std == pytest.approx(0.1e9)
    assert fo.affects_component("qd0")
    assert not fo.affects_component("qd1")


@pytest.mark.platform_p1
def test_ac_04_7_pump_drift_from_environment_block() -> None:
    """``environment.pump_drift {std, correlation_time}`` → 共享 OU，套用到所有量子點。"""
    from qcsope.hardware import device_from_mapping
    from qcsope.hardware.yamlio import safe_load

    doc = safe_load(P1.read_text(encoding="utf-8"))
    doc.setdefault("environment", {})["pump_drift"] = {
        "std": 0.02,
        "correlation_time": {"value": 2, "unit": "s"},
    }
    rd = device_from_mapping(doc, base_dir=P1.parent).realize(seed=0)
    model = EnvironmentModel.from_device(rd)
    drift = next(p for p in model.processes if p.name == "pump_power_factor")
    assert isinstance(drift, OUProcess)
    assert (drift.mean, drift.std, drift.correlation_time_s) == (1.0, 0.02, 2.0)
    assert drift.affects == ("qd0",)
