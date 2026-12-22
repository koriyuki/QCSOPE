"""``NoiseBudget.show()`` 開啟儀表板（spec §17、§19.1：``res.noise_budget().show()`` opens the
dashboard page for this result）。

把 noise budget 寫成一個只有文件的 run bundle（:func:`runs_dir`），在背景執行緒啟動本機儀表板（每個
資料夾一個），再以瀏覽器開啟 ``/?run=<id>#noise``。環境變數 ``QCSOPE_DASHBOARD=off`` 時不開啟（測試
與無頭環境），``show()`` 仍回傳文字摘要。

``NoiseBudget.show()`` opens the dashboard: the budget is written as a document-only run bundle under
:func:`runs_dir`, a local dashboard is started in a background thread (one per folder), and the
browser opens ``/?run=<id>#noise``. With ``QCSOPE_DASHBOARD=off`` nothing is opened (tests,
headless use); ``show()`` still returns the text summary.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import socket
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

from qcsope.analysis.noise_budget import NoiseBudget, register_viewer
from qcsope.dashboard.bundle import write_document_bundle
from qcsope.dashboard.server import HOST, _require, create_app

__all__ = ["dashboard_enabled", "open_noise_budget", "runs_dir"]

#: 資料夾 → 已啟動的儀表板網址 / folder → URL of the dashboard started for it
_SERVERS: dict[str, str] = {}
_LOCK = threading.Lock()


def runs_dir() -> Path:
    """``$QCSOPE_RUNS_DIR``，未設定時 ``~/.qcsope/runs``（與長時間執行的檢查點相同）/ the runs folder."""
    env = os.environ.get("QCSOPE_RUNS_DIR")
    return Path(env) if env else Path.home() / ".qcsope" / "runs"


def dashboard_enabled() -> bool:
    """``QCSOPE_DASHBOARD`` 不是 ``off``／``0``／``false`` / whether ``show()`` opens the dashboard."""
    return os.environ.get("QCSOPE_DASHBOARD", "on").strip().lower() not in ("off", "0", "false", "no")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((HOST, 0))
        return int(s.getsockname()[1])


def _ensure_server(root: Path) -> str:
    """在背景執行緒啟動 ``root`` 的儀表板（已啟動則沿用）/ start (or reuse) the dashboard for ``root``."""
    key = str(root.resolve())
    with _LOCK:
        if key in _SERVERS:
            return _SERVERS[key]
        uvicorn = _require("uvicorn")
        port = _free_port()
        config = uvicorn.Config(create_app(root), host=HOST, port=port, log_level="warning")
        server = uvicorn.Server(config)
        threading.Thread(target=server.run, name=f"qcsope-dashboard-{port}", daemon=True).start()
        deadline = time.monotonic() + 10.0
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        url = f"http://{HOST}:{port}"
        _SERVERS[key] = url
        return url


def open_noise_budget(nb: NoiseBudget, root: str | Path | None = None) -> str:
    """寫入 bundle、啟動儀表板並開啟 Noise 頁；回傳網址 / write the bundle, start the dashboard and
    open the Noise page; returns the URL."""
    folder = Path(root) if root is not None else runs_dir()
    doc = nb.to_json()
    stamp = _dt.datetime.now(_dt.UTC).strftime("%Y%m%dT%H%M%S")
    digest = hashlib.sha256(json.dumps(doc, sort_keys=True, default=str).encode()).hexdigest()[:8]
    run_id = f"noise-budget-{stamp}-{digest}"
    manifest: dict[str, Any] = {"source": "simulation", "metric": nb.metric, "method": nb.method}
    if nb.platform_label:
        manifest["platform_label"] = nb.platform_label
    write_document_bundle(
        folder, run_id, "noise_budget", manifest, {"noise_budget": doc}, name=f"noise budget: {nb.metric}"
    )
    url = f"{_ensure_server(folder)}/?run={run_id}#noise"
    webbrowser.open(url)
    return url


def _viewer(nb: NoiseBudget) -> str | None:
    return open_noise_budget(nb) if dashboard_enabled() else None


register_viewer(_viewer)
