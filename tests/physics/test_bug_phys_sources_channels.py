"""PHYS-03、06、07、10、11、12、15、17、19：量子點擴散、前饋延遲、產生器設定、多光子分支、頻譜與偵測器。
Regressions for the quantum-dot, feed-forward, generator, multi-photon, spectral and detector bugs."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from phys_helpers import params

from qcsope.backends.executor import _distinguishable, _packet, _source_spectrum, _spectral_grid
from qcsope.channels.generators import linear_cluster_target, resource_state
from qcsope.channels.primitives import (
    extract_instrument,
    extract_instrument_family,
    extract_preparation,
)
from qcsope.engines.t0.fock import FockEngine, LinearOpticalNetwork, MixedInput
from qcsope.engines.t0.wavepacket import overlap
from qcsope.hardware import RealizedDevice, load_device
from qcsope.physics.base import DetectorPOVM
from qcsope.physics.detectors.dynamics import count_rate, simulate_poisson_clicks
from qcsope.physics.electronics import device_feedforward
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.sources.qd import QuantumDotSource
from qcsope.physics.sources.spdc import SPDCSource

ROOT = Path(__file__).resolve().parents[2]
DEV = ROOT / "devices" / "photonic"


@pytest.fixture(scope="module")
def p1() -> RealizedDevice:
    return load_device(DEV / "p1_primitives.qhdl.yaml", preset="ideal").realize(seed=0)


# ------------------------------------------------------------------------------- PHYS-03 / PHYS-12
_SD = 1e9
_TAU = 100e-12


def _dots(**extra: Any) -> tuple[list[QuantumDotSource], Any]:
    p = params(radiative_lifetime=_TAU, spectral_diffusion_std=_SD, **extra)
    return [QuantumDotSource(n, "L1", {"phonon.model": "none"}) for n in "ab"], p


def _hom(dots: list[QuantumDotSource], p: Any, env: EnvironmentSample) -> float:
    s = 2**-0.5
    bs = LinearOpticalNetwork(np.array([[s, 1j * s], [1j * s, s]]), ("a", "b"), ("c", "d"))
    eye = np.eye(2, dtype=complex)
    ems = [d.derive_dynamics(p, env, 925e-9) for d in dots]
    dist, _ = FockEngine().mixed_output_distribution(
        bs, _distinguishable(MixedInput(1.0, (eye[0], eye[1])), [0, 1], ems)
    )
    return 1.0 - 2.0 * dist.get((1, 1), 0.0)


def test_bug_phys_03_slow_diffusion_counted_once() -> None:
    dots, p = _dots(spectral_diffusion_correlation_time=1e-3)
    assert _hom(dots, p, EnvironmentSample()) == pytest.approx(1.0, abs=1e-9)
    # 對兩個慢偏移的常態分布作 Gauss–Hermite 平均；獨立公式：V = ⟨1/(1+(Δω τ)²)⟩ / the exact average
    x, w = np.polynomial.hermite_e.hermegauss(61)
    w = w / w.sum()
    sd = math.sqrt(2.0) * _SD
    # 只有差值有意義：把差放在 a / only the difference matters: put it on dot a
    got = sum(
        wi * _hom(dots, p, EnvironmentSample.of({"a.frequency_offset": float(xi * sd)}))
        for xi, wi in zip(x, w, strict=True)
    )
    d = np.linspace(-8 * sd, 8 * sd, 200001)
    pdf = np.exp(-0.5 * (d / sd) ** 2) / (sd * math.sqrt(2 * math.pi))
    exact = float(np.trapezoid(pdf / (1.0 + (2.0 * math.pi * d * _TAU) ** 2), d))
    assert exact == pytest.approx(0.6919, abs=1e-4)
    assert got == pytest.approx(exact, abs=2e-3)


def test_bug_phys_03_without_correlation_time_m_keeps_the_loss() -> None:
    dots, p = _dots()
    m = dots[0].derive_dynamics(p, EnvironmentSample(), 925e-9).internal["indistinguishability"]
    assert m == pytest.approx(dots[0].indistinguishability(p), rel=1e-12)
    assert m < 0.6


@pytest.mark.parametrize(("area", "factor"), [(0.0, 1.0), (math.pi, 0.0)])
def test_bug_phys_12_nothing_excited(area: float, factor: float) -> None:
    p = params(radiative_lifetime=_TAU, excitation__pulse_area=area, excitation__pulse_fwhm=5e-12)
    env = EnvironmentSample.of({"q.pump_power_factor": factor})
    q = QuantumDotSource("q", "L2", {}).properties(p, env)
    assert (q.efficiency, q.g2) == (0.0, 0.0)
    assert q.indistinguishability == 1.0


# ------------------------------------------------------------------------------------------ PHYS-06
def test_bug_phys_06_eo_switch_time_and_slowest_part(tmp_path: Path) -> None:
    import yaml

    from qcsope.hardware.yamlio import safe_load

    doc = safe_load((DEV / "p2_fbqc_small.qhdl.yaml").read_text(encoding="utf-8"))
    doc["presets"] = {}
    eo = [c for c in doc["components"] if c["type"] == "eo_phase_modulator"]
    for c in doc["components"]:
        if c["type"] == "eo_switch":
            c["design"]["switching_time"] = {"value": 50, "unit": "ns"}
    eo[0]["fidelity"] = "L0"  # 一個理想零件不可把整級歸零 / one ideal part must not zero the stage
    path = tmp_path / "dev.qhdl.yaml"
    path.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    f = device_feedforward(load_device(path).realize(seed=0))
    assert f.eo_s == pytest.approx(50e-9)
    assert load_device(path).components[f.sources["eo"]].type == "eo_switch"


# ------------------------------------------------------------------------------------------ PHYS-07
def test_bug_phys_07_generator_units_and_unknown_keys() -> None:
    rd = load_device(DEV / "p2_fbqc_small.qhdl.yaml").realize(seed=0)
    target = linear_cluster_target(3)

    def fid(cfg: dict[str, Any]) -> float:
        return resource_state(rd, "qd_spin_cluster", cfg).fidelity(target)

    si = fid({"t2_star_s": 1e-9})
    assert fid({"t2_star_s": {"value": 1, "unit": "ns"}}) == pytest.approx(si, abs=1e-12)
    assert fid({"larmor_period_s": {"value": 1, "unit": "ns"}}) == pytest.approx(fid({}), abs=1e-12)
    with pytest.raises(ValueError, match="t2_star"):
        fid({"t2_star": 1e-9})
    with pytest.raises(ValueError, match="branching_error"):
        fid({"branching_error": 1.5})
    inst = resource_state(rd, "qd_spin_cluster", {"t2_star_s": {"value": 1, "unit": "ns"}})
    assert inst.provenance.control["t2_star_s"] == pytest.approx(1e-9)


# --------------------------------------------------------------------------- PHYS-10 / PHYS-17 / PHYS-19
def test_bug_phys_10_branch_weights_sum_to_one(p1: RealizedDevice) -> None:
    def prep(g2: float) -> Any:
        return extract_preparation(
            p1, "bell_pair_heralded", photon_g2=g2, branch_min_weight=0.0, cache_dir=False
        )

    p0 = prep(0.0).herald_prob
    assert p0 == pytest.approx(0.125, abs=1e-9)
    for g2 in (0.05, 0.2):
        r, out = g2 / 2.0, prep(g2)
        # 沒有光源加倍的分支貢獻 (1−r)⁴/8，其餘至多為其權重 / bounds from the branch weights
        assert (1.0 - r) ** 4 * p0 - 1e-9 <= out.herald_prob <= (1.0 - r) ** 4 * p0 + 1.0 - (1.0 - r) ** 4
        assert abs(out.herald_prob - p0) < 0.05 * g2
        assert out.truncated_weight == pytest.approx(4 * r**3 * (1 - r) + r**4, abs=1e-12)


def test_bug_phys_17_invalid_inputs_refused(p1: RealizedDevice) -> None:
    for t in (2.0, -1.0, math.nan):
        with pytest.raises(ValueError, match="transmission"):
            extract_preparation(p1, "bell_pair_heralded", transmission=t, cache_dir=False)
    with pytest.raises(ValueError, match="photon_g2"):
        extract_preparation(p1, "bell_pair_heralded", photon_g2=-0.1, cache_dir=False)
    with pytest.raises(ValueError, match="purity"):
        extract_preparation(p1, "bell_pair_heralded", photon_purity=1.2, cache_dir=False)
    for x in ([1.5, 1.0], [-0.5, 1.0], [1.0, math.nan], [1.0, 1.0, 1.0]):
        with pytest.raises(ValueError, match="purit"):
            extract_instrument(p1, "fusion_II", input_purity=x, cache_dir=False)
    for control in ({"nope.phase": 1.0}, {"nope": 1.0}):
        with pytest.raises(ValueError, match="nope"):
            extract_instrument(p1, "fusion_II", control, cache_dir=False)


def test_bug_phys_19_repeated_grid_values(p1: RealizedDevice) -> None:
    env = EnvironmentSample.of({"chip_temperature": 298.0})
    fam = extract_instrument_family(
        p1, "fusion_II", {}, {"chip_temperature": [298.0, 298.0]}, cache_dir=False
    )
    assert fam.at(env).tp_error() < 1e-9
    with pytest.raises(ValueError, match="chip_temperature"):
        extract_instrument_family(p1, "fusion_II", {}, {"chip_temperature": []}, cache_dir=False)


# ------------------------------------------------------------------------------------------ PHYS-11
def test_bug_phys_11_spectral_grid_sees_spdc_detuning() -> None:
    s = SPDCSource("s", "L1", {"crystal": "ppktp", "phase_matching": "type_ii"})
    p = params(
        pump_wavelength=775e-9,
        crystal_length=10e-3,
        pump_power=1e-3,
        temperature=303.15,
        phase_matching_temperature=303.15,
    )
    ems = [
        s.derive_dynamics(p, EnvironmentSample.of({"s.temperature": t}), 1550e-9) for t in (303.15, 323.15)
    ]
    f = [float(e.internal["frequency_offset_hz"]) for e in ems]
    packets = [_packet(e, 0.0, 0.0, 2 * math.pi * x) for e, x in zip(ems, f, strict=True)]
    assert packets[0] is not None
    assert packets[1] is not None
    want = abs(overlap(packets[0], packets[1])) ** 2
    assert 0.05 < want < 0.5
    for bins, widen in ((801, False), (16, True)):
        nu = _spectral_grid(ems, 1550e-9, bins, widen=widen)
        assert nu is not None
        a, b = (_source_spectrum(e, nu) for e in ems)
        assert abs(np.vdot(a, b)) ** 2 == pytest.approx(want, rel=2e-3)
    same = _spectral_grid(ems[:1], 1550e-9, 16, widen=True)
    assert same is not None
    assert len(same) == 16


# ------------------------------------------------------------------------------------------ PHYS-15
def _recovery(tau: float) -> DetectorPOVM:
    return DetectorPOVM(
        1.0, 0, 0, "d", "L2", (), memory="recovery", recovery_time_s=tau,
        afterpulse_probability=0, afterpulse_time_s=0,
    )  # fmt: skip


def test_bug_phys_15_recovery_count_rate_limits() -> None:
    assert count_rate(_recovery(50e-9), 0.0) == 0.0
    assert count_rate(_recovery(0.0), 1e6) == 1e6
    for r in np.logspace(0, 14, 29):
        got = count_rate(_recovery(50e-9), float(r))
        assert 0.0 < got <= r
    assert count_rate(_recovery(50e-9), 1.0) == pytest.approx(1.0, rel=1e-6)
    assert count_rate(_recovery(50e-9), 1e14) == pytest.approx(
        math.sqrt(2 * 1e14 / (math.pi * 50e-9)), rel=1e-3
    )


@pytest.mark.parametrize("r", [1e7, 1e8, 1e10])
def test_bug_phys_15_recovery_count_rate_against_events(r: float) -> None:
    span = 4e5 / r
    n = len(simulate_poisson_clicks(_recovery(50e-9), r, span, np.random.default_rng(5)))
    # 更新過程的計數變異小於泊松 / renewal counts vary less than Poisson ones
    assert abs(n - count_rate(_recovery(50e-9), r) * span) < 5.0 * math.sqrt(n)
