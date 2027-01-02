"""替換自製模組之前凍結的輸出（spec §23.6 規則 3）/ outputs frozen before the replacements (§23.6 rule 3).

``memory_be0f5ff.json``：main@be0f5ff 的程式把每個記憶實驗以種子 1000–1099 各跑一次，存下每個隨種子改變的輸出的
平均與標準差。
``memory_be0f5ff.json``: the code of main@be0f5ff ran every memory experiment once for each of the seeds 1000–1099;
the file holds the mean and the standard deviation of every output that depends on the seed.
"""

from __future__ import annotations

import json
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
    "lindblad_rhs",
}
#: 記憶實驗：Stim 的亂數不同，且隨平台而異，所以以統計比對（規則 3）/ memory experiments: Stim draws other random
#: numbers, and different ones on every platform, so the comparison is statistical (rule 3)
MEMORY = {n: n.split("_", 2)[1:] for n in fb.WORKLOADS if n.startswith("qec_d")}
OLD = json.loads((Path(__file__).parent / "memory_be0f5ff.json").read_text(encoding="utf-8"))
#: 第一輪與複驗的種子 / seeds of the first round and of the confirmation
SEEDS, MORE_SEEDS = range(100, 108), range(200, 232)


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


def _runs(name: str, seeds: range) -> list[dict[str, Any]]:
    d, decoder = int(MEMORY[name][0][1:]), MEMORY[name][1]
    return [_leaves(fb.memory(d, decoder, OLD["workloads"][name]["shots"], seed=s)) for s in seeds]


def _off(name: str, runs: list[dict[str, Any]]) -> dict[str, tuple[float, float, float]]:
    """平均與舊程式的平均相差 3 個標準誤以上的輸出 / outputs whose mean is 3 standard errors or more away from the
    old program's mean."""
    bad = {}
    for key, (mean, std) in OLD["workloads"][name]["mean_and_std"].items():
        new = float(np.mean([r[key] for r in runs]))
        z = (new - mean) / (std * np.sqrt(1 / len(runs) + 1 / OLD["runs"]))
        if abs(z) >= 3.0:
            bad[key] = (new, mean, z)
    return bad


@pytest.mark.parametrize("name", list(MEMORY))
def test_spec_23_6_memory_experiments_match_the_frozen_baseline(name: str) -> None:
    """不隨種子改變的輸出必須相同；其餘輸出（邏輯失敗數與解碼延遲）的平均以 |z| < 3 與舊程式 100 次執行的平均比對。
    四個實驗比對約 50 個數字，所以正確的程式在一個平台上也有約 8 % 的機會超出一次；超出的數字以 32 個新種子複驗，標準
    相同，誤報因此少於 0.1 %。

    Outputs that do not depend on the seed must be equal. The means of the others (logical failures and decoding
    latency) are compared with the means of 100 runs of the old program, |z| < 3. The four experiments compare about 50
    numbers, so on one platform in about twelve even correct code is outside once. Whatever is outside is measured again
    with 32 new seeds under the same criterion, which leaves fewer than 0.1 % false alarms."""
    runs, want = _runs(name, SEEDS), _leaves(fb.load()["workloads"][name])
    varying = OLD["workloads"][name]["mean_and_std"]
    for r in runs:
        assert r.keys() == want.keys()
        assert fb.differences(*({k: v for k, v in x.items() if k not in varying} for x in (r, want))) == []
    bad = _off(name, runs)
    if bad:
        again = _off(name, _runs(name, MORE_SEEDS))
        bad = {k: (v, again[k]) for k, v in bad.items() if k in again}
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
