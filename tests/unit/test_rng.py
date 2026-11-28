"""AC-00.4：``qcsope.rng`` 同 seed 重現；spawn 子串流互不相關（|r| < 0.01，10⁶ 樣本）。

AC-00.4: ``qcsope.rng`` reproducible with the same seed; spawned streams uncorrelated
(|r| < 0.01 over 10^6 samples).
"""

from __future__ import annotations

import itertools

import numpy as np
import pytest

from qcsope.rng import RandomStreams, make_generator

N = 1_000_000


def test_ac_00_4_same_seed_bit_identical() -> None:
    a = RandomStreams(42).generator().random(1000)
    b = RandomStreams(42).generator().random(1000)
    assert np.array_equal(a, b)
    assert np.array_equal(
        make_generator(42).integers(0, 2**63, 100), make_generator(42).integers(0, 2**63, 100)
    )


def test_ac_00_4_different_seed_differs() -> None:
    assert not np.array_equal(
        RandomStreams(1).generator().random(100), RandomStreams(2).generator().random(100)
    )


def test_ac_00_4_generator_restarts_each_call() -> None:
    rs = RandomStreams(7)
    assert np.array_equal(rs.generator().random(10), rs.generator().random(10))


def test_ac_00_4_spawned_streams_uncorrelated() -> None:
    root = RandomStreams(2026)
    children = root.spawn(4)
    samples = [c.generator().standard_normal(N) for c in children]
    samples.append(root.generator().standard_normal(N))
    for x, y in itertools.combinations(samples, 2):
        r = float(np.corrcoef(x, y)[0, 1])
        assert abs(r) < 0.01  # σ_r ≈ 1/√N = 0.001 → 0.01 is 10σ
    # 也檢查 lag-1 自相關 / also lag-1 autocorrelation within one stream
    x = samples[0]
    assert abs(float(np.corrcoef(x[:-1], x[1:])[0, 1])) < 0.01


def test_ac_00_4_spawn_is_reproducible_and_non_repeating() -> None:
    a, b = RandomStreams(5), RandomStreams(5)
    first_a, first_b = a.spawn(3), b.spawn(3)
    assert [c.spawn_key for c in first_a] == [(0,), (1,), (2,)]
    for ca, cb in zip(first_a, first_b, strict=True):
        assert np.array_equal(ca.generator().random(50), cb.generator().random(50))
    second = a.spawn(2)
    assert [c.spawn_key for c in second] == [(3,), (4,)]


def test_ac_00_4_child_equals_spawn_and_matches_numpy_seedsequence() -> None:
    rs = RandomStreams(11)
    spawned = RandomStreams(11).spawn(3)[2]
    assert np.array_equal(rs.child(2).generator().random(20), spawned.generator().random(20))
    # 與 numpy SeedSequence.spawn 相同（跨語言重現的基礎）/ identical to numpy's own spawn
    ref = np.random.SeedSequence(11).spawn(3)[2]
    expected = np.random.Generator(np.random.PCG64(ref)).random(20)
    assert np.array_equal(spawned.generator().random(20), expected)


def test_ac_00_4_nested_spawn_keys() -> None:
    grandchild = RandomStreams(3).child(1).child(4)
    assert grandchild.spawn_key == (1, 4)
    other = RandomStreams(3).child(4).child(1)
    assert not np.array_equal(grandchild.generator().random(10), other.generator().random(10))


def test_ac_00_4_json_round_trip_resumes_spawn_counter() -> None:
    rs = RandomStreams(9, (2,))
    rs.spawn(5)
    restored = RandomStreams.from_json(rs.to_json())
    assert restored == rs
    assert restored.spawn(1)[0].spawn_key == (2, 5)


@pytest.mark.parametrize("bad", [-1, -100])
def test_negative_seed_rejected(bad: int) -> None:
    with pytest.raises(ValueError, match="non-negative"):
        RandomStreams(bad)
    with pytest.raises(ValueError, match="non-negative"):
        make_generator(bad)


def test_bad_arguments_rejected() -> None:
    rs = RandomStreams(0)
    with pytest.raises(ValueError, match="non-negative"):
        rs.child(-1)
    with pytest.raises(ValueError, match="non-negative"):
        rs.spawn(-1)
    with pytest.raises(ValueError, match="malformed"):
        RandomStreams.from_json({"seed": "x"})
