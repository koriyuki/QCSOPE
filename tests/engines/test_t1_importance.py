"""T1 重要性抽樣（``condition_on_fusions``）不偏：與精確密度矩陣計算一致。

T1 importance sampling (``condition_on_fusions``) is unbiased: it matches the exact density-matrix
calculation.

隨機混合 3-qubit 態、與態相關成功率的隨機 fusion instrument（qubit 0、1）與隨機 POVM（qubit 2）。
加權的 accepted_fraction 必須等於 P(fusion 成功)，條件分布必須等於精確的條件分布（5σ）。
A random mixed 3-qubit state, a random fusion instrument with state-dependent success on qubits 0 and
1, and a random POVM on qubit 2. The weighted accepted fraction must equal P(fusion success) and the
conditional distribution must equal the exact one (5σ). 只用自己寫的隨機 Kraus 算子 / own random
Kraus operators only (QCSOPE_FORBID_IDEAL=1).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from qcsope.engines.t1 import ExecutablePattern, FuseStep, MeasStep, PrepStep, T1Engine

C = NDArray[np.complex128]


@dataclass(frozen=True)
class Prep:
    herald_prob: float
    false_herald_fraction: float
    state_given_herald: C


@dataclass(frozen=True)
class Instr:
    outcomes: dict[str, tuple[C, ...]]
    erasure_outcomes: frozenset[str] = frozenset()
    classical_bits: dict[str, tuple[int, ...]] = field(default_factory=dict)


def _rows(rng: np.random.Generator, n_rows: int, dim: int) -> list[C]:
    a = rng.normal(size=(n_rows, dim)) + 1j * rng.normal(size=(n_rows, dim))
    q, _ = np.linalg.qr(a)
    return [q[i : i + 1, :].astype(np.complex128) for i in range(n_rows)]


def _setup(seed: int) -> tuple[C, Instr, Instr]:
    rng = np.random.default_rng(seed)
    a = rng.normal(size=(8, 3)) + 1j * rng.normal(size=(8, 3))
    rho = a @ a.conj().T
    rho = np.asarray(rho / np.trace(rho), dtype=np.complex128)
    r = _rows(rng, 8, 4)
    fusion = Instr(
        {"success_a": (r[0], r[1]), "success_b": (r[2],), "fail": (r[3], r[4], r[5]), "lost": (r[6], r[7])},
        frozenset({"lost"}),
        {"success_a": (0, 0), "success_b": (1, 1)},
    )
    m = _rows(rng, 4, 2)
    meas = Instr({"0": (m[0], m[1]), "1": (m[2], m[3])}, classical_bits={"0": (0,), "1": (1,)})
    return rho, fusion, meas


def _exact(rho: C, fusion: Instr, meas: Instr) -> tuple[float, dict[str, float]]:
    joint: dict[str, float] = {}
    for lab, ks in fusion.outcomes.items():
        if not lab.startswith("success"):
            continue
        for b, ms in meas.outcomes.items():
            p = sum(
                float(np.trace(np.kron(k, m) @ rho @ np.kron(k, m).conj().T).real) for k in ks for m in ms
            )
            joint[b] = joint.get(b, 0.0) + p
    tot = sum(joint.values())
    return tot, {k: v / tot for k, v in joint.items()}


def _pattern(rho: C, fusion: Instr, meas: Instr) -> ExecutablePattern:
    def m_of(_module: str, _angle: float, _env: Any, _copy: int) -> Instr:
        return meas

    steps = (
        PrepStep((0, 1, 2), "s", 1.0, (0.0, 0.0, 0.0)),
        FuseStep((0, 1), "f", ("fx", "fz")),
        MeasStep(2, "mz", "Z", 0.0, (), (), 0, "m2", 0, 0),
    )
    return ExecutablePattern(steps, 1, lambda _k, _e: Prep(1.0, 0.0, rho), lambda _k, _e: fusion, m_of)


@pytest.mark.parametrize("seed", [91, 92])
def test_importance_sampling_unbiased(seed: int) -> None:
    rho, fusion, meas = _setup(seed)
    p_ok, cond = _exact(rho, fusion, meas)
    assert 0.05 < p_ok < 0.95
    n = 4000
    res = T1Engine(rng=np.random.default_rng(seed)).run_pattern(
        _pattern(rho, fusion, meas), n, condition_on_heralds=True, condition_on_fusions=True
    )
    assert res.weighted
    assert res.accepted == n  # 每條軌跡都走成功分支 / every trajectory takes a success branch
    assert abs(res.accepted_fraction - p_ok) < 5 * res.accepted_fraction_sigma() + 1e-12
    for k, p in cond.items():
        est, se = res.conditional([k])
        assert abs(est - p) < 5 * se + 1e-12, (k, est, p, se)
    assert 0 < res.effective_samples() <= n
    probs = res.probabilities()
    assert sum(probs.values()) == pytest.approx(1.0)
    # 直接抽樣得到同樣的接受率 / direct sampling gives the same accepted fraction
    direct = T1Engine(rng=np.random.default_rng(seed + 1)).run_pattern(_pattern(rho, fusion, meas), n)
    assert not direct.weighted
    assert abs(direct.accepted_fraction - p_ok) < 5 * math.sqrt(p_ok * (1 - p_ok) / n)
    assert set(direct.aborts) <= {"fusion_failed", "fusion_erased"}


def test_condition_on_fusions_requires_heralds() -> None:
    rho, fusion, meas = _setup(91)
    # 參數誤用：ValueError（§27.B 沒有 SIM-E005）/ argument misuse: ValueError (§27.B has no SIM-E005)
    with pytest.raises(ValueError, match="condition_on_heralds"):
        T1Engine(rng=np.random.default_rng(0)).run_pattern(
            _pattern(rho, fusion, meas), 10, condition_on_heralds=False, condition_on_fusions=True
        )
