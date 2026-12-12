"""SPEC-ENV-009（spec §7.16、§9.6）：T1 的預告在該軌跡的環境下計算。

與態無關的事件（多工預告 1 − (1 − p_h)^M、假預告）先前以 ``env=None`` 一次預抽；現在每條軌跡先抽環境，
製備 instrument 在該環境下取得，預告機率也隨之改變。條件化抽樣（``condition_on_heralds``）以
presurvival = max s_i 搭配稀疏化或重要性權重，使接受比例仍無偏。

SPEC-ENV-009: T1 heralds are evaluated in each trajectory's own environment. The state-independent
events (multiplexed herald 1 − (1 − p_h)^M, false herald) used to be pre-sampled once with
``env=None``; now every trajectory draws its environment first and gets its preparation there.
Conditioned sampling uses presurvival = max s_i with thinning or importance weights so the accepted
fraction stays unbiased.

此目錄在 QCSOPE_FORBID_IDEAL=1 下執行：只用自己寫的 Kraus 算子 / own Kraus operators only.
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
M = 10
P_H = {"cold": 0.02, "hot": 0.2}  # 每個環境下單一來源的預告機率 / per-source herald probability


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


BELL = np.zeros((4, 4), dtype=np.complex128)
BELL[np.ix_([0, 3], [0, 3])] = 0.5
Z = Instr(
    {"0": (np.array([[1, 0]], dtype=np.complex128),), "1": (np.array([[0, 1]], dtype=np.complex128),)},
    classical_bits={"0": (0,), "1": (1,)},
)


def _multiplexed(p: float) -> float:
    return 1.0 - (1.0 - p) ** M


def _pattern(seen: list[Any], fused: bool = False) -> ExecutablePattern:
    def prep(_key: str, env: Any) -> Prep:
        seen.append(env)
        return Prep(P_H["cold"] if env is None else P_H[env], 0.0, BELL)

    def meas(_module: str, _angle: float, _env: Any, _copy: int) -> Instr:
        return Z

    def sample_env(rng: np.random.Generator) -> str:
        return "hot" if rng.random() < 0.5 else "cold"

    # 名義 success_prob 故意取 cold 的值；env_dependent 時必須被每條軌跡的值取代 / the nominal value is
    # the cold one on purpose and must be replaced per trajectory
    prep_step = PrepStep((0, 1), "bell", _multiplexed(P_H["cold"]), (0.0, 0.0), M)
    if fused:
        # 第二對 Bell 與第一對做 Z⊗Z 宇稱「fusion」（破壞性，2 個結果）/ a destructive ZZ-parity fusion
        par = {
            "success_even": (np.array([[1, 0, 0, 0]], dtype=np.complex128),
                             np.array([[0, 0, 0, 1]], dtype=np.complex128)),
            "success_odd": (np.array([[0, 1, 0, 0]], dtype=np.complex128),
                            np.array([[0, 0, 1, 0]], dtype=np.complex128)),
        }  # fmt: skip
        fus = Instr(par, classical_bits={"success_even": (0, 0), "success_odd": (0, 1)})
        steps: tuple[Any, ...] = (
            prep_step,
            PrepStep((2, 3), "bell", _multiplexed(P_H["cold"]), (0.0, 0.0), M),
            FuseStep((1, 2), "f", ("fx", "fz")),
            MeasStep(0, "mz", "Z", 0.0, (), (), 0, "m0", 0, 0),
            MeasStep(3, "mz", "Z", 0.0, (), (), 0, "m3", 1, 0),
        )
        return ExecutablePattern(steps, 2, prep, lambda _k, _e: fus, meas, sample_env=sample_env)
    steps = (
        prep_step,
        MeasStep(0, "mz", "Z", 0.0, (), (), 0, "m0", 0, 0),
        MeasStep(1, "mz", "Z", 0.0, (), (), 1, "m1", 1, 0),
    )
    return ExecutablePattern(steps, 2, prep, lambda _k, _e: Z, meas, sample_env=sample_env)


def test_spec_env_009_heralds_follow_trajectory_environment() -> None:
    seen: list[Any] = []
    n = 6000
    res = T1Engine(rng=np.random.default_rng(11)).run_pattern(_pattern(seen), n, record=True)
    # 預期：兩個環境各半的平均（不是 cold 的名義值）/ the average over both environments
    p = 0.5 * (_multiplexed(P_H["cold"]) + _multiplexed(P_H["hot"]))
    assert res.accepted / n == pytest.approx(p, abs=4 * math.sqrt(p * (1 - p) / n))
    assert abs(res.accepted / n - _multiplexed(P_H["cold"])) > 0.1
    assert res.aborts["herald"] == n - res.accepted
    # 製備 instrument 以軌跡的環境取得；被模擬的軌跡大多是 hot（預告較易成功）/ preparations were
    # requested in the trajectory's environment; accepted trajectories are mostly hot
    assert {"cold", "hot"} <= set(seen)
    envs = [r["env"] for r in res.records]
    p_hot = _multiplexed(P_H["hot"]) / (_multiplexed(P_H["hot"]) + _multiplexed(P_H["cold"]))
    frac = sum(e == "hot" for e in envs) / len(envs)
    assert frac == pytest.approx(p_hot, abs=4 * math.sqrt(p_hot * (1 - p_hot) / len(envs)))
    assert set(res.counts) <= {"00", "11"}


def test_spec_env_009_conditioned_heralds_stay_unbiased() -> None:
    n = 6000
    p = 0.5 * (_multiplexed(P_H["cold"]) + _multiplexed(P_H["hot"]))
    # 稀疏化 / thinning
    thin = T1Engine(rng=np.random.default_rng(12)).run_pattern(_pattern([]), n, condition_on_heralds=True)
    assert thin.presurvival == pytest.approx(_multiplexed(P_H["hot"]))
    assert thin.accepted_fraction == pytest.approx(p, abs=4 * thin.accepted_fraction_sigma())
    assert thin.aborts["herald_environment"] > 0
    assert "herald" not in thin.aborts
    # 權重（fusion 也條件化）/ weights (fusions conditioned too)
    s_cold, s_hot = _multiplexed(P_H["cold"]) ** 2, _multiplexed(P_H["hot"]) ** 2
    w = T1Engine(rng=np.random.default_rng(13)).run_pattern(
        _pattern([], fused=True), n, condition_on_heralds=True, condition_on_fusions=True
    )
    assert w.weighted
    assert w.presurvival == pytest.approx(s_hot)
    # 兩對 Bell 的 ZZ 宇稱 fusion 必定成功：接受比例 = E[s] / the parity fusion always succeeds
    assert w.accepted_fraction == pytest.approx(0.5 * (s_cold + s_hot), abs=4 * w.accepted_fraction_sigma())
    # 無條件化時應給出相同的接受比例 / unconditioned run agrees
    u = T1Engine(rng=np.random.default_rng(14)).run_pattern(_pattern([], fused=True), n)
    q = 0.5 * (s_cold + s_hot)
    assert u.accepted / n == pytest.approx(q, abs=4 * math.sqrt(q * (1 - q) / n))


def test_spec_env_009_nominal_patterns_keep_lazy_environment() -> None:
    """multiplexing = 0 時預告不依環境：環境在軌跡開始時才抽（舊的亂數序列不變）。
    With multiplexing = 0 the heralds do not depend on the environment and it is drawn lazily."""
    seen: list[Any] = []
    pat = _pattern(seen)
    flat = ExecutablePattern(
        tuple(PrepStep(s.qubits, s.key, s.success_prob, s.loss) if isinstance(s, PrepStep) else s for s in pat.steps),
        pat.n_clbits, pat.preparation, pat.fusion, pat.measurement, sample_env=pat.sample_env,
    )  # fmt: skip
    n = 3000
    res = T1Engine(rng=np.random.default_rng(15)).run_pattern(flat, n)
    p = _multiplexed(P_H["cold"])
    assert res.accepted / n == pytest.approx(p, abs=4 * math.sqrt(p * (1 - p) / n))
