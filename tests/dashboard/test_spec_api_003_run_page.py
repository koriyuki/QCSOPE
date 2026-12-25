"""SPEC-API-003（spec §20.2）：Run 頁、noise budget 的 what-if 滑桿與 ``GET /api/runs/{id}/events``。

SPEC-API-003 (spec §20.2): the Run page, the noise-budget what-if sliders and
``GET /api/runs/{id}/events``.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from qcsope.analysis.what_if import bundle_knobs, bundle_what_if
from qcsope.dashboard import RunStore
from qcsope.dashboard.api import RunNotFoundError
from qcsope.dashboard.jobs import JobError, JobManager
from qcsope.results import Result


def test_spec_api_003_events_are_paged_columns(runs_v2: Path) -> None:
    store = RunStore(runs_v2)
    first = store.events("h-p1", 0, 5)
    assert first["schema"] == "qcsope.event_batch/0.1"
    total = first["total"]
    assert total > 5
    assert set(first["columns"]) == {"shot", "detector", "t_click_s", "true_cause"}
    assert all(len(v) == 5 for v in first["columns"].values())
    assert set(first["columns"]["detector"]) <= set(first["detector_table"])
    assert sum(first["clicks_per_detector"].values()) == total
    # 分頁接續且與 bundle 的 EventBatch 一致 / pages are contiguous and match the bundle's EventBatch
    ev = Result.load(runs_v2 / "h-p1").events
    assert ev is not None
    nxt = store.events("h-p1", 5, 5)
    assert nxt["columns"]["shot"] == ev.shot[5:10].tolist()
    assert nxt["columns"]["t_click_s"] == ev.t_click_s[5:10].tolist()
    last = store.events("h-p1", total - 2, 10)
    assert len(last["columns"]["shot"]) == 2
    with pytest.raises(ValueError, match="limit"):
        store.events("h-p1", 0, 0)
    with pytest.raises(RunNotFoundError):
        store.events("qec-p2", 0, 10)  # 沒有事件 / no events


def test_spec_api_003_run_page_documents(runs_dir: Path, runs_v2: Path) -> None:
    store = RunStore(runs_v2)
    h = next(r for r in store.list_runs() if r["id"] == "h-p1")
    assert {"circuit", "events", "program", "provenance"} <= set(h["has"])
    assert store.document("h-p1", "circuit")["ops"][0]["name"] == "h"
    assert store.document("h-p1", "program")["schema"] == "qcsope.pir/0.1"
    ir = store.document("bell-full", "ir")
    assert ir["schema"] == "qcsope.ir_views/0.1"
    assert ir["pattern_svg"].startswith("<svg")
    assert ir["fusion_network"]["fusions"] > 0


def test_spec_api_003_what_if_reruns_the_physics(runs_v2: Path) -> None:
    d = runs_v2 / "h-p1"
    info = bundle_knobs(d)
    keys = {k["key"]: k for k in info["knobs"]}
    assert info["supported"]
    assert keys["detector_efficiency"]["value"] == pytest.approx(0.95)
    up = bundle_what_if(d, {"detector_efficiency": 0.99})
    down = bundle_what_if(d, {"detector_efficiency": 0.6})
    assert up["baseline"] == down["baseline"]
    # 探測器效率越高，接受到的機率越大 / higher detector efficiency → larger accepted probability
    assert up["what_if"]["value"] > up["baseline"]["value"] > down["what_if"]["value"]
    same = bundle_what_if(d, {"detector_efficiency": keys["detector_efficiency"]["value"]})
    assert same["delta"] == pytest.approx(0.0, abs=1e-12)
    with pytest.raises(ValueError, match="range"):
        bundle_what_if(d, {"detector_efficiency": 1.5})
    with pytest.raises(ValueError, match="unknown slider"):
        bundle_what_if(d, {"nope": 1.0})


def test_spec_api_003_what_if_job(runs_v2: Path) -> None:
    store = RunStore(runs_v2)
    jm = JobManager(None, store.bundle_dir)
    job = jm.submit({"run": "h-p1", "what_if": {"source_coupling": 0.95}, "shots": None})
    for _ in range(600):
        j = jm.get(job["id"])
        if j["status"] in ("done", "failed"):
            break
        time.sleep(0.1)
    assert j["status"] == "done", j
    assert j["result"]["what_if"]["value"] > j["result"]["baseline"]["value"]
    with pytest.raises(JobError):
        jm.submit({"run": "no-such-run", "what_if": {"source_coupling": 0.9}})
    with pytest.raises(JobError):
        jm.submit({"run": "h-p1", "what_if": {}})
    # T3 run 不支援 what-if（job 失敗並說明）/ T3 runs fail with an explanation
    bad = jm.submit({"run": "t3-grover2", "what_if": {"detector_efficiency": 0.9}})
    for _ in range(600):
        j = jm.get(bad["id"])
        if j["status"] in ("done", "failed"):
            break
        time.sleep(0.1)
    assert j["status"] == "failed"
    assert "T0" in j["error"]


def test_spec_api_003_http_routes(runs_v2: Path) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from qcsope.dashboard import create_app

    c = TestClient(create_app(runs_v2), base_url="http://127.0.0.1:8765")
    r = c.get("/api/runs/h-p1/events", params={"offset": 2, "limit": 3})
    assert r.status_code == 200
    assert r.json()["offset"] == 2
    assert len(r.json()["columns"]["shot"]) == 3
    assert c.get("/api/runs/h-p1/events", params={"limit": 0}).status_code == 422
    assert c.get("/api/runs/qec-p2/events").status_code == 404
    k = c.get("/api/runs/h-p1/what_if").json()
    assert k["schema"] == "qcsope.what_if_knobs/0.1"
    assert "detector_efficiency" in {x["key"] for x in k["knobs"]}
    # 無法重建的 run 回報原因而不是 404 / runs that cannot be rebuilt explain why instead of 404
    q = c.get("/api/runs/qec-p2/what_if").json()
    assert (q["supported"], q["knobs"]) == (False, [])
    assert "circuit.json" in q["reason"]
    assert c.get("/api/runs/nope/what_if").status_code == 404
    assert c.get("/api/runs/h-p1/circuit").json()["schema"] == "qcsope.logical_ir/0.1"


def test_spec_api_003_what_if_on_t1_fbqc_runs(tmp_path: Path) -> None:
    """T1／FBQC run 也能 what-if：同 seed、同 shot 數重新抽樣（條件化抽樣含重要性權重），回報標準誤 /
    T1 / FBQC runs support what-if: re-sampled with the same seed and shots (importance-weighted
    conditioned sampling), with standard errors. (The ideal preset's L0 detectors ignore
    ``system_efficiency``, so this uses the §19.1 setup under ``literature_2026``.)"""
    from fbqc_helpers import bell, p2_backend

    from qcsope.compiler.compile import CompileOptions

    vb = p2_backend("literature_2026")
    prog = vb.compile(bell(), CompileOptions(min_success_probability=1e-5))
    d = tmp_path / "bell-t1"
    vb.run(prog, 32, 1).result().save(d)
    info = bundle_knobs(d)
    assert info["tier"] == "T1"
    assert info["supported"]
    assert info["exact"] is False
    assert info["shots"] == 32
    keys = {k["key"]: k for k in info["knobs"]}
    assert "detector_efficiency" in keys
    up = bundle_what_if(d, {"detector_efficiency": 1.0})
    down = bundle_what_if(d, {"detector_efficiency": 0.5})
    assert (up["tier"], up["shots"]) == ("T1", 32)
    assert up["baseline"] == down["baseline"]
    # 探測器效率越高，預告（接受）機率越大 / higher detector efficiency → larger herald probability
    assert up["what_if"]["value"] > up["baseline"]["value"] > down["what_if"]["value"]
    assert up["delta_std_error"] > 0.0


def test_spec_api_003_shot_provenance(runs_v2: Path) -> None:
    """``GET /api/runs/{id}/shots/{k}``：Provenance 頁的 shot 選擇器 / the shot selector's data."""
    store = RunStore(runs_v2)
    res = Result.load(runs_v2 / "h-p1")
    ev = res.events
    assert ev is not None
    k = int(ev.shot[0])
    doc = store.shot("h-p1", k)
    assert doc["schema"] == "qcsope.shot_provenance/0.1"
    assert doc["n_shots"] == res.n_shots
    assert len(doc["events"]) == int((ev.shot == k).sum())
    assert {e["true_cause"] for e in doc["events"]} <= {str(x) for x in ev.true_cause}
    assert doc["ops"]
    assert all(0.0 <= e["t_in_slot_s"] < ev.slot_s for e in doc["events"])
    if doc["shot_class"] == "accepted":
        assert doc["bits"] is not None
        assert len(doc["bits"]) == len(next(iter(res.counts)))
    with pytest.raises(ValueError, match="shot"):
        store.shot("h-p1", res.n_shots)
    with pytest.raises(RunNotFoundError):
        store.shot("qec-p2", 0)
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from qcsope.dashboard import create_app

    c = TestClient(create_app(runs_v2), base_url="http://127.0.0.1:8765")
    assert c.get(f"/api/runs/h-p1/shots/{k}").json()["shot"] == k
    assert c.get("/api/runs/h-p1/shots/-1").status_code == 422
    assert c.get("/api/runs/qec-p2/shots/0").status_code == 404
