"""SPEC-ENV-012：分析報告在 B1 結果上帶「驗證平台，非目標架構」標籤（spec §5.3.1）。

SPEC-ENV-012: analysis reports on B1 results carry the validation-bench label (spec §5.3.1).
"""

from __future__ import annotations

import pytest
from cp3_helpers import cached_backend, h_circuit

from qcsope.analysis.noise_budget import noise_budget, probability_metric
from qcsope.results import B1_LABEL_EN, B1_LABEL_ZH

LABEL = f"{B1_LABEL_ZH} / {B1_LABEL_EN}"


def _budget(platform: str):  # type: ignore[no-untyped-def]
    return noise_budget(
        cached_backend(platform),
        h_circuit(),
        probability_metric(lambda p: p.get("0", 0.0)),
        shots=200,
        groups=["detector_efficiency"],
    )


@pytest.mark.platform_b1
def test_spec_env_012_noise_budget_on_b1_is_labelled() -> None:
    nb = _budget("b1")
    assert nb.platform_label == LABEL
    assert nb.to_json()["platform_label"] == LABEL
    assert nb.show().splitlines()[0] == f"⚠ {LABEL}"


@pytest.mark.platform_p1
def test_spec_env_012_noise_budget_on_p1_is_not_labelled() -> None:
    nb = _budget("p1")
    assert nb.platform_label is None
    assert not nb.show().startswith("⚠")
