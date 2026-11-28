"""AC-03.5：單 qubit 態與過程斷層掃描（MLE）；L0 過程保真度 > 0.9999。

AC-03.5: single-qubit state and process tomography with MLE; L0 process fidelity > 0.9999.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from cp3_helpers import backend, circuit

from qcsope.analysis import process_fidelity, process_tomography, state_fidelity, state_tomography
from qcsope.analysis.tomography import mle_process, mle_state
from qcsope.validation import circuit_unitary, ideal_output_state

PLATFORMS = [
    pytest.param("p1", marks=pytest.mark.platform_p1),
    pytest.param("b1", marks=pytest.mark.platform_b1),
]
GATES = [(("h", ()),), (("u", (0.7, 0.3, -1.1)),), (("t", ()), ("rx", (1.9,)))]


def _choi_checks(choi: np.ndarray) -> None:
    assert float(np.min(np.linalg.eigvalsh(choi))) >= -1e-9  # CP
    tp = np.trace(choi.reshape(2, 2, 2, 2), axis1=1, axis2=3)
    assert float(np.max(np.abs(tp - np.eye(2)))) < 1e-6  # TP


@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize("gates", GATES)
def test_ac_03_5_l0_process_fidelity(platform: str, gates: tuple[tuple[str, tuple[float, ...]], ...]) -> None:
    qc = circuit(*gates)
    res = process_tomography(backend(platform, "ideal"), qc)
    _choi_checks(res.choi)
    assert process_fidelity(res.choi, circuit_unitary(qc.to_ir())) > 0.9999


@pytest.mark.platform_p1
def test_ac_03_5_l0_sampled_process_tomography() -> None:
    """抽樣資料的 MLE 仍為 CP、TP，保真度在統計誤差內接近 1 / sampled MLE stays CP-TP and near 1."""
    qc = circuit(("u", (0.7, 0.3, -1.1)))
    res = process_tomography(backend("p1", "ideal"), qc, shots=4000, seed=3)
    _choi_checks(res.choi)
    assert process_fidelity(res.choi, circuit_unitary(qc.to_ir())) > 0.98


@pytest.mark.parametrize("platform", PLATFORMS)
def test_ac_03_5_state_tomography_ideal_and_literature(platform: str) -> None:
    qc = circuit(("u", (1.2, -0.8, 0.4)))
    psi = ideal_output_state(qc.to_ir())
    ideal = state_tomography(backend(platform, "ideal"), qc)
    assert state_fidelity(ideal.rho, psi) == pytest.approx(1.0, abs=1e-9)
    lit = state_tomography(backend(platform, seed=5), qc)
    w = np.linalg.eigvalsh(lit.rho)
    assert w.min() >= -1e-12
    assert np.trace(lit.rho).real == pytest.approx(1.0, abs=1e-12)
    f = state_fidelity(lit.rho, psi)
    assert 0.9 < f < 1.0 - 1e-6  # 有可見的物理誤差 / a visible physical error
    assert all(0.0 < a < 1.0 for a in lit.accepted_fraction.values())


@pytest.mark.platform_p1
def test_ac_03_5_state_tomography_sampled_within_statistics() -> None:
    qc = circuit(("ry", (math.pi / 3,)))
    shots = 20_000
    res = state_tomography(backend("p1", "ideal"), qc, shots=shots, seed=1)
    bloch = res.bloch
    expected = np.array([math.sin(math.pi / 3), 0.0, math.cos(math.pi / 3)])
    assert float(np.max(np.abs(bloch - expected))) < 5 * 2 / math.sqrt(shots)


def test_mle_state_projects_unphysical_data() -> None:
    """|r| > 1 的頻率 → MLE 仍得到合法密度矩陣 / unphysical frequencies still give a valid state."""
    e = [
        np.array([1, 0]),
        np.array([0, 1]),
        np.array([1, 1]) / math.sqrt(2),
        np.array([1, -1]) / math.sqrt(2),
    ]
    e += [np.array([1, 1j]) / math.sqrt(2), np.array([1, -1j]) / math.sqrt(2)]
    proj = [np.outer(v, v.conj()) for v in e]
    counts = [1.0, 0.0, 1.0, 0.0, 0.5, 0.5]  # Bloch (1, 0, 1)：長度 √2 / length √2
    rho = mle_state(proj, counts, n_iter=20_000)
    assert float(np.min(np.linalg.eigvalsh(rho))) >= -1e-12
    assert np.trace(rho).real == pytest.approx(1.0)


def test_mle_process_projects_unphysical_data() -> None:
    """不一致的頻率 → JFH 迭代仍給出 CP、TP 的 Choi / inconsistent data still give a CP-TP Choi."""
    rng = np.random.default_rng(0)
    states = [
        np.array([1, 0]),
        np.array([0, 1]),
        np.array([1, 1]) / math.sqrt(2),
        np.array([1, 1j]) / math.sqrt(2),
    ]
    bases = [
        (np.array([1, 0]), np.array([0, 1])),
        (np.array([1, 1]) / math.sqrt(2), np.array([1, -1]) / math.sqrt(2)),
        (np.array([1, 1j]) / math.sqrt(2), np.array([1, -1j]) / math.sqrt(2)),
    ]
    data = []
    for s in states:
        rho = np.outer(s, s.conj())
        for e0, e1 in bases:
            f = float(np.clip(abs(np.vdot(e0, s)) ** 2 + rng.normal(0, 0.08), 0.0, 1.0))
            data += [(rho, np.outer(e0, e0.conj()), 100 * f), (rho, np.outer(e1, e1.conj()), 100 * (1 - f))]
    _choi_checks(mle_process(data))
