"""UI-02、UI-14：損壞的 bundle 與不合法的請求只影響自己，不讓儀表板停擺或回 HTTP 500。

UI-02, UI-14: a damaged bundle or a malformed request affects only itself; the dashboard keeps working and
never answers HTTP 500.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from qcsope.analysis.what_if import load_bundle_run
from qcsope.backends import VirtualBackend
from qcsope.dashboard import RunStore, write_run_bundle
from qcsope.experiment.presets import device_path
from qcsope.frontend import QuantumCircuit
from qcsope.results.bundle import write_text_atomic

GOOD = b'{"schema": "x"}'


@pytest.fixture(scope="module")
def h_run(tmp_path_factory: pytest.TempPathFactory) -> Path:
    qc = QuantumCircuit(1, 1, name="h")
    qc.h(0).measure(0, 0)
    vb = VirtualBackend(device_path("p1_single_qubit"), preset="literature_2026", seed=3)
    return write_run_bundle(tmp_path_factory.mktemp("src"), vb.run(qc, 100, seed=1).result(), run_id="h")


@pytest.fixture
def runs(tmp_path: Path, h_run: Path) -> Path:
    for name in ("good", "bad"):
        shutil.copytree(h_run, tmp_path / name)
    return tmp_path


def _client(runs: Path) -> Any:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from qcsope.dashboard import create_app

    return TestClient(create_app(runs, None), base_url="http://127.0.0.1:8765", raise_server_exceptions=False)


@pytest.mark.parametrize("content", [b"", b'{"schema": "x", "na', b'{"a": 1}', b"[1]", b"\xff\xfe{\x00"])
def test_bug_ui_02_one_damaged_manifest_does_not_hide_the_other_runs(runs: Path, content: bytes) -> None:
    from qcsope.cli import _dashboard_report

    (runs / "bad" / "manifest.json").write_bytes(content)
    found, errors = RunStore(runs).scan()
    assert [r["id"] for r in found] == ["good"]
    assert [e["id"] for e in errors] == ["bad"]
    assert "manifest.json" in errors[0]["error"]
    report = "\n".join(_dashboard_report(runs, runs / "none"))  # 啟動時 / at start-up
    assert "(1 個 run / runs)" in report
    assert "skipped bad" in report
    client = _client(runs)
    assert [r["id"] for r in client.get("/api/runs").json()] == ["good"]
    status = client.get("/api/status").json()["runs"]
    assert status["n_runs"] == 1
    assert [e["id"] for e in status["errors"]] == ["bad"]


def test_bug_ui_02_datasets_are_not_runs_and_a_bom_is_read(runs: Path) -> None:
    """``calibrate --save-data runs/x`` 寫的資料集也有 manifest.json / a dataset has a manifest.json too."""
    (runs / "data1").mkdir()
    (runs / "data1" / "manifest.json").write_text('{"dataset_schema": "1.0"}', "utf-8")
    man = (runs / "bad" / "manifest.json").read_bytes()
    (runs / "bad" / "manifest.json").write_bytes(b"\xef\xbb\xbf" + man)
    found, errors = RunStore(runs).scan()
    assert {r["id"] for r in found} == {"good", "bad"}
    assert errors == []


def test_bug_ui_02_a_saved_dataset_is_recognised(tmp_path: Path) -> None:
    from qcsope.integration.dataset import MeasurementDataset

    data = MeasurementDataset("simulation", "d", "chip", "2026-12-01T00:00:00+00:00", ())
    data.save(tmp_path / "runs" / "data1")
    assert RunStore(tmp_path / "runs").scan() == ([], [])


def test_bug_ui_02_readers_never_see_a_half_written_file(tmp_path: Path) -> None:
    f = tmp_path / "manifest.json"
    text = json.dumps({"schema": "x", "pad": "x" * 200_000})
    write_text_atomic(f, text)
    stop = threading.Event()
    broken: list[str] = []

    def read() -> None:
        while not stop.is_set():
            try:
                json.loads(f.read_text("utf-8"))
            except PermissionError:  # Windows：正在改名的瞬間 / at the moment of the rename
                pass
            except ValueError as e:
                broken.append(str(e))

    th = threading.Thread(target=read)
    th.start()
    try:
        for _ in range(60):
            write_text_atomic(f, text)
    finally:
        stop.set()
        th.join()
    assert broken == []
    assert [p.name for p in tmp_path.iterdir()] == ["manifest.json"]  # 沒有留下暫存檔 / no temporary left


@pytest.mark.parametrize("held_s", [5.0, 60.0])
def test_bug_ui_02_a_file_held_open_on_windows_is_replaced_once_it_is_free(
    held_s: float, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    f = tmp_path / "results.json"
    f.write_text("old", encoding="utf-8")
    now, replace = [0.0], os.replace

    def busy(src: Path, dst: Path) -> None:
        if now[0] < held_s:
            raise PermissionError(13, "Access is denied")
        replace(src, dst)

    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    monkeypatch.setattr("qcsope.results.bundle.time", clock)
    monkeypatch.setattr("qcsope.results.bundle.os.replace", busy)
    if held_s < 10.0:
        write_text_atomic(f, "new")
        assert f.read_text("utf-8") == "new"
    else:  # 一直沒有放開：說出錯誤，保留舊檔 / never let go: an error, and the old file stays
        with pytest.raises(PermissionError):
            write_text_atomic(f, "new")
        assert f.read_text("utf-8") == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["results.json"]


@pytest.mark.parametrize(
    ("name", "content", "urls"),
    [
        ("results.json", b'{"schema": "x", "acc', ("results",)),
        ("circuit.json", b"", ("circuit",)),
        ("provenance.jsonl", b'{"a":', ("provenance", "shots/0")),
        ("provenance.jsonl", b'{"schema": "x"}\n', ("provenance", "shots/0")),
        ("events/part-0000.npz", b"PK\x03\x04abc", ("events", "shots/0")),
        ("events/part-0000.npz", b"", ("events", "shots/0")),
        ("events/decoded-0000.npz", b"", ("shots/0", "provenance")),
        ("events/decoded-0000.npz", b"PK\x03\x04abc", ("shots/0", "provenance")),
    ],
)
def test_bug_ui_14_damaged_files_are_422_with_the_file_name(
    runs: Path, name: str, content: bytes, urls: tuple[str, ...]
) -> None:
    client = _client(runs)
    for url in urls:
        assert client.get(f"/api/runs/bad/{url}").status_code == 200
    (runs / "bad" / name).write_bytes(content)
    for url in urls:
        r = client.get(f"/api/runs/bad/{url}")
        assert r.status_code == 422, (url, r.text)
        assert Path(name).name in r.json()["detail"]
        assert client.get(f"/api/runs/good/{url}").status_code == 200


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("circuit.json", GOOD),
        ("circuit.json", b"{"),
        ("results.json", b"{"),
        ("results.json", b'{"schema": "x", "counts": {"0": "x"}}'),
        ("results.json", b'{"schema": "x", "counts": [1]}'),
        ("device.qhdl.yaml", b"a: ["),
        ("device.qhdl.yaml", b"qhdl_version: '0.2'\n"),
    ],
)
def test_bug_ui_14_a_run_that_cannot_be_rebuilt_says_why(runs: Path, name: str, content: bytes) -> None:
    (runs / "bad" / name).write_bytes(content)
    r = _client(runs).get("/api/runs/bad/what_if")
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["supported"] is False
    assert doc["reason"]


def test_bug_ui_14_rebuild_errors_name_the_bundle(runs: Path) -> None:
    (runs / "bad" / "circuit.json").write_bytes(GOOD)
    with pytest.raises(ValueError, match="bad"):
        load_bundle_run(runs / "bad")


BAD_JOBS: list[Any] = [
    {"knob": "cryo_epsilon", "value": None},
    {"knob": "cryo_epsilon", "value": "abc"},
    {"knob": "cryo_epsilon", "value": [1]},
    {"preset": "E3", "kwargs": [1]},
    {"preset": "E3", "kwargs": "ab"},
    {"run": "good", "what_if": {"detector_efficiency": None}},
    {"run": "good", "what_if": {"detector_efficiency": [1]}},
    {"run": "good", "what_if": {"detector_efficiency": 0.9}, "shots": "x"},
    {"run": "good", "what_if": {"detector_efficiency": 0.9}, "shots": float("inf")},
]


@pytest.mark.parametrize("body", BAD_JOBS)
def test_bug_ui_14_malformed_job_requests_are_422(runs: Path, body: Any) -> None:
    r = _client(runs).post(
        "/api/experiments", content=json.dumps(body), headers={"Content-Type": "application/json"}
    )
    assert r.status_code == 422, r.text
    assert r.json()["detail"]


@pytest.mark.parametrize("body", [{"use": [1]}, {"use": {"a": 1}}, {"use": None}, {"use": "nope"}, {}, [1]])
def test_bug_ui_14_malformed_pack_requests_are_4xx(runs: Path, body: Any) -> None:
    r = _client(runs).post("/api/datapacks", json=body)
    assert r.status_code in (400, 404), r.text


def test_bug_ui_14_a_linked_run_folder_is_readable(runs: Path, h_run: Path) -> None:
    try:
        os.symlink(h_run, runs / "lnk", target_is_directory=True)
    except OSError:  # Windows 需要權限 / needs a privilege on Windows
        pytest.skip("cannot create symbolic links here / 此處無法建立符號連結")
    store = RunStore(runs)
    assert "lnk" in {r["id"] for r in store.list_runs()}
    assert store.document("lnk", "manifest") == store.document("good", "manifest")
