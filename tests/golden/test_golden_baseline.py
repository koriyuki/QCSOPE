"""替換自製模組之前凍結的輸出（spec §23.6 規則 3）/ outputs frozen before the replacements (§23.6 rule 3)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import freeze_baseline as fb

#: 編譯 Shor-15 需要數分鐘，只在 nightly 執行 / compiling Shor-15 takes minutes: nightly only
SLOW = {"shor15"}
#: 隨 kernel 一起刪除的 conformance 向量（spec §23.6）/ vectors deleted together with their kernel (§23.6)
DELETED_VECTORS = {
    "uf_decode",
    "frame_cz_layer",
    "frame_inject",
    "tableau_h",
    "tableau_s",
    "tableau_cz",
}
#: 記憶實驗：Stim 的亂數不同，改以統計比對（規則 3）/ memory experiments: Stim draws other random numbers, so
#: the comparison is statistical (rule 3)
MEMORY = {n: n.split("_", 2)[1:] for n in fb.WORKLOADS if n.startswith("qec_d")}
#: 估計抽樣標準差的種子 / seeds for the sampling standard deviation
SEEDS = range(100, 108)


def test_golden_file_covers_every_workload() -> None:
    doc = fb.load()
    assert doc["baseline_commit"] == fb.BASELINE_COMMIT
    assert set(doc["workloads"]) == set(fb.WORKLOADS)


@pytest.mark.parametrize(
    "name",
    [pytest.param(n, marks=pytest.mark.slow) if n in SLOW else n for n in fb.WORKLOADS if n not in MEMORY],
)
def test_spec_23_6_outputs_equal_the_frozen_baseline(name: str) -> None:
    got, want = fb.compute(name), fb.load()["workloads"][name]
    if name == "files":
        want["conformance"] = {k: v for k, v in want["conformance"].items() if k not in DELETED_VECTORS}
    assert fb.differences(got, want) == []


def _leaves(doc: Any, path: str = "") -> dict[str, Any]:
    if isinstance(doc, dict):
        return {k: v for key, x in doc.items() for k, v in _leaves(x, f"{path}/{key}").items()}
    if isinstance(doc, list):
        return {k: v for i, x in enumerate(doc) for k, v in _leaves(x, f"{path}[{i}]").items()}
    return {path: doc}


@pytest.mark.parametrize("name", list(MEMORY))
def test_spec_23_6_memory_experiments_match_the_frozen_baseline(name: str) -> None:
    """不隨種子改變的輸出必須相同；失敗數與解碼統計以 |z| < 3 比對，標準差由 8 個種子估計。
    Outputs that do not depend on the seed must be equal; failures and decoding statistics are compared with
    |z| < 3, the standard deviation coming from 8 seeds."""
    want = fb.load()["workloads"][name]
    d, decoder = int(MEMORY[name][0][1:]), MEMORY[name][1]
    runs = [_leaves(fb.memory(d, decoder, want["shots"], seed=s)) for s in SEEDS]
    old = _leaves(want)
    assert all(r.keys() == old.keys() for r in runs)
    bad = {}
    for key, ref in old.items():
        values = [r[key] for r in runs]
        if all(v == values[0] for v in values):
            if fb.differences({"v": values[0]}, {"v": ref}):
                bad[key] = (values[0], ref)
        else:
            x = np.array(values, dtype=float)
            z = (float(ref) - x.mean()) / (x.std(ddof=1) * np.sqrt(1 + 1 / len(x)))
            if abs(z) >= 3.0:
                bad[key] = (x.mean(), ref, z)
    assert not bad


def test_differences_reports_what_changed() -> None:
    want = {"counts": {"0": 5}, "p": 0.5, "xs": [1.0, 2.0], "label": "a"}
    assert fb.differences({**want, "p": 0.5 * (1 + 1e-12)}, want) == []
    assert fb.differences({**want, "counts": {"0": 6}}, want) == ["/counts/0: 6 != 5"]
    assert fb.differences({**want, "p": 0.5001}, want) == ["/p: 0.5001 != 0.5"]
    assert fb.differences({**want, "xs": [1.0, 2.5]}, want) == ["/xs[1]: 2.5 != 2.0"]
    assert fb.differences({**want, "xs": [1.0]}, want) != []
    assert fb.differences({k: v for k, v in want.items() if k != "label"}, want) == ["/label: missing"]
    assert fb.differences({**want, "extra": 1}, want) == ["/extra: new"]
