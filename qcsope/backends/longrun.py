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
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.mbqc import MBQCProgram
from qcsope.engines.t1 import T1Engine, T1Result
from qcsope.errors import BackendError
from qcsope.frontend import LogicalIR, QuantumCircuit
from qcsope.hardware import device_from_mapping
from qcsope.results import Result
from qcsope.rng import make_generator

__all__ = [
    "JOB_SCHEMA",
    "PROGRESS_SCHEMA",
    "merge_t1_results",
    "read_progress",
    "resume",
    "run_resumable",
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


def _run_chunks(
    backend: Any,
    prog: MBQCProgram,
    bundle: Path,
    job: Mapping[str, Any],
    progress: dict[str, Any],
    *,
    checkpoint_every_s: float,
    stop_after_chunks: int | None,
    t0: float,
) -> Result | None:
    from qcsope.backends.fbqc import executable_pattern

    shots, chunk, seed, mode = int(job["shots"]), int(job["chunk_shots"]), int(job["seed"]), job["mode"]
    n_chunks = math.ceil(shots / chunk)
    parts = [t1_from_json(p) for p in progress["parts"]]
    exe, _ = executable_pattern(prog, backend.realized)
    last_save = time.monotonic()
    ran = 0

    def save(status: str) -> None:
        progress.update(
            status=status,
            chunks_done=len(parts),
            parts=[t1_to_json(p) for p in parts],
            shots_done=sum(p.shots for p in parts),
            updated=_now(),
        )
        _write_atomic(bundle / "progress.json", progress)

    try:
        while len(parts) < n_chunks:
            if stop_after_chunks is not None and ran >= stop_after_chunks:
                save("interrupted")
                return None
            c = len(parts)
            n = min(chunk, shots - c * chunk)
            eng = T1Engine(int(job["max_live"]), _chunk_seed_rng(seed, c))
            parts.append(
                eng.run_pattern(
                    exe,
                    n,
                    condition_on_heralds=mode == "fusions",
                    condition_on_fusions=mode == "fusions",
                )
            )
            ran += 1
            if time.monotonic() - last_save >= checkpoint_every_s:
                save("running")
                last_save = time.monotonic()
    except KeyboardInterrupt:  # 存下已完成的區塊再離開 / keep finished chunks, then leave
        save("interrupted")
        raise
    save("done")
    res = backend.mbqc_result(prog, merge_t1_results(parts), seed, shots, mode, t0)
    res.manifest.update(
        resumable=True,
        chunk_shots=chunk,
        chunks=n_chunks,
        seed_sequence_spawn_key=list(_SPAWN),
        resumed=bool(progress.get("resumed", False)),
    )
    return res  # type: ignore[no-any-return]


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
) -> Result | None:
    """在 T1 上以可續跑的方式執行，進度寫入 ``bundle/progress.json`` / run resumably on T1.

    Args:
        backend: ``VirtualBackend``（T1 / MBQC 路線）。
        chunk_shots: 每個區塊的 shot 數（寫入 job.json；續跑沿用）/ shots per chunk.
        checkpoint_every_s: 存檔間隔（預設取 backend 的 ``checkpoint_every_s``）/ checkpoint interval.
        stop_after_chunks: 執行這麼多區塊後停下（模擬中斷，測試用）/ stop after this many chunks
            (simulated interruption, for tests).
    Returns:
        完成時的 ``Result``；被停下時 None / the result, or None when stopped early.
    Raises:
        BackendError: BACK-E003（shots 或區塊大小不合法、程式不是 MBQC、裝置帶 calibration）。
    """
    if int(shots) <= 0 or int(chunk_shots) <= 0:
        raise BackendError(
            "BACK-E003", "shots 與 chunk_shots 必須為正", "shots and chunk_shots must be positive"
        )
    if backend._calibration:
        raise BackendError(
            "BACK-E003",
            "可續跑的執行尚不支援 calibration overlay",
            "resumable runs do not support calibration overlays yet",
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
    dev = backend.device
    run_seed = backend.seed if seed is None else int(seed)
    job = {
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
        },
        "circuit": prog.logical_ir.to_json(),
        "options": _options_json(opts),
        "shots": int(shots),
        "seed": run_seed,
        "chunk_shots": int(chunk_shots),
        "mode": backend.sampling_mode(prog, int(shots)),
        "max_live": int(max_live),
        "pir_sha256": hashlib.sha256(prog.physical_ir.dumps().encode("utf-8")).hexdigest(),
        "created": _now(),
    }
    _write_atomic(out / "job.json", job)
    progress: dict[str, Any] = {
        "schema": PROGRESS_SCHEMA,
        "status": "running",
        "chunks_total": math.ceil(int(shots) / int(chunk_shots)),
        "chunks_done": 0,
        "parts": [],
    }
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
    )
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
