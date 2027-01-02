"""SPEC-API-004（spec §21.1）：run bundle 的檔案、schema 與 RunManifest 欄位。

SPEC-API-004 (spec §21.1): run-bundle files, schemas and RunManifest fields.
"""

from __future__ import annotations

import json
import shutil
from functools import cache
from pathlib import Path

import numpy as np
import pytest
import stim

import qcsope as qs
from qcsope.compiler.compile import CompileOptions
from qcsope.hardware import load_device
from qcsope.provenance.manifest import RUN_MANIFEST_FIELDS, git_commit, host_platform, run_manifest
from qcsope.results import Result
from qcsope.results.bundle import BUNDLE_LAYOUT, SCHEMA, migrate_bundle

DEV = Path(__file__).resolve().parents[2] / "devices" / "photonic"
ALL_FILES = (
    "manifest.json",
    "device.qhdl.yaml",
    "realized_device.json",
    "circuit.json",
    "program.pir.json",
    "channels/index.json",
    "events/part-0000.npz",
    "results.json",
    "provenance.jsonl",
    "progress.json",
    "log.jsonl",
)


@cache
def _t0() -> Result:
    vb = qs.VirtualBackend(DEV / "p1_single_qubit.qhdl.yaml", seed=3)
    qc = qs.QuantumCircuit(1, name="h")
    qc.h(0).measure(0)
    return vb.run(qc, 400).result()


@cache
def _t1() -> Result:
    vb = qs.VirtualBackend(load_device(DEV / "p2_fbqc_small.qhdl.yaml", preset="ideal"), tier="T1", seed=3)
    qc = qs.QuantumCircuit(2, name="bell")
    qc.h(0).cx(0, 1).measure_all()
    prog = vb.compile(qc, CompileOptions(multiplexing=64))
    return vb.run(prog, 40, 1).result()


def _schemas_ok(d: Path) -> None:
    for f in d.rglob("*.json"):
        doc = json.loads(f.read_text(encoding="utf-8"))
        assert isinstance(doc.get("schema"), str), f
        assert "/" in doc["schema"], f
    for f in d.rglob("*.jsonl"):
        for line in f.read_text(encoding="utf-8").splitlines():
            assert json.loads(line)["schema"].count("/") == 1, f


def test_spec_api_004_manifest_has_every_section_21_1_field() -> None:
    m = _t0().manifest
    missing = [k for k in RUN_MANIFEST_FIELDS if k not in m]
    assert not missing
    assert m["schema"] == "qcsope.run_manifest/0.1"
    assert m["git_commit"] == git_commit()
    assert m["platform"] == host_platform()
    assert m["device_platform"] == "P1"
    assert (m["shots_requested"], m["shots_completed"]) == (400, 400)
    assert m["numpy"] == np.__version__
    assert m["stim"] == stim.__version__  # 有自己的亂數（spec P7）/ has random numbers of its own (P7)


def test_spec_api_004_git_commit_is_the_checkout_head() -> None:
    sha = git_commit()
    assert sha == "unknown" or (len(sha) == 40 and int(sha, 16) >= 0)
    if (Path(__file__).resolve().parents[2] / ".git").exists() and shutil.which("git"):
        assert sha != "unknown"


def test_spec_api_004_run_manifest_rejects_missing_backend_fields() -> None:
    with pytest.raises(ValueError, match="device_hash"):
        run_manifest({"seed": 0, "shots": 1})


def test_spec_api_004_t0_bundle_has_the_section_21_1_layout(tmp_path: Path) -> None:
    res = _t0()
    d = res.save(tmp_path / "run")
    for name in ALL_FILES:
        assert (d / name).is_file(), name
    _schemas_ok(d)
    dev = load_device(d / "device.qhdl.yaml", preset=None)
    assert dev.hash() == res.manifest["device_hash"]
    rd = json.loads((d / "realized_device.json").read_text(encoding="utf-8"))
    assert rd["realized_hash"] == res.manifest["realized_hash"]
    assert rd["components"]
    pir = json.loads((d / "program.pir.json").read_text(encoding="utf-8"))
    assert pir == res.physical_ir_json
    circ = json.loads((d / "circuit.json").read_text(encoding="utf-8"))
    assert (circ["schema"], circ["name"]) == (SCHEMA["circuit"], "h")
    log = [json.loads(x) for x in (d / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert log[-1]["message"] == "run complete"
    progress = json.loads((d / "progress.json").read_text(encoding="utf-8"))
    assert (progress["status"], progress["shots_completed"]) == ("done", 400)
    back = Result.load(d)
    assert back.counts == res.counts
    assert len(back.op_traces) == len(res.op_traces) > 0
    assert back.events is not None


def test_spec_api_004_t1_bundle_saves_the_extracted_instruments(tmp_path: Path) -> None:
    res = _t1()
    assert res.instruments
    d = res.save(tmp_path / "run")
    index = json.loads((d / BUNDLE_LAYOUT["channels"]).read_text(encoding="utf-8"))
    assert index["schema"] == SCHEMA["channels"]
    cited = {h for t in res.op_traces for h in t.instrument_hashes}
    assert {e["hash"] for e in index["instruments"]} == cited
    for e in index["instruments"]:
        assert e["file"] is not None
        with np.load(d / "channels" / e["file"], allow_pickle=False) as z:
            assert "meta" in z.files
    _schemas_ok(d)


def test_spec_api_004_legacy_bundle_is_migrated(tmp_path: Path) -> None:
    res = _t0()
    d = tmp_path / "old"
    d.mkdir()
    # 舊版配置（無 schema）/ the unversioned legacy layout
    man = {k: v for k, v in res.manifest.items() if k != "schema"}
    (d / "manifest.json").write_text(json.dumps(man, default=str), encoding="utf-8")
    (d / "result.json").write_text(json.dumps({"counts": res.counts, "weights": None, "exact": None}))
    np.savez_compressed(d / "decoded.npz", shot_class=res.decoded.shot_class, bits=res.decoded.bits)
    assert Result.load(d).counts == res.counts  # 讀取時遷移 / migrated on read
    migrate_bundle(d)
    assert not (d / "result.json").exists()
    assert not (d / "decoded.npz").exists()
    assert json.loads((d / "manifest.json").read_text(encoding="utf-8"))["schema"] == SCHEMA["manifest"]
    assert Result.load(d).counts == res.counts
    _schemas_ok(d)


def test_spec_api_004_dashboard_bundle_keeps_the_layout(tmp_path: Path) -> None:
    from qcsope.dashboard import RunStore
    from qcsope.dashboard.bundle import write_run_bundle

    res = _t0()
    d = write_run_bundle(tmp_path, res, run_id="h1", ideal={"0": 0.5, "1": 0.5})
    for name in ALL_FILES:
        assert (d / name).is_file(), name
    _schemas_ok(d)
    store = RunStore(tmp_path)
    assert "provenance" in store.list_runs()[0]["has"]
    prov = store.document("h1", "provenance")
    assert prov["schema"] == "qcsope.provenance/0.1"
    assert len(prov["traces"]) == len(res.op_traces)
    results = store.document("h1", "results")
    assert results["ideal"] == {"0": 0.5, "1": 0.5}
    assert Result.load(d).counts == res.counts
