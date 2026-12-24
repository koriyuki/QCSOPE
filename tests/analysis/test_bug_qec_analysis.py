"""QEC-06、08、09、10、16、17：noise budget 基準、Shor 的成功率區間、演算法與斷層掃描的引數。

QEC-06, 08, 09, 10, 16, 17: the noise-budget baseline, Shor's success interval, and the arguments of the
algorithms and of tomography.
"""

from __future__ import annotations

import math
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scipy.stats import binom

from qcsope.algorithms import grover, shor_circuit, shor_factor, theoretical_success
from qcsope.algorithms.shor import _stopped_interval
from qcsope.analysis import (
    compare_sources,
    fbqc_noise_budget,
    noise_budget,
    probability_metric,
    process_tomography,
    state_tomography,
)
from qcsope.analysis.comparison import source_multiphoton
from qcsope.backends import VirtualBackend
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device
from qcsope.logical import LogicalErrorModel

DEV = Path(__file__).resolve().parents[2] / "devices/photonic"


@cache
def _p1() -> VirtualBackend:
    return VirtualBackend(DEV / "p1_single_qubit.qhdl.yaml", preset="literature_2026", seed=0)


def _hh() -> QuantumCircuit:
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.h(0)
    qc.measure(0, 0)
    return qc


# ------------------------------------------------------------------------------------- QEC-06
def test_bug_qec_06_listed_groups_do_not_change_the_baseline() -> None:
    metric = probability_metric(lambda p: p.get("0", 0.0))
    full = noise_budget(_p1(), _hh(), metric, "inclusion", None)
    asked = ["dark_counts", "detector_efficiency"]
    part = noise_budget(_p1(), _hh(), metric, "inclusion", None, groups=asked)
    ablation = noise_budget(_p1(), _hh(), metric, "ablation", None, groups=asked)
    assert part.ideal.value == ablation.ideal.value == pytest.approx(full.ideal.value, abs=1e-12)
    assert full.ideal.value == pytest.approx(1.0, abs=1e-6)
    assert sorted(part.contributions) == sorted(asked)
    for g in asked:
        assert part.contributions[g].value == pytest.approx(full.contributions[g].value, abs=1e-12)
    # 探測效率 0.95 的 inclusion 值 / the inclusion value of a 0.95 detector efficiency
    assert part.contributions["detector_efficiency"].value == pytest.approx(0.05, abs=1e-3)


# ------------------------------------------------------------------------------------- QEC-08
def _miss_probabilities(p: float, m: int, runs: int) -> tuple[float, float]:
    """區間不含真值的機率（下側、上側），對所有結果精確加總 / exact probability that the interval misses."""
    low = high = 0.0
    for r in range(1, runs + 1):
        for k in range(0 if r == runs else 1, m + 1):
            prob = float((1 - p) ** (m * (r - 1)) * binom.pmf(k, m, p))
            lo, hi = _stopped_interval([m] * r, k)
            low, high = low + prob * (p < lo), high + prob * (p > hi)
    return low, high


@pytest.mark.parametrize("p", [0.03, 0.2, 0.5, 0.9])
@pytest.mark.parametrize(("m", "runs"), [(1, 20), (4, 5), (30, 2)])
def test_bug_qec_08_interval_covers_despite_stopping_at_the_first_success(
    p: float, m: int, runs: int
) -> None:
    low, high = _miss_probabilities(p, m, runs)
    assert low <= 0.025 + 1e-9
    assert high <= 0.025 + 1e-9


def test_bug_qec_08_interval_closed_forms() -> None:
    assert _stopped_interval([1], 1) == pytest.approx((0.025, 1.0))
    n = 6  # 第 6 次才成功 / success at the sixth trial
    want = (1 - 0.975 ** (1 / n), 1 - 0.025 ** (1 / (n - 1)))
    assert _stopped_interval([1] * n, 1) == pytest.approx(want)
    assert _stopped_interval([5, 5], 0) == pytest.approx((0.0, 1 - 0.025 ** (1 / 10)))


def test_bug_qec_08_shor_reports_an_honest_interval() -> None:
    b = VirtualBackend(
        DEV / "p2_fbqc_small.qhdl.yaml",
        preset="ideal",
        tier="T3",
        logical_error_model=LogicalErrorModel.ideal(3),
    )
    n, covered, points = 40, 0, []
    for s in range(n):
        rep = shor_factor(b, 15, 7, seed=1000 * s)
        assert rep.p_success_per_shot is not None
        assert rep.p_success_per_shot_interval is not None
        lo, hi = rep.p_success_per_shot_interval
        assert rep.p_success_given_accepted_interval == pytest.approx((lo, hi))  # 全部接受 / all accepted
        covered += lo <= 0.5 <= hi
        points.append(rep.p_success_per_shot)
        assert rep.to_json()["p_success_per_shot_interval"] == [lo, hi]
    assert covered >= 0.95 * n - 5 * math.sqrt(0.05 * 0.95 * n)
    # 經驗比例（spec §19.1）偏高：平均 ln 2，不是 0.5 / the empirical fraction (spec §19.1) is biased
    assert abs(np.mean(points) - math.log(2)) < 5 * np.std(points) / math.sqrt(n)
    many = shor_factor(b, 15, 7, shots_per_run=400)
    assert many.p_success_per_shot_interval is not None
    lo, hi = many.p_success_per_shot_interval
    assert hi - lo < 0.11
    assert lo - 0.05 < 0.5 < hi + 0.05


@pytest.mark.parametrize("kw", [{"max_runs": 0}, {"shots_per_run": 0}])
def test_bug_qec_08_shor_needs_runs_and_shots(kw: dict[str, int]) -> None:
    with pytest.raises(ValueError, match="positive integers"):
        shor_factor(_p1(), 15, 7, **kw)  # type: ignore[arg-type]


# ------------------------------------------------------------------------------------- QEC-09
def test_bug_qec_09_unknown_algorithm_arguments() -> None:
    with pytest.raises(ValueError, match="unknown variant"):
        shor_circuit(15, 7, "foo")  # type: ignore[arg-type]
    for k in (-3, 1.5):
        with pytest.raises(ValueError, match="non-negative integer"):
            grover(2, "11", k)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="non-negative integer"):
            theoretical_success(2, k)  # type: ignore[arg-type]
    assert theoretical_success(2, 0) == pytest.approx(0.25)
    assert grover(2, "11", 0).n_qubits == 2


# ------------------------------------------------------------------------------------- QEC-10
def test_bug_qec_10_tomography_refuses_what_it_cannot_represent() -> None:
    cond = QuantumCircuit(1, 1)
    cond.x(0)
    with cond.if_bit(0, 1):
        cond.x(0)
    mid = QuantumCircuit(1, 1)
    mid.h(0)
    mid.measure(0, 0)
    mid.x(0)
    for fn in (state_tomography, process_tomography):
        with pytest.raises(ValueError, match="classically controlled"):
            fn(_p1(), cond)
        with pytest.raises(ValueError, match="mid-circuit measurement"):
            fn(_p1(), mid)
    end = QuantumCircuit(1, 1)
    end.x(0)
    plain = state_tomography(_p1(), end).bloch
    end.measure(0, 0)  # 末端量測照舊去掉 / a final measurement is still dropped
    assert state_tomography(_p1(), end).bloch == pytest.approx(plain, abs=1e-12)


# ------------------------------------------------------------------------------------- QEC-16
def test_bug_qec_16_pump_sweep_reports_p_multi_at_each_power() -> None:
    qd = VirtualBackend(DEV / "p1_postselected_cz.qhdl.yaml", preset="ideal")
    # 只有 SPDC 用 L1：真正的光子數分布 / only the SPDC sources at L1: a real pair-number distribution
    dev = load_device(
        DEV / "p1_postselected_cz_spdc.qhdl.yaml", preset="ideal", overrides={"spdc_*.fidelity": "L1"}
    )
    sp = VirtualBackend(dev, preset=None)
    bell = QuantumCircuit(2, 2)
    bell.h(0)
    bell.cx(0, 1)
    bell.measure_all()
    pts: Any = compare_sources({"bell": bell}, qd, sp, pump_powers_w=[5e-3]).pump_sweep["bell"]
    assert set(pts[0]) == {
        "pump_power_w", "mean_pairs", "p_multi", "accepted_fraction", "success", "success_single",
        "multiphoton_effect",
    }  # fmt: skip
    # 理想預告、熱分布：P(n ≥ 2 | n ≥ 1) = μ / (1 + μ) / ideal heralding, thermal pairs
    mu = pts[0]["mean_pairs"]
    assert pts[0]["p_multi"] == pytest.approx(mu / (1 + mu), rel=1e-3)
    low, high = (
        source_multiphoton(sp, "spdc_c", "h_c", {"spdc_c": {"pump_power": p}})["p_multi"]
        for p in (1e-3, 5e-3)
    )
    assert high == pytest.approx(pts[0]["p_multi"], rel=1e-9)
    assert high == pytest.approx(5 * low, rel=0.01)


# ------------------------------------------------------------------------------------- QEC-17
@pytest.mark.parametrize("step", [0.0, -0.1, 1.0, math.nan])
def test_bug_qec_17_fbqc_sensitivity_step_is_checked(step: float) -> None:
    b = VirtualBackend(DEV / "p2_fbqc_small.qhdl.yaml", preset="ideal")
    with pytest.raises(ValueError, match=r"step must be in \(0, 1\)"):
        fbqc_noise_budget(b, _hh(), 10, method="sensitivity", step=step)
