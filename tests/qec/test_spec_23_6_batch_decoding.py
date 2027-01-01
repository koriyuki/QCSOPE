"""批次解碼（spec §14.4、§23.6）：``decode_shots`` 回傳的切面奇偶屬於某個最小權重修正。

Batch decoding (spec §14.4, §23.6): the cut parities that ``decode_shots`` returns belong to a minimum-weight
correction.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pytest
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csr_matrix, hstack, identity, vstack

from qcsope.engines.t2 import pack_bits
from qcsope.qec import MWPMDecoder, SyndromeGraph, cubic_graph, planar_code_graph, ring6_graph
from qcsope.qec.batch import ErasedClusters, count_bits, pair_clusters, shot_columns
from qcsope.qec.decoders import Decoder


def _errors(g: SyndromeGraph, shots: int, p_erase: float, p_flip: float) -> tuple[np.ndarray, np.ndarray]:
    """(syndrome bool[S, n], erased bool[S, E])；被抹除的邊以 1/2 機率翻轉 / erased edges flip with probability 1/2."""
    rng = np.random.default_rng(7)
    erased = rng.random((shots, g.n_edges)) < p_erase
    flips = rng.random(erased.shape) < np.where(erased, 0.5, p_flip)
    return g.syndrome(flips), erased


def _weight(g: SyndromeGraph, syndrome: np.ndarray, erased: np.ndarray, w: np.ndarray) -> float:
    return float(w @ (MWPMDecoder().decode(g, syndrome, erased, w) & ~erased))


def _lightest(
    g: SyndromeGraph, syndrome: np.ndarray, erased: np.ndarray, w: np.ndarray, parity: np.ndarray
) -> float:
    """整數規劃：syndrome 與切面奇偶都符合的最輕修正的權重 / integer program: the weight of the lightest correction
    with the given syndrome and cut parities."""
    n, e = g.n_nodes, g.n_edges
    ends = csr_matrix((np.ones(2 * e), (g.edges.T.ravel(), np.tile(np.arange(e), 2))), shape=(n, e))
    rows = vstack([ends, csr_matrix(g.logical_cuts.astype(float))])
    # 奇偶 = 和 − 2 × 整數 / parity = sum − 2 × an integer
    constraint = hstack([rows, -2 * identity(rows.shape[0])]).tocsr()
    target = np.concatenate([syndrome, parity]).astype(float)
    result = milp(
        np.concatenate([w * ~erased, np.zeros(rows.shape[0])]),
        constraints=LinearConstraint(constraint, target, target),
        integrality=np.ones(constraint.shape[1]),
        bounds=Bounds(0, np.concatenate([np.ones(e), np.full(rows.shape[0], e)])),
    )
    assert result.success
    return float(result.fun)


@pytest.mark.parametrize(
    ("build", "size", "p_erase", "p_flip"),
    [
        (ring6_graph, 2, 0.10, 0.05),  # 同一對節點之間有兩條邊 / two edges join the same pair of nodes
        (ring6_graph, 3, 0.15, 0.0),
        (ring6_graph, 3, 0.06, 0.03),
        (ring6_graph, 3, 0.02, 0.01),
        (cubic_graph, 4, 0.10, 0.04),
    ],
)
@pytest.mark.parametrize("equal", [True, False])
def test_returned_parities_belong_to_a_minimum_weight_correction(
    build: Callable[[int], SyndromeGraph], size: int, p_erase: float, p_flip: float, equal: bool
) -> None:
    g, shots = build(size), 40
    syndromes, erased = _errors(g, shots, p_erase, p_flip)
    w = np.ones(g.n_edges) if equal else np.random.default_rng(1).uniform(1, 3, g.n_edges)
    parity, stats = MWPMDecoder().decode_shots(g, pack_bits(syndromes.T), pack_bits(erased.T), shots, w)
    assert np.array_equal(stats.defects, syndromes.sum(axis=1))
    for s in range(shots):
        lightest = _lightest(g, syndromes[s], erased[s], w, parity[s])
        assert lightest == pytest.approx(_weight(g, syndromes[s], erased[s], w), abs=1e-5)


def test_pairing_solves_shots_with_isolated_clusters_and_keeps_the_others_equivalent() -> None:
    """解完的 shot 是最小權重，包括有孤立叢集、最小權重大於 k/2 的；沒解完的 shot，剩下的 defect 有相同的最小權重。

    Solved shots are of minimum weight, also those with isolated clusters, whose minimum exceeds k/2; in the others the
    defects that are left have the same minimum weight."""
    g, shots = ring6_graph(3), 1500
    syndromes, erased = _errors(g, shots, 0.05, 0.02)
    clusters = ErasedClusters(g, range(3))
    crossed, left, solved = pair_clusters(g, clusters.crossing, 3, syndromes.T, erased.T, True)
    k = left.sum(axis=0)
    w = np.ones(g.n_edges)
    weight = np.array([_weight(g, syndromes[s], erased[s], w) for s in range(shots)])
    assert solved.mean() > 0.9
    isolated = np.flatnonzero(solved & (weight > k / 2))
    assert isolated.size > 20
    assert np.all(weight[isolated] == k[isolated] / 2 + 1)
    for s in isolated[:20].tolist():
        parity = crossed[s] >> np.arange(3) & 1
        assert _lightest(g, syndromes[s], erased[s], w, parity) == pytest.approx(weight[s], abs=1e-6)
    for s in np.flatnonzero(~solved).tolist():
        assert _weight(g, left[:, s], erased[s], w) == weight[s]


@pytest.mark.parametrize("build", [ring6_graph, cubic_graph, planar_code_graph])
def test_batches_and_single_shots_agree_when_the_minimum_is_unique(
    build: Callable[[int], SyndromeGraph],
) -> None:
    """隨機實數權重下最小權重修正唯一，所以整批與逐 shot 解碼的奇偶相同 / with random real weights the minimum-weight
    correction is unique, so batches and single shots give the same parities."""
    g, shots = build(3), 200
    syndromes, erased = _errors(g, shots, 0.0, 0.08)
    w = np.random.default_rng(2).uniform(1, 2, g.n_edges)
    words = pack_bits(syndromes.T), pack_bits(erased.T)
    decoder = MWPMDecoder()
    parity, stats = decoder.decode_shots(g, *words, shots, w)
    expected, each = Decoder.decode_shots(
        decoder, g, *words, shots, w
    )  # 逐 shot 呼叫 decode / one decode per shot
    assert np.array_equal(parity, expected)
    assert stats.per_shot() == each.per_shot()
    one, _ = decoder.decode_shots(g, *words, shots, w, cuts=[0])
    assert np.array_equal(one, expected[:, :1])


def test_batches_are_deterministic() -> None:
    g, shots = ring6_graph(4), 300
    syndromes, erased = (pack_bits(x.T) for x in _errors(g, shots, 0.06, 0.03))
    first, _ = MWPMDecoder().decode_shots(g, syndromes, erased, shots)
    again, _ = MWPMDecoder().decode_shots(g, syndromes, erased, shots)
    assert np.array_equal(first, again)


def test_a_syndrome_without_a_correction_is_an_error() -> None:
    g = ring6_graph(3)
    syndrome = np.zeros((g.n_nodes, 3), dtype=bool)
    syndrome[4, 1] = (
        True  # 週期晶格上 defect 數一定是偶數 / a periodic lattice always has an even number of defects
    )
    with pytest.raises(ValueError, match="no perfect matching"):
        MWPMDecoder().decode_shots(g, pack_bits(syndrome), np.zeros((g.n_edges, 1), dtype=np.uint64), 3)


def test_erased_clusters_need_a_periodic_lattice() -> None:
    assert ErasedClusters.supports(ring6_graph(2))
    assert ErasedClusters.supports(cubic_graph(3))
    planar = planar_code_graph(3)
    assert not ErasedClusters.supports(planar)
    with pytest.raises(ValueError, match="periodic"):
        ErasedClusters(planar, [0])


def test_bit_sliced_helpers() -> None:
    bits = np.random.default_rng(3).random((700, 130)) < 0.5
    words = pack_bits(bits)
    assert np.array_equal(count_bits(words)[:130], bits.sum(axis=0))
    at = np.array([0, 63, 64, 129])
    assert np.array_equal(shot_columns(words, at), bits[:, at])
