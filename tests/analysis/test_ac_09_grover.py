"""AC-09.1、09.2、09.6：FBQC 上的 Grover（無 QEC）。

AC-09.1, 09.2, 09.6: Grover on FBQC (no QEC).

L0 的 fusion 成功率 1/2（boosted 3/4）使 Grover-3 的 shot 成功率約 10⁻⁴，所以後端自動以重要性
抽樣（只抽 fusion 成功分支，帶權重）估計條件分布；條件分布對任何輸入態都不偏。
At L0 the fusion success probability (1/2, boosted 3/4) makes the Grover-3 shot success ~10⁻⁴, so the
backend automatically uses importance sampling (fusion-success branches only, weighted); the conditional
distribution is unbiased for any input state.

理想分布由 ``qcsope.validation`` 計算，因此此檔放在 tests/analysis（不在 QCSOPE_FORBID_IDEAL 目錄）。
The ideal distribution comes from ``qcsope.validation``, hence tests/analysis.
"""

from __future__ import annotations

import math
from functools import cache
from itertools import product

import pytest
from fbqc_helpers import p2_backend

from qcsope.algorithms import grover, theoretical_success
from qcsope.analysis import fbqc_report
from qcsope.backends import VirtualBackend
from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.mbqc import MBQCProgram
from qcsope.results import ModelUncertainty

OPTS = CompileOptions(multiplexing=64)


@cache
def _ideal_backend() -> VirtualBackend:
    return p2_backend("ideal")  # type: ignore[no-any-return]


def _success(n: int, marked: str, shots: int, seed: int) -> tuple[float, float, int]:
    vb = _ideal_backend()
    prog = vb.compile(grover(n, marked), OPTS)
    assert isinstance(prog, MBQCProgram)
    res = vb.run(prog, shots, seed).result()
    assert res.manifest["sampling"] == "fusions"  # 預期接受數 < 50 / few expected accepted shots
    est = res.success_probability(lambda k: k == marked)
    return est.value, est.std_error, est.n


def test_ac_09_1_theory_values() -> None:
    assert theoretical_success(2) == pytest.approx(1.0)
    assert theoretical_success(3) == pytest.approx(0.9453125)


@pytest.mark.parametrize("marked", ["".join(b) for b in product("01", repeat=2)])
def test_ac_09_1_l0_grover2_all_marked(marked: str) -> None:
    p, _se, n = _success(2, marked, 300, seed=int(marked, 2))
    assert n > 200
    # 理論值 1.0：L0 的條件分布不得出現其他鍵 / theory 1.0: no other key may appear at L0
    assert p == pytest.approx(1.0, abs=1e-12)


def _grover3_check(marked: str, shots: int) -> None:
    p, se, n = _success(3, marked, shots, seed=100 + int(marked, 2))
    target = theoretical_success(3)
    sigma = math.sqrt(target * (1 - target) / n)
    assert abs(p - target) < 5 * max(sigma, se), (marked, p, target, n)


def test_ac_09_1_l0_grover3_one_marked() -> None:
    _grover3_check("101", 150)


@pytest.mark.slow
@pytest.mark.parametrize("marked", ["".join(b) for b in product("01", repeat=3)])
def test_ac_09_1_l0_grover3_all_marked(marked: str) -> None:
    _grover3_check(marked, 1500)


# ------------------------------------------------------------------------------------- AC-09.2
def test_ac_09_2_literature_report() -> None:
    vb = p2_backend("literature_2026", seed=3)
    rep = fbqc_report(vb, grover(2, "11"), 600, options=OPTS, seed=5)
    assert rep.success_keys == ("11",)
    assert rep.sampling == "fusions"
    # accepted_fraction：極小但為正，與成本模型的預測一致 / tiny but positive, matching the cost model
    assert 0 < rep.accepted_fraction < 1e-10
    assert rep.log10_accepted < -10
    assert abs(math.log10(rep.accepted_fraction) - rep.log10_accepted) < 0.1
    # P(success | accepted) 與 TVD / conditional success and TVD
    s = rep.success
    assert 0.6 < s.value < 1.0
    assert s.low < s.value < s.high
    assert rep.tvd.value == pytest.approx(1.0 - s.value, abs=1e-3)  # 理想分布集中在一個鍵 / one ideal key
    assert 1.0 - rep.cost["infidelity"] - 5 * s.std_error < s.value  # 成本模型是保守下界 / conservative bound
    # 資源 / resources
    for k in ("resource_states", "fusions", "multiplexing", "delay_length_m"):
        assert k in rep.resources, rep.resources
    assert rep.resources["multiplexing"] == 64
    assert set(rep.abort_budget) <= {"fusion_failed", "fusion_erased", "measurement_erased", "herald", "loss"}
    doc = rep.to_json()
    assert doc["success"]["value"] == s.value
    text = rep.show()
    assert "P(success | accepted)" in text
    assert "TVD" in text


# ------------------------------------------------------------------------------------- AC-09.6
def test_ac_09_6_model_uncertainty_separate_from_statistics() -> None:
    """製程變異（arm / gap）在 L1 的 MZI 上 → 不同實體的 P(11) 不同；統計誤差另外回報。
    Fabrication variation (arm / gap) on L1 MZIs → instances differ in P(11); the statistical error is
    reported separately."""
    vb = p2_backend("ideal", overrides={"mx*_mzi.fidelity": "L1"}, seed=2)
    res = vb.run(vb.compile(grover(2, "11"), OPTS), 300, 1).result()
    mu = res.model_uncertainty(n_ensemble=4, metric=lambda r: r.probabilities().get("11", 0.0))
    assert isinstance(mu, ModelUncertainty)
    assert mu.n_ensemble == 4
    assert len(mu.values) == 4
    assert mu.band[0] <= mu.band[1]
    assert mu.model_std > 0
    assert mu.statistical_std > 0
    assert mu.term == "effective model"
    text = mu.show()
    assert "model" in text
    assert "stat" in text
    assert mu.to_json()["band"] == list(mu.band)
    # 同 seed 的重跑可重現 / a re-run with the same seed reproduces
    assert res.rerun is not None
    assert res.rerun(1000).probabilities() == res.rerun(1000).probabilities()
