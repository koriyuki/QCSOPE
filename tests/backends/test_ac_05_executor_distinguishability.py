"""AC-05：執行器把不同光源的光子標記為部分可區分（Gram 矩陣 + 正交雜質分支）。

AC-05: the executor marks photons from different sources as partially distinguishable.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from qcsope.backends.executor import _distinguishable
from qcsope.engines.t0.fock import MixedInput
from qcsope.physics.base import SourceEmission

TAU = 150e-12


def _em(m: float = 1.0, df: float = 0.0) -> SourceEmission:
    return SourceEmission(
        ("out",), {(1,): 1.0}, {"out": "H"}, 925e-9, TAU, "qd", "L1", (),
        internal={"indistinguishability": m, "frequency_offset_hz": df},
    )  # fmt: skip


def _inp() -> MixedInput:
    e = np.eye(2, dtype=np.complex128)
    return MixedInput(1.0, (e[0], e[1]))


def test_identical_pure_sources_give_unit_gram() -> None:
    out = _distinguishable(_inp(), [0, 1], [_em(), _em()])
    assert len(out) == 1
    assert out[0].gram is not None
    assert np.allclose(out[0].gram, np.ones((2, 2)))


def test_impure_sources_split_into_orthogonal_branches() -> None:
    m = 0.81
    out = _distinguishable(_inp(), [0, 1], [_em(m), _em(m)])
    assert sum(b.weight for b in out) == pytest.approx(1.0, rel=1e-12)
    x = math.sqrt(m)
    # 雙方皆在波包中的分支權重 x²，Gram 非對角 = 1 → HOM 可見度 = x² = M
    full = [b for b in out if b.gram is not None and abs(b.gram[0, 1]) > 0.5]
    assert len(full) == 1
    assert full[0].weight == pytest.approx(x * x, rel=1e-12)


def test_frequency_detuning_reduces_overlap() -> None:
    gamma = 1 / TAU
    df = gamma / (2 * math.pi)  # Δ = γ → |⟨ξ|ξ⟩|² = 1/2
    out = _distinguishable(_inp(), [0, 1], [_em(), _em(df=df)])
    assert out[0].gram is not None
    assert abs(out[0].gram[0, 1]) ** 2 == pytest.approx(0.5, rel=1e-12)


def test_same_source_photons_share_internal_state() -> None:
    e = np.eye(3, dtype=np.complex128)
    inp = MixedInput(1.0, (e[0], e[1], e[2]))
    out = _distinguishable(inp, [0, 0, 1], [_em(0.5), _em(0.5)])
    for b in out:
        assert b.gram is not None
        assert b.gram[0, 1] == pytest.approx(1.0)
