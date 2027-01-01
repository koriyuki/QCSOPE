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
import os
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

import numpy as np

from qcsope.backends.base import checked_count, checked_interval, checked_seed, checked_shots
from qcsope.backends.executor import ExecutionSettings, resolve_workers, spawned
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
from qcsope.results.bundle import check_target, record_files, save_result, write_text_atomic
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
_JOB_FIELDS = ("device_doc", "preset", "overrides", "backend", "circuit", "options", "shots", "seed",
               "chunk_shots", "mode", "max_live", "pir_sha256")  # fmt: skip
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
        # −inf（沒有軌跡能被預告）在嚴格 JSON 中寫成 null / −inf (nothing can be heralded) is null in JSON
        "log_presurvival": r.log_presurvival if math.isfinite(r.log_presurvival) else None,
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
        -math.inf if d.get("log_presurvival", 0.0) is None else float(d.get("log_presurvival", 0.0)),
        float(d.get("log_weight_scale", 0.0)),
        bool(d.get("independence_assumption", False)),
    )


def _as_weighted(r: T1Result) -> T1Result:
    """每個被接受 shot 權重 1 的加權形式 / the weighted form, every accepted shot with weight one."""
    ones = {k: float(v) for k, v in r.counts.items()}
    return replace(r, weights=ones, weights_sq=dict(ones), weight_sq_sum=float(r.accepted))


def merge_t1_results(parts: Sequence[T1Result]) -> T1Result:
    """依序合併區塊結果（同一程式）/ merge chunk results in order.

    ``presurvival`` 是該區塊各軌跡存活機率的最大值；環境逐軌跡抽樣（閃爍、泵浦漂移）時各區塊不同，因此
    以最大者為共同基準，其餘區塊的權重乘上 exp(ln s_c − ln s_max)。未加權的區塊此時改為帶權重。
    ``presurvival`` is the largest survival among a chunk's trajectories; with a per-trajectory
    environment (blinking, pump drift) it differs between chunks, so the largest one becomes the common
    reference and the other chunks' weights are multiplied by exp(ln s_c − ln s_max); unweighted chunks
    then become weighted.

    Raises:
        ValueError: 沒有區塊、或區塊的加權方式不一致 / no parts, or parts sampled in different ways.
    """
    if not parts:
        raise ValueError("沒有區塊可合併 / no chunks to merge")
    first = parts[0]
    weighted = first.weights is not None
    if any(
        (p.weights is not None) != weighted or p.independence_assumption != first.independence_assumption
        for p in parts
    ):
        raise ValueError("區塊不一致 / inconsistent chunks")
    ref = max(parts, key=lambda p: p.log_presurvival)
    if not weighted and any(p.log_presurvival != ref.log_presurvival for p in parts):
        parts = [_as_weighted(p) for p in parts]
        weighted = True
    # 各區塊的權重單位：自己的 scale 加上存活機率與最大者的比 / each chunk's weight unit: its own scale
    # times its survival relative to the largest
    units = [
        p.log_weight_scale
        + (0.0 if p.log_presurvival == ref.log_presurvival else p.log_presurvival - ref.log_presurvival)
        for p in parts
    ]
    counts: dict[str, int] = {}
    aborts: dict[str, int] = {}
    weights: dict[str, float] = {}
    weights_sq: dict[str, float] = {}
    wsq = 0.0
    # 各區塊的權重單位不同，換到最大的單位 / chunks store weights in different units; use the largest
    scale = max((u for p, u in zip(parts, units, strict=True) if p.weights), default=0.0)
    for p, u in zip(parts, units, strict=True):
        f = math.exp(u - scale) if p.weights else 1.0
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
        ref.presurvival,
        weights if weighted else None,
        wsq,
        weights_sq if weighted else None,
        ref.log_presurvival,
        scale if weighted else 0.0,
        first.independence_assumption,
    )


# ------------------------------------------------------------------------------------- files
def _write_atomic(path: Path, doc: Mapping[str, Any]) -> None:
    write_text_atomic(path, json.dumps(doc, ensure_ascii=False, indent=1, allow_nan=False))


def read_progress(bundle: str | Path) -> dict[str, Any]:
    """讀取 ``progress.json`` / read ``progress.json``.

    Raises:
        BackendError: BACK-E003，檔案不存在、損壞或 schema 不符 / missing, damaged or of another schema.
    """
    return _read_document(Path(bundle), "progress.json", PROGRESS_SCHEMA)


def _read_document(bundle: Path, name: str, schema: str) -> dict[str, Any]:
    try:
        doc = json.loads((bundle / name).read_text("utf-8"))
    except FileNotFoundError as e:
        raise BackendError(
            "BACK-E003",
            f"{bundle} 沒有 {name}",
            f"{bundle} has no {name}",
            "給 run_resumable 建立的資料夾（內有 job.json 與 progress.json）；一般執行的結果以 "
            "Result.load() 讀取",
            "give a folder made by run_resumable (it holds job.json and progress.json); read the result "
            "of an ordinary run with Result.load()",
        ) from e
    except (OSError, ValueError) as e:  # JSONDecodeError、UnicodeDecodeError 是 ValueError
        raise _damaged(name, str(e)) from e
    if not isinstance(doc, dict) or doc.get("schema") != schema:
        raise BackendError(
            "BACK-E003",
            f"{name} 的 schema 不符",
            f"{name} has the wrong schema",
            f"需要 {schema}，檔案為 {doc.get('schema') if isinstance(doc, dict) else type(doc).__name__}；以"
            "寫入它的 QCSOPE 版本續跑，或在新的資料夾重新執行",
            f"needed {schema}, the file has "
            f"{doc.get('schema') if isinstance(doc, dict) else type(doc).__name__}; resume with the QCSOPE "
            "version that wrote it, or run again in a new folder",
        )
    return doc


def _damaged(name: str, why: str) -> BackendError:
    return BackendError(
        "BACK-E003",
        f"{name} 損壞，無法續跑（{why}）",
        f"{name} is damaged; the run cannot be resumed ({why})",
        "從備份還原檔案，或以新的資料夾重新執行",
        "restore the file from a backup, or run again into a new folder",
    )


def _parts_from(progress: Mapping[str, Any], job: Mapping[str, Any]) -> list[T1Result]:
    """``progress.json`` 中已完成的區塊；與工作不符時為 BACK-E003 / the finished chunks in
    ``progress.json``, checked against the job (BACK-E003 when they do not fit)."""
    shots, chunk = int(job["shots"]), int(job["chunk_shots"])
    try:
        parts = [t1_from_json(p) for p in progress["parts"]]
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise _damaged("progress.json", f"{type(e).__name__}: {e}") from e
    if any(p.shots != min(chunk, shots - c * chunk) for c, p in enumerate(parts)):
        raise _damaged("progress.json", "chunks do not match job.json / 區塊與 job.json 不符")
    return parts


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
    rd: Any,
    known: Any,
    cache_dir: Any,
    overrides: Mapping[str, Mapping[str, float]],
    environment: Any,
    backend: Any,
) -> Any:
    """後端快取的模組 instrument；有 overrides 或固定環境時另建 / the backend's cached module
    instruments, or new ones under overrides or a fixed environment."""
    from qcsope.compiler.modules import ModuleInstruments

    if not overrides and environment is None:
        return backend.module_instruments()
    return ModuleInstruments(
        rd, known=known, overrides=overrides, cache_dir=cache_dir, environment=environment
    )


def _t1_chunk(job: tuple[Any, ...]) -> T1Result:
    """一個區塊（模組頂層，供 spawn 的 worker 使用）：在 worker 內重建模組 instrument 與可執行程式，
    以該區塊自己的 SeedSequence 子串流執行 / one chunk, module level for spawned workers: rebuild
    the module instruments and the executable in the worker and run on the chunk's own child stream."""
    from qcsope.backends.fbqc import executable_pattern
    from qcsope.compiler.modules import ModuleInstruments

    rd, known, cache_dir, prog, max_live, seed, c, n, mode, overrides, environment, ideal_fusion = job
    mods = ModuleInstruments(
        rd, known=known, overrides=overrides, cache_dir=cache_dir, environment=environment
    )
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
    parts = _parts_from(progress, job)
    settings = settings_from_json(job.get("settings"))
    overrides = settings.overrides if settings is not None else {}
    environment = settings.environment if settings is not None else None
    ideal_fusion = bool(settings is not None and settings.ideal_fusion)
    mods = _module_instruments(
        backend.realized, backend.model, backend.cache_dir, overrides, environment, backend
    )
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
            with spawned(n_workers) as run_all:
                for part in run_all(_t1_chunk, jobs):  # 依序回收：存檔總是前綴 / in order: saves are prefixes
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
        "pir_sha256": str(job["pir_sha256"]),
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
        record_files(where[0], ("job.json", "progress.json"))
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
        BackendError: BACK-E003（shots 或區塊大小不合法、程式不是 MBQC、``bundle`` 已有另一次執行）/
            invalid shots or chunk size, not an MBQC program, or ``bundle`` already holds a run.
    """
    shots, chunk_shots = checked_shots(shots), checked_count("chunk_shots", chunk_shots)
    run_seed = backend.seed if seed is None else checked_seed(seed)
    every = backend.checkpoint_every_s if checkpoint_every_s is None else checked_interval(checkpoint_every_s)
    out = Path(bundle)
    if (out / "job.json").exists():
        raise BackendError(
            "BACK-E003",
            f"{out} 已有一個可續跑的工作，不覆寫它的進度",
            f"{out} already holds a resumable job; its progress is not overwritten",
            "以 resume() 或 `qcsope resume` 續跑，或使用新的資料夾",
            "continue it with resume() or `qcsope resume`, or use a new folder",
        )
    if (out / "manifest.json").exists():
        raise BackendError(
            "BACK-E003",
            f"{out} 已有另一次執行的結果",
            f"{out} already holds the result of another run",
            "使用新的資料夾",
            "use a new folder",
        )
    check_target(out)  # 使用者的同名檔案 / files of the user's with the same names
    opts = options or CompileOptions()
    prog = backend.compile(circuit, opts)
    if not isinstance(prog, MBQCProgram):
        raise BackendError(
            "BACK-E003",
            "可續跑的執行只支援 T1 / MBQC 程式",
            "resumable runs support T1 / MBQC programs only",
            "這個程式以 VirtualBackend.run() 執行；要能續跑，請使用含 fbqc 區塊的裝置與 "
            "CompileOptions(route='mbqc')",
            "run this program with VirtualBackend.run(); to be able to resume, use a device with an fbqc "
            "section and CompileOptions(route='mbqc')",
        )
    out.mkdir(parents=True, exist_ok=True)
    job = job_document(backend, prog, shots, run_seed, chunk_shots, int(max_live), settings)
    _write_atomic(out / "job.json", job)
    progress = _new_progress(job)
    _write_atomic(out / "progress.json", progress)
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
    # 模擬的實體可能與後端的裝置不同（with_realized、Experiment、模型不確定度的實體）/ the simulated
    # instance may differ from the backend's device (with_realized, Experiment, uncertainty instances)
    dev = backend.realized.device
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
        "realized": backend.realized.state_json(),
        # 控制模型不是實體的已知部分時（模型不確定度的實體）/ when the control model is not the known part
        # of the instance (model-uncertainty instances)
        "control": None if backend._control is None else backend._control.state_json(),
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


def _safe_name(name: str) -> str:
    """電路名稱中可放進任何檔案系統的部分（名稱可來自匯入的電路）/ the part of a circuit name that is
    safe in a folder name on every file system (names can come from imported circuits)."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)[:40].strip("._-") or "run"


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
        out = runs_dir() / f"{stamp}-{_safe_name(prog.logical_ir.name)}-{key}"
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
    workers: int | Literal["auto"] = "auto",
    cache_dir: str | Path | None = None,
) -> Result | None:
    """從 ``bundle`` 的 job.json 與 progress.json 續跑（``qcsope resume``）/ resume a run.

    Args:
        workers, cache_dir: 同 ``VirtualBackend``；屬於執行的電腦而不是結果，所以不記在 job.json / as in
            ``VirtualBackend``; they belong to the computer, not to the result, so job.json does not hold them.

    Raises:
        BackendError: BACK-E003（檔案缺漏或損壞，或重建的裝置實體、重新編譯的 PIR 與原本不同）/ missing
            or damaged files, or the rebuilt instance or the recompiled PIR differs from the original.
    """
    from qcsope.backends.virtual import VirtualBackend

    every = checked_interval(checkpoint_every_s)
    out = Path(bundle)
    job = _read_document(out, "job.json", JOB_SCHEMA)
    progress = read_progress(out)
    missing = [k for k in _JOB_FIELDS if k not in job]
    if missing:
        raise _damaged("job.json", f"missing / 缺少 {', '.join(missing)}")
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
        workers=workers,
        cache_dir=cache_dir,
        calibration=[_overlay_from_json(o) for o in b.get("calibration", [])],
    )
    backend._model_calibration = tuple(_overlay_from_json(o) for o in b.get("model_calibration", []))
    state = job.get("realized")  # 舊的 job.json 沒有 / absent from older job.json files
    if state is not None and state["realized_hash"] != backend.realized.hash():
        backend._realized = backend.realized.with_state(state)
        if backend.realized.hash() != state["realized_hash"]:
            raise BackendError(
                "BACK-E003",
                "重建的裝置實體與原本執行的不同，無法續跑",
                "the rebuilt device instance differs from the one the run started on; cannot resume",
                "以寫入 job.json 的 QCSOPE 版本續跑，或在新的資料夾以 run_resumable 重新執行",
                "resume with the QCSOPE version that wrote job.json, or start again in a new folder with "
                "run_resumable",
            )
    if job.get("control") is not None:
        backend._control = backend.realized.with_state(job["control"])
    opts = CompileOptions(**job["options"])
    prog = backend.compile(LogicalIR.from_json(job["circuit"]), opts)
    sha = hashlib.sha256(prog.physical_ir.dumps().encode("utf-8")).hexdigest()
    if sha != job["pir_sha256"]:
        raise BackendError(
            "BACK-E003",
            "重新編譯的 PIR 與原本的不同（編譯器或裝置已改變），無法續跑",
            "the recompiled PIR differs from the original (compiler or device changed); cannot resume",
            "以寫入 job.json 的 QCSOPE 版本續跑，或在新的資料夾以 run_resumable 重新執行",
            "resume with the QCSOPE version that wrote job.json, or start again in a new folder with "
            "run_resumable",
        )
    progress["resumed"] = True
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
