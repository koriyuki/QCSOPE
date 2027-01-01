"""煙霧測試：只安裝 wheel、機器上沒有編譯器時，每個外部求解器都能載入並算出正確結果（AC-16.1、spec §23.6）。

Smoke tests: installed from wheels on a machine without a compiler, every external solver loads and gives the
right answer (AC-16.1, spec §23.6).
"""

from __future__ import annotations

import numpy as np
import pytest

from qcsope.backends import VirtualBackend
from qcsope.engines.lindblad import mesolve
from qcsope.frontend import from_qasm3
from qcsope.hardware import load_device
from qcsope.qec import MWPMDecoder, memory_experiment
from qcsope.resources import data_dir

DEVICES = data_dir("devices") / "photonic"


def test_smoke_h_gate_from_qasm_to_probabilities() -> None:
    """openqasm3 解析、編譯、T0 光子引擎 / parsing with openqasm3, compiling and the T0 photon engine."""
    circuit = from_qasm3("OPENQASM 3.0; qubit[1] q; bit[1] c; h q[0]; c[0] = measure q[0];")
    vb = VirtualBackend(DEVICES / "p1_single_qubit.qhdl.yaml", preset="ideal", seed=1)
    exact = vb.exact(vb.compile(circuit))
    assert (exact["0"], exact["1"]) == pytest.approx((0.5, 0.5), abs=1e-6)


def test_smoke_memory_experiment() -> None:
    """Stim 抽樣、PyMatching 解碼：抹除率 6.4 % 低於門檻，d = 5 的邏輯錯誤比 d = 3 少 / Stim samples and PyMatching
    decodes: with 6.4 % erasure, below threshold, d = 5 makes fewer logical errors than d = 3."""
    lossy = {"bf_d*.fidelity": "L1", "bf_d*.system_efficiency": 0.99}
    device = load_device(DEVICES / "p2_fbqc_small.qhdl.yaml", preset="ideal", overrides=lossy).realize(0)
    d3, d5 = (memory_experiment(device, d, d, 4000, MWPMDecoder(), seed=1).p_logical for d in (3, 5))
    assert d5.value > 0.0
    assert d5.high < d3.low


def test_smoke_rabi_oscillation() -> None:
    """QuTiP：共振驅動的二能階系統，激發機率 sin²(Ωt/2) / a resonantly driven two-level system."""
    t = np.linspace(0.0, 2.0 * np.pi, 9)
    h = np.array([[0.0, 0.5], [0.5, 0.0]], dtype=np.complex128)
    rho = mesolve(h, np.diag([1.0 + 0j, 0.0]), [], t)
    np.testing.assert_allclose(rho[:, 1, 1].real, np.sin(t / 2.0) ** 2, atol=1e-7)
