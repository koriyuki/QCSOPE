"""H-01、E-04、E-05、E-18：重複使用 bundle 資料夾時只留下新執行的檔案；同名 overlay 各自保留。

H-01, E-04, E-05, E-18: a re-used bundle folder holds the new run's files only; overlays of the same name are
all kept.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest
import yaml
from fbqc_helpers import bell, p2_backend

from qcsope.analysis.what_if import load_bundle_run
from qcsope.backends import VirtualBackend
from qcsope.backends.longrun import resume, run_resumable
from qcsope.cli import main
from qcsope.compiler.compile import CompileOptions
from qcsope.dashboard import RunStore, write_document_bundle, write_run_bundle
from qcsope.dashboard.bundle import BUNDLE_FILES, write_bundle_document
from qcsope.errors import BackendError
from qcsope.experiment.presets import device_path
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device
from qcsope.results import Result
from qcsope.results.bundle import RUN_FILES, record_files, save_document_run

P1 = device_path("p1_single_qubit")
H = QuantumCircuit(1, 1, name="h").h(0).measure(0, 0)
X = QuantumCircuit(1, 1, name="x").x(0).measure(0, 0)


def _files(d: Path) -> set[str]:
    return {f.relative_to(d).as_posix() for f in d.rglob("*") if f.is_file()}


def _run(qc: QuantumCircuit, seed: int = 1) -> Result:
    return VirtualBackend(P1, seed=seed).run(qc, 50, seed=seed).result()


def _full(root: Path, run_id: str = "r") -> Path:
    """一個含所有選用文件的 bundle / a bundle with every optional document."""
    kinds = {k: {"mark": "old"} for k in ("qec", "calibration", "experiments", "ir")}
    d = write_run_bundle(root, _run(H), run_id=run_id, noise_budget={"mark": "old"}, extra=kinds)
    write_bundle_document(d, "failure_rates", {"mark": "old"})
    (d / "qec").mkdir()
    (d / "qec" / "memory.json").write_text("{}", encoding="utf-8")
    (d / "calibration.qhdl-cal.yaml").write_text("old: 1\n", encoding="utf-8")
    # 寫出這兩個檔案的程式會記下它們；沒有記錄的檔案屬於使用者，不會刪除（R2-V-03）/ the programs that write
    # these two record them; a file without a record is the user's and is never deleted (R2-V-03)
    record_files(d, ("qec/memory.json", "calibration.qhdl-cal.yaml"))
    return d


def test_r2_h_01_every_dashboard_file_is_known_to_belong_to_a_run() -> None:
    assert set(BUNDLE_FILES.values()) - {"manifest.json"} <= set(RUN_FILES)


def test_r2_e_05_saving_another_run_leaves_only_its_files(tmp_path: Path) -> None:
    fresh = _files(_run(X).save(tmp_path / "fresh"))
    d = _full(tmp_path)
    assert _files(d) > fresh
    (d / "notes.txt").write_text("mine", encoding="utf-8")  # 不是執行的檔案，不動 / not a run's file: kept
    _run(X).save(d)
    assert _files(d) == fresh | {"notes.txt"}


def test_r2_h_01_document_bundle_over_a_run(tmp_path: Path) -> None:
    d = _full(tmp_path)
    write_document_bundle(tmp_path, "r", "qec", {"tier": "T2"}, {"qec": {"mark": "new"}})
    assert _files(d) == {"manifest.json", "qec.json"}
    assert RunStore(tmp_path).list_runs()[0]["has"] == ["manifest", "provenance", "qec"]
    # 不合法的文件種類不會先清掉原本的 / a bad document kind does not clear the folder first
    with pytest.raises(ValueError, match="unknown document kind"):
        write_document_bundle(tmp_path, "r", "x", {}, {"nonsense": {}})
    assert _files(d) == {"manifest.json", "qec.json"}


def test_r2_h_01_library_document_run_over_a_run(tmp_path: Path) -> None:
    d = _full(tmp_path)
    save_document_run(d, {"kind": "qec_memory", "seed": 1, "shots_completed": 10}, {"ler": 0.1})
    assert _files(d) == {"manifest.json", "results.json", "provenance.jsonl", "progress.json", "log.jsonl"}


def test_r2_h_01_same_run_keeps_its_documents(tmp_path: Path) -> None:
    d = _full(tmp_path)
    before = _files(d)
    Result.load(d).save(d)
    assert _files(d) == before


def test_r2_h_01_cli_reuses_out(tmp_path: Path) -> None:
    circuits = {}
    for name, gate in (("h", "h"), ("x", "x")):
        circuits[name] = tmp_path / f"{name}.py"
        circuits[name].write_text(
            f"from qcsope import QuantumCircuit\ncircuit = QuantumCircuit(1, 1).{gate}(0).measure(0, 0)\n",
            encoding="utf-8",
        )
    out = tmp_path / "runs" / "ow"
    args = ["--device", str(P1), "--shots", "50", "--out", str(out)]
    assert main(["run", str(circuits["h"]), *args]) == 0
    assert main(["budget", str(out), "--exact"]) == 0
    assert (out / "noise_budget.json").is_file()
    assert main(["run", str(circuits["x"]), *args]) == 0
    assert not (out / "noise_budget.json").exists()


def _part(bundle: Path, stop: int | None) -> Result | None:
    opts = CompileOptions(multiplexing=64)
    return run_resumable(
        p2_backend("ideal"), bell(), 100, bundle, options=opts, chunk_shots=50, stop_after_chunks=stop
    )


def test_r2_e_18_finished_job_is_cleared_unfinished_is_refused(tmp_path: Path) -> None:
    done, half = tmp_path / "done", tmp_path / "half"
    first = _part(done, None)
    assert first is not None
    # 續跑已完成的工作：同一次執行，工作檔留著 / resuming a finished job is the same run; the job files stay
    write_bundle_document(done, "noise_budget", {"mark": "own"})
    again = resume(done)
    assert again is not None
    assert again.counts == first.counts
    assert {"job.json", "progress.json", "noise_budget.json"} <= _files(done)
    other = _run(X)
    other.save(done)
    assert "job.json" not in _files(done)
    assert json.loads((done / "progress.json").read_text(encoding="utf-8"))["shots_completed"] == 50
    with pytest.raises(BackendError, match=r"job\.json"):
        resume(done)
    assert Result.load(done).counts == other.counts

    assert _part(half, 1) is None
    before = _files(half)
    with pytest.raises(BackendError, match="not finished") as ei:
        other.save(half)
    assert ei.value.code == "BACK-E003"
    qasm = tmp_path / "x.qasm"
    qasm.write_text(
        "OPENQASM 3.0;\nqubit[1] q;\nbit[1] c;\nx q[0];\nc[0] = measure q[0];\n", encoding="utf-8"
    )
    assert main(["run", str(qasm), "--device", str(P1), "--shots", "5", "--out", str(half)]) == 1
    assert _files(half) == before
    final = resume(half)
    assert final is not None
    assert final.counts == first.counts


def test_r2_e_04_overlays_with_the_same_file_name(tmp_path: Path) -> None:
    dev = load_device(P1)
    doc = yaml.safe_load(P1.read_text(encoding="utf-8"))
    entry = {"uncertainty": 0.01, "calibrated_at": "2027-03-01T09:00:00Z", "routine": "t"}
    # 不分大小寫也相同的名稱：Windows 上是同一個檔案 / also equal when case is ignored: one file on Windows
    values = {"a/chip.cal.yaml": ("det_r0", 0.5), "b/Chip.cal.yaml": ("det_r1", 0.6)}
    for name, (det, value) in values.items():
        f = tmp_path / name
        f.parent.mkdir()
        cal = {
            "layer": "calibration",
            "applies_to": {"design_hash": dev.design_hash()},
            "entries": {f"{det}.system_efficiency": {"value": value, **entry}},
        }
        f.write_text(yaml.safe_dump(cal), encoding="utf-8")
    doc["overlays"] = {"calibration": list(values)}
    (tmp_path / "d.qhdl.yaml").write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")

    def check(path: Path, seed: int) -> VirtualBackend:
        b = VirtualBackend(path, preset=None, seed=seed)
        for det, value in values.values():
            assert b.realized.resolve(f"{det}.system_efficiency").value_si == value
        return b

    b = check(tmp_path / "d.qhdl.yaml", 1)
    out = b.run(X, 10, seed=1).result().save(tmp_path / "out")
    c = check(out / "device.qhdl.yaml", 1)
    # 存回裝置所在的 bundle：名稱不變、內容不變 / saving over the bundle the device came from
    names = {f for f in _files(out) if f.startswith("overlays/")}
    c.run(X, 20, seed=2).result().save(out)
    check(out / "device.qhdl.yaml", 1)
    assert {f for f in _files(out) if f.startswith("overlays/")} == names
    assert len(names) == 2


@pytest.mark.parametrize("name", ["manifest.json", "results.json", "provenance.jsonl"])
def test_r2_e_12_other_format_versions_are_refused(tmp_path: Path, name: str) -> None:
    d = _run(H).save(tmp_path / "r")
    f = d / name
    text = f.read_text(encoding="utf-8")
    assert "/0.1" in text
    f.write_text(text.replace("/0.1", "/0.2"), encoding="utf-8")
    with pytest.raises(ValueError, match="format version"):
        Result.load(d)
    if name != "provenance.jsonl":
        with pytest.raises(ValueError, match="format version"):
            load_bundle_run(d)
    if name == "manifest.json":
        runs, errors = RunStore(tmp_path).scan()
        assert not runs
        assert "format version" in errors[0]["error"]


def test_r2_e_13_load_then_save_is_a_complete_copy(tmp_path: Path) -> None:
    prog = p2_backend("ideal").compile(bell(), CompileOptions(multiplexing=64))
    res = p2_backend("ideal").run(prog, 50, seed=1).result()
    a = write_run_bundle(tmp_path, res, run_id="a", ideal={"00": 0.5, "11": 0.5}, noise_budget={"x": 1})
    b = Result.load(a).save(tmp_path / "b")
    assert _files(a) == _files(b)
    for name in _files(a) - {"events/decoded-0000.npz", "log.jsonl"}:  # npz 含時間 / npz holds times
        assert (a / name).read_bytes() == (b / name).read_bytes(), name
    assert Result.load(b).counts == res.counts
    # 給了裝置就用它，不混入原本的 overlay / a given device wins and gets none of the old overlays
    c = Result.load(a).save(tmp_path / "c", device=load_device(P1))
    assert load_device(c / "device.qhdl.yaml", preset=None).hash() == load_device(P1).hash()
    # 內容改過的結果不是那次執行 / a result whose content was changed is no longer that run
    other = dataclasses.replace(Result.load(a), decoded=_run(X).decoded)
    assert "tvd" not in json.loads((other.save(tmp_path / "e") / "results.json").read_text(encoding="utf-8"))
