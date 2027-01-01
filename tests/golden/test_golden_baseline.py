"""替換自製模組之前凍結的輸出（spec §23.6 規則 3）/ outputs frozen before the replacements (§23.6 rule 3)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import freeze_baseline as fb

#: 編譯 Shor-15 需要數分鐘，只在 nightly 執行 / compiling Shor-15 takes minutes: nightly only
SLOW = {"shor15"}


def test_golden_file_covers_every_workload() -> None:
    doc = fb.load()
    assert doc["baseline_commit"] == fb.BASELINE_COMMIT
    assert set(doc["workloads"]) == set(fb.WORKLOADS)


@pytest.mark.parametrize(
    "name", [pytest.param(n, marks=pytest.mark.slow) if n in SLOW else n for n in fb.WORKLOADS]
)
def test_spec_23_6_outputs_equal_the_frozen_baseline(name: str) -> None:
    assert fb.differences(fb.compute(name), fb.load()["workloads"][name]) == []


def test_differences_reports_what_changed() -> None:
    want = {"counts": {"0": 5}, "p": 0.5, "xs": [1.0, 2.0], "label": "a"}
    assert fb.differences({**want, "p": 0.5 * (1 + 1e-12)}, want) == []
    assert fb.differences({**want, "counts": {"0": 6}}, want) == ["/counts/0: 6 != 5"]
    assert fb.differences({**want, "p": 0.5001}, want) == ["/p: 0.5001 != 0.5"]
    assert fb.differences({**want, "xs": [1.0, 2.5]}, want) == ["/xs[1]: 2.5 != 2.0"]
    assert fb.differences({**want, "xs": [1.0]}, want) != []
    assert fb.differences({k: v for k, v in want.items() if k != "label"}, want) == ["/label: missing"]
    assert fb.differences({**want, "extra": 1}, want) == ["/extra: new"]
