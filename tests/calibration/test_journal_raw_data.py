"""期刊原始數據的比對（data/journal/）/ comparison with the raw data of journal papers (data/journal/).

這些測試釘住「差多少」，不要求相符：``results.json`` 如實記錄不符的項目。模型改變使數字改變時，重跑
``python tools/compare_journal_data.py --write`` 並檢查差異，不可為了通過而修改原始數據。
These tests pin how large the gaps are; they do not require agreement, and ``results.json`` records the misses as
they are. When a model change moves a number, rerun the command above and review the change; never edit the data.
"""

from __future__ import annotations

import json
import pickle
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import compare_journal_data as cj  # noqa: E402
import journal_data as jd  # noqa: E402

RESULTS = {
    (r["dataset"], r["quantity"]): r
    for r in json.loads((ROOT / "data/journal/results.json").read_text(encoding="utf-8"))
}


def test_committed_raw_files_are_unmodified() -> None:
    assert jd.verify() == []


def test_only_files_with_a_licence_are_committed() -> None:
    for name, ds in jd.manifest()["datasets"].items():
        if any(f.get("committed") for f in ds["files"]):
            assert ds["licence"] in ("CC-BY-4.0", "MIT"), name


def test_every_dataset_is_compared() -> None:
    names = set(jd.manifest()["datasets"])
    assert set(cj.COMPARISONS) == names == {d for d, _ in RESULTS}


@pytest.mark.parametrize("name", sorted(cj.COMPARISONS))
def test_recorded_gaps_are_current(name: str) -> None:
    """模擬器現在算出的值就是報告中的值 / the simulator still gives the recorded values."""
    if name == "phoquks2025":
        pytest.skip("260 MB of raw files, not in the repository")
    rows, skipped = cj.compare([name])
    if skipped:
        pytest.skip("raw files are not in the repository (no licence or too large)")
    assert rows
    for r in rows:
        ref = RESULTS[name, r["quantity"]]
        assert r["verdict"] == ref["verdict"], r["quantity"]
        for key in ("measured", "ours"):
            if ref[key] is None:
                assert r[key] is None
            else:
                assert r[key] == pytest.approx(ref[key], rel=1e-5, abs=1e-9), (r["quantity"], key)


def test_batched_two_photon_formula_equals_the_engine() -> None:
    rng = np.random.default_rng(7)
    z = rng.normal(size=(4, 6, 6)) + 1j * rng.normal(size=(4, 6, 6))
    u = np.linalg.qr(z)[0]
    for overlap in (0.0, 0.972, 1.0):
        assert cj.engine_check(u, (2, 3), overlap) < 1e-12


class _Evil:
    def __reduce__(self) -> tuple[object, tuple[str]]:
        return eval, ("1/0",)


def test_downloaded_pickles_cannot_run_code(tmp_path: Path) -> None:
    p = tmp_path / "evil.npy"
    np.save(p, np.array({"a": _Evil()}, dtype=object), allow_pickle=True)
    with pytest.raises(pickle.UnpicklingError, match="refused"):
        jd.load_object_npy(p)


def test_verdict_rules() -> None:
    def verdict(measured: float, ours: float | None, **kw: float) -> str:
        return str(cj.row("d", "q", measured, ours, "prediction", **kw)["verdict"])  # type: ignore[arg-type]

    assert verdict(1.0, 1.2, sigma=0.1) == "agree"
    assert verdict(1.0, 1.04, sigma=0.01) == "close"
    assert verdict(1.0, 1.2, sigma=0.05) == "off"
    assert verdict(1.0, 1.0, sigma=0.01, misfit=0.2) == "off"
    assert verdict(1.0, None) == "no_prediction"
