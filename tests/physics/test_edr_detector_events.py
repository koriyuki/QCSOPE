"""EDR DEF-PHYS-010.6：探測器 dead time／afterpulse 事件邏輯與 η(ε)。

Detector dead-time / afterpulse event logic and the η(ε) cryo knob.
"""

from __future__ import annotations

import itertools

import numpy as np
import pytest
from phys_helpers import params

from qcsope.physics.base import DetectorResponse
from qcsope.physics.detectors import SNSPD
from qcsope.physics.detectors.dynamics import apply_memory, simulate_poisson_clicks
from qcsope.physics.environment import EnvironmentSample


def _resp(**kw: object) -> DetectorResponse:
    base: dict[str, object] = {
        "efficiency": 0.8,
        "dark_count_rate_hz": 0.0,
        "jitter_sigma_s": 0.0,
        "component_id": "d",
        "fidelity": "L2",
        "effects": (),
    }
    base.update(kw)
    return DetectorResponse(**base)  # type: ignore[arg-type]


def test_edr_paralyzable_afterpulse_restarts_dead_time() -> None:
    """afterpulse 必定發生（p = 1）：其後 τ 內的光子不得點擊 / a photon within τ after an
    afterpulse must not click."""
    tau = 10e-9
    resp = _resp(
        memory="paralyzable", recovery_time_s=tau, afterpulse_probability=1.0, afterpulse_time_s=1e-15
    )
    # 0 點擊 → afterpulse 在 ≈ τ；光子在 τ + 0.5τ（afterpulse 的 dead time 內）/ photon inside the
    # afterpulse's dead time
    t = np.array([0.0, 1.5 * tau])
    keep, ap = apply_memory(t, resp, np.random.default_rng(0), duration_s=1.2 * tau)
    assert keep[0]
    assert ap.size == 1
    assert not keep[1]


def test_edr_afterpulses_clipped_to_record() -> None:
    resp = _resp(
        memory="non_paralyzable", recovery_time_s=20e-9, afterpulse_probability=0.5, afterpulse_time_s=1e-6
    )
    rng = np.random.default_rng(5)
    dur = 1e-4
    clicks = simulate_poisson_clicks(resp, 2e6, dur, rng)
    assert clicks.max() <= dur


def test_edr_no_click_within_dead_time_nonparalyzable() -> None:
    """任兩次點擊（含 afterpulse）間隔 ≥ dead time / clicks, afterpulses included, are ≥ τ apart."""
    tau = 30e-9
    resp = _resp(
        memory="non_paralyzable", recovery_time_s=tau, afterpulse_probability=0.3, afterpulse_time_s=5e-9
    )
    clicks = simulate_poisson_clicks(resp, 3e7, 2e-4, np.random.default_rng(8))
    assert np.diff(clicks).min() >= tau * (1 - 1e-9)


def test_edr_snspd_efficiency_temperature_knob() -> None:
    """η(ε) 隨 ε 單調下降，旋鈕關閉時為 η0 / η(ε) decreases with ε; η0 when off."""
    base = {"system_efficiency": 0.9}
    knob = {**base, "efficiency_half_temperature": 6.0, "efficiency_temperature_width": 0.5}
    etas = []
    for eps in (0.01, 2.0, 5.0, 6.0, 8.0):
        env = EnvironmentSample.of({"cryo_temperature": eps})
        etas.append(SNSPD("d", "L1", {}).derive_dynamics(params(**knob), env, 925e-9).efficiency)
        off = SNSPD("d", "L1", {}).derive_dynamics(params(**base), env, 925e-9).efficiency
        assert off == pytest.approx(0.9)
    assert all(a > b for a, b in itertools.pairwise(etas))
    assert etas[0] == pytest.approx(0.9, rel=1e-6)
    assert etas[-1] < 0.1
