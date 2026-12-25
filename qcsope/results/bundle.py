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
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import yaml

from qcsope.errors import is_critical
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
    "SCHEMA",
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


def _bundled_device_doc(device: Any, d: Path) -> dict[str, Any]:
    """裝置文件，所引用的 overlay 檔（製程、實體、校正）複製進 bundle 的 ``overlays/<種類>/``，讓
    ``device.qhdl.yaml`` 讀回時不依賴原始目錄（spec §21.1）。
    The device document with its referenced overlay files (fabrication, instance, calibration)
    copied into the bundle's ``overlays/<kind>/``, so ``device.qhdl.yaml`` reloads without the
    original directory.

    一定有 ``data_pack`` 區塊，所以之後不論選用哪個資料包，讀回的都是同一個裝置（spec §12.6.7 規則 5）/ there
    always is a ``data_pack`` block, so it reloads as the same device whatever pack is active later (spec
    §12.6.7 rule 5)."""
    doc = {**device.raw, DATA_PACK_KEY: device.raw.get(DATA_PACK_KEY) or dict(NOTHING_BOUND)}
    refs = doc.get("overlays")
    src_dir = Path(device.path).parent if device.path is not None else None
    if not isinstance(refs, dict) or src_dir is None:
        return doc
    out: dict[str, Any] = {}
    for kind, paths in refs.items():
        if not isinstance(paths, list):
            out[kind] = paths
            continue
        moved = []
        for p in paths:
            src = Path(p) if Path(p).is_absolute() else src_dir / p
            rel = Path("overlays") / str(kind) / src.name
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            if not ((d / rel).exists() and src.samefile(d / rel)):  # 裝置就是從這個 bundle 載入的
                shutil.copyfile(src, d / rel)
            moved.append(rel.as_posix())
        out[kind] = moved
    doc["overlays"] = out
    return doc


def _is_same_run(d: Path, manifest: Mapping[str, Any]) -> bool:
    """``d`` 是空的，或已存著同一次執行（舊 manifest 含新 manifest 的全部欄位）/ ``d`` holds no run, or
    the same one (its manifest contains every field of the new manifest)."""
    f = d / BUNDLE_LAYOUT["manifest"]
    if not f.exists():
        return True
    try:
        old = json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return False
    return isinstance(old, dict) and all(k in old and old[k] == v for k, v in _clean(manifest).items())


def _remove_stale(d: Path) -> None:
    """移除另一次執行的選用檔案：新結果沒有寫的檔案會被當成它的一部分讀回 / remove another run's optional
    files, which would otherwise load as part of the new result."""
    for name in ("device", "realized_device", "circuit", "program", "events"):
        (d / BUNDLE_LAYOUT[name]).unlink(missing_ok=True)
    for f in (d / "channels").glob("*.npz"):
        f.unlink()
    if not (d / "job.json").exists():
        (d / BUNDLE_LAYOUT["progress"]).unlink(missing_ok=True)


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
        end, wait_s = time.monotonic() + REPLACE_TIMEOUT_S, 0.005
        while True:
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if time.monotonic() >= end:
                    raise
                time.sleep(wait_s)
                wait_s = min(2.0 * wait_s, 0.1)
    finally:
        tmp.unlink(missing_ok=True)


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
    # overlay 先複製（來源可能就在這個 bundle 中），再清掉另一次執行的檔案 / copy the overlays first (their
    # source may be this very bundle), then clear another run's files
    device_doc = _bundled_device_doc(device, d) if device is not None else None
    if not _is_same_run(d, result.manifest):
        _remove_stale(d)
    _dump(
        d / BUNDLE_LAYOUT["manifest"],
        {"schema": RUN_MANIFEST_SCHEMA, **result.manifest, **dict(manifest_extra or {})},
    )
    if device_doc is not None:
        write_text_atomic(
            d / BUNDLE_LAYOUT["device"], yaml.safe_dump(device_doc, sort_keys=False, allow_unicode=True)
        )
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
    _dump(d / BUNDLE_LAYOUT["results"], summary)
    _dump_traces(d / BUNDLE_LAYOUT["provenance"], result.op_traces)
    if not (d / BUNDLE_LAYOUT["progress"]).exists():  # longrun 自己維護 / longrun maintains its own
        _dump(
            d / BUNDLE_LAYOUT["progress"],
            {"schema": SCHEMA["progress"], "status": "done", "shots_completed": result.n_shots},
        )
    _dump_lines(d / BUNDLE_LAYOUT["log"], (*_log(result), *log), sort_keys=True)
    return d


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
    _dump(d / BUNDLE_LAYOUT["manifest"], {"schema": RUN_MANIFEST_SCHEMA, **manifest})
    if realized is not None:
        write_text_atomic(
            d / BUNDLE_LAYOUT["device"],
            yaml.safe_dump(_bundled_device_doc(realized.device, d), sort_keys=False, allow_unicode=True),
        )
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


def read_provenance(path: str | Path) -> tuple[ProvenanceTrace, ...]:
    """讀取 ``provenance.jsonl`` / read ``provenance.jsonl``."""
    p = Path(path)
    if not p.exists():
        return ()
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            doc = json.loads(line)
            doc.pop("schema", None)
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
    """讀取 run bundle（舊版自動遷移，不改寫檔案）/ load a run bundle (legacy migrated on the fly)."""
    from qcsope.results.result import Result

    d = Path(path)
    if _is_legacy(d):
        return _load_legacy(d)
    manifest = json.loads((d / BUNDLE_LAYOUT["manifest"]).read_text(encoding="utf-8"))
    summary = json.loads((d / BUNDLE_LAYOUT["results"]).read_text(encoding="utf-8"))
    for name, doc in (("manifest", manifest), ("results", summary)):
        if not str(doc.get("schema", "")).startswith(SCHEMA[name].rsplit("/", 1)[0] + "/"):
            raise ValueError(f"{d / BUNDLE_LAYOUT[name]}: schema {doc.get('schema')!r} ≠ {SCHEMA[name]!r}")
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
    )
