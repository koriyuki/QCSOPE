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
from qcsope.dashboard.bundle import SCHEMAS, BundleFileError
from qcsope.dashboard.devices import (
    DeviceNotFoundError,
    DeviceStore,
    component_info,
    data_packs_doc,
    device_assembly,
    device_layout,
    device_model,
    device_twin,
)
from qcsope.dashboard.guard import LocalOnly, content_security_policy
from qcsope.dashboard.jobs import JobError, JobManager
from qcsope.errors import HardwareError, QCSOPEError
from qcsope.hardware import DEFAULT_PRESET
from qcsope.integration.datapack import activate, discover
from qcsope.resources import data_dir

__all__ = [
    "DEFAULT_DEVICES",
    "HINTS",
    "HOST",
    "create_app",
    "resolve_devices",
    "serve",
    "static_dir",
    "status_doc",
]

#: 伺服器只綁定本機 / the server binds to localhost only.
HOST = "127.0.0.1"
#: 隨套件附上的裝置目錄（repo 或 wheel）/ the device directory that comes with the package.
DEFAULT_DEVICES = data_dir("devices")

#: 沒有資料時建議的指令 / commands suggested when there is no data
HINTS = {
    "runs": "qcsope dashboard --demo",
    "devices": "qcsope dashboard --devices <QCSOPE 資料夾 / repo folder>/devices",
}


def resolve_devices(devices: str | Path | None) -> Path:
    """裝置目錄：明確指定者優先，其次是目前資料夾的 ``devices/``，最後是隨套件的 ``devices/``。

    The device directory: an explicit path wins, then ``./devices`` if it holds QHDL files, then the
    ``devices/`` that comes with the package.
    """
    if devices is not None:
        return Path(devices).expanduser().resolve()
    here = Path.cwd() / "devices"
    if here.is_dir() and any(here.rglob("*.qhdl.yaml")):
        return here.resolve()
    return DEFAULT_DEVICES


def status_doc(store: RunStore, dstore: DeviceStore) -> dict[str, Any]:
    """``GET /api/status``：搜尋的資料夾與數量，空的時候附上建議指令 / folders, counts and hints."""
    runs_dir = store.root.resolve()
    runs, errors = store.scan()
    return {
        "runs": {
            "dir": str(runs_dir),
            "exists": runs_dir.is_dir(),
            "n_runs": len(runs),
            "errors": errors,
        },
        "devices": dstore.status(),
        "hints": HINTS,
    }


def static_dir() -> Path:
    """前端檔案（原生 ES modules + vendored Plotly.js）/ front-end files.

    原始碼在 repo 的 ``web/``（spec §23.1）；wheel 把它打包成 ``qcsope/dashboard/static``。
    The sources live in the repository's ``web/`` (spec §23.1); the wheel ships them as
    ``qcsope/dashboard/static``.
    """
    packaged = Path(str(resources.files("qcsope.dashboard") / "static"))
    if packaged.is_dir():
        return packaged
    return Path(__file__).resolve().parents[2] / "web"


def _require(module: str = "fastapi") -> Any:
    try:
        return importlib.import_module(module)
    except ImportError as e:  # pragma: no cover - 依安裝而定 / depends on the install
        raise ImportError(
            "儀表板需要 fastapi 與 uvicorn：pip install 'qcsope[dashboard]' / the dashboard needs "
            "fastapi and uvicorn: pip install 'qcsope[dashboard]'"
        ) from e


def create_app(runs: str | Path, devices: str | Path | None = DEFAULT_DEVICES) -> Any:
    """建立 FastAPI app / build the FastAPI app.

    REST（全部 JSON；spec §20.2）/ REST (all JSON):

    * ``GET /api/runs``、``GET /api/runs/{id}/{manifest|results|noise_budget|failure_rates|qec|
      calibration|experiments|provenance|circuit|program|ir}``
    * ``GET /api/runs/{id}/events?offset&limit``（分頁 EventBatch / paged EventBatch）、
      ``GET /api/runs/{id}/what_if``（noise budget 滑桿 / noise-budget sliders）、
      ``GET /api/runs/{id}/shots/{k}``（單一 shot 的溯源 / one shot's provenance）
    * ``GET /api/devices``、``GET /api/devices/{hash}/layout``、``…/twin``（``?run=id``：含該 run 自己的校正 / with
      the calibration of that run）、``…/components/{id}``
    * ``GET /api/devices/{hash}/assembly``（整機 3D 組裝 / the 3D machine）、``…/models/{sha}``（CAD glTF）
    * ``GET /api/datapacks``、``POST /api/datapacks`` ``{"use": 名稱}``：切換替代／真實資料包 / switch
      between the stand-in and real data packs
    * ``POST /api/experiments`` → job（含 ``{"run": id, "what_if": {...}}``）、``GET /api/jobs/{id}`` →
      ``{status, progress, result}``

    只接受本機名稱的請求；POST 的內容必須是 ``application/json``（:mod:`qcsope.dashboard.guard`）/ only requests
    to local host names are answered, and a POST needs ``application/json`` (:mod:`qcsope.dashboard.guard`).
    """
    fastapi = _require()
    responses = _require("fastapi.responses")
    staticfiles = _require("fastapi.staticfiles")
    store = RunStore(runs)
    dstore = DeviceStore(devices, presets=(None, "ideal", DEFAULT_PRESET))
    jobs = JobManager(dstore.by_file, store.bundle_dir)
    app = fastapi.FastAPI(title="QCSOPE dashboard", version="2")
    app.state.jobs = jobs
    app.add_middleware(LocalOnly)

    def damaged_file(request: Any, exc: Exception) -> Any:
        """bundle 檔案損壞：422 與說明，不是伺服器錯誤 / a damaged bundle file: 422, not a server error."""
        return responses.JSONResponse({"detail": str(exc)}, status_code=422)

    app.add_exception_handler(BundleFileError, damaged_file)

    def not_found(e: Exception) -> Any:
        return fastapi.HTTPException(status_code=404, detail=f"not found: {e}")

    def list_runs() -> list[dict[str, Any]]:
        return store.list_runs()

    app.add_api_route("/api/runs", list_runs, methods=["GET"])

    def status() -> dict[str, Any]:
        return status_doc(store, dstore)

    app.add_api_route("/api/status", status, methods=["GET"])

    def route(kind: str) -> Any:
        def handler(run_id: str) -> dict[str, Any]:
            try:
                return store.document(run_id, kind)
            except RunNotFoundError as e:
                raise not_found(e) from e

        handler.__name__ = f"get_{kind}"
        return handler

    for kind in SCHEMAS:
        app.add_api_route(f"/api/runs/{{run_id}}/{kind}", route(kind), methods=["GET"])

    def events(run_id: str, offset: int = 0, limit: int = 1000) -> dict[str, Any]:
        try:
            return store.events(run_id, offset, limit)
        except RunNotFoundError as e:
            raise not_found(e) from e
        except ValueError as e:
            raise fastapi.HTTPException(status_code=422, detail=str(e)) from e

    def what_if_knobs(run_id: str) -> dict[str, Any]:
        from qcsope.analysis.what_if import bundle_knobs

        try:
            d = store.bundle_dir(run_id)
        except RunNotFoundError as e:
            raise not_found(e) from e
        try:
            return {"schema": "qcsope.what_if_knobs/0.1", **bundle_knobs(d)}
        except (OSError, ValueError, QCSOPEError) as e:
            # 無法重建（缺少或損壞的 circuit.json／device.qhdl.yaml）不是錯誤，頁面顯示說明 / not rebuildable
            return {"schema": "qcsope.what_if_knobs/0.1", "supported": False, "knobs": [], "reason": str(e)}

    def shot(run_id: str, k: int) -> dict[str, Any]:
        try:
            return store.shot(run_id, k)
        except RunNotFoundError as e:
            raise not_found(e) from e
        except ValueError as e:
            raise fastapi.HTTPException(status_code=422, detail=str(e)) from e

    app.add_api_route("/api/runs/{run_id}/events", events, methods=["GET"])
    app.add_api_route("/api/runs/{run_id}/shots/{k}", shot, methods=["GET"])
    app.add_api_route("/api/runs/{run_id}/what_if", what_if_knobs, methods=["GET"])

    # -- devices --------------------------------------------------------------------------------------
    def list_devices() -> list[dict[str, Any]]:
        return dstore.list_devices()

    def layout(device_hash: str) -> dict[str, Any]:
        try:
            return device_layout(dstore.realized(device_hash))
        except DeviceNotFoundError as e:
            raise not_found(e) from e

    def assembly(device_hash: str) -> dict[str, Any]:
        try:
            return device_assembly(dstore.realized(device_hash).device)
        except DeviceNotFoundError as e:
            raise not_found(e) from e
        except HardwareError as e:
            raise fastapi.HTTPException(status_code=422, detail=str(e)) from e

    def model(device_hash: str, sha: str) -> Any:
        try:
            glb = device_model(dstore.realized(device_hash).device, sha)
        except (DeviceNotFoundError, KeyError) as e:
            raise not_found(e) from e
        return responses.Response(content=glb, media_type="model/gltf-binary")

    def twin(device_hash: str, run: str = "") -> dict[str, Any]:
        try:
            return device_twin(
                dstore.realized(device_hash), calibration=store.calibration(run) if run else None
            )
        except (DeviceNotFoundError, RunNotFoundError) as e:
            raise not_found(e) from e

    def component(device_hash: str, cid: str) -> dict[str, Any]:
        try:
            return component_info(dstore.realized(device_hash), cid)
        except DeviceNotFoundError as e:
            raise not_found(e) from e

    app.add_api_route("/api/devices", list_devices, methods=["GET"])
    app.add_api_route("/api/devices/{device_hash}/layout", layout, methods=["GET"])
    app.add_api_route("/api/devices/{device_hash}/assembly", assembly, methods=["GET"])
    app.add_api_route("/api/devices/{device_hash}/models/{sha}", model, methods=["GET"])
    app.add_api_route("/api/devices/{device_hash}/twin", twin, methods=["GET"])
    app.add_api_route("/api/devices/{device_hash}/components/{cid}", component, methods=["GET"])

    # -- data packs -----------------------------------------------------------------------------------
    def get_packs() -> dict[str, Any]:
        return data_packs_doc()

    async def use_pack(request: Any) -> dict[str, Any]:
        """切換資料包（只接受 GET 列出的名稱）/ switch the data pack (only names listed by GET)."""
        try:
            name = (await request.json())["use"]
        except Exception as e:
            raise fastapi.HTTPException(status_code=400, detail='body must be {"use": "<name>"}') from e
        if not isinstance(name, str) or name not in discover():
            raise fastapi.HTTPException(status_code=404, detail=f"找不到資料包 / data pack not found: {name}")
        try:
            activate(name)
        except HardwareError as e:  # 維持原來的選擇 / the previous choice stays in force
            raise fastapi.HTTPException(status_code=422, detail=str(e)) from e
        return data_packs_doc()

    use_pack.__annotations__["request"] = fastapi.Request
    app.add_api_route("/api/datapacks", get_packs, methods=["GET"])
    app.add_api_route("/api/datapacks", use_pack, methods=["POST"])

    # -- experiments / jobs -----------------------------------------------------------------------------
    async def submit(request: Any) -> Any:
        try:
            body = await request.json()
        except Exception as e:
            raise fastapi.HTTPException(status_code=400, detail="body must be JSON / 需要 JSON") from e
        if not isinstance(body, dict):
            raise fastapi.HTTPException(status_code=400, detail="body must be an object / 需要物件")
        try:
            job = jobs.submit(body)
        except JobError as e:
            raise fastapi.HTTPException(status_code=422, detail=str(e)) from e
        return responses.JSONResponse(job, status_code=202)

    def get_job(job_id: str) -> dict[str, Any]:
        try:
            return jobs.get(job_id)
        except KeyError as e:
            raise not_found(e) from e

    submit.__annotations__["request"] = fastapi.Request
    app.add_api_route("/api/experiments", submit, methods=["POST"])
    app.add_api_route("/api/jobs/{job_id}", get_job, methods=["GET"])

    static = static_dir()

    def index() -> Any:
        html = (static / "index.html").read_text(encoding="utf-8")
        return responses.HTMLResponse(
            html, headers={"Content-Security-Policy": content_security_policy(html)}
        )

    app.add_api_route("/", index, methods=["GET"])
    app.mount("/static", staticfiles.StaticFiles(directory=static), name="static")
    return app


def serve(
    runs: str | Path = "runs", port: int = 8765, devices: str | Path | None = DEFAULT_DEVICES
) -> None:  # pragma: no cover - 互動 / interactive
    """啟動伺服器（http://127.0.0.1:port）/ start the server."""
    _require()
    uvicorn = _require("uvicorn")
    uvicorn.run(create_app(runs, devices), host=HOST, port=int(port), log_level="warning")
