"""SPEC-ENG-016：P2 原生集合含 X 量測（spec §10.1「{J(α), CZ, Z-measure, X-measure}」）。

量測前最後一個 J(0)（無古典項）與 Z 量測合併為 ``MX``（J(0)·MZ = 量 X），圖樣少一個節點與一條邊。
X 讀出被 Z frame 與 fusion 副產物翻轉；X frame 與它對易。

SPEC-ENG-016: the P2 native set includes the X measurement. A trailing J(0) (no classical terms)
merges with the Z measurement into ``MX``, saving one pattern node and one edge. X readouts are
flipped by the Z frame and fusion byproducts; an X frame commutes with them.
"""

from __future__ import annotations

from functools import cache
from typing import Any

import numpy as np
import pytest
from fbqc_helpers import p2_backend, random_circuit

from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.native import decompose
from qcsope.compiler.pattern import build_pattern, pattern_has_gflow
from qcsope.frontend import QuantumCircuit
from qcsope.validation.ideal import circuit_unitary, ideal_distribution
from qcsope.validation.pattern import equal_up_to_phase, native_unitary, simulate_pattern_ideal

TOL = 1e-10
OPTS = CompileOptions(multiplexing=64)


def _x_bell() -> QuantumCircuit:
    """Bell 態，q0 以 X 讀出（q1 的 H·H 抵消，仍以 Z 讀出）：00、11 各 1/2 / a Bell state with q0
    read out in X (q1's H·H cancels, so it stays a Z readout): 00 and 11 at 1/2 each."""
    qc = QuantumCircuit(2, 2, name="x_bell")
    qc.h(0)
    qc.cx(0, 1)
    qc.h(0)
    qc.h(1)
    qc.measure(0, 0)
    qc.measure(1, 1)
    return qc


def test_spec_eng_016_trailing_j0_becomes_mx() -> None:
    nir = decompose(_x_bell())
    assert nir.count("MX") == 1
    assert nir.count("MZ") == 1
    assert nir.rules_applied["x_measure"] == 1
    plain = decompose(_x_bell(), x_measure=False)
    assert plain.count("MX") == 0
    assert plain.count("MZ") == 2
    p, p0 = build_pattern(nir), build_pattern(plain)
    assert len(p0.nodes) - len(p.nodes) == 1
    assert len(p0.edges) - len(p.edges) == 1
    assert {n.logical_wire: n.plane for n in p.nodes.values() if n.is_output} == {0: "X", 1: "Z"}


def test_spec_eng_016_classical_j_is_not_folded() -> None:
    """帶古典項的 J（rz_if）不是 J(0)，必須留下；只有其後無古典項的 J(0) 併入 MX /
    a J carrying classical terms stays; only the plain J(0) after it folds into MX."""
    qc = QuantumCircuit(2, 2)
    qc.h(0)
    qc.measure(0, 0)
    with qc.if_bit(0, 1):
        qc.z(1)
    qc.measure(1, 1)
    nir = decompose(qc)
    w1 = [op for op in nir.ops if op.qubits == (1,)]
    assert w1[-1].kind == "MX"
    assert w1[-2].kind == "J"
    assert w1[-2].cond  # rz_if 的 J 保留 / the rz_if J is kept


def _random(seed: int) -> QuantumCircuit:
    rng = np.random.default_rng(1600 + seed)
    return random_circuit(rng, int(rng.integers(1, 4)), int(rng.integers(2, 9)), measure=True)


def test_spec_eng_016_random_circuits_use_mx() -> None:
    hits = sum(decompose(_random(s), prepare_zero=False).count("MX") > 0 for s in range(40))
    assert hits >= 10  # 40 個中 13 個有 MX / 13 of 40 have one


@pytest.mark.parametrize("seed", range(40))
def test_spec_eng_016_mx_preserves_the_unitary(seed: int) -> None:
    qc = _random(seed)
    nir = decompose(qc, prepare_zero=False)
    target = circuit_unitary(qc.to_ir())
    assert equal_up_to_phase(native_unitary(nir), target) < TOL
    p = build_pattern(nir)
    assert pattern_has_gflow(p)
    for k in range(3):
        assert equal_up_to_phase(simulate_pattern_ideal(p, np.random.default_rng(k)), target) < TOL


@cache
def _prog() -> tuple[Any, Any]:
    vb = p2_backend("ideal", seed=3)
    return vb, vb.compile(_x_bell(), OPTS)


def test_spec_eng_016_mx_output_slots() -> None:
    _vb, prog = _prog()
    outs = [m for m in prog.network.measurements if m.role == "output"]
    assert {m.clbit for m in outs} == {0, 1}
    by = {m.clbit: m for m in outs}
    assert by[0].basis == "X"
    assert by[0].module == "mx_static"
    assert by[0].x_signals == ()
    assert not by[0].feedforward
    assert prog.network.output_x[0] == ()
    assert by[1].basis == "Z"
    assert by[1].module == "mz"
    assert prog.physical_ir.logical_bits  # PIR 帶出 X 讀出的位元 / the PIR carries the X readouts


def test_spec_eng_016_mx_t1_matches_ideal_distribution() -> None:
    vb, prog = _prog()
    ideal = ideal_distribution(_x_bell())
    assert ideal == pytest.approx({"00": 0.5, "11": 0.5})
    res = vb.run_t1(prog, 400, 11, condition_on_fusions=True)
    probs = res.probabilities()
    assert set(probs) <= {"00", "11"}  # X 讀出經 frame 修正後完全相關 / perfectly correlated after the frame
    assert probs.get("00", 0.0) == pytest.approx(0.5, abs=5 * 0.025)
