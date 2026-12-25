"""R2-I-03：已知的殘餘耦合真的有補償（綴飾頻率與綴飾基底），剩下的誤差由 COMP-W070 以整個電路報告。

R2-I-03: a known residual coupling is really compensated (dressed frequencies and basis), and COMP-W070
reports what remains for the whole circuit. Before, a 1 MHz coupling (inside the declared typical range)
gave P(01) = 3.8e-3 on an otherwise ideal Bell state, while the warning said 1.3e-4.
"""

from __future__ import annotations

import math
from functools import cache
from pathlib import Path

import numpy as np
import pytest
from fbqc_helpers import bell

from qcsope.backends import VirtualBackend
from qcsope.hardware import load_device

pytest.importorskip("qcsope_superconducting")

from qcsope_superconducting.physics import TransmonSystem, build_system, evolve

SC = Path(__file__).resolve().parents[2] / "devices/superconducting/sc_minimal.qhdl.yaml"
MHZ = 1e6


@cache
def _backend(g_res_mhz: float) -> VirtualBackend:
    dev = load_device(SC, preset="ideal").with_overrides(
        {"c01.residual_coupling": {"value": g_res_mhz, "unit": "MHz"}}
    )
    return VirtualBackend(dev, fabrication="known")


def _system(g_res_mhz: float) -> TransmonSystem:
    s = build_system(_backend(g_res_mhz).model)
    return s.in_frames({q.id: f for q, f in zip(s.qubits, s.qubit_hz, strict=True)})


def test_r2_i_03_dressed_frequencies_match_perturbation_theory() -> None:
    """二階微擾：f0 → f0 + g²/Δ、f1 → f1 − g²/Δ；ζ = 2g²[1/(Δ − α1) − 1/(Δ + α0)]（Krantz2019 §IV）。
    Second order in g: f0 → f0 + g²/Δ, f1 → f1 − g²/Δ, ζ = 2g²[1/(Δ − α1) − 1/(Δ + α0)]."""
    g = 0.2 * MHZ
    s = _system(0.2)
    q0, q1 = s.qubits
    delta = q0.idle_hz - q1.idle_hz
    assert s.qubit_hz[0] - q0.idle_hz == pytest.approx(g**2 / delta, rel=1e-3)
    assert s.qubit_hz[1] - q1.idle_hz == pytest.approx(-(g**2) / delta, rel=1e-3)
    # |11⟩ 閒置時的相位率就是 ζ / the phase rate of an idle |11⟩ is ζ
    zz = 2 * g**2 * (1 / (delta - q1.anharmonicity_hz) - 1 / (delta + q0.anharmonicity_hz))
    t = 1e-6
    k11 = s.dims[1] + 1
    b0, b1 = s.qubit_basis(0.0), s.qubit_basis(t)
    assert b0 is not None
    assert b1 is not None
    plus = (b0[:, 0] + b0[:, k11]) / math.sqrt(2)
    rho = evolve(s, np.outer(plus, plus.conj()), [], 0.0, t, open_system=False)
    coherence = (b1.conj().T @ rho @ b1)[k11, 0]
    assert abs(coherence) == pytest.approx(0.5, abs=1e-4)
    assert np.angle(coherence) == pytest.approx(-2 * math.pi * zz * t, rel=0.02)


def test_r2_i_03_readout_does_not_depend_on_the_idle_time() -> None:
    """色散讀出量測閒置 Hamiltonian 的本徵態，所以等待不改變結果；裸態機率則以 (2√2 g/δ)² 振盪 / a dispersive
    readout measures eigenstates of the idle Hamiltonian, so waiting changes nothing; the bare populations
    beat with an amplitude of (2√2·g/δ)²."""
    s = _system(1.0)
    k11 = s.dims[1] + 1
    b0 = s.qubit_basis(0.0)
    assert b0 is not None
    rho = np.outer(b0[:, k11], b0[:, k11].conj())
    for t in (0.0, 3e-9, 14.3e-9, 50e-9):
        now = evolve(s, rho, [], 0.0, t, open_system=False) if t else rho
        assert s.level_populations(now, t)[k11] == pytest.approx(1.0, abs=1e-6)


def test_r2_i_03_without_residual_coupling_nothing_changes() -> None:
    s = _system(0.0)
    assert s.qubit_basis(1e-7) is None
    assert s.qubit_hz == tuple(q.idle_hz for q in s.qubits)
    prog = _backend(0.0).compile(bell())
    meta = prog.physical_ir.to_json()["metadata"]
    # 閘彼此獨立：整個電路的誤差就是那個 CZ 的 / independent gates: the circuit's error is that of its CZ
    assert meta["known_model_circuit_infidelity"] == pytest.approx(
        meta["known_model_worst_cz_infidelity"], rel=1e-3
    )
    assert not prog.diagnostics


def test_r2_i_03_known_residual_coupling_is_compensated_and_the_rest_reported() -> None:
    vb = _backend(1.0)
    prog = vb.compile(bell())
    p = vb.exact(prog)
    error = 1.0 - p["00"] - p["11"]
    assert error < 6e-4  # 修正前 3.8e-3 / before: 3.8e-3
    meta = prog.physical_ir.to_json()["metadata"]
    assert meta["known_model_worst_cz_infidelity"] < 1e-5  # 修正前 1.3e-4 / before: 1.3e-4
    # 警告報的是整個電路，不小於這個 Bell 態看得到的錯誤的一半 / the warning is about the whole circuit and no
    # smaller than half the error seen on this Bell state
    assert meta["known_model_circuit_infidelity"] > 0.5 * error
    assert any("COMP-W070" in d and "whole circuit" in d for d in prog.diagnostics)
