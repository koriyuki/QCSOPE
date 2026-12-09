"""SPEC-QEC-008（spec §16.2、§3 P8）：沒有被接受 shot 的執行不計入 P(成功 | 接受)；全部執行都沒有
接受的 shot 時回報 None，不是 0.0。

Runs without accepted shots are left out of P(success | accepted); with none accepted at all the
estimate is None, never 0.0.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from qcsope.algorithms import shor_factor


@dataclass
class _Res:
    counts: dict[str, int]
    manifest: dict[str, Any] = field(default_factory=dict)

    def probabilities(self) -> dict[str, float]:
        n = sum(self.counts.values())
        return {k: v / n for k, v in self.counts.items()}


class _Backend:
    """依序回傳預先給定計數的假後端 / a fake backend returning scripted counts."""

    def __init__(self, runs: list[dict[str, int]]) -> None:
        self.runs = list(runs)

    def compile(self, qc: Any, options: Any = None) -> Any:
        return qc

    def run(self, prog: Any, shots: int, seed: int | None = None) -> Any:
        counts = self.runs.pop(0)

        class _Job:
            def result(self) -> _Res:
                return _Res(counts)

        return _Job()


def test_spec_qec_008_rejected_runs_do_not_dilute_the_conditional() -> None:
    # 「000」→ x = 0：無法分解 / x = 0 never factors; empty runs are rejected runs
    rep = shor_factor(_Backend([{}, {"000": 4}, {}, {"000": 4}]), 15, 7, max_runs=4, shots_per_run=4,
                      variant="textbook")  # fmt: skip
    assert not rep.success
    assert rep.p_success_given_accepted == pytest.approx(0.0)
    assert rep.accepted_fraction == pytest.approx(0.5)
    assert rep.p_success_per_shot == pytest.approx(0.0)


def test_spec_qec_008_no_accepted_shot_reports_none() -> None:
    rep = shor_factor(_Backend([{}, {}]), 15, 7, max_runs=2, shots_per_run=4, variant="textbook")
    assert rep.p_success_given_accepted is None
    assert rep.p_correct_r_given_accepted is None
    assert rep.p_success_per_shot is None
    assert rep.log10_p_success_per_shot is None


def test_spec_qec_008_conditional_is_not_halved_by_an_empty_run() -> None:
    # x = 2 → r = 4 → 3 × 5（「010」在兩種位元序都是 2）/ x = 2 factors 15 either bit order
    rep = shor_factor(_Backend([{}, {"010": 4}]), 15, 7, max_runs=2, shots_per_run=4, variant="textbook")
    assert rep.success
    assert rep.factors == (3, 5)
    assert rep.p_success_given_accepted == pytest.approx(1.0)  # 舊實作為 0.5 / was 0.5
    assert rep.p_success_per_shot == pytest.approx(0.5)
