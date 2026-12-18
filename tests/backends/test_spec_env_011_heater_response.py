"""SPEC-ENV-011：SimulatedLab 的加熱器依一階響應趨近目標功率（spec §7.4）。

SPEC-ENV-011: SimulatedLab heaters approach the commanded power with the first-order step response
1 − e^{−t/τ_th}; L0 components are the ideal spec and switch instantly.
"""

from __future__ import annotations

import math

import pytest

from qcsope.backends.lab import SimulatedLab
from qcsope.hardware import load_device

BENCH = "devices/photonic/p1_calibration_bench.qhdl.yaml"
CHANNEL = "mzi_a.internal_phase"
PATH = "mzi_a.internal_phase.power"


def _lab(preset: str = "literature_2026") -> SimulatedLab:
    return SimulatedLab(load_device(BENCH, preset=preset).realize(0), seed=1)


def test_spec_env_011_heater_follows_first_order_step() -> None:
    lab = _lab()
    tau = lab._heater_time_constant(PATH)
    assert tau == pytest.approx(10e-6)
    lab.drivers.heater.set_power(CHANNEL, 0.02)
    assert lab._effective_control(PATH, 0.02) == 0.0
    lab.drivers.timing.wait(tau)
    assert lab._effective_control(PATH, 0.02) == pytest.approx(0.02 * (1 - math.exp(-1)), rel=1e-12)
    # 中途改變目標：從當前（未穩定）功率起算 / a new target starts from the current, unsettled power
    start = lab._effective_control(PATH, 0.02)
    lab.drivers.heater.set_power(CHANNEL, 0.0)
    lab.drivers.timing.wait(2 * tau)
    assert lab._effective_control(PATH, 0.0) == pytest.approx(start * math.exp(-2), rel=1e-12)
    lab.drivers.timing.wait(50 * tau)
    assert lab._effective_control(PATH, 0.0) == pytest.approx(0.0, abs=1e-20)


def test_spec_env_011_synchronize_waits_five_tau() -> None:
    lab = _lab()
    lab.drivers.heater.set_power(CHANNEL, 0.02)
    lab.drivers.timing.synchronize()
    frac = lab._effective_control(PATH, 0.02) / 0.02
    assert frac == pytest.approx(1 - math.exp(-5), rel=1e-12)


def test_spec_env_011_l0_heater_is_instant() -> None:
    lab = _lab("ideal")
    assert lab._rd.device.components["mzi_a"].fidelity == "L0"
    lab.drivers.heater.set_power(CHANNEL, 0.02)
    assert lab._effective_control(PATH, 0.02) == 0.02
