"""AC-15.2：離子阱最小模型（兩離子、Raman 單 qubit 閘、含聲子模的 Mølmer–Sørensen 閘）。

AC-15.2: the minimal trapped-ion model (two ions, Raman single-qubit gates, MS gate with the phonon mode).
"""

from __future__ import annotations

import math
from functools import cache
from pathlib import Path

import numpy as np
import pytest
from fbqc_helpers import bell
from scipy.stats import poisson

from qcsope.backends import VirtualBackend
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device

pytest.importorskip("qcsope_trapped_ion")

from qcsope_trapped_ion.compiler import CompileSettings, calibrate_ms
from qcsope_trapped_ion.models import AMU, HBAR, MASS_AMU, lamb_dicke
from qcsope_trapped_ion.physics import Pulse, build_system, evolve

ROOT = Path(__file__).resolve().parents[2]
ION = ROOT / "devices/trapped_ion/ion_minimal.qhdl.yaml"


@cache
def _backend(preset: str) -> VirtualBackend:
    return VirtualBackend(ION, preset=preset, fabrication="known")


@cache
def _exact(preset: str) -> dict[str, float]:
    be = _backend(preset)
    return dict(be.exact(be.compile(bell())))


def test_ac_15_2_lamb_dicke_parameter() -> None:
    """η = 2k √(ħ/(2·N·m·ω))，反向 355 nm、1 MHz、兩個 ¹⁷¹Yb⁺ / counter-propagating 355 nm beams."""
    m = MASS_AMU["171Yb+"] * AMU
    k = 2 * math.pi / 355e-9
    expect = 2 * k * math.sqrt(HBAR / (2 * 2 * m * 2 * math.pi * 1e6))
    assert math.isclose(lamb_dicke(355e-9, math.pi, m, 1e6, 2), expect, rel_tol=1e-12)
    assert lamb_dicke(355e-9, 0.0, m, 1e6, 2) == 0.0  # 同向光束不耦合運動 / copropagating: no coupling
    system = build_system(_backend("ideal").realized)
    assert math.isclose(system.eta, expect, rel_tol=1e-9)
    assert 0.05 < system.eta < 0.3


def test_ac_15_2_carrier_rabi_flop() -> None:
    """載波 π 脈衝 1/(2Ω) 把 |0⟩ 翻到 |1⟩ / a carrier π pulse flips the ion."""
    system = build_system(_backend("ideal").realized)
    om = system.max_rabi_hz
    op = {"op": "raman_pulse", "target": "ion0", "laser": "laser", "rabi_frequency_hz": om, "phase_rad": 0.0}
    dur = 0.5 / om
    rho = evolve(system, system.initial_state(), [Pulse(0.0, dur, op)], 0.0, dur)
    spin = np.einsum("ajbj->ab", rho.reshape(4, system.cutoff, 4, system.cutoff))
    assert math.isclose(float(np.real(spin[2, 2])), 1.0, abs_tol=1e-12)  # |10⟩


def test_ac_15_2_ms_calibration_starts_from_the_closed_loop_condition() -> None:
    system = build_system(_backend("ideal").realized)
    s = CompileSettings()
    cal = calibrate_ms(system, ("ion0", "ion1"), s)
    assert cal.infidelity < 1e-5
    assert cal.sign in (1, -1)
    om = s.ms_fraction * system.max_rabi_hz
    # ηΩ = δ/2、τ = 1/δ（相空間一圈）/ one phase-space loop
    assert math.isclose(cal.detuning_hz, 2 * system.eta * om, rel_tol=0.02)
    assert math.isclose(cal.duration_s, 1 / cal.detuning_hz, rel_tol=0.02)


def test_ac_15_2_ms_disentangles_the_phonon_mode() -> None:
    """閘後聲子回到初始態（迴路閉合）/ the motion returns to its initial state."""
    be = _backend("ideal")
    prog = be.compile(bell())
    ms = [i for i in prog.physical_ir.doc["instructions"] if i["op"] == "ms_gate"]
    assert len(ms) == 1
    system = build_system(be.realized)
    pulse = Pulse(0.0, float(ms[0]["duration_s"]), ms[0])
    rho = evolve(system, system.initial_state(), [pulse], 0.0, pulse.end)
    r4 = rho.reshape(4, system.cutoff, 4, system.cutoff)
    phonon = np.real(np.einsum("ajak->jk", r4).diagonal())
    assert phonon[0] > 1 - 1e-5
    spin = np.einsum("ajbj->ab", r4)
    # |00⟩ → (|00⟩ ± i|11⟩)/√2
    assert math.isclose(float(np.real(spin[0, 0])), 0.5, abs_tol=1e-5)
    assert math.isclose(float(np.real(spin[3, 3])), 0.5, abs_tol=1e-5)
    assert math.isclose(abs(spin[0, 3]), 0.5, abs_tol=1e-5)


def test_ac_15_2_ideal_bell() -> None:
    p = _exact("ideal")
    assert p["00"] + p["11"] > 1 - 1e-4
    assert abs(p["00"] - p["11"]) < 1e-4


def test_ac_15_2_single_qubit_circuit() -> None:
    qc = QuantumCircuit(1, 1, name="x")
    qc.x(0)
    qc.measure(0, 0)
    be = _backend("ideal")
    p = be.exact(be.compile(qc))
    assert math.isclose(p.get("1", 0.0), 1.0, abs_tol=1e-9)


def test_ac_15_2_debye_waller_sideband() -> None:
    """L1 的邊帶矩陣元素 |⟨n|B|n+1⟩| = η e^{−η²/2} L_n^1(η²)/√(n+1)，偏離 L0 的 η√(n+1)。
    The L1 sideband elements carry the Debye–Waller factor and differ from the Lamb–Dicke limit."""
    from scipy.special import eval_genlaguerre

    s0 = build_system(_backend("ideal").realized)
    s1 = build_system(_backend("literature_2026").realized)
    assert not s0.debye_waller
    assert s1.debye_waller
    eta, d = s1.eta, s1.cutoff
    # 自旋 |00⟩ 區塊即聲子算符本身 / the |00⟩ spin block is the phonon operator itself
    b1 = s1.sideband[np.ix_(range(d), range(d))]
    b0 = s0.sideband[np.ix_(range(d), range(d))]
    for n in range(d - 1):
        expect = eta * math.exp(-(eta**2) / 2) * eval_genlaguerre(n, 1, eta**2) / math.sqrt(n + 1)
        assert math.isclose(abs(b1[n, n + 1]), abs(expect), rel_tol=1e-6)
        assert math.isclose(abs(b0[n, n + 1]), eta * math.sqrt(n + 1), rel_tol=1e-12)


def test_ac_15_2_detection_is_poisson_threshold() -> None:
    system = build_system(_backend("literature_2026").realized)
    e_dark, e_bright = system.assignment[0]
    mu_d = 50 * 200e-6
    mu_b = 0.02 * 2e7 * 200e-6 + mu_d
    assert math.isclose(e_dark, float(poisson.sf(1, mu_d)), rel_tol=1e-12)
    assert math.isclose(e_bright, float(poisson.cdf(1, mu_b)), rel_tol=1e-12)


def test_ac_15_2_literature_bell_is_imperfect_and_hotter_traps_are_worse() -> None:
    p = _exact("literature_2026")
    good = p["00"] + p["11"]
    assert 0.99 < good < 1.0
    hot = VirtualBackend(
        load_device(ION, preset="literature_2026", overrides={"trap.mean_phonons": 1.0}), fabrication="known"
    )
    ph = dict(hot.exact(hot.compile(bell())))
    assert ph["00"] + ph["11"] < good - 1e-3  # 熱運動使 MS 閘去同步 / thermal motion dephases the MS gate
    be = _backend("literature_2026")
    res = be.run(be.compile(bell()), shots=100, seed=1).result()
    effects = set(res.manifest["effects"])
    assert {
        f"trapped_ion:{t}" for t in ("spin_dephasing", "motional_heating", "debye_waller", "detection_error")
    } <= effects
    assert res.manifest["populations"]["trap.mean_phonons_final"] > 0.05


def test_spec_api_018_l2_required_params_checked_when_model_is_built() -> None:
    """L2 選填參數缺少時，建立模型就給 PHYS-E001（以前要等模擬中途）；L1 不需要它們。
    A missing L2-only parameter fails with PHYS-E001 when the model is built; L1 does not need it."""
    import copy

    from qcsope.errors import PhysicsError
    from qcsope.hardware import device_from_mapping
    from qcsope.physics.models import build_component

    doc = copy.deepcopy(load_device(ION)._base_doc)
    for c in doc["components"]:
        if c["id"] == "laser":
            c["design"].pop("light_shift_per_rabi")
    l2 = device_from_mapping(copy.deepcopy(doc), preset="l2", base_dir=ION.parent).realize(0)
    with pytest.raises(PhysicsError) as ei:
        build_component(l2, "laser")
    assert ei.value.code == "PHYS-E001"
    assert "light_shift_per_rabi" in str(ei.value)
    l1 = device_from_mapping(copy.deepcopy(doc), preset="literature_2026", base_dir=ION.parent).realize(0)
    assert build_component(l1, "laser").fidelity == "L1"
