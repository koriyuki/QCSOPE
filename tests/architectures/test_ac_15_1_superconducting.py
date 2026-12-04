"""AC-15.1：超導最小模型（transmon 含 |2⟩ 洩漏、DRAG、flux-pulse CZ、Lindblad T1/Tφ）。

AC-15.1: the minimal superconducting model (transmon with |2⟩ leakage, DRAG, flux-pulse CZ, Lindblad).
"""

from __future__ import annotations

import math
from functools import cache
from pathlib import Path

import numpy as np
import pytest
from fbqc_helpers import bell

from qcsope.backends import VirtualBackend
from qcsope.physics import NOMINAL_ENVIRONMENT
from qcsope.physics.base import Hamiltonian
from qcsope.physics.models import build_component, component_params

pytest.importorskip("qcsope_superconducting")

from qcsope_superconducting.compiler import CompileSettings, calibrate_cz, calibrate_pulse
from qcsope_superconducting.physics import build_system

ROOT = Path(__file__).resolve().parents[2]
SC = ROOT / "devices/superconducting/sc_minimal.qhdl.yaml"


@cache
def _backend(preset: str) -> VirtualBackend:
    return VirtualBackend(SC, preset=preset, fabrication="known")


@cache
def _exact(preset: str) -> dict[str, float]:
    be = _backend(preset)
    return dict(be.exact(be.compile(bell())))


def test_ac_15_1_transmon_is_a_duffing_oscillator_with_leakage_level() -> None:
    rd = _backend("literature_2026").realized
    q0 = build_component(rd, "q0")
    act = q0.derive_dynamics(component_params(rd, "q0"), NOMINAL_ENVIRONMENT, 1.55e-6)
    assert isinstance(act, Hamiltonian)
    assert act.dim == 3  # |0⟩, |1⟩, |2⟩
    assert act.hermiticity_error() < 1e-12
    # 非諧性：E2 − 2E1 = 2πα / anharmonicity
    e = np.real(np.diag(act.h0))
    assert math.isclose((e[2] - 2 * e[1] + e[0]) / (2 * math.pi), -220e6, rel_tol=1e-9)
    assert len(act.collapse) == 2  # T1 與 Tφ / relaxation and dephasing
    assert {"drive_i", "drive_q", "detuning"} <= set(act.controls)


def test_ac_15_1_l0_transmon_is_closed() -> None:
    rd = _backend("ideal").realized
    act = build_component(rd, "q1").derive_dynamics(component_params(rd, "q1"), NOMINAL_ENVIRONMENT, 1.55e-6)
    assert isinstance(act, Hamiltonian)
    assert act.collapse == ()


def test_ac_15_1_drag_pulse_calibration() -> None:
    system = build_system(_backend("ideal").realized)
    cal = calibrate_pulse(system, "q1", math.pi / 2, CompileSettings())
    assert cal.infidelity < 1e-6
    assert cal.leakage < 1e-5
    assert cal.drag != 0.0  # DRAG 修正確實使用 / the DRAG correction is used


def test_ac_15_1_flux_cz_calibration() -> None:
    system = build_system(_backend("ideal").realized)
    cal = calibrate_cz(system, ("q0", "q1"), CompileSettings())
    assert cal.tunable == "q0"
    assert cal.infidelity < 1e-4
    assert 0.0 < cal.amplitude <= 1.0
    assert cal.leakage < 1e-3


def test_ac_15_1_ideal_bell() -> None:
    p = _exact("ideal")
    assert p["00"] + p["11"] > 1 - 1e-4
    assert abs(p["00"] - p["11"]) < 1e-4


def test_ac_15_1_literature_bell_has_relaxation_and_readout_error() -> None:
    p = _exact("literature_2026")
    assert 0.9 < p["00"] + p["11"] < 0.999
    be = _backend("literature_2026")
    res = be.run(be.compile(bell()), shots=200, seed=3).result()
    effects = set(res.manifest["effects"])
    assert {
        f"superconducting:{t}"
        for t in ("energy_relaxation", "pure_dephasing", "leakage", "readout_assignment_error")
    } <= effects
    assert any(k.endswith(".leakage") for k in res.manifest["populations"])
