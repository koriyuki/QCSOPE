"""Run bundle 檔案配置（spec §21.1）：``Result.save``／``Result.load`` 的實作。

Run-bundle layout (spec §21.1): the implementation behind ``Result.save`` / ``Result.load``.

::

    runs/<id>/
    ├── manifest.json          RunManifest（schema qcsope.run_manifest/0.1）
    ├── device.qhdl.yaml       套用 preset／overrides 後的裝置（讀回得到同一 device_hash）
    ├── realized_device.json   抽樣的製程實體（qcsope.realized_device/0.1；``role`` = ``instance``，
    │                          或真實機器時的 ``control_model``）
    ├── circuit.json           LogicalIR（qcsope.logical_ir/0.1）
    ├── program.pir.json       Physical IR（qcsope.pir/0.1）
    ├── channels/              萃取的 instrument（<hash>.npz）+ index.json（qcsope.channel_index/0.1）
    ├── events/part-0000.npz   EventBatch 欄位；events/decoded-0000.npz 每個 shot 的分類與位元
    ├── results.json           計數、shot 分類、估計（qcsope.results/0.1）
    ├── provenance.jsonl       每個邏輯操作一行 ProvenanceTrace（qcsope.provenance_trace/0.1）
    ├── progress.json          續跑狀態（qcsope.progress/0.1；長時間執行由 longrun 維護）
    └── log.jsonl              結構化記錄（qcsope.log/0.1）

**[中]** 只用 JSON、YAML、NPZ（``allow_pickle=False``）；每份 JSON（含 JSONL 的每一行）都有 ``schema``。
舊版（無 schema 的 ``result.json``、``decoded.npz``、``events.npz``、``physical_ir.json``）由
:func:`migrate_bundle` 轉成目前版本，:func:`load_result` 讀取時自動遷移（不改寫檔案）。

**[EN]** JSON, YAML and NPZ only (``allow_pickle=False``); every JSON document, including each JSONL
line, carries ``schema``. The unversioned legacy layout is converted by :func:`migrate_bundle`;
:func:`load_result` migrates it on the fly without rewriting files.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import threading
import time
from collections.abc import Callable, Collection, Iterable, Mapping
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import yaml

from qcsope.errors import BackendError, is_critical
from qcsope.frontend.circuit import QuantumCircuit
from qcsope.frontend.ir import LogicalIR
from qcsope.hardware import Device, RealizedDevice
from qcsope.hardware.binding import DATA_PACK_KEY, NOTHING_BOUND
from qcsope.jsontypes import as_list
from qcsope.provenance.manifest import RUN_MANIFEST_SCHEMA
from qcsope.provenance.trace import ProvenanceTrace
from qcsope.results.decode import DecodedShots
from qcsope.results.events import EventBatch

if TYPE_CHECKING:
    from qcsope.results.result import Result

__all__ = [
    "BUNDLE_LAYOUT",
    "RUN_FILES",
    "SCHEMA",
    "check_schema",
    "check_target",
    "clear_other_run",
    "load_result",
    "log_entry",
    "migrate_bundle",
    "read_provenance",
    "save_document_run",
    "save_result",
    "write_text_atomic",
]

#: 檔名（spec §21.1）/ file names
BUNDLE_LAYOUT = {
    "manifest": "manifest.json",
    "device": "device.qhdl.yaml",
    "realized_device": "realized_device.json",
    "circuit": "circuit.json",
    "program": "program.pir.json",
    "channels": "channels/index.json",
    "events": "events/part-0000.npz",
    "decoded": "events/decoded-0000.npz",
    "results": "results.json",
    "provenance": "provenance.jsonl",
    "progress": "progress.json",
    "log": "log.jsonl",
}

#: 一次執行可能留在 bundle 的所有檔案（manifest 以外）：§21.1 配置、儀表板與 ``qcsope budget`` 的文件、QEC、
#: 校正、續跑的工作 / every file a run may leave in its bundle besides the manifest: the §21.1 layout, the
#: documents of the dashboard and ``qcsope budget``, QEC, calibration, and the resumable job
RUN_FILES = (
    *(f for k, f in BUNDLE_LAYOUT.items() if k != "manifest"),
    "noise_budget.json",
    "failure_rates.json",
    "ir.json",
    "qec.json",
    "calibration.json",
    "calibration.qhdl-cal.yaml",
    "experiments.json",
    "job.json",
    "channels/*.npz",
    "events/*.npz",
    "overlays/*/*",
    "qec/*.json",
)

#: 各文件的 schema / schema of each document
SCHEMA = {
    "manifest": RUN_MANIFEST_SCHEMA,
    "realized_device": "qcsope.realized_device/0.1",
    "circuit": "qcsope.logical_ir/0.1",
    "channels": "qcsope.channel_index/0.1",
    "results": "qcsope.results/0.1",
    "provenance": "qcsope.provenance_trace/0.1",
    "progress": "qcsope.progress/0.1",
    "log": "qcsope.log/0.1",
}


def _bundled_device_doc(device: Any) -> tuple[dict[str, Any], dict[str, bytes]]:
    """裝置文件，所引用的 overlay 檔（製程、實體、校正）改指向 bundle 的 ``overlays/<種類>/``，讓
    ``device.qhdl.yaml`` 讀回時不依賴原始目錄（spec §21.1）；另回傳要寫入的檔案（相對路徑 → 內容）。先全部讀進
    記憶體：來源可能就在要覆寫的 bundle 中。不同資料夾的同名檔案各有自己的名稱（不分大小寫，Windows 相同）。
    The device document whose overlay files (fabrication, instance, calibration) point into the bundle's
    ``overlays/<kind>/``, so ``device.qhdl.yaml`` reloads without the original directory, and the files to
    write (relative path → content). They are read first, because their source may be the very bundle that is
    overwritten. Files of the same name from different folders get names of their own (ignoring case, as
    Windows does).

    一定有 ``data_pack`` 區塊，所以之後不論選用哪個資料包，讀回的都是同一個裝置（spec §12.6.7 規則 5）/ there
    always is a ``data_pack`` block, so it reloads as the same device whatever pack is active later (spec
    §12.6.7 rule 5)."""
    doc = {**device.raw, DATA_PACK_KEY: device.raw.get(DATA_PACK_KEY) or dict(NOTHING_BOUND)}
    refs = doc.get("overlays")
    src_dir = Path(device.path).parent if device.path is not None else None
    files: dict[str, bytes] = {}
    if not isinstance(refs, dict) or src_dir is None:
        return doc, files
    out: dict[str, Any] = {}
    for kind, paths in refs.items():
        if not isinstance(paths, list):
            out[kind] = paths
            continue
        moved = []
        used: set[str] = set()
        for p in paths:
            src = src_dir / p  # 絕對路徑時就是 p / p itself when absolute
            name, k = src.name, 1
            while name.casefold() in used:
                k += 1
                name = f"{k}-{src.name}"
            used.add(name.casefold())
            rel = f"overlays/{kind}/{name}"
            files[rel] = src.read_bytes()
            moved.append(rel)
        out[kind] = moved
    doc["overlays"] = out
    return doc, files


def _write_device(d: Path, doc: Mapping[str, Any], overlays: Mapping[str, bytes]) -> None:
    for rel, data in overlays.items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_bytes(data)
    write_text_atomic(d / BUNDLE_LAYOUT["device"], yaml.safe_dump(doc, sort_keys=False, allow_unicode=True))


def _is_same_run(d: Path, manifest: Mapping[str, Any]) -> bool:
    """``d`` 是空的、已存著同一次執行（舊 manifest 含新 manifest 的全部欄位），或是這次執行自己的檢查點目錄 /
    ``d`` holds no run, the same one (its manifest contains every field of the new manifest), or is this
    run's own checkpoint directory."""
    own = manifest.get("checkpoint_bundle")
    if own is not None and Path(str(own)).resolve() == d.resolve():
        return True
    f = d / BUNDLE_LAYOUT["manifest"]
    if not f.exists():
        return not (d / "job.json").exists()
    try:
        old = json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return False
    # 舊版 manifest 沒有 schema / a legacy manifest has no schema
    new = {k: v for k, v in _clean(manifest).items() if k != "schema"}
    return isinstance(old, dict) and all(k in old and old[k] == v for k, v in new.items())


def check_target(path: str | Path, manifest: Mapping[str, Any] | None = None) -> None:
    """``path`` 存著另一個還沒跑完的可續跑工作時拒絕寫入：它的進度無法重建。已完成的工作可以覆寫。
    Refuse to write into a folder that holds another resumable job which has not finished: its progress
    could not be recovered. A finished job may be overwritten.

    Args:
        manifest: 要寫入的執行；None = 還不知道（執行前檢查）/ the run to write; None when it is not known
            yet (a check before running).
    Raises:
        BackendError: BACK-E003。
    """
    d = Path(path)
    if not (d / "job.json").exists() or (manifest is not None and _is_same_run(d, manifest)):
        return
    try:
        status = json.loads((d / BUNDLE_LAYOUT["progress"]).read_text(encoding="utf-8"))["status"]
    except (OSError, ValueError, LookupError, TypeError):
        status = "damaged"
    if status != "done":
        raise BackendError(
            "BACK-E003",
            f"{d} 是一個還沒跑完的可續跑工作（{status}），不覆寫它的進度",
            f"{d} holds a resumable job that has not finished ({status}); its progress is not overwritten",
            "以 `qcsope resume` 續跑、使用另一個資料夾，或先刪除它",
            "continue it with `qcsope resume`, use another folder, or delete it first",
        )


def clear_other_run(d: Path, manifest: Mapping[str, Any], keep: Collection[str] = ()) -> None:
    """``d`` 存著另一次執行時，移除它的所有檔案（``RUN_FILES``）：留下的檔案會被當成新執行的一部分讀回與顯示。
    When ``d`` holds another run, remove all of its files (``RUN_FILES``); anything left would load and be
    shown as part of the new run.

    Args:
        manifest: 新執行的 manifest / the new run's manifest.
        keep: 新執行一定會重寫的檔案，直接取代而不先刪除 / files the new run always rewrites; they are
            replaced rather than deleted first.
    Raises:
        BackendError: BACK-E003，``d`` 是另一個還沒跑完的工作 / ``d`` holds another unfinished job.
    """
    if _is_same_run(d, manifest):
        return
    check_target(d, manifest)
    for pattern in RUN_FILES:
        for f in list(d.glob(pattern)):
            if f.is_file() and f.relative_to(d).as_posix() not in keep:
                _retry(partial(f.unlink, missing_ok=True))


#: 檔案正被別的程式開著時，重試取代多久 / how long a file that another program holds open is retried
REPLACE_TIMEOUT_S = 10.0


def write_text_atomic(path: Path, text: str) -> None:
    """先寫暫存檔再改名：同時讀取的程式（儀表板）只看到舊的或新的完整檔案（UTF-8）。Windows 不能取代別的程式正
    開著的檔案，所以會重試 :data:`REPLACE_TIMEOUT_S` 秒，長時間模擬的結果才不會因此寫不進去。
    Write a temporary file, then rename: a concurrent reader (the dashboard) sees either the old or the
    new complete file (UTF-8). Windows cannot replace a file that another program holds open, so the rename
    is repeated for :data:`REPLACE_TIMEOUT_S`; the results of a long simulation are not lost to a reader.

    Raises:
        PermissionError: 時限內一直無法取代 / the file could not be replaced in that time.
    """
    tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        _retry(lambda: os.replace(tmp, path))
    finally:
        tmp.unlink(missing_ok=True)


def _retry(action: Callable[[], object]) -> None:
    """重複檔案操作，直到別的程式放開檔案（Windows）/ repeat a file operation until another program lets go of
    the file (Windows)."""
    end, wait_s = time.monotonic() + REPLACE_TIMEOUT_S, 0.005
    while True:
        try:
            action()
            return
        except PermissionError:
            if time.monotonic() >= end:
                raise
            time.sleep(wait_s)
            wait_s = min(2.0 * wait_s, 0.1)


def _dump(path: Path, doc: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(
        path, json.dumps(_clean(doc), indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
    )


def _dump_lines(path: Path, records: Iterable[Mapping[str, Any]], *, sort_keys: bool = False) -> None:
    """JSON Lines，一行一筆 / JSON Lines, one record per line."""
    lines = (
        json.dumps(_clean(r), ensure_ascii=False, sort_keys=sort_keys, allow_nan=False) + "\n"
        for r in records
    )
    write_text_atomic(path, "".join(lines))


def _dump_traces(path: Path, traces: Iterable[ProvenanceTrace]) -> None:
    _dump_lines(path, ({"schema": SCHEMA["provenance"], **t.to_json()} for t in traces))


def _clean(x: Any) -> Any:
    """可寫入嚴格 JSON 的物件（NaN／inf → null）/ strict-JSON value (NaN / inf → null)."""
    if isinstance(x, Mapping):
        return {str(k): _clean(v) for k, v in x.items()}
    if isinstance(x, set | frozenset):
        return [_clean(v) for v in sorted(x, key=str)]
    if isinstance(x, list | tuple):
        return [_clean(v) for v in x]
    if isinstance(x, np.ndarray):
        return _clean(x.tolist())
    if isinstance(x, bool | np.bool_):
        return bool(x)
    if isinstance(x, int | np.integer):
        return int(x)
    if isinstance(x, float | np.floating):
        v = float(x)
        return v if math.isfinite(v) else None
    if x is None or isinstance(x, str):
        return x
    return str(x)


def log_entry(level: str, message: str, code: str = "", **fields: Any) -> dict[str, Any]:
    """``log.jsonl`` 的一行 / one ``log.jsonl`` record."""
    return {"schema": SCHEMA["log"], "level": level, "code": code, "message": message, **fields}


def _log(result: Result) -> list[dict[str, Any]]:
    man = result.manifest
    out: list[dict[str, Any]] = []
    for code in as_list(man.get("model_validity_warnings")):
        out.append(log_entry("warning", "model validity warning", str(code)))
    for w in as_list(man.get("warnings")):
        out.append(log_entry("critical" if is_critical(str(w)) else "warning", str(w)))
    for d in as_list(man.get("compile_diagnostics")):
        text = d if isinstance(d, str) else json.dumps(d, sort_keys=True, default=str)
        out.append(log_entry("info", text, "compile"))
    out.append(
        log_entry(
            "info",
            "run complete",
            tier=man.get("tier"),
            shots_completed=man.get("shots_completed", result.n_shots),
            wall_time_s=man.get("wall_time_s"),
        )
    )
    return out


def _channels(result: Result, root: Path) -> dict[str, Any]:
    used: dict[str, list[int]] = {}
    for t in result.op_traces:
        for h in t.instrument_hashes:
            used.setdefault(h, [])
            if t.logical_op_index is not None:
                used[h].append(int(t.logical_op_index))
    files: dict[str, str] = {}
    for h, ins in sorted(result.instruments.items()):
        name = f"{h.split(':', 1)[-1]}.npz"
        ins.save_npz(root / "channels" / name)
        files[h] = name
    return {
        "schema": SCHEMA["channels"],
        "instruments": [
            {"hash": h, "logical_ops": sorted(set(ops)), "file": files.get(h)}
            for h, ops in sorted(used.items())
        ],
    }


def result_estimates(result: Result) -> dict[str, Any]:
    """每個位元串 P(鍵 | accepted) 的估計（含 95% 區間）/ per-key estimates with 95% intervals."""
    return {k: result.success_probability(k.__eq__).to_json() for k in sorted(result.probabilities())}


#: :func:`save_result` 每次都重寫的檔案；progress.json 只在沒有時才寫，所以不在其中 / the files
#: :func:`save_result` always rewrites; progress.json is written only when absent, so it is not one of them
_ALWAYS_WRITTEN = tuple(BUNDLE_LAYOUT[k] for k in ("channels", "decoded", "results", "provenance", "log"))


def save_result(
    result: Result,
    path: str | Path,
    *,
    circuit: QuantumCircuit | LogicalIR | None = None,
    device: Device | None = None,
    realized: RealizedDevice | None = None,
    manifest_extra: Mapping[str, Any] | None = None,
    results_extra: Mapping[str, Any] | None = None,
    log: Iterable[Mapping[str, Any]] = (),
) -> Path:
    """依 spec §21.1 寫出 run bundle / write the §21.1 run bundle.

    Args:
        circuit / device / realized: 邏輯電路、``Device`` 與 ``RealizedDevice``；未給時取自
            ``result.origin``（後端執行邏輯電路時設定）/ default to ``result.origin``.
        manifest_extra: 加入 manifest 的欄位（例如儀表板的 ``run_id``）/ extra manifest fields.
        results_extra: 加入 ``results.json`` 的欄位（例如理想分布、TVD）/ extra ``results.json`` fields.
        log: 額外的 ``log.jsonl`` 紀錄 / extra log records.
    Returns:
        bundle 目錄 / the bundle directory.
    """
    d = Path(path)
    d.mkdir(parents=True, exist_ok=True)
    origin = result.origin
    role = "instance"
    if origin is not None:
        circuit = circuit if circuit is not None else origin.circuit
        backend = origin.backend
        device = device if device is not None else backend.device
        if realized is None:
            realized = backend.realized
            if realized is None and origin.noise_backend is not None:
                # 真實機器的實體參數未知：寫出控制系統所用的模型（數位分身：已知設計 + calibration
                # overlay），並標明角色（SPEC-ENG-012）/ the real machine's instance is unknown: write the
                # model the control system uses (the digital twin) and mark its role
                realized = origin.noise_backend.realized
                role = "control_model"
    device_files = _bundled_device_doc(device) if device is not None else None
    # 讀回的結果（Result.load）本身沒有的文件，由它的 bundle 複製 / the documents a loaded result does not
    # hold itself are copied from its bundle
    source = result.source if result.source is not None and _is_same_run_at(result) else None
    clear_other_run(d, result.manifest, _ALWAYS_WRITTEN)
    _dump(
        d / BUNDLE_LAYOUT["manifest"],
        {"schema": RUN_MANIFEST_SCHEMA, **result.manifest, **dict(manifest_extra or {})},
    )
    if device_files is not None:
        _write_device(d, *device_files)
    if realized is not None:
        _dump(d / BUNDLE_LAYOUT["realized_device"], {**realized.to_json(), "role": role})
    if circuit is not None:
        ir = circuit.to_ir() if isinstance(circuit, QuantumCircuit) else circuit
        _dump(d / BUNDLE_LAYOUT["circuit"], ir.to_json())
    if result.physical_ir_json is not None:
        write_text_atomic(
            d / BUNDLE_LAYOUT["program"],
            json.dumps(result.physical_ir_json, sort_keys=True, indent=1, ensure_ascii=False),
        )
    if source is None or result.instruments:
        _dump(d / BUNDLE_LAYOUT["channels"], _channels(result, d))
    if isinstance(result.events, EventBatch):
        result.events.save(d / BUNDLE_LAYOUT["events"])
    (d / BUNDLE_LAYOUT["decoded"]).parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        d / BUNDLE_LAYOUT["decoded"], shot_class=result.decoded.shot_class, bits=result.decoded.bits
    )
    summary = {
        "schema": SCHEMA["results"],
        "n_shots": result.n_shots,
        "counts": result.counts,
        "shot_classes": result.shot_classes,
        "accepted_fraction": result.accepted_fraction,
        "exact": result.exact,
        # 儀表板 Results 頁需要的機率與逐鍵估計（SPEC-API-008）/ what the dashboard Results page reads
        "probabilities": result.probabilities(),
        "estimates": result_estimates(result),
        "weighted": result.weights is not None,
        # 重要性抽樣權重（Σw, Σw²）/ importance weights
        "weights": None
        if result.weights is None
        else {k: list(v) for k, v in sorted(result.weights.items())},
        **dict(results_extra or {}),
    }
    if source is not None:
        _copy_missing(source, d, with_device=device_files is None)
        # 理想分布、TVD… / the ideal distribution, TVD…
        summary = {**json.loads((source / BUNDLE_LAYOUT["results"]).read_text(encoding="utf-8")), **summary}
    _dump(d / BUNDLE_LAYOUT["results"], summary)
    _dump_traces(d / BUNDLE_LAYOUT["provenance"], result.op_traces)
    if not (d / BUNDLE_LAYOUT["progress"]).exists():  # longrun 自己維護 / longrun maintains its own
        _dump(
            d / BUNDLE_LAYOUT["progress"],
            {"schema": SCHEMA["progress"], "status": "done", "shots_completed": result.n_shots},
        )
    _dump_lines(d / BUNDLE_LAYOUT["log"], (*_log(result), *log), sort_keys=True)
    return d


def _is_same_run_at(result: Result) -> bool:
    """結果讀自的 bundle 現在仍存著同一次執行 / the bundle the result was loaded from still holds that run."""
    d = result.source
    if d is None or not (d / BUNDLE_LAYOUT["manifest"]).is_file() or not _is_same_run(d, result.manifest):
        return False
    old = json.loads((d / BUNDLE_LAYOUT["results"]).read_text(encoding="utf-8"))
    return bool(old.get("counts") == result.counts)


def _copy_missing(source: Path, d: Path, *, with_device: bool) -> None:
    """把 ``source`` 的執行檔案中 ``d`` 還沒有的複製過去；續跑的工作與進度只屬於原本的資料夾。
    Copy the run files of ``source`` that ``d`` does not have yet; a resumable job and its progress belong
    to their own folder only."""
    skip = {"job.json", BUNDLE_LAYOUT["progress"]}
    for pattern in RUN_FILES:
        for f in source.glob(pattern):
            rel = f.relative_to(source).as_posix()
            device = rel == BUNDLE_LAYOUT["device"] or rel.startswith("overlays/")
            if not f.is_file() or (d / rel).exists() or rel in skip or (device and not with_device):
                continue
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, d / rel)


def save_document_run(
    path: str | Path,
    manifest: Mapping[str, Any],
    results: Mapping[str, Any],
    *,
    realized: RealizedDevice | None = None,
    traces: Iterable[ProvenanceTrace] = (),
    documents: Mapping[str, Mapping[str, Any]] | None = None,
    log: Iterable[Mapping[str, Any]] = (),
) -> Path:
    """沒有 ``Result`` 的執行（QEC 記憶實驗、邏輯區塊…）依同一個 §21.1 配置寫出 bundle：manifest、
    裝置文件與實體、``results.json``、``provenance.jsonl``、``progress.json``、``log.jsonl``，外加
    ``documents``（相對路徑 → JSON 文件，例如 ``qec/memory.json``）/ write a run without a ``Result``
    (QEC memory experiments, logical blocks…) in the same §21.1 layout, plus ``documents`` (relative
    path → JSON document, e.g. ``qec/memory.json``)."""
    d = Path(path)
    d.mkdir(parents=True, exist_ok=True)
    device_files = _bundled_device_doc(realized.device) if realized is not None else None
    clear_other_run(d, manifest, ("results.json", "provenance.jsonl", "progress.json", "log.jsonl"))
    _dump(d / BUNDLE_LAYOUT["manifest"], {"schema": RUN_MANIFEST_SCHEMA, **manifest})
    if realized is not None and device_files is not None:
        _write_device(d, *device_files)
        _dump(d / BUNDLE_LAYOUT["realized_device"], {**realized.to_json(), "role": "instance"})
    _dump(d / BUNDLE_LAYOUT["results"], {"schema": SCHEMA["results"], **results})
    _dump_traces(d / BUNDLE_LAYOUT["provenance"], traces)
    shots = manifest.get("shots_completed")
    _dump(
        d / BUNDLE_LAYOUT["progress"],
        {"schema": SCHEMA["progress"], "status": "done", "shots_completed": shots},
    )
    _dump_lines(d / BUNDLE_LAYOUT["log"], log, sort_keys=True)
    for rel, doc in (documents or {}).items():
        target = d / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(target, json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False))
    return d


def check_schema(doc: Mapping[str, Any], known: str, path: str | Path) -> None:
    """文件的 schema 必須正是這個版本能讀的（spec §21.1：不相容的變更會升版並附遷移函式；目前只有 0.1，沒有
    可遷移的舊編號）/ the document's schema must be the one this release reads (spec §21.1: incompatible
    changes bump the version and come with a migration; only 0.1 exists so far, nothing to migrate from).

    Raises:
        ValueError: 其他文件，或其他版本 / another document, or another version.
    """
    got = doc.get("schema")
    if got == known:
        return
    if str(got).rpartition("/")[0] == known.rpartition("/")[0]:
        raise ValueError(
            f"{path} 的格式版本是 {got!r}，這個版本的 QCSOPE 只能讀 {known!r}；請用寫出它的版本讀取 / "
            f"{path} has format version {got!r}, but this QCSOPE reads {known!r}; read it with the release "
            "that wrote it"
        )
    raise ValueError(f"{path}: schema {got!r} ≠ {known!r}")


def read_provenance(path: str | Path) -> tuple[ProvenanceTrace, ...]:
    """讀取 ``provenance.jsonl`` / read ``provenance.jsonl``.

    Raises:
        ValueError: 損壞的行，或這個版本不能讀的格式版本 / a damaged line, or a format version this release
            does not read.
    """
    p = Path(path)
    if not p.exists():
        return ()
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            doc = json.loads(line)
            if "schema" in doc:  # 舊版的行沒有 / legacy lines have none
                check_schema(doc, SCHEMA["provenance"], p)
                del doc["schema"]
            out.append(ProvenanceTrace.from_json(doc))
    return tuple(out)


def _is_legacy(d: Path) -> bool:
    return not (d / BUNDLE_LAYOUT["results"]).exists() and (d / "result.json").exists()


def migrate_bundle(path: str | Path) -> Path:
    """把舊版（無 schema）的 bundle 就地轉成目前的 §21.1 配置 / migrate a legacy bundle in place.

    舊檔案 ``result.json``、``decoded.npz``、``events.npz``、``physical_ir.json`` 轉寫後移除；已是目前
    版本時不動 / legacy files are rewritten and removed; current bundles are left alone.
    """
    from qcsope.results.result import Result

    d = Path(path)
    if not _is_legacy(d):
        return d
    res = _load_legacy(d)
    old_manifest = json.loads((d / BUNDLE_LAYOUT["manifest"]).read_text(encoding="utf-8"))
    upgraded = Result(
        res.decoded,
        {"schema": RUN_MANIFEST_SCHEMA, **old_manifest},
        res.events,
        res.physical_ir_json,
        res.exact,
        res.weights,
        op_traces=res.op_traces,
    )
    save_result(
        upgraded, d, log=[log_entry("info", "migrated from the unversioned bundle layout", "migrate")]
    )
    for name in ("result.json", "decoded.npz", "events.npz", "physical_ir.json"):
        (d / name).unlink(missing_ok=True)
    return d


def _load_legacy(d: Path) -> Result:
    from qcsope.results.result import Result

    manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    summary = json.loads((d / "result.json").read_text(encoding="utf-8"))
    with np.load(d / "decoded.npz", allow_pickle=False) as z:
        decoded = DecodedShots(z["shot_class"].astype(np.int8), z["bits"].astype(np.int8))
    events = EventBatch.load(d / "events.npz") if (d / "events.npz").exists() else None
    pir_f = d / "physical_ir.json"
    pir = json.loads(pir_f.read_text(encoding="utf-8")) if pir_f.exists() else None
    raw_w = summary.get("weights")
    weights = None if raw_w is None else {k: (float(v[0]), float(v[1])) for k, v in raw_w.items()}
    return Result(
        decoded,
        manifest,
        events,
        pir,
        summary.get("exact"),
        weights,
        op_traces=read_provenance(d / "provenance.jsonl"),
    )


def load_result(path: str | Path) -> Result:
    """讀取 run bundle（舊版自動遷移，不改寫檔案）/ load a run bundle (legacy migrated on the fly).

    Raises:
        ValueError: 不是 run bundle，或格式版本不同 / not a run bundle, or another format version.
    """
    from qcsope.results.result import Result

    d = Path(path)
    if _is_legacy(d):
        return _load_legacy(d)
    manifest = json.loads((d / BUNDLE_LAYOUT["manifest"]).read_text(encoding="utf-8"))
    summary = json.loads((d / BUNDLE_LAYOUT["results"]).read_text(encoding="utf-8"))
    for name, doc in (("manifest", manifest), ("results", summary)):
        check_schema(doc, SCHEMA[name], d / BUNDLE_LAYOUT[name])
    with np.load(d / BUNDLE_LAYOUT["decoded"], allow_pickle=False) as z:
        decoded = DecodedShots(z["shot_class"].astype(np.int8), z["bits"].astype(np.int8))
    ev = d / BUNDLE_LAYOUT["events"]
    events = EventBatch.load(ev) if ev.exists() else None
    pf = d / BUNDLE_LAYOUT["program"]
    pir = json.loads(pf.read_text(encoding="utf-8")) if pf.exists() else None
    raw_w = summary.get("weights")
    weights = None if raw_w is None else {k: (float(v[0]), float(v[1])) for k, v in raw_w.items()}
    return Result(
        decoded,
        manifest,
        events,
        pir,
        summary.get("exact"),
        weights,
        op_traces=read_provenance(d / BUNDLE_LAYOUT["provenance"]),
        source=d.resolve(),
    )
