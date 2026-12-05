"""§17 MUST：所有群組理想 → 理想值；某群組參數變差 → 其貢獻單調增加。

§17 MUST tests: with every group ideal the metric equals the ideal value; degrading a group's
parameter increases its contribution monotonically.
"""

from __future__ import annotations

import pytest
from cp3_helpers import accepted_p1, backend, five_sigma, h_circuit

from qcsope.analysis import (
    DEFAULT_GROUPS,
    applicable_groups,
    group_overrides,
    noise_budget,
    probability_metric,
)


@probability_metric
def _accepted(p: dict[str, float]) -> float:
    return p.get("0", 0.0) + p.get("1", 0.0)


@probability_metric
def _success(p: dict[str, float]) -> float:
    """H 之後的「成功」= accepted 且結果為 0 的機率 × 2（理想值 1）/ ideal value 1."""
    return 2.0 * p.get("0", 0.0)


def _acc(p: dict[str, float]) -> float:
    return p.get("0", 0.0) + p.get("1", 0.0)


@pytest.mark.platform_p1
def test_noise_budget_all_ideal_equals_ideal_exact() -> None:
    b = backend("p1", seed=3)
    nb = noise_budget(b, h_circuit(), _accepted, shots=None, metric_name="accepted")
    assert nb.ideal.value == pytest.approx(1.0, abs=1e-12)
    assert nb.total.value < 0.8
    assert nb.method == "ablation"
    assert set(nb.contributions) <= set(DEFAULT_GROUPS)
    top = nb.ranked()[0][0]
    assert top == "source_efficiency"
    assert "Shapley" in nb.show()


@pytest.mark.platform_p1
def test_noise_budget_all_ideal_equals_ideal_sampled() -> None:
    b = backend("p1", seed=3)
    shots = 20_000
    nb = noise_budget(
        b,
        h_circuit(),
        probability_metric(lambda p: accepted_p1(p) if _acc(p) else 0.5),
        shots=shots,
        groups=["source_efficiency", "coupler_error", "phase_error", "environment_drift"],
        metric_name="P(1|accepted)",
    )
    assert abs(nb.ideal.value - 0.5) <= five_sigma(0.5, shots)
    assert nb.total.std_error > 0


@pytest.mark.platform_p1
def test_noise_budget_inclusion_method() -> None:
    b = backend("p1", seed=3)
    nb = noise_budget(b, h_circuit(), _accepted, method="inclusion", shots=None)
    assert nb.ideal.value == pytest.approx(1.0, abs=1e-12)
    # inclusion：只開 source_efficiency 時的損失最大 / only source_efficiency on loses the most
    assert max(nb.contributions, key=lambda g: nb.contributions[g].value) == "source_efficiency"


@pytest.mark.platform_p1
@pytest.mark.parametrize("group", ["detector_efficiency", "switch_loss", "waveguide_loss"])
def test_noise_budget_contribution_grows_monotonically(group: str) -> None:
    """變差參數 → 該群組的 ablation 貢獻單調增加 / a worse parameter → a larger contribution."""
    knobs = {
        "detector_efficiency": [
            {"det_r0.design.system_efficiency": e, "det_r1.design.system_efficiency": e}
            for e in (0.95, 0.8, 0.6)
        ],
        "switch_loss": [{"demux0.design.stage_loss": {"value": v, "unit": "dB"}} for v in (0.2, 1.0, 3.0)],
        "waveguide_loss": [{"wg_sin_925.loss": {"value": v, "unit": "dB/cm"}} for v in (0.5, 2.0, 5.0)],
    }[group]
    contributions = []
    for ov in knobs:
        b = backend("p1", seed=3, overrides=ov)
        nb = noise_budget(b, h_circuit(), _success, shots=None, groups=[group])
        contributions.append(nb.contributions[group].value)
    assert contributions[0] < contributions[1] < contributions[2]


@pytest.mark.platform_p1
def test_group_overrides_only_touch_physical_parameters() -> None:
    """理想化 = 改物理參數；製程抽樣換回已知設計值 / idealization edits physical parameters only."""
    b = backend("p1", seed=3)
    rd = b.realized
    groups = applicable_groups(rd)
    assert "source_efficiency" in groups
    assert "phase_error" in groups
    assert "fusion_failure" not in groups  # CP3 沒有 fusion / no fusion in CP3
    ph = group_overrides(rd, "phase_error")
    assert ph["mzi_q0"]["arm_length_mismatch"] == 0.0
    assert ph["rail0"]["length"] == pytest.approx(5e-3)  # 設計值 / design value
