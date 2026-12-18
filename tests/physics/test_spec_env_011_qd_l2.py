"""SPEC-ENV-011：量子點 L2 三能階（雙激子）與遠端量子點的 Stark 調諧殘差 σ_tune（spec §7.10）。

SPEC-ENV-011: the quantum-dot L2 three-level ladder (biexciton, two-photon excitation) and the Stark
tuning residual σ_tune of remote dots (spec §7.10).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pytest
from fbqc_helpers import p2_device

from qcsope.physics import build_component
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.environment import EnvironmentSample, StaticGaussianProcess
from qcsope.physics.sources.qd import lorentzian_overlap, lorentzian_overlap_average
from qcsope.physics.sources.qd_master import first_rabi_peak, solve_two_photon_biexciton

TAU_X, TAU_XX = 150e-12, 75e-12
E_B = 0.4e12  # 結合能 1.65 meV（/h）/ binding energy E_b/h


def _qd(fidelity: str, scheme: str = "two_photon", sigma_tune: float = 0.0, **design: Any) -> Any:
    def edit(doc: dict[str, Any]) -> None:
        qd = next(c for c in doc["components"] if c["id"] == "qd_gen")
        qd["fidelity"] = fidelity
        qd["design"]["biexciton_lifetime"] = {"value": TAU_XX * 1e12, "unit": "ps"}
        qd["design"]["biexciton_binding_energy"] = {"value": E_B * 1e-9, "unit": "GHz"}
        qd["design"]["pure_dephasing_rate_0K"] = {"value": 0.0, "unit": "1/ns"}
        qd["design"]["phonon"]["model"] = "none"
        if sigma_tune:
            qd["design"]["stark_tuning_residual"] = {"value": sigma_tune * 1e-9, "unit": "GHz"}
        qd["design"].update(design)
        qd["runtime"]["excitation"] = {"scheme": scheme, "pulse_fwhm": {"value": 2, "unit": "ps"}}

    rd = p2_device(None, edit=edit)
    return rd, build_component(rd, "qd_gen")


def test_spec_env_011_cascade_limits_indistinguishability() -> None:
    """γ* = 0、短脈衝：X 光子的 M → γ_XX/(γ_XX + γ_X)；g2 遠小於共振二能階 / cascade limit."""

    def solve(area: float) -> Any:
        return solve_two_photon_biexciton(
            exciton_lifetime_s=TAU_X,
            biexciton_lifetime_s=TAU_XX,
            binding_energy=2 * math.pi * E_B,
            pulse_area=area,
            pulse_fwhm_s=2e-12,
        )

    peak = first_rabi_peak(lambda a: solve(a).emission_probability, 0.5, 8 * math.pi)
    assert peak > math.pi  # 二階躍遷需要更大的面積 / the second-order transition needs a larger area
    r = solve(peak)
    assert r.emission_probability > 0.95
    assert r.indistinguishability == pytest.approx(TAU_X / (TAU_X + TAU_XX), rel=0.02)
    assert r.g2 < 0.01


def test_spec_env_011_qd_l2_two_photon_scheme() -> None:
    _, l2 = _qd("L2")
    p = l2.properties(l2.parameters())
    assert p.excitation_probability > 0.95  # 自動取第一個 Rabi 峰 / the first Rabi peak
    assert p.indistinguishability_zpl == pytest.approx(TAU_X / (TAU_X + TAU_XX), rel=0.02)
    assert p.g2 < 0.01 + 2 * 0.0035  # 再激發 + 雷射漏光 / re-excitation + laser leakage
    assert "timing_jitter" in l2.effects_included()
    # L1 用同一個串聯因子，在弱 γ* 下與 L2 相符（< 2 %）/ the L1 cascade factor matches L2
    _, l1 = _qd("L1")
    m1 = l1.properties(l1.parameters()).indistinguishability_zpl
    assert m1 == pytest.approx(p.indistinguishability_zpl, rel=0.02)
    # 共振方案不受雙激子參數影響 / the resonant scheme ignores the biexciton parameters
    _, res = _qd("L1", scheme="resonant_pi_pulse")
    assert res.properties(res.parameters()).indistinguishability_zpl == pytest.approx(1.0)
    assert "timing_jitter" not in res.effects_included()


def test_spec_env_011_stark_tuning_residual() -> None:
    sigma = 0.3e9
    rd, qd = _qd("L1", scheme="resonant_pi_pulse", sigma_tune=sigma)
    model = EnvironmentModel.from_device(rd)
    proc = next(p for p in model.processes if p.name == "qd_gen.tuning_offset")
    assert isinstance(proc, StaticGaussianProcess)
    assert model.std("qd_gen.tuning_offset") == pytest.approx(sigma)
    assert "remote_source_mismatch" in qd.effects_included()
    rng = np.random.default_rng(5)
    state = proc.initial(rng)
    assert proc.advance(state, 1.0, rng)[0] == state[0]  # 準靜態 / quasi-static
    # 光子的頻率偏移帶有殘差 / the photon's frequency offset carries the residual
    em = qd.derive_dynamics(qd.parameters(), EnvironmentSample.of({"qd_gen.tuning_offset": 1.2e8}), 925e-9)
    assert em.internal["frequency_offset_hz"] == pytest.approx(1.2e8)
    # 兩個獨立量子點：平均重疊 = 解析的高斯平均（Δν 的 σ = √2 σ_tune）/ two independent dots
    gamma = 1.0 / 150e-12
    d = np.array([proc.initial(rng)[0] - proc.initial(rng)[0] for _ in range(20000)])
    mc = lorentzian_overlap(gamma, 2 * math.pi * d)
    expected = lorentzian_overlap_average(gamma, 2 * math.pi * math.sqrt(2.0) * sigma)
    assert float(np.mean(mc)) == pytest.approx(expected, abs=4 * float(np.std(mc)) / math.sqrt(d.size))
    assert expected < 0.9  # 可見度下降可觀測 / a visible reduction
