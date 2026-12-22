"""SPEC-API-004（spec §21.1）：可續跑執行與 T2 邏輯錯誤模型的記憶實驗都寫出同一套 §21.1 Run Bundle。

先前 ``run_resumable()`` 只留下 ``job.json``／``progress.json``，``logical/model._save_bundle()`` 只寫
manifest、``qec/*.json`` 與 provenance。現在兩者都有完整的 manifest、裝置文件與實體、``results.json``、
``provenance.jsonl``、``progress.json`` 與 ``log.jsonl``。

SPEC-API-004: resumable runs and the T2 memory experiments behind a logical error model write the
same §21.1 run bundle (manifest, device document and instance, results, provenance, progress, log).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from fbqc_helpers import p2_backend

from qcsope.backends import run_resumable
from qcsope.compiler.compile import CompileOptions
from qcsope.frontend import QuantumCircuit
from qcsope.provenance.manifest import RUN_MANIFEST_SCHEMA
from qcsope.results.bundle import BUNDLE_LAYOUT, SCHEMA, read_provenance
from qcsope.results.result import Result

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "logical"))

COMMON = ("manifest", "device", "realized_device", "results", "provenance", "progress", "log")


def _schemas_ok(d: Path) -> None:
    for kind in COMMON:
        assert (d / BUNDLE_LAYOUT[kind]).is_file(), kind
    man = json.loads((d / BUNDLE_LAYOUT["manifest"]).read_text("utf-8"))
    assert man["schema"] == RUN_MANIFEST_SCHEMA
    assert "git_commit" in man
    assert json.loads((d / BUNDLE_LAYOUT["results"]).read_text("utf-8"))["schema"] == SCHEMA["results"]
    prog = json.loads((d / BUNDLE_LAYOUT["progress"]).read_text("utf-8"))
    assert prog["schema"] == SCHEMA["progress"]
    assert prog["status"] == "done"
    assert read_provenance(d / BUNDLE_LAYOUT["provenance"])


def test_spec_api_004_resumable_run_is_a_full_bundle(tmp_path: Path) -> None:
    qc = QuantumCircuit(2, 2, name="bell")
    qc.h(0).cx(0, 1).measure_all()
    vb = p2_backend("ideal", seed=3)
    out = tmp_path / "bell"
    res = run_resumable(vb, qc, 8, out, seed=5, options=CompileOptions(multiplexing=64), chunk_shots=4)
    assert res is not None
    _schemas_ok(out)
    for kind in ("circuit", "program", "channels", "decoded"):
        assert (out / BUNDLE_LAYOUT[kind]).is_file(), kind
    assert (out / "job.json").is_file()  # 續跑資訊仍在 / the resume record stays
    prog = json.loads((out / BUNDLE_LAYOUT["progress"]).read_text("utf-8"))
    assert prog["chunks_done"] == prog["chunks_total"] == 2  # longrun 的進度不被覆寫 / kept
    loaded = Result.load(out)
    assert loaded.counts == res.counts


def test_spec_api_004_logical_model_memory_runs_are_full_bundles() -> None:
    from logical_helpers import model, run_dir

    model("below")
    dirs = sorted(p for p in Path(run_dir()).iterdir() if p.name.startswith("qec-"))
    assert dirs
    for d in dirs:
        _schemas_ok(d)
        man = json.loads((d / BUNDLE_LAYOUT["manifest"]).read_text("utf-8"))
        assert man["run_id"] == d.name
        assert man["tier"] == "T2"
        payload = sorted((d / "qec").glob("*.json"))
        assert payload
        res = json.loads((d / BUNDLE_LAYOUT["results"]).read_text("utf-8"))
        assert res["experiment"] in {p.stem for p in payload}
