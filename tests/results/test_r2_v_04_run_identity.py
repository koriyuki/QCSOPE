"""R2-V-04：改了 ``Result.manifest`` 的欄位（例如加備註）仍是同一次執行，存檔時不丟掉它的文件。

R2-V-04: a result whose manifest was edited (a note, say) is still the same run; saving it loses none of its
documents.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from qcsope.backends import VirtualBackend
from qcsope.dashboard import write_run_bundle
from qcsope.dashboard.bundle import write_bundle_document
from qcsope.experiment.presets import device_path
from qcsope.frontend import QuantumCircuit
from qcsope.results import Result

X = QuantumCircuit(1, 1, name="x").x(0).measure(0, 0)


def _run(preset: str, seed: int) -> Result:
    vb = VirtualBackend(device_path("p1_single_qubit"), preset=preset, seed=1)
    return vb.run(X, 50, seed=seed).result()


def _files(d: Path) -> set[str]:
    return {f.relative_to(d).as_posix() for f in d.rglob("*") if f.is_file()}


def _manifest(d: Path) -> dict[str, Any]:
    return dict(json.loads((d / "manifest.json").read_text(encoding="utf-8")))


@pytest.mark.parametrize(
    "edit",
    [{"note": "cooldown 7"}, {"circuit": "renamed", "warnings": []}, {"created": "later", "tier": "T9"}],
)
def test_r2_v_04_an_edited_manifest_keeps_the_runs_documents(tmp_path: Path, edit: dict[str, Any]) -> None:
    d = write_run_bundle(tmp_path, _run("ideal", 1), run_id="z", noise_budget={"mark": "own"})
    before = _files(d)
    assert {"circuit.json", "device.qhdl.yaml", "realized_device.json", "noise_budget.json"} <= before
    r = Result.load(d)
    r.manifest.update(edit)
    copy = r.save(tmp_path / "copy")  # 另一個資料夾：完整的複本 / another folder: a complete copy
    assert _files(copy) == before
    r.save(d)
    assert _files(d) == before
    r.manifest["note"] = "changed again"
    r.save(d)
    assert _files(d) == before
    for path in (copy, d):
        man = _manifest(path)
        assert {k: man[k] for k in edit if k != "note"} == {k: v for k, v in edit.items() if k != "note"}
    assert _manifest(d)["note"] == "changed again"


def test_r2_v_04_a_result_without_a_wall_time(tmp_path: Path) -> None:
    d = Result.from_probabilities({"0": 0.25, "1": 0.75}).save(tmp_path / "e")
    write_bundle_document(d, "noise_budget", {"mark": "own"})
    before = _files(d)
    r = Result.load(d)
    r.manifest["note"] = "mine"
    r.save(d)
    assert _files(d) == before
    assert _files(r.save(tmp_path / "copy")) == before - {"progress.json"} | {"progress.json"}
    Result.from_probabilities({"0": 0.5, "1": 0.5}).save(d)  # 內容不同：另一個結果 / another result
    assert _files(d) == before - {"noise_budget.json"}


def test_r2_v_04_equal_counts_are_not_the_same_run(tmp_path: Path) -> None:
    """理想裝置上的兩次執行計數相同，但不是同一次 / two runs on an ideal device give equal counts but are two
    runs."""
    a, b = _run("ideal", 1), _run("ideal", 2)
    assert a.counts == b.counts
    d = a.save(tmp_path / "r")
    write_bundle_document(d, "noise_budget", {"mark": "of a"})
    b.save(d)
    assert "noise_budget.json" not in _files(d)
    loaded = Result.load(d)
    a.save(d)
    copy = loaded.save(tmp_path / "copy")  # 來源現在是 a，不混入它的文件 / its source holds run a now
    assert "circuit.json" not in _files(copy)
