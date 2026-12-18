"""SPEC-ENG-016：P3 signal shifting（spec §10.1「標準化與 signal shifting」）。

^t[M_i^α]^s = S_i^t [M_i^α]^s：量測節點的 Z 依賴移出角度，之後含 s_i 的 domain 併入 t。等價改寫：
每個結果分支修正後仍是電路么正矩陣，gflow 不變，T1 結果不變。

SPEC-ENG-016: P3 signal shifting. Measured nodes lose their Z dependencies; later domains containing
s_i absorb t. An equivalent rewrite: every corrected branch is still the circuit unitary, gflow holds
and T1 results are unchanged.
"""

from __future__ import annotations

import numpy as np
import pytest
from fbqc_helpers import grover2, random_circuit

from qcsope.compiler.native import decompose
from qcsope.compiler.pattern import build_pattern, pattern_has_gflow, signal_shift
from qcsope.frontend import QuantumCircuit
from qcsope.validation.ideal import circuit_unitary, ideal_output_state
from qcsope.validation.pattern import equal_up_to_phase, simulate_pattern_ideal

TOL = 1e-10


def _random(seed: int) -> QuantumCircuit:
    rng = np.random.default_rng(1700 + seed)
    return random_circuit(rng, int(rng.integers(1, 4)), int(rng.integers(2, 10)))


@pytest.mark.parametrize("seed", range(30))
def test_spec_eng_016_shifted_pattern_keeps_the_unitary(seed: int) -> None:
    qc = _random(seed)
    nir = decompose(qc, prepare_zero=False)
    plain = build_pattern(nir, shift_signals=False)
    p = build_pattern(nir)
    assert p == signal_shift(plain)
    # 量測節點沒有 Z 依賴 / measured nodes have no Z dependencies
    assert all(not p.nodes[v].z_deps for v in p.measurement_order)
    assert pattern_has_gflow(p)
    # 圖與角度不變，只有依賴改寫 / graph and angles unchanged, only dependencies rewritten
    assert p.edges == plain.edges
    assert {v: n.angle for v, n in p.nodes.items()} == {v: n.angle for v, n in plain.nodes.items()}
    target = circuit_unitary(qc.to_ir())
    for k in range(4):
        assert equal_up_to_phase(simulate_pattern_ideal(p, np.random.default_rng(k)), target) < TOL


def test_spec_eng_016_shifting_removes_z_dependencies_on_grover2() -> None:
    nir = decompose(grover2())
    plain = build_pattern(nir, shift_signals=False)
    p = build_pattern(nir)
    assert any(plain.nodes[v].z_deps for v in plain.measurement_order)  # 有東西可移 / something to shift
    assert all(not p.nodes[v].z_deps for v in p.measurement_order)
    out = simulate_pattern_ideal(p, np.random.default_rng(3))[:, 0]
    assert equal_up_to_phase(out, ideal_output_state(grover2().to_ir())) < TOL


def test_spec_eng_016_shift_is_idempotent() -> None:
    p = build_pattern(decompose(grover2()))
    assert signal_shift(p) == p
