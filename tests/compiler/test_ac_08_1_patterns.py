"""AC-08.1：P2（原生分解）與 P3（量測圖樣）驗證（spec §10.3、§10.4）。

AC-08.1: P2 (native decomposition) and P3 (measurement pattern) validation (spec §10.3, §10.4).

驗證只在此（validation 層）使用理想矩陣：原生指令的么正矩陣 = 電路么正矩陣（差一個全域相位）；
圖樣在任意量測結果分支下經 byproduct 修正後實作同一個么正矩陣；每個圖樣都有 gflow；
Bell、GHZ-3、Grover-2 的節點數固定為 golden 值。
Ideal matrices are used only here (validation tier): the native-op unitary equals the circuit unitary
up to a global phase; on any outcome branch the byproduct-corrected pattern implements the same
unitary; every pattern has gflow; Bell, GHZ-3 and Grover-2 node counts are pinned to golden values.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from fbqc_helpers import bell, ghz3, grover2, random_circuit

from qcsope.compiler.native import decompose, load_rules, normalize_angle, simplify
from qcsope.compiler.pattern import build_pattern, find_gflow, needs_feedforward, pattern_has_gflow
from qcsope.frontend import QuantumCircuit
from qcsope.validation import ideal_output_state
from qcsope.validation.ideal import circuit_unitary
from qcsope.validation.pattern import equal_up_to_phase, native_state, native_unitary, simulate_pattern_ideal

TOL = 1e-9

# golden：(原生 J 數, 原生 CZ 數, 圖樣節點, 圖樣邊) / (native J, native CZ, nodes, edges)
# (J, CZ, 節點, 邊) 不用 MX（x_measure=False）與用 MX：量測前的 J(0) 併入 X 量測，每個少一個節點與邊 /
# (J, CZ, nodes, edges) without and with MX: a trailing J(0) folds into the X measurement, one node and
# edge fewer each (SPEC-ENG-016, spec §10.1 P2)
GOLDEN = {
    "bell": (bell, (1, 1, 3, 2), (0, 1, 2, 1, 1)),
    "ghz3": (ghz3, (2, 2, 5, 4), (1, 2, 4, 3, 1)),
    "grover2": (grover2, (8, 2, 10, 10), (6, 2, 8, 8, 2)),
}


def _cases(n_cases: int, seed: int) -> list[QuantumCircuit]:
    rng = np.random.default_rng(seed)
    return [random_circuit(rng, int(rng.integers(1, 4)), int(rng.integers(1, 9))) for _ in range(n_cases)]


@pytest.mark.parametrize("qc", _cases(40, 801), ids=lambda q: q.name)
def test_ac_08_1_p2_native_unitary_matches_circuit(qc: QuantumCircuit) -> None:
    nir = decompose(qc, prepare_zero=False)
    assert all(op.kind in ("J", "CZ") for op in nir.ops)
    assert equal_up_to_phase(native_unitary(nir), circuit_unitary(qc.to_ir())) < TOL


@pytest.mark.parametrize("qc", _cases(25, 802), ids=lambda q: q.name)
def test_ac_08_1_p3_pattern_unitary_on_random_branches(qc: QuantumCircuit) -> None:
    """每個隨機結果分支經修正後都等於電路么正矩陣 / every corrected branch equals the circuit unitary."""
    p = build_pattern(decompose(qc, prepare_zero=False))
    assert pattern_has_gflow(p)
    target = circuit_unitary(qc.to_ir())
    for k in range(4):
        u = simulate_pattern_ideal(p, np.random.default_rng(k))
        assert equal_up_to_phase(u, target) < TOL, k


@pytest.mark.parametrize("qc", _cases(15, 803), ids=lambda q: q.name)
def test_ac_08_1_prepare_zero_state(qc: QuantumCircuit) -> None:
    """prepare_zero：原生指令與圖樣都由 |0…0⟩ 產生電路輸出態 / native ops and pattern give the output state."""
    nir = decompose(qc)
    psi = ideal_output_state(qc.to_ir())
    assert equal_up_to_phase(native_state(nir), psi) < TOL
    out = simulate_pattern_ideal(build_pattern(nir), np.random.default_rng(5))[:, 0]
    assert equal_up_to_phase(out, psi) < TOL


@pytest.mark.parametrize("name", list(GOLDEN))
def test_ac_08_1_golden_node_counts(name: str) -> None:
    make, plain, with_mx = GOLDEN[name]
    qc = make()
    for x_measure, golden in ((False, plain), (True, with_mx)):
        nir = decompose(qc, x_measure=x_measure)
        p = build_pattern(nir)
        got = (nir.count("J"), nir.count("CZ"), len(p.nodes), len(p.edges))
        if x_measure:
            got = (*got, nir.count("MX"))
        assert got == golden
        assert pattern_has_gflow(p)
        out = simulate_pattern_ideal(p, np.random.default_rng(0))[:, 0]
        assert equal_up_to_phase(out, ideal_output_state(qc.to_ir())) < TOL


def test_ac_08_1_simplification_rules() -> None:
    rules = load_rules()
    assert {r.name for r in rules} == {"cancel_hadamard_pair", "merge_z_rotations"}
    counts: dict[str, int] = {}
    assert simplify([0.0, 0.0], rules, counts) == []
    assert simplify([0.3, 0.0, 0.4], rules, counts) == pytest.approx([0.7])
    assert counts == {"cancel_hadamard_pair": 1, "merge_z_rotations": 1}
    # H·H 抵銷後只剩 prepare 的 J(0) / H·H cancels, leaving nothing but the preparation
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.h(0)
    nir = decompose(qc, prepare_zero=False)
    assert nir.count("J") == 0
    assert normalize_angle(2 * math.pi + 0.1) == pytest.approx(0.1)


def test_ac_08_1_gflow_and_feedforward_flags() -> None:
    p = build_pattern(decompose(ghz3()))
    flow = find_gflow(p)
    assert flow is not None
    g, layer = flow
    assert set(g) == set(p.measurement_order)
    # Pauli 角度的節點不需要 feed-forward / Pauli-angle nodes never need feed-forward
    assert not any(needs_feedforward(n) for n in p.nodes.values())
    qc = QuantumCircuit(1, 1)
    qc.ry(0.7, 0)
    assert any(needs_feedforward(n) for n in build_pattern(decompose(qc)).nodes.values())
    assert all(layer[u] >= 0 for u in g)


@pytest.mark.parametrize("basis", ["X", "Y"])
def test_ac_08_1_bell_in_rotated_bases_has_gflow(basis: str) -> None:
    """回歸：量測順序只需與圖樣自己的依賴相容，不必與最大延遲 gflow 相容。
    Regression: the measurement order must respect the pattern's own dependencies, not the maximally
    delayed gflow (Bell measured in the Y basis used to be rejected)."""
    qc = QuantumCircuit(2, 2)
    qc.h(0)
    qc.cx(0, 1)
    for q in (0, 1):
        if basis == "Y":
            qc.sdg(q)
        qc.h(q)
        qc.measure(q, q)
    p = build_pattern(decompose(qc))
    assert pattern_has_gflow(p)
    for k in range(3):
        out = simulate_pattern_ideal(p, np.random.default_rng(k))[:, 0]
        assert equal_up_to_phase(out, ideal_output_state(qc.to_ir())) < TOL
