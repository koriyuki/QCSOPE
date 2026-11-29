"""CP10 編譯器變更的單元測試：causal-flow 憑證、節點度上限、古典控制的 J（rz_if）、stabilizer 基底快取。

Unit tests for the CP10 compiler changes: the causal-flow certificate, the node-degree cap, classically
controlled J (``rz_if``) and the cached stabilizer basis. 理想矩陣只在 validation 層 / ideal matrices
come from the validation tier only.
"""

from __future__ import annotations

import math
from collections import Counter

import numpy as np
import pytest
from fbqc_helpers import random_circuit

from qcsope.algorithms import shor_circuit
from qcsope.compiler.native import MAX_NODE_DEGREE, decompose
from qcsope.compiler.pattern import build_pattern, find_causal_flow, find_gflow, pattern_has_gflow
from qcsope.compiler.stabilizer import Pauli, SymbolicTableau
from qcsope.errors import CompileError
from qcsope.frontend import QuantumCircuit
from qcsope.validation.ideal import circuit_unitary, ideal_distribution
from qcsope.validation.pattern import equal_up_to_phase, simulate_pattern_ideal

TOL = 1e-9


def _cases(n_cases: int, seed: int, width: int = 4, depth: int = 14) -> list[QuantumCircuit]:
    rng = np.random.default_rng(seed)
    return [
        random_circuit(rng, int(rng.integers(2, width)), int(rng.integers(4, depth))) for _ in range(n_cases)
    ]


@pytest.mark.parametrize("qc", _cases(20, 1001), ids=lambda q: q.name)
def test_causal_flow_certificate_agrees_with_gflow(qc: QuantumCircuit) -> None:
    p = build_pattern(decompose(qc, prepare_zero=False))
    f = find_causal_flow(p)
    assert f is not None
    assert find_gflow(p) is not None
    for v, fv in f.items():
        assert fv in p.neighbours(v)
        assert p.nodes[fv].logical_wire == p.nodes[v].logical_wire
    assert pattern_has_gflow(p)


def test_causal_flow_rejects_bad_order() -> None:
    qc = QuantumCircuit(2)
    qc.h(0)
    qc.cz(0, 1)
    qc.h(0)
    qc.h(1)
    p = build_pattern(decompose(qc, prepare_zero=False))
    from dataclasses import replace

    bad = replace(p, measurement_order=tuple(reversed(p.measurement_order)))
    assert find_causal_flow(bad) is None


@pytest.mark.parametrize("cap", [1, 2, None])
@pytest.mark.parametrize("qc", _cases(12, 1002, width=4, depth=20), ids=lambda q: q.name)
def test_degree_cap_keeps_the_unitary(qc: QuantumCircuit, cap: int | None) -> None:
    """J(0)·J(0) = H·H = I：上限改變圖樣但不改變么正矩陣 / the cap changes the pattern, not the unitary."""
    nir = decompose(qc, prepare_zero=False, max_node_degree=cap)
    p = build_pattern(nir)
    if cap is not None:
        cz_on: Counter[int] = Counter()
        for a, b in p.edges:
            if not _chain(p, a, b):  # CZ 邊 / a CZ edge
                cz_on[a] += 1
                cz_on[b] += 1
        assert max(cz_on.values(), default=0) <= cap
    target = circuit_unitary(qc.to_ir())
    for k in range(2):
        assert equal_up_to_phase(simulate_pattern_ideal(p, np.random.default_rng(k)), target) < TOL


def _chain(p: object, a: int, b: int) -> bool:
    """同一線上相鄰的節點（J 建立的邊）/ consecutive nodes on one wire (an edge made by J)."""
    nodes = p.nodes  # type: ignore[attr-defined]
    wa, wb = nodes[a].logical_wire, nodes[b].logical_wire
    if wa != wb:
        return False
    on_wire = sorted(v for v, n in nodes.items() if n.logical_wire == wa)
    i = on_wire.index(min(a, b))
    return i + 1 < len(on_wire) and on_wire[i + 1] == max(a, b)


def test_default_degree_cap_value() -> None:
    assert MAX_NODE_DEGREE == 4
    nir = decompose(shor_circuit(15, 7, "iterative"), max_node_degree=1)
    assert nir.rules_applied["degree_split"] > 100


def test_rz_if_lowers_to_conditioned_j() -> None:
    qc = QuantumCircuit(2, 2)
    qc.h(0)
    qc.measure(0, 0)
    qc.h(1)
    qc.rz_if(math.pi / 2, 1, 0)
    qc.h(1)
    qc.measure(1, 1)
    nir = decompose(qc)
    conds = [op for op in nir.ops if op.cond]
    assert len(conds) == 1
    assert conds[0].cond == ((0, math.pi / 2),)
    p = build_pattern(nir)
    terms = [n for n in p.nodes.values() if n.c_terms]
    assert len(terms) == 1
    assert terms[0].c_terms == ((0, -math.pi / 2),)  # 節點座標系的角度取負 / node frame negates
    # validation 的分支模擬：b=0 → H·H|0⟩ = |0⟩；b=1 → H·S·H|0⟩ / branch simulation
    dist = ideal_distribution(qc.to_ir())
    assert dist["00"] == pytest.approx(0.5)
    assert dist["10"] == pytest.approx(0.25)
    assert dist["11"] == pytest.approx(0.25)


def test_rz_if_before_measurement_is_rejected() -> None:
    qc = QuantumCircuit(2, 2)
    qc.rz_if(0.3, 1, 0)
    qc.measure(0, 0)
    with pytest.raises(CompileError, match="COMP-E020"):
        decompose(qc)


def test_tableau_cached_basis_invalidation() -> None:
    tab = SymbolicTableau()
    tab.add(Pauli.of([(0, "Z"), (1, "Z")]))
    tab.add(Pauli.of([(0, "X"), (1, "X")]))
    assert tab.sign_of(Pauli.of([(0, "Y"), (1, "Y")])) == (1, 0)  # YY = −(XX)(ZZ)
    tab.measure(Pauli.of([(0, "Z")]), "m0")
    const, mask = tab.sign_of(Pauli.of([(1, "Z")]))  # 量測後的群改變 / the group changed
    assert mask == 1
    assert const == 0
    with pytest.raises(ValueError, match="not in the stabilizer group"):
        tab.sign_of(Pauli.of([(0, "X")]))
