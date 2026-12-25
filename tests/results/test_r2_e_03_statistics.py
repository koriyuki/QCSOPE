"""E-03、E-08、E-09、E-14：加權結果的區間與估計、接受率的統計誤差。

E-03, E-08, E-09, E-14: intervals and estimates of weighted results, statistical errors of the acceptance.
"""

from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np
import pytest
from fbqc_helpers import p2_backend, ry_wires

from qcsope.backends import VirtualBackend
from qcsope.compiler.compile import CompileOptions
from qcsope.experiment.presets import device_path
from qcsope.results import DecodedShots, Estimate, Result

ZERO, ONE = "0".__eq__, "1".__eq__


def _weighted(w: dict[str, list[float]], **manifest: float) -> Result:
    """由每個 shot 的權重（鍵 → 權重）建立結果 / a result from the shots' weights (key → weights)."""
    bits = np.array([[int(k)] for k, ws in w.items() for _ in ws], dtype=np.int8)
    shots = DecodedShots(np.zeros(len(bits), dtype=np.int8), bits)
    return Result(shots, dict(manifest), weights={k: (sum(v), sum(x * x for x in v)) for k, v in w.items()})


@pytest.mark.parametrize("k", [0, 1, 13, 19, 20])
def test_r2_e_03_equal_weights_give_the_wilson_interval_of_the_counts(k: int) -> None:
    r = _weighted({"1": [3e-5] * k, "0": [3e-5] * (20 - k)})
    got, want = r.success_probability(ONE), Estimate.proportion(k, 20)
    for name in ("value", "low", "high", "std_error"):
        assert getattr(got, name) == pytest.approx(getattr(want, name), abs=1e-9), name
    assert (got.n, got.method) == (20, "wilson")


def test_r2_e_03_coverage_with_unequal_weights() -> None:
    # 每個 shot 的權重與結果無關，E[w·1]/E[w] = 0.95；95 % 區間應約 95 % 的時候含真值（Wald 只有 64 %）
    # weights independent of the outcome, so the true ratio is 0.95; a 95 % interval should hold it about
    # 95 % of the time (the Wald interval: 64 %)
    rng = np.random.default_rng(1)
    hits = 0
    for _ in range(1000):
        one = rng.random(30) < 0.95
        w = rng.uniform(0.5, 1.5, 30)
        e = _weighted({"1": list(w[one]), "0": list(w[~one])}).success_probability(ONE)
        hits += e.low <= 0.95 <= e.high
    assert 0.90 <= hits / 1000 <= 1.0


def test_r2_e_03_a_rare_light_outcome_does_not_shrink_the_interval() -> None:
    # 一個權重極小的 shot：p ≈ 5e-5，但 20 個 shot 不能排除 10 % / one very light shot: p ≈ 5e-5, yet 20
    # shots cannot exclude 10 %
    e = _weighted({"1": [1e-3], "0": [1.0] * 20}).success_probability(ONE)
    assert e.high > 0.1


def test_r2_e_03_fbqc_run() -> None:
    b = p2_backend("ideal")
    r = b.run(b.compile(ry_wires(1, 0.0), CompileOptions(multiplexing=64)), 8, seed=1).result()
    assert r.weights is not None
    assert r.counts == {"0": 8}
    e = r.success_probability(ZERO)
    want = Estimate.proportion(8, 8)
    assert (e.value, e.high) == (1.0, 1.0)
    assert e.low == pytest.approx(want.low, abs=1e-6)


def _accepted(r: Result) -> float:
    return r.accepted_fraction


@pytest.mark.parametrize(
    ("metric", "p"),
    [
        (_accepted, 0.6),
        (lambda r: r.class_fraction("erased").value, 0.4),
        (lambda r: r.probabilities(include_rejected=True).get("0", 0.0), 0.3),
        (lambda r: r.counts.get("0", 0) / r.n_shots, 0.3),
    ],
)
def test_r2_e_08_statistical_error_of_acceptance(metric: Callable[[Result], float], p: float) -> None:
    n = 1000
    cls = np.array([0] * 600 + [2] * 400, dtype=np.int8)
    bits = np.array([[0]] * 300 + [[1]] * 300 + [[-1]] * 400, dtype=np.int8)
    r = Result(DecodedShots(cls, bits), {})
    # 二項標準差；100 次重抽的相對誤差約 7 %，容許 4σ / the binomial error; 100 replicates give it to
    # about 7 %, 4σ allowed
    assert r._stat_error(metric) == pytest.approx(math.sqrt(p * (1 - p) / n), rel=0.28)


def test_r2_e_08_statistical_error_of_a_weighted_acceptance() -> None:
    # 權重 1±0.5：接受率的相對標準誤 = 0.5/√n / weights 1 ± 0.5: relative error 0.5/√n of the acceptance
    n, acc = 400, 1e-5
    r = _weighted({"0": [0.5, 1.5] * (n // 2)}, accepted_fraction=acc, accepted_fraction_sigma=acc * 0.025)
    assert r._stat_error(_accepted) == pytest.approx(acc * 0.5 / math.sqrt(n), rel=0.28)


def test_r2_e_08_model_uncertainty_reports_it() -> None:
    b = VirtualBackend(device_path("p1_single_qubit"), seed=1)
    r = b.run(ry_wires(1, 1.0), 400, seed=1).result()
    p = r.accepted_fraction
    mu = r.model_uncertainty(2, metric=_accepted)
    assert mu.statistical_std == pytest.approx(math.sqrt(p * (1 - p) / 400), rel=0.3)


def test_r2_e_09_three_ways_to_the_accepted_fraction_agree() -> None:
    b = p2_backend("ideal")
    r = b.run(b.compile(ry_wires(1, 1.0), CompileOptions(multiplexing=64)), 100, seed=1).result()
    assert r.weights is not None
    acc = r.accepted_fraction
    assert 0.0 < acc < 0.9
    everything = r.probabilities(include_rejected=True)
    got = r.class_fraction("accepted")
    assert got.value == acc
    assert got.std_error == r.manifest["accepted_fraction_sigma"]
    assert math.fsum(v for k, v in everything.items() if k != "aborted_herald") == pytest.approx(acc)
    assert r.class_fraction("aborted_herald").value == everything["aborted_herald"] == 1.0 - acc
    assert r.class_fraction("erased").value == r.class_fraction("invalid").value == 0.0


def test_r2_e_14_point_values_use_the_weights() -> None:
    r = _weighted({"0": [0.6], "1": [0.4]})
    assert r.fidelity_to({"0": 1.0}).value == pytest.approx(0.6)
    assert r.tvd_to({"0": 1.0}).value == pytest.approx(0.4)


def test_r2_counts_are_unchanged_by_the_vectorized_tally() -> None:
    cls = np.array([0, 0, 1, 0, 0], dtype=np.int8)
    bits = np.array([[1, 0], [0, 1], [-1, -1], [1, 0], [0, 0]], dtype=np.int8)
    assert DecodedShots(cls, bits).counts() == {"00": 1, "01": 1, "10": 2}
    assert DecodedShots(cls, np.zeros((5, 0), dtype=np.int8)).counts() == {"": 4}
    assert DecodedShots(np.ones(2, dtype=np.int8), np.zeros((2, 0), dtype=np.int8)).counts() == {}
