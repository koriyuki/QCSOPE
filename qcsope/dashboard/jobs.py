"""儀表板的實驗 job（``POST /api/experiments``、``GET /api/jobs/{id}``；spec §20.2）。

Experiment jobs of the dashboard (``POST /api/experiments``, ``GET /api/jobs/{id}``; spec §20.2).

三種請求 / three request kinds:

* ``{"knob": "cryo_epsilon", "value": K}``：低溫 ε 旋鈕 → E7 在該 ε 的 M 與 HOM 可見度 /
  the ε knob → E7's M and HOM visibility at that ε.
* ``{"knob": "chip_temperature", "value": ΔT}``：晶片溫度旋鈕（偏離 TEC 設定點的 K）→ E1 的過程保真度 /
  the chip-temperature knob → E1's process fidelity.
* ``{"preset": "E3", "kwargs": {...}}``：執行一個預設實驗 / run a preset.
* ``{"run": run id, "what_if": {滑桿: SI 值}, "shots": n | null}``：noise budget 的 what-if 滑桿，由
  run bundle 重建後端重跑（null = 精確機率）/ the noise-budget what-if sliders, re-run from the bundle.
* ``{"device": 檔名, "circuit": [[閘, [qubits], [params]], …], "injections": [{component, effect,
  value, unit, mode}], "shots": n}``：一般故障注入執行 / a general fault-injection run.

計算在背景執行緒中進行（一次一個），瀏覽器輪詢 job 狀態 / work runs on one background thread and the
browser polls the job status.
"""

from __future__ import annotations

import datetime as _dt
import threading
import uuid
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from qcsope.dashboard.bundle import jsonable

__all__ = ["JobError", "JobManager"]

_PRESET_KWARGS = {
    "E1": {"offsets_k"},
    "E2": {"angles_deg"},
    "E3": {"alphas_db_cm"},
    "E4": {"bandwidths_thz"},
    "E5": {"rates_hz"},
    "E6": {"delays_ps", "shots"},
    "E7": {"epsilons_k"},
    "E8": {"latencies_us", "shots"},
}
_MAX_SHOTS = 200_000
#: 保留的已完成 job 數；更早的刪除，長時間執行的伺服器才不會一直變大 / finished jobs kept; older ones are
#: dropped, so that a long-lived server does not keep growing
MAX_FINISHED_JOBS = 200


class JobError(ValueError):
    """請求格式錯誤 / malformed request."""


def _floats(v: Any, name: str) -> list[float]:
    if not isinstance(v, list) or not v or len(v) > 32:
        raise JobError(f"{name} must be a list of 1–32 numbers / 需要 1–32 個數字")
    return [float(x) for x in v]


def _knob(name: str, value: float) -> dict[str, Any]:
    from qcsope.experiment.presets import e1_chip_temperature, e7_cryo_epsilon

    if name == "cryo_epsilon":
        if not 0.0 <= value <= 300.0:
            raise JobError("ε must be within 0–300 K / ε 須在 0–300 K")
        r = e7_cryo_epsilon((value,), grover_shots=0)
    elif name == "chip_temperature":
        if not -50.0 <= value <= 50.0:
            raise JobError("ΔT must be within ±50 K / ΔT 須在 ±50 K")
        r = e1_chip_temperature((value,))
    else:
        raise JobError(f"unknown knob {name!r} / 未知的旋鈕")
    return {
        "knob": name,
        "value": value,
        "metrics": {k: v[0] for k, v in r.metrics.items()},
        "preset": r.to_json(),
    }


def _preset(pid: str, kwargs: Mapping[str, Any]) -> dict[str, Any]:
    from qcsope.experiment.presets import run_preset

    allowed = _PRESET_KWARGS.get(pid)
    if allowed is None:
        raise JobError(f"unknown preset {pid!r} / 未知的預設實驗")
    kw: dict[str, Any] = {}
    for k, v in kwargs.items():
        if k not in allowed:
            raise JobError(f"{pid} does not take {k!r} / 不接受此參數")
        kw[k] = min(int(v), _MAX_SHOTS) if k == "shots" else _floats(v, k)
    return {"preset": run_preset(pid, **kw).to_json()}


def _inject(req: Mapping[str, Any], resolve_device: Callable[[str], Any]) -> dict[str, Any]:
    from qcsope.backends import VirtualBackend
    from qcsope.experiment import Experiment
    from qcsope.frontend import QuantumCircuit

    rd = resolve_device(str(req["device"]))
    gates = req.get("circuit") or []
    if not isinstance(gates, list) or len(gates) > 64:
        raise JobError("circuit must be a list of ≤ 64 gates / 電路最多 64 個閘")
    nq = 1 + max((q for g in gates for q in g[1]), default=0)
    qc = QuantumCircuit(nq, nq, name="dashboard")
    for g in gates:
        qc.append(
            str(g[0]), tuple(int(q) for q in g[1]), tuple(float(p) for p in (g[2] if len(g) > 2 else ()))
        )
    qc.measure_all()
    b = VirtualBackend(rd.device, seed=int(req.get("seed", 0)))
    exp = Experiment(b)
    for inj in req.get("injections") or []:
        exp.inject(
            str(inj["component"]),
            str(inj["effect"]),
            float(inj["value"]),
            inj.get("unit"),
            inj.get("mode", "add"),
        )
    shots = min(int(req.get("shots", 2000)), _MAX_SHOTS)
    res = exp.run(qc, shots, seed=int(req.get("seed", 0)))
    return {
        "counts": res.counts,  # type: ignore[union-attr]
        "accepted_fraction": res.accepted_fraction,  # type: ignore[union-attr]
        "shot_classes": res.shot_classes,  # type: ignore[union-attr]
        "experiment": res.manifest["experiment"],  # type: ignore[union-attr]
    }


def _what_if(bundle: Any, values: Mapping[str, float], key: str | None, shots: int | None) -> dict[str, Any]:
    from qcsope.analysis.what_if import bundle_what_if

    return bundle_what_if(bundle, values, metric_key=key, shots=shots)


class JobManager:
    """背景 job 佇列（單一工作執行緒）/ background job queue (one worker thread).

    Args:
        resolve_device: 裝置檔名 → RealizedDevice（一般注入請求使用）/ device name → realized device.
        resolve_run: run id → bundle 目錄（what-if 請求使用）/ run id → bundle directory (what-if).
    """

    def __init__(
        self,
        resolve_device: Callable[[str], Any] | None = None,
        resolve_run: Callable[[str], Any] | None = None,
    ) -> None:
        self._resolve_run = resolve_run
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="qcsope-job")
        self._resolve = resolve_device

    def _work(self, req: Mapping[str, Any]) -> Callable[[], dict[str, Any]]:
        if "knob" in req:
            name, value = str(req["knob"]), float(req.get("value", 0.0))
            return lambda: _knob(name, value)
        if "preset" in req:
            pid, kw = str(req["preset"]), dict(req.get("kwargs") or {})
            if pid not in _PRESET_KWARGS:
                raise JobError(f"unknown preset {pid!r} / 未知的預設實驗")
            return lambda: _preset(pid, kw)
        if "what_if" in req:
            if self._resolve_run is None or "run" not in req:
                raise JobError("what-if needs a run / what-if 需要 run")
            values = req.get("what_if")
            if not isinstance(values, dict) or not values or len(values) > 8:
                raise JobError("what_if must map 1–8 sliders to values / what_if 需要 1–8 個滑桿")
            try:
                bundle = self._resolve_run(str(req["run"]))
            except LookupError as e:
                raise JobError(f"unknown run {req['run']!r} / 沒有這個 run") from e
            shots = req.get("shots")
            n = None if shots is None else max(1, min(int(shots), _MAX_SHOTS))
            vals = {str(k): float(v) for k, v in values.items()}
            key = req.get("metric_key")
            return lambda: _what_if(bundle, vals, None if key is None else str(key), n)
        if "device" in req:
            if self._resolve is None:
                raise JobError("no device store / 沒有裝置目錄")
            resolve = self._resolve
            return lambda: _inject(req, resolve)
        raise JobError("request needs 'knob', 'preset' or 'device' / 請求需要 knob、preset 或 device")

    def submit(self, req: Mapping[str, Any]) -> dict[str, Any]:
        """排入一個 job；格式錯誤時拋出 :class:`JobError` / queue a job; a malformed request raises it."""
        try:
            work = self._work(req)
        except JobError:
            raise
        except (TypeError, ValueError, OverflowError, KeyError) as e:
            raise JobError(f"malformed request / 請求格式錯誤: {type(e).__name__}: {e}") from e
        jid = uuid.uuid4().hex[:12]
        job = {
            "id": jid,
            "status": "queued",
            "progress": 0.0,
            "request": jsonable(req),
            "created": _dt.datetime.now(_dt.UTC).isoformat(),
            "result": None,
            "error": None,
        }
        with self._lock:
            finished = [k for k, j in self._jobs.items() if j["status"] in ("done", "failed")]
            for k in finished[: max(0, len(finished) - MAX_FINISHED_JOBS + 1)]:
                del self._jobs[k]
            self._jobs[jid] = job

        def run() -> None:
            with self._lock:
                job["status"] = "running"
            try:
                out = jsonable(work())
                with self._lock:
                    job.update(status="done", progress=1.0, result=out)
            except Exception as e:  # 回報給瀏覽器 / reported to the browser
                with self._lock:
                    job.update(status="failed", progress=1.0, error=f"{type(e).__name__}: {e}")

        self._pool.submit(run)
        return self.get(jid)

    def get(self, jid: str) -> dict[str, Any]:
        """Raises: KeyError（未知或已刪除的 job / a job that is unknown or was dropped）。"""
        with self._lock:
            return dict(self._jobs[jid])

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
