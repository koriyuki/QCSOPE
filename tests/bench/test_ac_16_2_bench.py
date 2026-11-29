"""AC-16.2：spec §24.6 的效能預算與 bench 報告。

AC-16.2: the spec §24.6 performance budgets and the bench report. The full quick-mode run of all ten
workloads is the CI ``bench`` job (``qcsope bench --mode quick``); here the catalogue must match the spec
table, the extrapolation must be linear in the run phase, and the fast workloads run within budget.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from qcsope import bench
from qcsope.cli import main as cli_main

#: spec §24.6 的預算表 / the budget table of spec §24.6 (seconds, full shot counts)
SPEC_24_6 = {
    "h_mvp": (10.0, 10_000),
    "hom_scan": (60.0, 50),
    "ghz3_extraction": (300.0, None),
    "bell_fbqc_t1": (120.0, 10_000),
    "grover2_t1": (600.0, 10_000),
    "grover3_t1": (3600.0, 10_000),
    "shor15_t1": (36_000.0, 1_000),
    "qec_d3": (3600.0, 1_000_000),
    "qec_d5": (21_600.0, 1_000_000),
    "shor15_t3": (3600.0, 10_000),
}


def test_ac_16_2_workloads_match_spec_table() -> None:
    got = {w.key: w for w in bench.WORKLOADS}
    assert set(got) == set(SPEC_24_6)
    assert set(bench.RUNNERS) == set(SPEC_24_6)
    for key, (budget, units) in SPEC_24_6.items():
        assert got[key].budget_s == budget, key
        if units is not None:
            assert got[key].full_units == units, key
        assert 0 < got[key].quick_units <= got[key].full_units


def test_ac_16_2_extrapolation_is_linear_in_run_phase(monkeypatch: pytest.MonkeyPatch) -> None:
    w = bench.Workload("fake", "假", "fake", 10.0, 1000, 10, "shots")
    monkeypatch.setattr(bench, "WORKLOADS", (w,))
    monkeypatch.setattr(bench, "RUNNERS", {"fake": lambda units: (1.0, 0.01 * units, "note")})
    (r,) = bench.run_bench("quick")
    assert r.extrapolated
    assert r.estimated_s == pytest.approx(1.0 + 0.1 * 100)
    assert not r.within_budget
    (r,) = bench.run_bench("full")
    assert not r.extrapolated
    assert r.units_run == 1000


@pytest.mark.perf
def test_ac_16_2_fast_workloads_within_budget(tmp_path: Path) -> None:
    out = tmp_path / "bench.json"
    code = cli_main(
        ["bench", "--mode", "quick", "--only", "h_mvp,hom_scan,ghz3_extraction", "--out", str(out)]
    )
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["schema"] == "qcsope.bench/0.1"
    assert "numpy" in doc["kernel_backends"]
    assert {r["key"] for r in doc["results"]} == {"h_mvp", "hom_scan", "ghz3_extraction"}
    assert code == 0, doc
    assert doc["all_within_budget"]
