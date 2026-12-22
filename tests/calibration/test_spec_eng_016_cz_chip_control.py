"""SPEC-ENG-016：postselected CZ 晶片上的控制換算與校正（RealBackend 流程，spec §12.3、§12.5）。

SPEC-ENG-016: phase-to-power conversion and calibration on the post-selected CZ chip (RealBackend
flow): a command just below 2π must not land in the wrong grid basin, and ``mzi_fringe`` must start
inside its efficiency bounds when double clicks push the coarse guess above 1.
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from qcsope.backends import MockLab, RealBackend
from qcsope.compiler.linear_optics import actuator_power
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device
from qcsope.physics.env_model import EnvironmentModel

ROOT = Path(__file__).resolve().parents[2]
CZ = ROOT / "devices/photonic/p1_postselected_cz.qhdl.yaml"


@pytest.mark.parametrize("command", [0.0, 1.0, 3.14, 2 * math.pi - 8.5e-5])
def test_spec_eng_016_actuator_power_reaches_every_phase(command: float) -> None:
    rd = load_device(CZ).realize(0).known()
    env = EnvironmentModel.from_device(rd).nominal()
    power, residual = actuator_power(rd, "r2_q1_ps", command, env, 925e-9)
    assert residual < 1e-6
    assert 0.0 <= power < 0.02  # 最小的等效功率（< 2π 的加熱）/ the lowest equivalent power


@pytest.mark.platform_p1
def test_spec_eng_016_cz_chip_compiles_calibrates_and_runs_on_mocklab() -> None:
    dev = load_device(CZ)
    rb = RealBackend(dev, MockLab(dev, seed=3).drivers)
    qc = QuantumCircuit(2, 2)
    qc.h(0)
    qc.cx(0, 1)
    qc.measure(0, 0)
    qc.measure(1, 1)
    rb.run(rb.compile(qc), 2_000).result()  # 曾因 2π 附近的指令報 BACK-E004 / used to raise BACK-E004
    cal = rb.calibrate("all")  # 曾因初值超出界限報 ValueError / used to raise ValueError
    assert [r.routine for r in cal.results] == ["mzi_fringe", "mzi_fringe"]
    for r in cal.results:
        assert 0.0 < r.chi2_red < 3.0, (r.target, r.chi2_red)
