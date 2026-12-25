"""儀表板開箱即用：裝置資料夾解析、/api/status 與空資料時的提示、示範 run。

The dashboard works out of the box: device-folder resolution, ``/api/status`` with hints when there is
no data, and the demo runs (``qcsope dashboard --demo``).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from qcsope.cli import _dashboard_report
from qcsope.dashboard import DeviceStore, RunStore
from qcsope.dashboard.server import DEFAULT_DEVICES, HINTS, resolve_devices, status_doc

ROOT = Path(__file__).resolve().parents[2]


def test_resolve_devices_prefers_explicit_then_cwd_then_bundled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert resolve_devices(tmp_path) == tmp_path.resolve()
    monkeypatch.chdir(tmp_path)  # 沒有 ./devices → 隨套件的 devices/ / no ./devices → the bundled one
    assert resolve_devices(None) == DEFAULT_DEVICES
    assert DEFAULT_DEVICES == ROOT / "devices"
    local = tmp_path / "devices" / "photonic"
    local.mkdir(parents=True)
    shutil.copy(ROOT / "devices/photonic/p1_single_qubit.qhdl.yaml", local)
    assert resolve_devices(None) == (tmp_path / "devices").resolve()


def test_status_reports_folders_counts_and_hints(tmp_path: Path) -> None:
    empty = status_doc(RunStore(tmp_path / "runs"), DeviceStore(tmp_path / "nope", presets=(None,)))
    folder = str((tmp_path / "runs").resolve())
    assert empty["runs"] == {"dir": folder, "exists": False, "n_runs": 0, "errors": []}
    assert empty["devices"]["exists"] is False
    assert empty["devices"]["n_devices"] == 0
    assert empty["hints"] == HINTS
    assert "--demo" in HINTS["runs"]
    ok = DeviceStore(DEFAULT_DEVICES / "photonic", presets=(None,)).status()
    assert ok["exists"]
    assert ok["n_devices"] >= ok["n_files"] - 1 > 0


def test_device_store_records_load_errors(tmp_path: Path) -> None:
    (tmp_path / "broken.qhdl.yaml").write_text("qhdl_version: '0.1'\ndevice: [", encoding="utf-8")
    st = DeviceStore(tmp_path, presets=(None,)).status()
    assert st["n_files"] == 1
    assert st["n_devices"] == 0
    assert st["errors"][0]["file"] == "broken.qhdl.yaml"


def test_cli_report_explains_empty_folders(tmp_path: Path) -> None:
    lines = "\n".join(_dashboard_report(tmp_path / "runs", tmp_path / "devices"))
    assert str(tmp_path / "runs") in lines
    assert HINTS["runs"] in lines
    assert "folder not found" in lines
    lines = "\n".join(_dashboard_report(tmp_path, DEFAULT_DEVICES))
    assert "⚠ 資料夾不存在" not in lines


def test_api_status_route(tmp_path: Path) -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from qcsope.dashboard import create_app

    client = TestClient(create_app(tmp_path, tmp_path / "missing"), base_url="http://127.0.0.1:8765")
    st = client.get("/api/status").json()
    assert st["runs"]["n_runs"] == 0
    assert st["devices"]["exists"] is False
    page = client.get("/").text
    assert 'id="setup-banner"' in page


def test_demo_runs_fill_every_page(tmp_path: Path) -> None:
    from qcsope.dashboard.demo import DEMO_RUNS, write_demo_runs

    write_demo_runs(tmp_path)
    runs = {r["id"]: r for r in RunStore(tmp_path).list_runs()}
    assert set(runs) == set(DEMO_RUNS)
    assert {"noise_budget", "results"} <= set(runs["h-p1"]["has"])
    assert "failure_rates" in runs["bell-p2"]["has"]
    assert "qec" in runs["qec-p2"]["has"]
    assert "calibration" in runs["cal-b1"]["has"]
    assert "experiments" in runs["experiments"]["has"]
