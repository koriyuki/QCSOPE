"""C-01、C-02、C-06：T1 組裝的重要性權重與 erasure 記錄（spec §8.3）/ T1 assembly importance weights and erasure
bookkeeping.

獨立基準：以密度矩陣直接計算單次嘗試的成功機率與成功後的狀態 / independent reference: the success
probability of one attempt and the state after it, from density matrices.
"""

from __future__ import annotations

import dataclasses
import itertools
import types
from typing import Any

import numpy as np
import pytest

from qcsope.engines.t1.engine import (
    AssemblyStep,
    ExecutablePattern,
    FuseStep,
    MeasStep,
    PrepStep,
    T1Engine,
    T1Result,
    _joint_probability,
)
from qcsope.rng import make_generator

S = 2**-0.5
#: Bell 態 (x, z) → 振幅；只有 z = 1 的兩個算成功（type-II）/ Bell states; only z = 1 succeed (type-II)
BELL = {(0, 0): [S, 0, 0, S], (1, 0): [S, 0, 0, -S], (0, 1): [0, S, S, 0], (1, 1): [0, S, -S, 0]}
SUCCESS = [np.array([BELL[k]], dtype=complex) for k in ((0, 1), (1, 1))]


def _ns(**kw: Any) -> Any:
    return types.SimpleNamespace(**kw)


def _fusion() -> Any:
    outcomes = {f"success_xx{x}_zz{z}": (np.array([v], complex),) for (x, z), v in BELL.items() if z}
    bits: dict[str, tuple[int, ...]] = {f"success_xx{x}_zz{z}": (x, z) for x, z in BELL if z}
    outcomes["fail"] = tuple(np.array([v], complex) for (_x, z), v in BELL.items() if not z)
    return _ns(
        outcomes={**outcomes, "erased": ()},
        erasure_outcomes=frozenset({"erased"}),
        classical_bits={**bits, "fail": (), "erased": ()},
    )


def _z_readout() -> Any:
    return _ns(
        outcomes={"0": (np.eye(2)[0:1] + 0j,), "1": (np.eye(2)[1:2] + 0j,), "erased": ()},
        erasure_outcomes=frozenset({"erased"}),
        classical_bits={"0": (0,), "1": (1,), "erased": ()},
    )


def _noisy_pair(eps: float) -> np.ndarray:
    """(1 − ε)|Φ+⟩⟨Φ+| + ε|00⟩⟨00|：兩個純態分量的 fusion 成功率不同 / its pure components fuse with
    different probabilities."""
    v, w = np.array([S, 0, 0, S]), np.array([1.0, 0, 0, 0])
    return np.asarray((1 - eps) * np.outer(v, v) + eps * np.outer(w, w), dtype=complex)


def _pattern(eps: float, retries: int, herald: float) -> ExecutablePattern:
    prep = _ns(herald_prob=herald, false_herald_fraction=0.0, state_given_herald=_noisy_pair(eps))
    step = AssemblyStep(
        (PrepStep((0, 1), "p", herald, (0.0, 0.0)), PrepStep((2, 3), "p", 1.0, (0.0, 0.0))),
        (FuseStep((1, 2), "f", ("a", "b")),),
        retries,
    )
    meas = tuple(MeasStep(q, "m", "Z", 0.0, (), (), 0, f"s{q}", c) for c, q in enumerate((0, 3)))
    return ExecutablePattern(
        (step, *meas), 2, lambda k, e: prep, lambda k, e: _fusion(), lambda m, a, e, c: _z_readout()
    )


def _exact(eps: float) -> tuple[float, dict[str, float]]:
    """單次嘗試的 fusion 成功率與成功後 qubit 0、3 的 Z 分布 / one attempt's fusion success and the Z
    distribution of qubits 0 and 3 after it."""
    rho = np.kron(_noisy_pair(eps), _noisy_pair(eps))
    p, dist = 0.0, {}
    for k in SUCCESS:
        op = np.kron(np.kron(np.eye(2), k), np.eye(2))
        out = op @ rho @ op.conj().T
        p += float(np.trace(out).real)
        for i in range(4):
            key = f"{i >> 1}{i & 1}"
            dist[key] = dist.get(key, 0.0) + float(out[i, i].real)
    return p, {k: v / p for k, v in dist.items()} if p else {}


def _conditioned(pattern: ExecutablePattern, shots: int, seed: int) -> T1Result:
    return T1Engine(rng=make_generator(seed)).run_pattern(
        pattern, shots, condition_on_heralds=True, condition_on_fusions=True
    )


# ------------------------------------------------------------------------------------- C-01
@pytest.mark.parametrize(("eps", "retries"), [(0.3, 4), (0.8, 4), (0.8, 1), (0.9, 10)])
def test_r2_c_01_conditioned_acceptance_is_unbiased(eps: float, retries: int) -> None:
    """接受率 = 1 − (1 − q·p)^R，p 是混合態的 fusion 成功率 / acceptance = 1 − (1 − q·p)^R with p the fusion
    success of the mixed state. The old weight averaged 1 − (1 − q·w)^R over the pure components w: 0.239
    instead of 0.507 for ε = 0.8, R = 4."""
    q = 0.9
    p, dist = _exact(eps)
    r = _conditioned(_pattern(eps, retries, q), 3000, 7)
    exact = 1.0 - (1.0 - q * p) ** retries
    assert abs(r.accepted_fraction - exact) < 4.0 * r.accepted_fraction_sigma()
    assert r.accepted_fraction_sigma() < 0.1 * exact
    for key, prob in dist.items():
        got, sigma = r.conditional([key])
        assert abs(got - prob) < 4.0 * max(sigma, 1e-3)


def test_r2_c_01_plain_and_conditioned_sampling_agree() -> None:
    pattern = _pattern(0.6, 3, 0.8)
    plain = T1Engine(rng=make_generator(5)).run_pattern(pattern, 3000)
    cond = _conditioned(pattern, 3000, 6)
    sigma = np.hypot(plain.accepted_fraction_sigma(), cond.accepted_fraction_sigma())
    assert abs(plain.accepted_fraction - cond.accepted_fraction) < 4.0 * sigma


def test_r2_c_01_attempts_with_their_own_environment() -> None:
    """``independence_assumption``：每次嘗試的 fusion 有自己的環境 e（一半的環境中 fusion 不可能成功）：
    接受率 = 1 − (1 − q·E_e[p])^R / every attempt has its own environment, in half of which the fusion
    cannot succeed."""
    base = _pattern(0.5, 3, 0.9)
    dead = _fusion()
    dead.outcomes = {**dead.outcomes, "erased": tuple(np.eye(4)[i : i + 1] + 0j for i in range(4))}
    for x in (0, 1):
        dead.outcomes[f"success_xx{x}_zz1"] = ()
    dead.outcomes["fail"] = ()
    good = _fusion()
    pattern = ExecutablePattern(
        base.steps,
        2,
        base.preparation,
        lambda k, e: good if e else dead,
        base.measurement,
        sample_env=lambda rng: bool(rng.random() < 0.5),  # type: ignore[arg-type,return-value]
        independence_assumption=True,
    )
    p, _dist = _exact(0.5)
    r = _conditioned(pattern, 3000, 11)
    exact = 1.0 - (1.0 - 0.9 * 0.5 * p) ** 3
    assert abs(r.accepted_fraction - exact) < 4.0 * r.accepted_fraction_sigma()


def test_r2_c_01_joint_probability_matches_the_full_density_matrix() -> None:
    """隨機三個片段（3、2、3 個 qubit）與兩個 effect：與 2⁸ 維的完整跡相同 / random pieces and effects against
    the full 2⁸-dimensional trace."""
    rng = make_generator(3)

    def psd(n: int, trace: float | None) -> np.ndarray:
        a = rng.normal(size=(2**n, 2**n)) + 1j * rng.normal(size=(2**n, 2**n))
        m = a @ a.conj().T
        return np.asarray(m / (np.trace(m).real if trace else np.linalg.eigvalsh(m)[-1]))

    pieces = [((0, 1, 2), psd(3, 1.0)), ((3, 4), psd(2, 1.0)), ((5, 6, 7), psd(3, 1.0))]
    tests = [((2, 3), psd(2, None)), ((7, 4), psd(2, None))]
    rho = np.kron(np.kron(pieces[0][1], pieces[1][1]), pieces[2][1])
    full = np.zeros((256, 256), dtype=complex)
    for i, j in itertools.product(range(256), repeat=2):
        bi, bj = [(i >> (7 - q)) & 1 for q in range(8)], [(j >> (7 - q)) & 1 for q in range(8)]
        if all(bi[q] == bj[q] for q in (0, 1, 5, 6)):
            full[i, j] = np.prod([e[2 * bi[a] + bi[b], 2 * bj[a] + bj[b]] for (a, b), e in tests])
    assert _joint_probability(pieces, tests) == pytest.approx(np.trace(full @ rho).real, rel=1e-12)


# ------------------------------------------------------------------------------------- C-02
def test_r2_c_02_a_component_that_cannot_succeed_has_zero_weight() -> None:
    """片段 |00⟩：兩個 |0⟩ 的 fusion 不可能成功 → 全部中止、接受率 0。片段是 |11⟩ 與 |00⟩ 的混合（比例 0.7、0.3）
    時，兩片相同的分量不可能成功（機率 0.58），其餘一定成功：接受率 = 1 − (1 − q·0.42)^R。
    Pieces |00⟩ never fuse: every trajectory aborts. For a 0.7 / 0.3 mixture of |11⟩ and |00⟩ the
    components with equal pieces cannot succeed (probability 0.58) and the others always do."""
    r = _conditioned(_pattern(1.0, 4, 0.9), 50, 1)
    assert r.accepted_fraction == 0.0
    assert r.aborts == {"fusion_failed": 50}
    mixed = _ns(
        herald_prob=0.9,
        false_herald_fraction=0.0,
        state_given_herald=np.diag([0.3, 0, 0, 0.7]).astype(complex),
    )
    pattern = dataclasses.replace(_pattern(0.0, 4, 0.9), preparation=lambda k, e: mixed)
    some = _conditioned(pattern, 2000, 1)
    assert abs(some.aborts["fusion_failed"] / 2000 - 0.58) < 4 * np.sqrt(0.58 * 0.42 / 2000)
    exact = 1.0 - (1.0 - 0.9 * 0.42) ** 4
    assert abs(some.accepted_fraction - exact) < 4 * some.accepted_fraction_sigma()


# ------------------------------------------------------------------------------------- C-06
def _state(*amps: float, false_herald: float = 0.0) -> Any:
    v = np.array(amps, dtype=complex)
    return _ns(herald_prob=1.0, false_herald_fraction=false_herald, state_given_herald=np.outer(v, v))


CZ = _ns(
    outcomes={"ok": (np.diag([1, 1, 1, -1]).astype(complex),)},
    erasure_outcomes=frozenset(),
    classical_bits={"ok": ()},
)


def test_r2_c_06_an_erased_input_erases_every_output() -> None:
    e = T1Engine(rng=make_generator(1))
    e.prepare([0], _state(1, 0, false_herald=1.0))
    e.prepare([1], _state(1, 0))
    e.prepare([2], _state(0, 1))
    assert e.apply_instrument((0, 1), CZ).label == "erased"
    assert e.state.erased == {0, 1}
    assert e.state.labels == (2,)
    assert e.measure(1, _z_readout(), 0).label == "erased"
    assert e.measure(2, _z_readout(), 0).label == "1"  # 無關的 qubit 不受影響 / others are untouched


def test_r2_c_06_measuring_or_preparing_clears_the_flag() -> None:
    e = T1Engine(rng=make_generator(1))
    e.prepare([0], _state(1, 0, false_herald=1.0))
    assert e.measure(0, _z_readout(), 0).label == "erased"
    assert e.state.erased == frozenset()
    e.prepare([0], _state(0, 1))
    assert e.measure(0, _z_readout(), 0).label == "1"
    # CZ 的 erased 輸出沒有量測就重新製備 / an erased CZ output prepared again without a measurement
    e.prepare([0], _state(1, 0, false_herald=1.0))
    e.prepare([1], _state(1, 0))
    e.apply_instrument((0, 1), CZ)
    e.prepare([1], _state(0, 1))
    assert e.state.erased == {0}
    assert e.measure(1, _z_readout(), 0).label == "1"


def test_r2_c_06_a_live_id_cannot_be_prepared_again() -> None:
    e = T1Engine(rng=make_generator(1))
    e.prepare([0], _state(1, 0))
    with pytest.raises(ValueError, match="still live"):
        e.prepare([0], _state(0, 1))
    with pytest.raises(ValueError, match="repeat"):
        e.prepare([1, 1], _state(1, 0, 0, 0))
    assert e.state.labels == (0,)
