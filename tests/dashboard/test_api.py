"""儀表板 API 合約測試（spec §20.2：pytest + httpx）/ dashboard API contract tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from qcsope.dashboard import HOST, SCHEMAS, RunNotFoundError, RunStore, jsonable, read_json, write_run_bundle


def test_bundle_files_have_schema(runs_dir: Path) -> None:
    d = runs_dir / "bell-full"
    for kind, schema in SCHEMAS.items():
        f = d / f"{kind}.json"
        if kind not in {"manifest", "results", "noise_budget", "failure_rates"} and not f.exists():
            continue  # v2 的選用文件 / optional v2 documents
        doc = read_json(f)
        assert doc["schema"] == schema
    res = read_json(d / "results.json")
    assert res["model_term"] == "effective model"
    assert set(res["ideal"]) == {"00", "11"}
    assert res["tvd"]["value"] >= 0
    assert res["model_uncertainty"]["band"] == [0.49, 0.51]
    man = read_json(d / "manifest.json")
    assert man["tier"] == "T1"
    assert man["run_id"] == "bell-full"
    # 不含 NaN（JSON 標準）/ no NaN
    json.loads((d / "results.json").read_text("utf-8"), parse_constant=lambda c: pytest.fail(c))


def test_jsonable_and_invalid_ids(tmp_path: Path) -> None:
    import numpy as np

    assert jsonable({"a": np.float64("nan"), "b": (np.int64(2),), 3: np.bool_(True)}) == {
        "a": None,
        "b": [2],
        "3": True,
    }
    store = RunStore(tmp_path)
    assert store.list_runs() == []
    for bad in ("../etc", "a/b", "..", ".hidden", ""):
        with pytest.raises(RunNotFoundError):
            store.document(bad, "manifest")
    with pytest.raises(ValueError, match="invalid run id"):
        write_run_bundle(tmp_path, None, run_id="../x")  # type: ignore[arg-type]


def test_store_lists_runs(runs_dir: Path) -> None:
    runs = RunStore(runs_dir).list_runs()
    assert {"bell-full", "bell-bare", "shor-compiled"} <= {r["id"] for r in runs}
    full = next(r for r in runs if r["id"] == "bell-full")
    # 結果帶 op trace（SPEC-PROV-003），所以 bundle 也有 provenance 頁 / results carry op traces
    # PIR（program.pir.json）與 MBQC 圖樣（ir.json）供 Run 頁 / PIR and MBQC pattern for the Run page
    assert full["has"] == sorted(
        # circuit.json：已編譯程式的結果也帶 origin（SPEC-ENG-012）/ compiled programs keep their origin
        ["circuit", "failure_rates", "ir", "manifest", "noise_budget", "program", "provenance", "results"]
    )
    assert set(full) >= {"id", "name", "created", "kind", "status"}


def test_http_contract(runs_dir: Path) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from qcsope.dashboard import create_app

    assert HOST == "127.0.0.1"
    c = TestClient(create_app(runs_dir), base_url="http://127.0.0.1:8765")
    r = c.get("/api/runs")
    assert r.status_code == 200
    assert {"bell-full", "bell-bare", "shor-compiled"} <= {x["id"] for x in r.json()}
    # AC-10.4：已知答案編譯的標示隨 manifest 提供 / the known-answer label travels in the manifest
    assert c.get("/api/runs/shor-compiled/manifest").json()["compiled_with_known_answer"] is True
    assert c.get("/api/runs/bell-full/manifest").json()["compiled_with_known_answer"] is False
    for kind, schema in SCHEMAS.items():
        r = c.get(f"/api/runs/bell-full/{kind}")
        if kind in {"qec", "calibration", "experiments", "provenance", "circuit"}:
            assert r.status_code in (200, 404), kind  # 選用 / optional
            continue
        assert r.status_code == 200, kind
        assert r.json()["schema"] == schema
    assert c.get("/api/runs/bell-bare/noise_budget").status_code == 404
    assert c.get("/api/runs/nope/manifest").status_code == 404
    assert c.get("/api/runs/..%2F..%2Fetc/manifest").status_code == 404
    page = c.get("/")
    assert page.status_code == 200
    assert "effective model" in page.text
    assert c.get("/static/app.js").status_code == 200
    assert c.get("/static/vendor/plotly-basic-2.35.2.min.js").status_code == 200
