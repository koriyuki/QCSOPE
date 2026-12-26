"""R2-V-03：存入 bundle 資料夾時只刪除或取代 QCSOPE 自己記錄過、而且沒有改過的檔案。

R2-V-03: saving into a bundle folder deletes or replaces only files that QCSOPE has on record as its own and
that are unchanged since.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from fbqc_helpers import bell, p2_backend

from qcsope.backends import VirtualBackend
from qcsope.backends.longrun import run_resumable
from qcsope.cli import main
from qcsope.compiler.compile import CompileOptions
from qcsope.dashboard import write_document_bundle, write_run_bundle
from qcsope.dashboard.bundle import BUNDLE_FILES, CALIBRATION_OVERLAY, write_bundle_document
from qcsope.dashboard.demo import write_demo_runs
from qcsope.errors import BackendError
from qcsope.experiment.presets import device_path
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device
from qcsope.results import Result
from qcsope.results.bundle import DOCUMENTS, record_files, save_document_run

P1 = device_path("p1_single_qubit")
H = QuantumCircuit(1, 1, name="h").h(0).measure(0, 0)
X = QuantumCircuit(1, 1, name="x").x(0).measure(0, 0)


def _run(qc: QuantumCircuit, seed: int = 1, device: Path = P1) -> Result:
    preset = None if device != P1 else "literature_2026"
    return VirtualBackend(device, preset=preset, seed=seed).run(qc, 50, seed=seed).result()


def _tree(d: Path) -> dict[str, bytes]:
    return {f.relative_to(d).as_posix(): f.read_bytes() for f in d.rglob("*") if f.is_file()}


def _put(d: Path, rel: str, text: str) -> bytes:
    f = d / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(text.encode("utf-8"))
    return f.read_bytes()


def _refused(d: Path, save: Callable[[], object], match: str) -> None:
    before = _tree(d)
    with pytest.raises(BackendError, match=match) as e:
        save()
    assert e.value.code == "BACK-E003"
    assert _tree(d) == before


def _as_old_version(d: Path) -> None:
    """舊版寫的 bundle：manifest 沒有檔案記錄 / a bundle of an older version: no file record in the manifest."""
    f = d / "manifest.json"
    man = json.loads(f.read_text(encoding="utf-8"))
    del man["files"]
    f.write_text(json.dumps(man), encoding="utf-8")


def test_r2_v_03_a_the_users_files_next_to_a_run_survive(tmp_path: Path) -> None:
    fresh = set(_tree(_run(X).save(tmp_path / "fresh")))
    d = tmp_path / "proj"
    mine = {
        rel: _put(d, rel, "mine")
        for rel in (
            "overlays/calibration/chipB.qhdl-cal.yaml",
            "qec/mynotes.json",
            "channels/mine.npz",
            "events/mine.npz",
            "notes.txt",
        )
    }
    _run(H).save(d)
    write_bundle_document(d, "noise_budget", {"mark": "old"})
    _run(X).save(d)
    after = _tree(d)
    assert set(after) == fresh | set(mine)  # noise_budget.json 屬於前一次執行 / was the earlier run's
    assert {r: after[r] for r in mine} == mine
    write_document_bundle(tmp_path, "proj", "qec", {"tier": "T2"}, {"qec": {"mark": "new"}})
    assert _tree(d).items() >= mine.items()
    assert set(_tree(d)) == {"manifest.json", "qec.json", *mine}


@pytest.mark.parametrize(
    "manifest", ['{"name": "app"}', '{"dataset_schema": "1.0"}', "[]", "{damaged", '{"schema": "other/0.1"}']
)
def test_r2_v_03_b_a_folder_with_another_programs_manifest_is_left_alone(
    tmp_path: Path, manifest: str
) -> None:
    d = tmp_path / "web"
    for rel in ("manifest.json", "log.jsonl", "experiments.json", "calibration.json"):
        _put(d, rel, manifest if rel == "manifest.json" else "mine")
    res = _run(H)
    match = "not the manifest of a QCSOPE run"
    _refused(d, lambda: res.save(d), match)
    _refused(d, lambda: write_run_bundle(tmp_path, res, run_id="web"), match)
    _refused(d, lambda: write_document_bundle(tmp_path, "web", "qec", {}, {"qec": {}}), match)
    _refused(d, lambda: save_document_run(d, {"seed": 1}, {"x": 1}), match)
    _refused(d, lambda: write_bundle_document(d, "qec", {}), match)


@pytest.mark.parametrize("name", ["results.json", "noise_budget.json", "device.qhdl.yaml", "qec/memory.json"])
def test_r2_v_03_a_users_document_is_never_taken_for_the_new_runs(tmp_path: Path, name: str) -> None:
    """會顯示成新執行文件的檔案：有沒有 manifest 都拒絕 / files that would be shown as documents of the new
    run: refused, with or without a manifest in the folder."""
    d = tmp_path / "r"
    _put(d, name, "{}")
    res = _run(H)
    _refused(d, lambda: res.save(d), name)
    with pytest.raises(BackendError, match=name):
        run_resumable(p2_backend("ideal"), bell(), 10, d)
    (d / name).unlink()
    res.save(d)
    if name in _tree(d):  # 換掉執行寫的檔案 / replace the file the run wrote
        (d / name).unlink()
    _put(d, name, "{}")
    _refused(d, lambda: _run(X).save(d), name)


@pytest.mark.parametrize(
    "name", ["manifest.json", "results.json", "device.qhdl.yaml", "log.jsonl", "noise_budget.json"]
)
def test_r2_v_03_files_edited_after_the_run_survive(tmp_path: Path, name: str) -> None:
    d = tmp_path / "r"
    first = _run(H)
    first.save(d)
    write_bundle_document(d, "noise_budget", {"mark": "old"})
    f = d / name
    text = f.read_text(encoding="utf-8")
    f.write_text(
        json.dumps({**json.loads(text), "note": "mine"}) if name.endswith(".json") else text + "\n",
        encoding="utf-8",
    )
    _refused(d, lambda: _run(X).save(d), name)
    if name != "noise_budget.json":
        _refused(d, lambda: first.save(d), name)  # 同一次執行也不覆寫 / nor by the same run
    else:
        _refused(d, lambda: write_bundle_document(d, "noise_budget", {"mark": "new"}), name)
        first.save(d)  # 不寫這個檔案 / does not write that file
        assert json.loads(f.read_text(encoding="utf-8"))["note"] == "mine"


def test_r2_v_03_edits_that_were_loaded_are_saved_back(tmp_path: Path) -> None:
    """手改的 manifest 讀回後存回：內容都在，不拒絕 / a manifest edited by hand, loaded and saved back: nothing is
    lost, so it is not refused."""
    d = _run(H).save(tmp_path / "r")
    for name in ("manifest.json", "results.json"):
        doc = json.loads((d / name).read_text(encoding="utf-8"))
        (d / name).write_text(json.dumps({**doc, "note": "mine"}), encoding="utf-8")
    Result.load(d).save(d)
    for name in ("manifest.json", "results.json"):
        assert json.loads((d / name).read_text(encoding="utf-8"))["note"] == "mine"
    _run(X).save(d)  # 又是 QCSOPE 寫的內容 / QCSOPE's own content again


def test_r2_v_03_a_bundle_of_an_older_version_is_not_replaced(tmp_path: Path) -> None:
    res = _run(H)
    d = write_run_bundle(tmp_path, res, run_id="r", noise_budget={"mark": "old"})
    _as_old_version(d)
    _refused(d, lambda: _run(X).save(d), "no record of writing")
    _refused(d, lambda: write_document_bundle(tmp_path, "r", "qec", {}, {"qec": {}}), "no record of writing")
    before = set(_tree(d))
    # 同一次執行可以更新，`qcsope budget` 也可以取代它的文件 / the same run may be updated, and `qcsope budget`
    # may replace its document
    write_bundle_document(d, "noise_budget", {"mark": "new"})
    Result.load(d).save(d)
    assert set(_tree(d)) == before
    # 沒有重寫的檔案仍然沒有記錄 / what was not written again still has no record
    _refused(d, lambda: _run(X).save(d), "device.qhdl.yaml")


def test_r2_v_03_a_t2_bundle_with_the_same_id_is_updated(tmp_path: Path) -> None:
    """T2 bundle 的 id 由物理設定決定：重跑同一個實驗會寫回同一個資料夾 / the id of a T2 bundle follows from the
    physical setup: repeating the experiment writes to the same folder."""
    d = tmp_path / "qec-1"

    def save(wall_time_s: float) -> None:
        man = {"id": "qec-1", "seed": 1, "shots_completed": 10, "wall_time_s": wall_time_s}
        save_document_run(d, man, {"ler": 0.1}, documents={"qec/memory.json": {"t": wall_time_s}})

    save(1.0)
    _as_old_version(d)
    save(2.0)
    assert json.loads((d / "qec/memory.json").read_text(encoding="utf-8")) == {"t": 2.0}
    assert json.loads((d / "results.json").read_text(encoding="utf-8"))["ler"] == 0.1


def _device_with_overlay(folder: Path, value: float) -> Path:
    """``folder/p1.qhdl.yaml``，校正 overlay 在 ``folder/overlays/calibration/chip.yaml`` / a device whose
    calibration overlay is ``folder/overlays/calibration/chip.yaml``."""
    entry = {"value": value, "uncertainty": 0.01, "calibrated_at": "2027-03-01T09:00:00Z", "routine": "t"}
    cal = {
        "layer": "calibration",
        "applies_to": {"design_hash": load_device(P1).design_hash()},
        "entries": {"det_r0.system_efficiency": entry},
    }
    _put(folder, "overlays/calibration/chip.yaml", yaml.safe_dump(cal))
    doc = yaml.safe_load(P1.read_text(encoding="utf-8"))
    doc["overlays"] = {"calibration": ["overlays/calibration/chip.yaml"]}
    _put(folder, "p1.qhdl.yaml", yaml.safe_dump(doc, allow_unicode=True))
    return folder / "p1.qhdl.yaml"


def test_r2_v_03_overlays_of_the_users_project(tmp_path: Path) -> None:
    proj, other = tmp_path / "proj", tmp_path / "other"
    own = _device_with_overlay(proj, 0.5)
    mine = _tree(proj)
    # 存進裝置自己的專案資料夾：overlay 就是使用者的檔案 / into the device's own project: the overlay is the
    # user's file
    _run(H, device=own).save(proj)
    assert load_device(proj / "device.qhdl.yaml", preset=None).hash() == load_device(own, preset=None).hash()
    # 同名但內容不同的 overlay 有自己的名稱 / an overlay of the same name with another content gets its own
    third = _device_with_overlay(other, 0.6)
    res = _run(X, device=third)
    res.save(proj)
    back = VirtualBackend(proj / "device.qhdl.yaml", preset=None).realized
    assert back.resolve("det_r0.system_efficiency").value_si == 0.6
    assert _tree(proj).items() >= mine.items()
    # 讀回再存入（整個 bundle 複製）也一樣 / the same when a loaded result, i.e. a whole bundle, is copied
    copied = Result.load(res.save(tmp_path / "a"))
    _run(X).save(proj)
    _refused(proj, lambda: copied.save(proj), "overlays/calibration/chip.yaml")
    _run(X).save(proj)
    assert set(_tree(proj)) == set(mine) | set(_tree(_run(X).save(tmp_path / "fresh")))
    assert _tree(proj).items() >= mine.items()


def test_r2_v_03_a_record_cannot_name_files_outside_the_folder(tmp_path: Path) -> None:
    d = _run(H).save(tmp_path / "r")
    outside = tmp_path / "mine.json"
    outside.write_bytes((d / "circuit.json").read_bytes())
    f = d / "manifest.json"
    man = json.loads(f.read_text(encoding="utf-8"))
    for name in ("../mine.json", str(outside), "x/../../mine.json"):
        man["files"][name] = man["files"]["circuit.json"]
    f.write_text(json.dumps(man), encoding="utf-8")
    _run(X).save(d)
    assert outside.is_file()


def test_r2_v_03_an_interrupted_save_can_be_repeated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    d = tmp_path / "r"
    res = _run(H)

    def stop(*_a: Any, **_kw: Any) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr("qcsope.results.bundle._dump_traces", stop)
        with pytest.raises(KeyboardInterrupt):
            res.save(d)
        assert "circuit.json" in _tree(d)
        other = _run(X)
        with pytest.raises(KeyboardInterrupt):
            other.save(d)  # 取代另一次執行時中斷 / interrupted while replacing another run
        with pytest.raises(KeyboardInterrupt):
            other.save(d)
    other.save(d)
    assert Result.load(d).counts == other.counts
    res.save(d)
    assert Result.load(d).counts == res.counts
    _run(X).save(d)
    assert set(_tree(d)) == set(_tree(_run(X).save(tmp_path / "fresh")))


def test_r2_v_03_a_checkpoint_folder_that_was_reused(tmp_path: Path) -> None:
    """工作完成後資料夾被另一次執行取代；原本的結果再存回時不是「自己的檢查點」/ a finished job's folder was taken
    by another run: saving the job's result there again is not saving into its own checkpoint."""
    d = tmp_path / "job"
    opts = CompileOptions(multiplexing=64)
    final = run_resumable(p2_backend("ideal"), bell(), 20, d, options=opts, chunk_shots=10)
    assert final is not None
    names = set(_tree(d)) - {"job.json"}
    _run(X).save(d)
    write_bundle_document(d, "noise_budget", {"mark": "of x"})
    final.save(d)
    assert set(_tree(d)) == names
    # 資料夾刪掉後開始另一個工作：它的進度不屬於原本的結果 / the folder was deleted and another job started in it:
    # its progress is not the old result's
    shutil.rmtree(d)
    assert (
        run_resumable(
            p2_backend("ideal"), bell(), 20, d, options=opts, seed=9, chunk_shots=10, stop_after_chunks=1
        )
        is None
    )
    _refused(d, lambda: final.save(d), "not finished")


def test_r2_v_03_calibrate_and_budget_over_their_own_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "runs" / "cal"
    argv = ["calibrate", "--device", str(P1), "--mocklab", "--routines", "mzi_fringe", "--shots", "200"]
    argv += ["--out", str(out)]
    assert main(argv) == 0
    assert main(argv) == 0
    assert set(_tree(out)) == {"manifest.json", "calibration.json", CALIBRATION_OVERLAY}
    edited = _put(out, CALIBRATION_OVERLAY, (out / CALIBRATION_OVERLAY).read_text("utf-8") + "# mine\n")
    capsys.readouterr()
    assert main(argv) == 1
    assert CALIBRATION_OVERLAY in capsys.readouterr().err
    assert (out / CALIBRATION_OVERLAY).read_bytes() == edited

    d = write_run_bundle(tmp_path / "runs", _run(H), run_id="h")
    for _ in range(2):
        assert main(["budget", str(d), "--exact"]) == 0
    _put(d, "noise_budget.json", "{}")
    assert main(["budget", str(d), "--exact"]) == 1
    assert (d / "noise_budget.json").read_bytes() == b"{}"


def test_r2_v_03_calibrate_keeps_measurements_and_run_apart(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """量測資料與 run bundle 各有 manifest.json，不能共用資料夾 / measurements and run bundle each have a
    manifest.json and cannot share a folder."""
    out = str(tmp_path / "cal")
    assert main(["calibrate", "--device", str(P1), "--save-data", out, "--out", out]) == 2
    assert "different folders" in capsys.readouterr().err
    assert not (tmp_path / "cal").exists()


def test_r2_v_03_the_demo_checks_its_runs_first(tmp_path: Path) -> None:
    _put(tmp_path, "qec-p2/qec.json", "mine")
    _refused(tmp_path, lambda: write_demo_runs(tmp_path), r"qec\.json")


def test_r2_v_03_every_file_a_page_reads_is_checked() -> None:
    assert {*BUNDLE_FILES.values(), CALIBRATION_OVERLAY, "qec/memory.json", "qec/block.json"} <= set(
        DOCUMENTS
    )


def test_r2_v_03_the_record_is_not_part_of_the_run(tmp_path: Path) -> None:
    res = _run(H)
    d = res.save(tmp_path / "r")
    man = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    assert set(man["files"]) == set(_tree(d))
    assert Result.load(d).manifest == json.loads(json.dumps(res.manifest))
    record_files(d, ["gone.json"])  # 不存在的檔案不記錄 / a file that is not there is not recorded
    assert json.loads((d / "manifest.json").read_text(encoding="utf-8")) == man
