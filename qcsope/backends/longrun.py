"""可中斷與續跑的長時間執行（spec §12.2、§21.1 ``progress.json``，CP10 AC-10.6）。

Interruptible, resumable long runs (spec §12.2, §21.1 ``progress.json``; CP10 AC-10.6).

做法 / approach:

* 把 ``shots`` 切成固定大小的區塊；第 c 個區塊用 ``SeedSequence(seed, spawn_key=(8, 1, c))`` 的獨立
  子串流，所以結果與區塊何時被執行無關。
  Shots are split into fixed-size chunks; chunk c uses the independent child stream
  ``SeedSequence(seed, spawn_key=(8, 1, c))``, so results do not depend on when a chunk runs.
* 每完成區塊、且距上次存檔超過 ``checkpoint_every_s`` 時，把已完成區塊的 T1 結果寫入
  ``progress.json``（先寫暫存檔再改名，中斷時不會留下半個檔）。
  After a chunk, if ``checkpoint_every_s`` has passed, the finished chunks are written to
  ``progress.json`` (temporary file then rename, so an interruption never leaves half a file).
* ``job.json`` 保存重建工作所需的一切（裝置文件、preset、seed、電路、編譯選項）；續跑時重新編譯，
  並以 PIR 的 sha256 確認程式相同。
  ``job.json`` stores everything needed to rebuild the job; resuming recompiles and checks the PIR's
  sha256.
* 區塊依序合併（整數相加、浮點數依區塊順序相加），所以中斷後續跑與一次跑完位元相同。
  Chunks are merged in order (integers added, floats summed in chunk order), so a resumed run is
  bit-identical to an uninterrupted one.
"""

from __future__ import annotations

import dataclasses
import datetime as _dt
import hashlib
import json
import math
import multiprocessing
import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from qcsope.backends.executor import ExecutionSettings, resolve_workers
from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.mbqc import MBQCProgram
from qcsope.engines.t1 import T1Engine, T1Result
from qcsope.errors import BackendError
from qcsope.frontend import LogicalIR, QuantumCircuit
from qcsope.hardware import device_from_mapping
from qcsope.hardware.overlays import Overlay
from qcsope.jsontypes import JSONValue
from qcsope.physics.environment import EnvironmentSample
from qcsope.results import Result
from qcsope.results.bundle import save_result
from qcsope.results.result import RunOrigin
from qcsope.rng import make_generator

__all__ = [
    "JOB_SCHEMA",
    "PROGRESS_SCHEMA",
    "RUN_CHUNK_SHOTS",
    "job_document",
    "merge_t1_results",
    "read_progress",
    "resume",
    "run_checkpointed",
    "run_resumable",
    "runs_dir",
    "t1_from_json",
    "t1_to_json",
]

JOB_SCHEMA = "qcsope.job/0.1"
PROGRESS_SCHEMA = "qcsope.progress/0.1"
_SPAWN = (8, 1)  # T1 執行串流 (8,) 之下的區塊子串流 / chunk streams under the T1 run stream (8,)


# ------------------------------------------------------------------------------------ T1 JSON
def t1_to_json(r: T1Result) -> dict[str, Any]:
    """T1Result → JSON（不含 records）；浮點數以 repr 寫出，讀回位元相同。
    T1Result → JSON (records dropped); floats round-trip exactly."""
    return {
        "counts": dict(sorted(r.counts.items())),
        "shots": r.shots,
        "aborts": dict(sorted(r.aborts.items())),
        "max_live": r.max_live,
        "presurvival": r.presurvival,
        "weights": None if r.weights is None else dict(sorted(r.weights.items())),
        "weight_sq_sum": r.weight_sq_sum,
        "weights_sq": None if r.weights_sq is None else dict(sorted(r.weights_sq.items())),
        "log_presurvival": r.log_presurvival,
        "log_weight_scale": r.log_weight_scale,
        "independence_assumption": r.independence_assumption,
    }


def t1_from_json(d: Mapping[str, Any]) -> T1Result:
    """:func:`t1_to_json` 的反函數 / inverse of :func:`t1_to_json`."""
    return T1Result(
        {str(k): int(v) for k, v in d["counts"].items()},
        int(d["shots"]),
        {str(k): int(v) for k, v in d["aborts"].items()},
        int(d["max_live"]),
        (),
        float(d["presurvival"]),
        None if d.get("weights") is None else {str(k): float(v) for k, v in d["weights"].items()},
        float(d.get("weight_sq_sum", 0.0)),
        None if d.get("weights_sq") is None else {str(k): float(v) for k, v in d["weights_sq"].items()},
        float(d.get("log_presurvival", 0.0)),
        float(d.get("log_weight_scale", 0.0)),
        bool(d.get("independence_assumption", False)),
    )


def merge_t1_results(parts: Sequence[T1Result]) -> T1Result:
    """依序合併區塊結果（同一程式；presurvival 是解析值，各區塊相同）/ merge chunk results in order.

    Raises:
        ValueError: 沒有區塊、或區塊的 presurvival / 加權方式不一致 / no parts, or inconsistent parts.
    """
    if not parts:
        raise ValueError("沒有區塊可合併 / no chunks to merge")
    first = parts[0]
    weighted = first.weights is not None
    if any(
        (p.weights is not None) != weighted
        or p.presurvival != first.presurvival
        or p.independence_assumption != first.independence_assumption
        for p in parts
    ):
        raise ValueError("區塊不一致 / inconsistent chunks")
    counts: dict[str, int] = {}
    aborts: dict[str, int] = {}
    weights: dict[str, float] = {}
    weights_sq: dict[str, float] = {}
    wsq = 0.0
    # 各區塊的權重單位不同，換到最大的單位 / chunks store weights in different units; use the largest
    scale = max((p.log_weight_scale for p in parts if p.weights), default=0.0)
    for p in parts:
        f = math.exp(p.log_weight_scale - scale) if weighted else 1.0
        for k, v in p.counts.items():
            counts[k] = counts.get(k, 0) + v
        for k, v in p.aborts.items():
            aborts[k] = aborts.get(k, 0) + v
        for k, w in (p.weights or {}).items():
            weights[k] = weights.get(k, 0.0) + w * f
        for k, w in (p.weights_sq or {}).items():
            weights_sq[k] = weights_sq.get(k, 0.0) + w * f * f
        wsq += p.weight_sq_sum * f * f
    return T1Result(
        counts,
        sum(p.shots for p in parts),
        aborts,
        max(p.max_live for p in parts),
        (),
        first.presurvival,
        weights if weighted else None,
        wsq,
        weights_sq if weighted else None,
        first.log_presurvival,
        scale if weighted else 0.0,
        first.independence_assumption,
    )


# ------------------------------------------------------------------------------------- files
def _write_atomic(path: Path, doc: Mapping[str, Any]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1, allow_nan=False), "utf-8")
    os.replace(tmp, path)


def read_progress(bundle: str | Path) -> dict[str, Any]:
    """讀取 ``progress.json`` / read ``progress.json``."""
    doc = json.loads((Path(bundle) / "progress.json").read_text("utf-8"))
    if doc.get("schema") != PROGRESS_SCHEMA:
        raise BackendError("BACK-E003", "progress.json 的 schema 不符", "progress.json has the wrong schema")
    return dict(doc)


def _options_json(opts: CompileOptions) -> dict[str, Any]:
    out = {}
    for name, v in dataclasses.asdict(opts).items():
        out[name] = dict(v) if isinstance(v, Mapping) else v
    return out


def _now() -> str:
    return _dt.datetime.now(_dt.UTC).isoformat()


# ---------------------------------------------------------------------------------- the loop
def _chunk_seed_rng(seed: int, c: int) -> Any:
    return make_generator(seed, (*_SPAWN, c))


def _module_instruments(
    rd: Any, known: Any, cache_dir: Any, overrides: Mapping[str, Mapping[str, float]], backend: Any
) -> Any:
    """後端快取的模組 instrument；有 overrides 時另建 / the backend's cached module instruments, or new
    ones under overrides."""
    from qcsope.compiler.modules import ModuleInstruments

    if not overrides:
        return backend.module_instruments()
    return ModuleInstruments(rd, known=known, overrides=overrides, cache_dir=cache_dir)


def _t1_chunk(job: tuple[Any, ...]) -> T1Result:
    """一個區塊（模組頂層，供 spawn 的 worker 使用）：在 worker 內重建模組 instrument 與可執行程式，
    以該區塊自己的 SeedSequence 子串流執行 / one chunk, module level for spawned workers: rebuild
    the module instruments and the executable in the worker and run on the chunk's own child stream."""
    from qcsope.backends.fbqc import executable_pattern
    from qcsope.compiler.modules import ModuleInstruments

    rd, known, cache_dir, prog, max_live, seed, c, n, mode, overrides, environment, ideal_fusion = job
    mods = ModuleInstruments(rd, known=known, overrides=overrides, cache_dir=cache_dir)
    exe, _ = executable_pattern(prog, rd, mods, environment=environment)
    return T1Engine(int(max_live), _chunk_seed_rng(int(seed), int(c))).run_pattern(
        exe,
        int(n),
        condition_on_heralds=mode == "fusions",
        condition_on_fusions=mode == "fusions",
        ideal_fusion=ideal_fusion,
    )


def _run_chunks(
    backend: Any,
    prog: MBQCProgram,
    bundle: Path | None,
    job: Mapping[str, Any],
    progress: dict[str, Any],
    *,
    checkpoint_every_s: float,
    stop_after_chunks: int | None,
    t0: float,
    make_bundle: Callable[[], Path] | None = None,
) -> Result | None:
    """依序執行區塊；``bundle`` 為 None 時，第一次需要存檔才以 ``make_bundle()`` 建立（短的執行不寫檔）。
    Run the chunks in order; with ``bundle=None`` the bundle is created by ``make_bundle()`` at the first
    checkpoint (short runs write nothing)."""
    from qcsope.backends.fbqc import executable_pattern

    shots, chunk, seed, mode = int(job["shots"]), int(job["chunk_shots"]), int(job["seed"]), job["mode"]
    n_chunks = math.ceil(shots / chunk)
    parts = [t1_from_json(p) for p in progress["parts"]]
    settings = settings_from_json(job.get("settings"))
    overrides = settings.overrides if settings is not None else {}
    environment = settings.environment if settings is not None else None
    ideal_fusion = bool(settings is not None and settings.ideal_fusion)
    mods = _module_instruments(backend.realized, backend.model, backend.cache_dir, overrides, backend)
    last_save = time.monotonic()
    ran = 0
    where: list[Path] = [bundle] if bundle is not None else []

    def save(status: str) -> None:
        if not where:
            if make_bundle is None:
                return
            where.append(make_bundle())
            _write_atomic(where[0] / "job.json", job)
        progress.update(
            status=status,
            chunks_done=len(parts),
            parts=[t1_to_json(p) for p in parts],
            shots_done=sum(p.shots for p in parts),
            updated=_now(),
        )
        _write_atomic(where[0] / "progress.json", progress)

    def run_one(c: int) -> T1Result:
        n = min(chunk, shots - c * chunk)
        # 每個區塊從新的環境串流開始，與 spawn worker 的區塊相同：結果與 worker 數無關（spec §12.2）
        # each chunk starts a fresh environment stream, as a spawned worker's chunk does, so the
        # result does not depend on the number of workers
        exe, _ = executable_pattern(prog, backend.realized, mods, environment=environment)
        eng = T1Engine(int(job["max_live"]), _chunk_seed_rng(seed, c))
        return eng.run_pattern(
            exe,
            n,
            condition_on_heralds=mode == "fusions",
            condition_on_fusions=mode == "fusions",
            ideal_fusion=ideal_fusion,
        )

    def done(part: T1Result) -> None:
        nonlocal last_save, ran
        parts.append(part)
        ran += 1
        if time.monotonic() - last_save >= checkpoint_every_s:
            save("running")
            last_save = time.monotonic()

    try:
        # 第一個區塊在本程序執行並計時；夠慢時其餘區塊交給 spawn worker（每個區塊有自己的子串流，
        # 結果與 worker 數無關，spec §12.2）/ the first chunk runs here and is timed; when slow enough
        # the rest go to spawned workers (each chunk has its own child stream, so the result does not
        # depend on the number of workers)
        if len(parts) < n_chunks and (stop_after_chunks is None or ran < stop_after_chunks):
            t_first = time.perf_counter()
            done(run_one(len(parts)))
            first_s = time.perf_counter() - t_first
        else:
            first_s = 0.0
        todo = list(range(len(parts), n_chunks))
        if stop_after_chunks is not None:
            todo = todo[: max(0, stop_after_chunks - ran)]
        n_workers = resolve_workers(backend.workers, len(todo), first_s) if todo else 1
        if n_workers > 1:
            jobs = [
                (
                    backend.realized,
                    backend.model,
                    backend.cache_dir,
                    prog,
                    int(job["max_live"]),
                    seed,
                    c,
                    min(chunk, shots - c * chunk),
                    mode,
                    overrides,
                    environment,
                    ideal_fusion,
                )
                for c in todo
            ]
            with multiprocessing.get_context("spawn").Pool(n_workers) as pool:
                for part in pool.imap(
                    _t1_chunk, jobs
                ):  # 依序回收：存檔總是前綴 / in order: saves are prefixes
                    done(part)
        else:
            for c in todo:
                done(run_one(c))
        if len(parts) < n_chunks:
            save("interrupted")
            return None
    except KeyboardInterrupt:  # 存下已完成的區塊再離開 / keep finished chunks, then leave
        save("interrupted")
        raise
    if where:
        save("done")
    res = backend.mbqc_result(prog, merge_t1_results(parts), seed, shots, mode, t0, mods)
    extra: dict[str, JSONValue] = {
        "resumable": True,
        "chunk_shots": chunk,
        "chunks": n_chunks,
        "seed_sequence_spawn_key": list(_SPAWN),
        "resumed": bool(progress.get("resumed", False)),
    }
    if where:
        extra["checkpoint_bundle"] = str(where[0])
    if settings is not None:
        extra["execution_settings"] = {
            "overrides": {c: dict(v) for c, v in settings.overrides.items()},
            "fixed_environment": settings.environment is not None,
            "ideal_fusion": settings.ideal_fusion,
        }
    # 與 VirtualBackend.run 相同：結果帶 origin（重跑類分析、run bundle）與 rerun（其他裝置實體），
    # 續跑的結果也一樣（SPEC-ENG-012）/ as VirtualBackend.run: the result carries origin and rerun,
    # resumed runs included
    origin = RunOrigin(backend, LogicalIR.from_json(job["circuit"]), shots, seed, prog)

    def rerun(k: int) -> Result:
        return backend._instance(k)._run_impl(prog, shots, seed, settings).result()  # type: ignore[no-any-return]

    final = replace(res, manifest={**res.manifest, **extra}, origin=origin, rerun=rerun)
    if where:
        # 檢查點目錄完成時即是完整的 §21.1 Run Bundle（job.json、progress.json 之外）
        # (SPEC-API-004) / a finished checkpoint directory is a complete §21.1 run bundle
        save_result(final, where[0], log=({"event": "resumable_run_done", "chunks": n_chunks},))
    return final  # type: ignore[no-any-return]


def run_resumable(
    backend: Any,
    circuit: QuantumCircuit | LogicalIR,
    shots: int,
    bundle: str | Path,
    *,
    seed: int | None = None,
    options: CompileOptions | None = None,
    chunk_shots: int = 16,
    checkpoint_every_s: float | None = None,
    stop_after_chunks: int | None = None,
    max_live: int = 24,
    settings: ExecutionSettings | None = None,
) -> Result | None:
    """在 T1 上以可續跑的方式執行，進度寫入 ``bundle/progress.json`` / run resumably on T1.

    Args:
        backend: ``VirtualBackend``（T1 / MBQC 路線）。
        chunk_shots: 每個區塊的 shot 數（寫入 job.json；續跑沿用）/ shots per chunk.
        checkpoint_every_s: 存檔間隔（預設取 backend 的 ``checkpoint_every_s``）/ checkpoint interval.
        stop_after_chunks: 執行這麼多區塊後停下（模擬中斷，測試用）/ stop after this many chunks
            (simulated interruption, for tests).
        settings: ``ExecutionSettings``（overrides、固定環境；記在 job.json，續跑沿用）/ execution
            settings, recorded in job.json and kept on resume.
    Returns:
        完成時的 ``Result``；被停下時 None / the result, or None when stopped early.
    Raises:
        BackendError: BACK-E003（shots 或區塊大小不合法、程式不是 MBQC）。
    """
    if int(shots) <= 0 or int(chunk_shots) <= 0:
        raise BackendError(
            "BACK-E003", "shots 與 chunk_shots 必須為正", "shots and chunk_shots must be positive"
        )
    opts = options or CompileOptions()
    prog = backend.compile(circuit, opts)
    if not isinstance(prog, MBQCProgram):
        raise BackendError(
            "BACK-E003",
            "可續跑的執行只支援 T1 / MBQC 程式",
            "resumable runs support T1 / MBQC programs only",
        )
    out = Path(bundle)
    out.mkdir(parents=True, exist_ok=True)
    run_seed = backend.seed if seed is None else int(seed)
    job = job_document(backend, prog, int(shots), run_seed, int(chunk_shots), int(max_live), settings)
    _write_atomic(out / "job.json", job)
    progress = _new_progress(job)
    _write_atomic(out / "progress.json", progress)
    every = backend.checkpoint_every_s if checkpoint_every_s is None else float(checkpoint_every_s)
    return _run_chunks(
        backend,
        prog,
        out,
        job,
        progress,
        checkpoint_every_s=every,
        stop_after_chunks=stop_after_chunks,
        t0=time.perf_counter(),
    )


def _overlay_json(ov: Overlay) -> dict[str, Any]:
    return {
        "layer": ov.layer,
        "entries": dict(ov.entries),
        "design_hash": ov.design_hash,
        "applies_to_instance": ov.applies_to_instance,
        "instance_id": ov.instance_id,
        "lot": ov.lot,
        "source": ov.source,
        "extra": dict(ov.extra),
        # 來源決定 twin level（V3／V3-mock），續跑不得降級 / the origin sets the twin level (V3 /
        # V3-mock), so a resumed run must not downgrade it
        "origin": ov.origin,
    }


def _overlay_from_json(doc: Mapping[str, Any]) -> Overlay:
    return Overlay(**doc)


def settings_to_json(settings: ExecutionSettings | None) -> dict[str, Any] | None:
    """``ExecutionSettings`` 中 T1 會用到的部分（overrides 與固定環境）寫進 job.json；續跑時以
    :func:`settings_from_json` 還原（spec §12.2）。
    The parts of ``ExecutionSettings`` T1 uses (overrides and the fixed environment), for job.json;
    :func:`settings_from_json` restores them on resume."""
    if settings is None:
        return None
    env = settings.environment
    return {
        "overrides": {c: {k: float(v) for k, v in p.items()} for c, p in settings.overrides.items()},
        "environment": None
        if env is None
        else {
            "values": {k: np.asarray(v, dtype=float).tolist() for k, v in env.values.items()},
            "seed_key": list(env.seed_key),
        },
        "ideal_fusion": bool(settings.ideal_fusion),
    }


def settings_from_json(doc: Mapping[str, Any] | None) -> ExecutionSettings | None:
    """:func:`settings_to_json` 的反函數 / inverse of :func:`settings_to_json`."""
    if doc is None:
        return None
    env_doc = doc.get("environment")
    env = (
        None
        if env_doc is None
        else EnvironmentSample(
            {k: np.asarray(v, dtype=np.float64) for k, v in env_doc["values"].items()},
            tuple(int(x) for x in env_doc["seed_key"]),
        )
    )
    return ExecutionSettings(
        overrides={c: {k: float(v) for k, v in p.items()} for c, p in doc["overrides"].items()},
        environment=env,
        ideal_fusion=bool(doc.get("ideal_fusion", False)),
    )


def job_document(
    backend: Any,
    prog: MBQCProgram,
    shots: int,
    seed: int,
    chunk_shots: int,
    max_live: int = 24,
    settings: ExecutionSettings | None = None,
) -> dict[str, Any]:
    """``job.json``：重建工作所需的一切（含 calibration overlay）/ everything needed to rebuild the job
    (calibration overlays included)."""
    dev = backend.device
    opts = prog.options if isinstance(prog.options, CompileOptions) else CompileOptions()
    return {
        "schema": JOB_SCHEMA,
        "device_doc": dev._base_doc,
        "device_base_dir": str(dev.path.parent) if dev.path is not None else None,
        "preset": dev.preset,
        "overrides": dict(dev.overrides),
        "backend": {
            "seed": backend.seed,
            "fabrication": backend.fabrication,
            "sampling": backend.sampling,
            "env_batches": backend.env_batches,
            # 模擬實體與控制模型的 calibration（SPEC-ENG-016）/ calibration of the simulated instance
            # and of the control model
            "calibration": [_overlay_json(ov) for ov in backend._calibration],
            "model_calibration": [_overlay_json(ov) for ov in backend._model_calibration],
        },
        "circuit": prog.logical_ir.to_json(),
        "options": _options_json(opts),
        "shots": int(shots),
        "seed": int(seed),
        "chunk_shots": int(chunk_shots),
        # ideal_fusion 需要 fusion 條件化抽樣 / ideal_fusion needs fusion-conditioned sampling
        "mode": "fusions"
        if settings is not None and settings.ideal_fusion
        else backend.sampling_mode(prog, int(shots)),
        "max_live": int(max_live),
        "settings": settings_to_json(settings),
        "pir_sha256": hashlib.sha256(prog.physical_ir.dumps().encode("utf-8")).hexdigest(),
        "created": _now(),
    }


def _new_progress(job: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema": PROGRESS_SCHEMA,
        "status": "running",
        "chunks_total": math.ceil(int(job["shots"]) / int(job["chunk_shots"])),
        "chunks_done": 0,
        "parts": [],
    }


def runs_dir() -> Path:
    """``VirtualBackend.run()`` 的檢查點目錄：``$QCSOPE_RUNS_DIR``，未設定時 ``~/.qcsope/runs`` /
    checkpoint directory of ``VirtualBackend.run()``."""
    env = os.environ.get("QCSOPE_RUNS_DIR")
    return Path(env) if env else Path.home() / ".qcsope" / "runs"


#: ``VirtualBackend.run()`` 的區塊大小 / chunk size of ``VirtualBackend.run()``
RUN_CHUNK_SHOTS = 64


def run_checkpointed(
    backend: Any,
    prog: MBQCProgram,
    shots: int,
    seed: int,
    t0: float,
    max_live: int = 24,
    settings: ExecutionSettings | None = None,
) -> Result:
    """``VirtualBackend.run()`` 的 T1 執行：與 :func:`run_resumable` 相同的區塊串流；執行超過
    ``checkpoint_every_s`` 時才在 :func:`runs_dir` 建立 bundle 並每隔 ``checkpoint_every_s`` 存檔，
    中斷後可 ``qcsope resume <bundle>``（spec §12.2）。
    T1 execution of ``VirtualBackend.run()``: the chunk streams of :func:`run_resumable`; once the run
    outlasts ``checkpoint_every_s`` a bundle is created under :func:`runs_dir` and written every
    ``checkpoint_every_s``, so an interrupted run can be resumed (spec §12.2)."""
    job = job_document(backend, prog, shots, seed, RUN_CHUNK_SHOTS, max_live, settings)
    key = hashlib.sha256(
        json.dumps({k: v for k, v in job.items() if k != "created"}, sort_keys=True, default=str).encode()
    ).hexdigest()[:16]

    def make_bundle() -> Path:
        stamp = _dt.datetime.now(_dt.UTC).strftime("%Y%m%dT%H%M%SZ")
        out = runs_dir() / f"{stamp}-{prog.logical_ir.name or 'run'}-{key}"
        out.mkdir(parents=True, exist_ok=True)
        return out

    res = _run_chunks(
        backend,
        prog,
        None,
        job,
        _new_progress(job),
        checkpoint_every_s=float(backend.checkpoint_every_s),
        stop_after_chunks=None,
        t0=t0,
        make_bundle=make_bundle,
    )
    assert res is not None
    return res


def resume(
    bundle: str | Path,
    *,
    checkpoint_every_s: float = 600.0,
    stop_after_chunks: int | None = None,
) -> Result | None:
    """從 ``bundle`` 的 job.json 與 progress.json 續跑（``qcsope resume``）/ resume a run.

    Raises:
        BackendError: BACK-E003（檔案缺漏，或重新編譯的 PIR 與原本不同）/ missing files, or the
            recompiled PIR differs from the original.
    """
    from qcsope.backends.virtual import VirtualBackend

    out = Path(bundle)
    try:
        job = json.loads((out / "job.json").read_text("utf-8"))
    except FileNotFoundError as e:
        raise BackendError("BACK-E003", f"{out} 沒有 job.json", f"{out} has no job.json") from e
    if job.get("schema") != JOB_SCHEMA:
        raise BackendError("BACK-E003", "job.json 的 schema 不符", "job.json has the wrong schema")
    progress = read_progress(out)
    base = Path(job["device_base_dir"]) if job.get("device_base_dir") else None
    dev = device_from_mapping(
        job["device_doc"], preset=job["preset"], overrides=job["overrides"], base_dir=base
    )
    b = job["backend"]
    backend = VirtualBackend(
        dev,
        tier="T1",
        seed=int(b["seed"]),
        env_batches=int(b["env_batches"]),
        fabrication=b["fabrication"],
        sampling=b["sampling"],
        calibration=[_overlay_from_json(o) for o in b.get("calibration", [])],
    )
    backend._model_calibration = tuple(_overlay_from_json(o) for o in b.get("model_calibration", []))
    opts = CompileOptions(**job["options"])
    prog = backend.compile(LogicalIR.from_json(job["circuit"]), opts)
    sha = hashlib.sha256(prog.physical_ir.dumps().encode("utf-8")).hexdigest()
    if sha != job["pir_sha256"]:
        raise BackendError(
            "BACK-E003",
            "重新編譯的 PIR 與原本的不同（編譯器或裝置已改變），無法續跑",
            "the recompiled PIR differs from the original (compiler or device changed); cannot resume",
        )
    progress["resumed"] = True
    return _run_chunks(
        backend,
        prog,
        out,
        job,
        progress,
        checkpoint_every_s=float(checkpoint_every_s),
        stop_after_chunks=stop_after_chunks,
        t0=time.perf_counter(),
    )
