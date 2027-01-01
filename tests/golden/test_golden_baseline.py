"""替換自製模組之前凍結的輸出（spec §23.6 規則 3）/ outputs frozen before the replacements (§23.6 rule 3)."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import freeze_baseline as fb

#: 編譯 Shor-15 需要數分鐘，只在 nightly 執行 / compiling Shor-15 takes minutes: nightly only
SLOW = {"shor15"}
#: 隨 kernel 一起刪除的 conformance 向量（spec §23.6）/ vectors deleted together with their kernel (§23.6)
DELETED_VECTORS = {"uf_decode"}


def test_golden_file_covers_every_workload() -> None:
    doc = fb.load()
    assert doc["baseline_commit"] == fb.BASELINE_COMMIT
    assert set(doc["workloads"]) == set(fb.WORKLOADS)


@pytest.mark.parametrize(
    "name", [pytest.param(n, marks=pytest.mark.slow) if n in SLOW else n for n in fb.WORKLOADS]
)
def test_spec_23_6_outputs_equal_the_frozen_baseline(name: str) -> None:
    got, want = fb.compute(name), fb.load()["workloads"][name]
    if name == "files":
        want["conformance"] = {k: v for k, v in want["conformance"].items() if k not in DELETED_VECTORS}
    if name.endswith("_mwpm"):
        # 等權重的匹配可以不同，所以失敗數以 z 檢定比較；其餘輸出仍須相同 / equal-weight matchings may
        # differ, so failures get a z test; every other output must still be equal
        n = want["shots"]
        a, b = got.pop("failures"), want.pop("failures")
        del got["p_logical"], want["p_logical"]
        p = (a + b) / (2 * n)
        assert abs(a - b) <= 3.0 * math.sqrt(2 * p * (1 - p) * n), (a, b)
    assert fb.differences(got, want) == []


def test_differences_reports_what_changed() -> None:
    want = {"counts": {"0": 5}, "p": 0.5, "xs": [1.0, 2.0], "label": "a"}
    assert fb.differences({**want, "p": 0.5 * (1 + 1e-12)}, want) == []
    assert fb.differences({**want, "counts": {"0": 6}}, want) == ["/counts/0: 6 != 5"]
    assert fb.differences({**want, "p": 0.5001}, want) == ["/p: 0.5001 != 0.5"]
    assert fb.differences({**want, "xs": [1.0, 2.5]}, want) == ["/xs[1]: 2.5 != 2.0"]
    assert fb.differences({**want, "xs": [1.0]}, want) != []
    assert fb.differences({k: v for k, v in want.items() if k != "label"}, want) == ["/label: missing"]
    assert fb.differences({**want, "extra": 1}, want) == ["/extra: new"]


def test_only_the_calibrated_tvd_gets_the_tolerance_of_the_fits() -> None:
    """同一份程式換一種 OpenBLAS 核心，校正後的 TVD 差至多 2e-9 / the same code on another OpenBLAS kernel moves the
    TVD after calibration by up to 2e-9."""
    want = {"before": [0.2], "after": [0.0015]}
    assert fb.differences({"before": [0.2], "after": [0.0015 + 2e-9]}, want) == []
    assert fb.differences({"before": [0.2], "after": [0.0015 + 2e-8]}, want) != []
    assert fb.differences({"before": [0.2 + 2e-9], "after": [0.0015]}, want) != []
