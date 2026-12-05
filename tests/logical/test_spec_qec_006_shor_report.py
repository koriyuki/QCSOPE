"""SPEC-QEC-006：``FactorReport`` 的 §16.2／§3 P8 如實回報欄位（P(r 正確 | 接受)、TVD、抽象層級、資源）。

SPEC-QEC-006: the §16.2 / §3 P8 honest-reporting fields of ``FactorReport`` (P(correct r | accepted),
TVD to ideal, abstraction level, resources).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any

import pytest
from logical_helpers import t3_backend

from qcsope.algorithms import shor_circuit, shor_factor
from qcsope.validation.ideal import ideal_distribution


@dataclass
class _Res:
    dist: dict[str, float]
    manifest: dict[str, Any] = field(default_factory=dict)

    @property
    def counts(self) -> dict[str, int]:
        return {k: 1 for k, p in self.dist.items() if p > 0}

    def probabilities(self) -> dict[str, float]:
        return dict(self.dist)


class _Job:
    def __init__(self, res: _Res) -> None:
        self._res = res

    def result(self) -> _Res:
        return self._res


class _ExactBackend:
    """回傳固定（精確）分布的後端：用來驗證欄位的定義 / a backend returning a fixed distribution."""

    def __init__(self, dist: dict[str, float]) -> None:
        self.dist = dist

    def compile(self, qc: Any, options: Any = None) -> Any:
        return qc

    def run(self, prog: Any, shots: int, seed: int) -> _Job:
        man = {
            "tier": "T0",
            "abstraction_level": "physical",
            "resources": {"photons": 7},
            "accepted_fraction": 0.5,
        }
        return _Job(_Res(self.dist, man))


def _ideal(a: int = 7, variant: str = "iterative") -> dict[str, float]:
    return {k: p for k, p in ideal_distribution(shor_circuit(15, a, variant).to_ir()).items() if p > 1e-15}


def test_spec_qec_006_ideal_baseline_is_exact() -> None:
    """理想分布：P(r 正確 | 接受) = 0.5（§16.2 a = 7 基準），TVD = 0 / ideal: 0.5 and zero TVD."""
    rep = shor_factor(_ExactBackend(_ideal()), 15, 7, max_runs=1)
    assert rep.p_correct_r_given_accepted == pytest.approx(0.5, abs=1e-12)
    assert rep.tvd_to_ideal == pytest.approx(0.0, abs=1e-12)
    assert rep.abstraction_level == "physical"
    assert rep.tier == "T0"
    assert rep.resources == {"photons": 7}
    assert rep.accepted_fraction == pytest.approx(0.5)
    assert rep.threshold_verdict is None


def test_spec_qec_006_correct_r_differs_from_any_period_and_tvd_detects_bias() -> None:
    """x = 4 給出候選 r = 2（a^2 ≢ 1），不算 r 正確；全部落在 x = 4 時 TVD = 0.75。
    x = 4 gives the candidate r = 2 (fails), so it is not "correct r"; all mass on x = 4 → TVD 0.75."""
    key4 = "001"  # x = 4（clbit 2 在右）/ x = 4 with clbit 0 on the left
    rep = shor_factor(_ExactBackend({key4: 1.0}), 15, 7, max_runs=2)
    assert rep.p_correct_r_given_accepted == 0.0
    assert rep.tvd_to_ideal == pytest.approx(0.75)
    assert not rep.success
    assert rep.runs == 2
    # 一半在 x = 2、一半在 x = 4 / half on x = 2, half on x = 4
    rep2 = shor_factor(_ExactBackend({"010": 0.5, key4: 0.5}), 15, 7, max_runs=1)
    assert rep2.p_correct_r_given_accepted == pytest.approx(0.5)
    assert rep2.tvd_to_ideal == pytest.approx(0.5)


def test_spec_qec_006_t3_reports_qec_resources_and_level() -> None:
    """T3：抽象層級 logical、QEC 硬體資源估算（§15 HardwareResourceReport）與閾值判定 /
    T3 reports the logical level, the QEC hardware resource estimate and the threshold verdict."""
    rep = shor_factor(t3_backend("below", "none"), 15, 7, max_runs=3, shots_per_run=400, variant="iterative")
    assert rep.tier == "T3"
    assert rep.abstraction_level == "logical"
    assert rep.threshold_verdict is not None
    assert rep.resources, "T3 必須回報 QEC 資源 / T3 must report QEC resources"
    assert "machine_time_s" in rep.resources
    assert rep.p_correct_r_given_accepted is not None
    # 低於閾值：接近理想 0.5，TVD 只剩抽樣雜訊 / below threshold: near 0.5, TVD ≈ sampling noise
    assert abs(rep.p_correct_r_given_accepted - 0.5) < 0.1
    assert rep.tvd_to_ideal is not None
    assert rep.tvd_to_ideal < 0.15
    doc = rep.to_json()
    json.dumps(doc, allow_nan=False)
    for k in (
        "accepted_fraction",
        "p_correct_r_given_accepted",
        "tvd_to_ideal",
        "abstraction_level",
        "resources",
    ):
        assert k in doc
    assert math.isclose(doc["accepted_fraction"], 1.0)


def test_spec_qec_006_no_accepted_shots_leaves_conditionals_undefined() -> None:
    rep = shor_factor(_ExactBackend({}), 15, 7, max_runs=1)
    assert rep.p_correct_r_given_accepted is None
    assert rep.tvd_to_ideal is None
