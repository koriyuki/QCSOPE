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
    w = bench.Workload("fake", "假", "fake", 20.0, 1000, 10, "shots")
    monkeypatch.setattr(bench, "WORKLOADS", (w,))
    # 完整量測比外推慢（外推低估）/ the full run is slower than the extrapolation predicts
    monkeypatch.setattr(
        bench, "RUNNERS", {"fake": lambda units: (1.0, 0.01 * units if units < 1000 else 50.0, "note")}
    )
    (r,) = bench.run_bench("quick")
    assert r.extrapolated
    assert r.estimated_s == pytest.approx(1.0 + 0.1 * 100)
    # 外推只是估計，不是預算判定（EDR DEF-PHYS-003）/ an extrapolation is no budget verdict
    assert r.within_budget is None
    assert r.verdict == "unverified_extrapolation"
    (r,) = bench.run_bench("full")
    assert not r.extrapolated
    assert r.units_run == 1000
    assert r.within_budget is False
    assert r.verdict == "over_budget"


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
    assert doc["verified"]  # 三項都是完整量測 / all three are full measurements
    assert doc["preset"] == "literature_2026"


def test_spec_api_005_ci_bench_job_runs_every_workload() -> None:
    """SPEC-API-005：每次 push 的 CI bench job 以 quick 模式跑全部 10 個工作負載（不用 ``--only``），
    報告必須涵蓋每個工作負載；本檔的 perf 測試只是其中三個快的完整量測 / the per-push CI bench job runs
    all ten workloads in quick mode (no ``--only``) and its report covers every workload; the perf test
    here only adds full measurements of the three fast ones."""
    import yaml

    wf = Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml"
    job = yaml.safe_load(wf.read_text(encoding="utf-8"))["jobs"]["bench"]
    runs = [str(s.get("run", "")) for s in job["steps"] if "qcsope bench" in str(s.get("run", ""))]
    assert len(runs) == 1
    assert "--mode quick" in runs[0]
    assert "--only" not in runs[0]
    assert set(bench.RUNNERS) == {w.key for w in bench.WORKLOADS} == set(SPEC_24_6)


def test_spec_api_005_quick_units_allow_an_extrapolation() -> None:
    """quick 模式每個工作負載至少跑 20 個單位（shor15_t1 從 4 個條件 shot 提高），外推不只靠極少數樣本 /
    quick mode runs at least 20 units per workload (shor15_t1 raised from 4 conditioned shots)."""
    for w in bench.WORKLOADS:
        assert w.quick_units >= min(20, w.full_units), w.key


def test_edr_bench_never_uses_the_ideal_preset() -> None:
    """EDR DEF-PHYS-003：bench 原始碼不得出現 ideal 預設 / the bench never selects the ideal preset."""
    import inspect

    src = inspect.getsource(bench)
    assert 'preset="ideal"' not in src
    assert '"ideal")' not in src
    assert bench.PRESET == "literature_2026"


def test_edr_cli_quick_extrapolation_is_not_a_pass(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    w = bench.Workload("fake", "假", "fake", 1e9, 1000, 10, "shots")
    monkeypatch.setattr(bench, "WORKLOADS", (w,))
    monkeypatch.setattr(bench, "RUNNERS", {"fake": lambda units: (0.0, 0.0, "note")})
    out = tmp_path / "b.json"
    assert cli_main(["bench", "--mode", "quick", "--out", str(out)]) == 0
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["verified"] is False
    assert doc["all_within_budget"] is False  # 外推不算達標 / an extrapolation is not a pass
    assert doc["results"][0]["verdict"] == "unverified_extrapolation"


def test_edr_full_bench_workflow_covers_every_workload() -> None:
    """完整 bench workflow 為每個工作負載各開一個 job（不外推）/ the full-bench workflow has one job per
    workload, run in full mode."""
    from pathlib import Path

    import yaml

    from qcsope.bench import WORKLOADS

    wf = Path(__file__).resolve().parents[2] / ".github/workflows/bench.yml"
    job = yaml.safe_load(wf.read_text(encoding="utf-8"))["jobs"]["workload"]
    assert job["strategy"]["matrix"]["key"] == [w.key for w in WORKLOADS]
    run = " ".join(str(s.get("run", "")) for s in job["steps"])
    assert "--mode full" in run
    assert "--mode quick" not in run


def test_spec_api_011_quick_extrapolation_over_budget_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """外推估計已超出預算時 exit 1（外推能證明超標）/ exit 1 when the extrapolation already exceeds the
    budget (an extrapolation can prove failure)."""
    w = bench.Workload("slow", "慢", "slow", 1.0, 1000, 10, "shots")
    monkeypatch.setattr(bench, "WORKLOADS", (w,))
    monkeypatch.setattr(bench, "RUNNERS", {"slow": lambda units: (0.0, 0.5, "note")})
    out = tmp_path / "b.json"
    assert cli_main(["bench", "--mode", "quick", "--out", str(out)]) == 1
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["results"][0]["verdict"] == "predicted_over_budget"
    assert doc["results"][0]["within_budget"] is None
    # 報告的總結與結束碼一致（SPEC-API-018）/ the report summary agrees with the exit code
    assert doc["any_over_budget"] is True


def test_spec_api_018_full_bench_respects_runner_time_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """預算超過 runner 上限的工作負載只跑可完成的比例並標為外推，不被中途砍掉；workflow 的上限與
    job timeout 一致 / a workload whose budget exceeds the runner limit runs the share that fits and is
    reported as extrapolated; the workflow's limit matches its job timeout."""
    import yaml

    seen: list[int] = []
    w = bench.Workload("long", "長", "long", 36_000.0, 1000, 10, "shots")
    short = bench.Workload("short", "短", "short", 100.0, 50, 5, "shots")
    monkeypatch.setattr(bench, "WORKLOADS", (w, short))

    def runner(units: int) -> tuple[float, float, str]:
        seen.append(units)
        return 0.0, units * 1.0, "note"

    monkeypatch.setattr(bench, "RUNNERS", {"long": runner, "short": runner})
    out = tmp_path / "b.json"
    cli_main(["bench", "--mode", "full", "--time-limit-s", "21600", "--out", str(out)])
    doc = json.loads(out.read_text(encoding="utf-8"))
    long_r, short_r = doc["results"]
    assert seen == [540, 50]  # 0.9 × 21600 / 36000 × 1000；短的照跑完整 / the short one runs fully
    assert long_r["extrapolated"] is True
    assert long_r["within_budget"] is None
    assert "runner limit" in long_r["note"]
    assert short_r["within_budget"] is True
    wf_path = Path(__file__).resolve().parents[2] / ".github/workflows/bench.yml"
    wf = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
    job = wf["jobs"]["workload"]
    step = next(s for s in job["steps"] if "qcsope bench" in str(s.get("run", "")))
    assert f"--time-limit-s {job['timeout-minutes'] * 60}" in step["run"]


def test_spec_api_011_bench_workflow_runs_weekly() -> None:
    import yaml

    wf = Path(__file__).resolve().parents[2] / ".github/workflows/bench.yml"
    doc = yaml.safe_load(wf.read_text(encoding="utf-8"))
    on = doc.get("on", doc.get(True))  # YAML 1.1 把 on 讀成 True / YAML 1.1 reads "on" as True
    assert on["schedule"][0]["cron"]
    assert "schedule" in doc["jobs"]["workload"]["if"]


def test_spec_api_016_ghz3_bench_bypasses_disk_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """GHZ-3 冷啟動基準必須真的萃取，不得命中預設磁碟快取 / the GHZ-3 cold-start bench must really
    extract, never hit the default disk cache (spec §24.6, §3 P8)."""
    import qcsope.channels.primitives as primitives
    from qcsope import bench

    calls: list[object] = []

    def fake(rd: object, kind: str, **k: object) -> None:
        calls.append(k.get("cache_dir"))

    monkeypatch.setattr(primitives, "extract_preparation", fake)
    *_t, note = bench._ghz3(2)
    assert calls == [False, False]
    assert "not disk-cached" in note


def test_r2_i_09_hom_scan_measures_the_bench_device(monkeypatch: pytest.MonkeyPatch) -> None:
    """R2-I-09：HOM 掃描走使用者的路線（校正台、literature_2026、模擬實驗室），不是固定的理想 50:50 矩陣。
    光源與光路的損耗使遠離零延遲的符合率遠低於無損耗的 1/2，dip 也不完美。
    R2-I-09: the HOM scan takes the user's route (calibration bench, literature_2026, simulated lab), not a
    fixed ideal 50:50 matrix. Source and optical loss keep the coincidence rate far from zero delay well
    below the lossless 1/2, and the dip is not perfect."""
    from qcsope.calibration import routines

    seen: list[routines.RoutineResult] = []
    real = routines.hom_dip

    def spy(*a: object, **k: object) -> list[routines.RoutineResult]:
        seen.extend(real(*a, **k))  # type: ignore[arg-type]
        return seen

    monkeypatch.setattr(routines, "hom_dip", spy)
    _setup, _run, note = bench._hom_scan(20)
    (fit,) = seen
    k, n = fit.data["coincidences"], fit.data["shots"]
    assert list(n) == [10_000] * 20
    assert 0.0 < max(k / n) < 0.25
    assert 0.5 < fit.params["visibility"].value < 1.0
    assert "literature_2026" in note
    assert "p1_calibration_bench" in note
