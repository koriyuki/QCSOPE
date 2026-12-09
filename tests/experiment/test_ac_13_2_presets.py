"""AC-13.2：預設實驗 E1–E8 的趨勢方向 / trend directions of the preset experiments E1–E8."""

from __future__ import annotations

import math

import numpy as np
import pytest

from qcsope.experiment.presets import PRESETS, PresetResult, run_preset


def _check(r: PresetResult) -> None:
    assert r.expected
    for metric in r.expected:
        assert r.trend_ok(metric), (r.id, metric, r.metrics[metric])
    # 每點都有 provenance 差異（注入確實改了物理參數）/ each point has a provenance diff
    assert len(r.changes) == len(r.values)
    assert all(ch for ch in r.changes)
    js = r.to_json()
    assert all(js["trend_ok"].values())


def test_ac_13_2_e1_chip_temperature() -> None:
    r = run_preset("E1")
    _check(r)
    assert r.metrics["process_fidelity"][0] > 0.999
    # SPEC-ENV-008：相位誤差由程序萃取，不是 2·arccos(√F) / phase error from the process, not 2·arccos(√F)
    phase = np.array(r.metrics["equivalent_phase_error_rad"])
    inverted = 2.0 * np.arccos(np.sqrt(np.minimum(1.0, r.metrics["process_fidelity"])))
    assert phase[0] < 1e-6
    assert not np.allclose(phase, inverted, atol=1e-3)
    # 單點（儀表板旋鈕）仍相對於設定點 / a single point (dashboard knob) is still relative to the set-point
    one = run_preset("E1", offsets_k=(2.0,))
    assert one.metrics["equivalent_phase_error_rad"][0] == pytest.approx(phase[-1], rel=1e-6)


def test_ac_13_2_e2_waveplate_angle_is_quadratic() -> None:
    r = run_preset("E2", angles_deg=(0.0, 1.0, 2.0))
    _check(r)
    f = np.array(r.metrics["process_fidelity"])
    d1, d2 = f[0] - f[1], f[0] - f[2]
    assert d2 / d1 == pytest.approx(4.0, rel=0.15)  # 1 − c·δθ²


def test_ac_13_2_e3_absorption_is_exponential() -> None:
    r = run_preset("E3")
    _check(r)
    a = np.array(r.values)
    s = np.log(np.array(r.metrics["photon_survival"]))
    slope = np.polyfit(a, s, 1)
    resid = s - np.polyval(slope, a)
    assert float(np.max(np.abs(resid))) < 1e-3  # ln(survival) 線性 / ln(survival) is linear in α
    assert slope[0] < 0


def test_ac_13_2_e4_photon_bandwidth() -> None:
    _check(run_preset("E4"))


def test_ac_13_2_e5_dark_counts_linear_at_low_rates() -> None:
    r = run_preset("E5", rates_hz=(0.0, 1e3, 2e3, 4e3))
    _check(r)
    e = np.array(r.metrics["readout_error"]) - r.metrics["readout_error"][0]
    assert e[2] / e[1] == pytest.approx(2.0, rel=0.02)
    assert e[3] / e[1] == pytest.approx(4.0, rel=0.02)


def test_ac_13_2_e6_two_photon_delay_follows_overlap() -> None:
    r = run_preset("E6")
    _check(r)
    v = np.array(r.metrics["hom_visibility"])
    # Lorentzian 頻譜 → 雙邊指數：V(Δt)/V(0) ≈ exp(−|Δt|/τ)，τ = 150 ps / two-sided exponential
    ratio = v[1:] / v[0]
    expect = np.exp(-np.array(r.values[1:]) / 150.0)
    assert np.all(np.abs(ratio - expect) < 0.08)


def test_ac_13_2_e7_cryo_epsilon_m_and_hom() -> None:
    r = run_preset("E7", grover_shots=0)
    _check(r)
    assert "grover2_success" not in r.metrics
    # HOM 由 T0 引擎量測（帶統計誤差），且與 M 一致（g² ≈ 0）/ HOM measured by T0 (with error bars)
    assert all(e > 0 for e in r.errors["hom_visibility"])
    for v, m, e in zip(
        r.metrics["hom_visibility"],
        r.metrics["indistinguishability_M"],
        r.errors["hom_visibility"],
        strict=True,
    ):
        assert abs(v - m) < 4 * e + 0.01


def test_spec_env_008_e7_runs_grover_by_default() -> None:
    import inspect

    from qcsope.experiment.presets import e7_cryo_epsilon

    assert inspect.signature(e7_cryo_epsilon).parameters["grover_shots"].default > 0


@pytest.mark.slow
def test_ac_13_2_e7_cryo_epsilon_grover() -> None:
    """（nightly）ε → Grover-2 成功率（T1）/ ε → Grover-2 success on T1."""
    r = run_preset("E7", epsilons_k=(0.5, 20.0), grover_shots=300)
    _check(r)


def test_ac_13_2_e8_decoder_latency() -> None:
    r = run_preset("E8")
    _check(r)
    assert r.metrics["logical_error"][-1] > r.metrics["logical_error"][0] + 3 * math.hypot(
        r.errors["logical_error"][0], r.errors["logical_error"][-1]
    )


def test_presets_cover_e1_to_e8() -> None:
    assert sorted(PRESETS) == [f"E{i}" for i in range(1, 9)]
