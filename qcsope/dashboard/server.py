"""本機儀表板伺服器（FastAPI + Uvicorn，只綁定 127.0.0.1；spec §20）。

Local dashboard server (FastAPI + Uvicorn, bound to 127.0.0.1 only; spec §20).

需要 ``pip install qcsope[dashboard]`` / needs the ``dashboard`` extra.
"""

from __future__ import annotations

import importlib
from importlib import resources
from pathlib import Path
from typing import Any

from qcsope.dashboard.api import RunNotFoundError, RunStore

__all__ = ["HOST", "create_app", "serve", "static_dir"]

#: 伺服器只綁定本機 / the server binds to localhost only.
HOST = "127.0.0.1"


def static_dir() -> Path:
    """前端檔案（原生 ES modules + vendored Plotly.js）/ front-end files."""
    return Path(str(resources.files("qcsope.dashboard") / "static"))


def _require(module: str = "fastapi") -> Any:
    try:
        return importlib.import_module(module)
    except ImportError as e:  # pragma: no cover - 依安裝而定 / depends on the install
        raise ImportError(
            "儀表板需要 fastapi 與 uvicorn：pip install 'qcsope[dashboard]' / the dashboard needs "
            "fastapi and uvicorn: pip install 'qcsope[dashboard]'"
        ) from e


def create_app(runs: str | Path) -> Any:
    """建立 FastAPI app / build the FastAPI app.

    REST（全部 JSON）/ REST (all JSON):
    ``GET /api/runs``、``GET /api/runs/{id}/{manifest|results|noise_budget|failure_rates}``。
    """
    fastapi = _require()
    responses = _require("fastapi.responses")
    staticfiles = _require("fastapi.staticfiles")
    store = RunStore(runs)
    app = fastapi.FastAPI(title="QCSOPE dashboard", version="1")

    def list_runs() -> list[dict[str, Any]]:
        return store.list_runs()

    app.add_api_route("/api/runs", list_runs, methods=["GET"])

    def route(kind: str) -> Any:
        def handler(run_id: str) -> dict[str, Any]:
            try:
                return store.document(run_id, kind)
            except RunNotFoundError as e:
                raise fastapi.HTTPException(status_code=404, detail=f"not found: {e}") from e

        handler.__name__ = f"get_{kind}"
        return handler

    for kind in ("manifest", "results", "noise_budget", "failure_rates"):
        app.add_api_route(f"/api/runs/{{run_id}}/{kind}", route(kind), methods=["GET"])

    static = static_dir()

    def index() -> Any:
        return responses.FileResponse(static / "index.html")

    app.add_api_route("/", index, methods=["GET"])
    app.mount("/static", staticfiles.StaticFiles(directory=static), name="static")
    return app


def serve(runs: str | Path = "runs", port: int = 8765) -> None:  # pragma: no cover - 互動 / interactive
    """啟動伺服器（http://127.0.0.1:port）/ start the server."""
    _require()
    uvicorn = _require("uvicorn")
    uvicorn.run(create_app(runs), host=HOST, port=int(port), log_level="warning")
