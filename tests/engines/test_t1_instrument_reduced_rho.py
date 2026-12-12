"""T1 destructive instruments: outcome probabilities come from the reduced density matrix and only
the sampled Kraus row is applied (bench AC-16.2 speed-up). The result must equal the direct
Kraus-on-state computation exactly (to round-off) for every outcome.

T1 破壞性 instrument：結果機率由約化密度矩陣求得，只作用抽中的 Kraus 列；結果須與直接計算一致。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from qcsope.engines.t1 import T1Engine
from qcsope.engines.t1.engine import TrajectoryState

C = NDArray[np.complex128]


@dataclass(frozen=True)
class Instr:
    outcomes: dict[str, tuple[C, ...]]
    erasure_outcomes: frozenset[str] = frozenset()
    classical_bits: dict[str, tuple[int, ...]] = field(default_factory=dict)


def _instr(rng: np.random.Generator, n: int, n_rows: int) -> Instr:
    a = rng.normal(size=(n_rows, 2**n)) + 1j * rng.normal(size=(n_rows, 2**n))
    q, _ = np.linalg.qr(a)  # n_rows × 2^n with orthonormal columns → Σ K†K = I
    rows = [q[i : i + 1, :].astype(np.complex128) for i in range(n_rows)]
    return Instr({f"m{j}": (rows[2 * j], rows[2 * j + 1]) for j in range(n_rows // 2)})


def test_t1_instrument_matches_direct_kraus_action() -> None:
    rng = np.random.default_rng(11)
    labels = (3, 7, 1, 4, 9)
    for trial in range(40):
        psi = rng.normal(size=(2,) * 5) + 1j * rng.normal(size=(2,) * 5)
        psi /= np.linalg.norm(psi)
        targets = (7, 9) if trial % 2 else (4,)
        n = len(targets)
        instr = _instr(rng, n, 2 * 2**n)
        eng = T1Engine(8, np.random.default_rng(trial))
        eng.state = TrajectoryState(psi.reshape(-1).copy(), labels, frozenset())
        out = eng.apply_instrument(targets, instr)
        axes = [labels.index(q) for q in targets]
        mat = np.moveaxis(psi, axes, list(range(n))).reshape(2**n, -1)
        born = {
            m: sum(float(np.linalg.norm(k.reshape(1, -1) @ mat) ** 2) for k in ks)
            for m, ks in instr.outcomes.items()
        }
        assert math.isclose(sum(born.values()), 1.0, rel_tol=1e-12)
        assert math.isclose(out.probability, born[out.label], rel_tol=1e-10, abs_tol=1e-14)
        # 後態必為某個屬於該結果的 Kraus 列作用後的歸一化態 / post-state = one Kraus row, normalized
        got = eng.state.psi.reshape(-1)
        cands = []
        for k in instr.outcomes[out.label]:
            v = (k.reshape(1, -1) @ mat).reshape(-1)
            cands.append(v / np.linalg.norm(v))
        assert min(float(np.linalg.norm(got - c)) for c in cands) < 1e-12
        assert eng.state.labels == tuple(q for q in labels if q not in targets)


def test_t1_instrument_outcome_frequencies_follow_born_rule() -> None:
    rng = np.random.default_rng(5)
    psi = rng.normal(size=(2,) * 3) + 1j * rng.normal(size=(2,) * 3)
    psi /= np.linalg.norm(psi)
    instr = _instr(rng, 1, 4)
    mat = np.moveaxis(psi, [1], [0]).reshape(2, -1)
    born = {m: sum(float(np.linalg.norm(k @ mat) ** 2) for k in ks) for m, ks in instr.outcomes.items()}
    eng = T1Engine(8, np.random.default_rng(0))
    n = 4000
    counts: dict[str, int] = {}
    for _ in range(n):
        eng.state = TrajectoryState(psi.reshape(-1).copy(), (0, 1, 2), frozenset())
        lab = eng.apply_instrument((1,), instr).label
        counts[lab] = counts.get(lab, 0) + 1
    for m, p in born.items():
        assert abs(counts.get(m, 0) / n - p) < 4 * math.sqrt(p * (1 - p) / n)
