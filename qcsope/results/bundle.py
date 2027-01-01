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

**[中]** manifest 的 ``files`` 記下 QCSOPE 寫進資料夾的每個檔案與其 SHA-256。存入另一次執行時只刪除或取代有記錄、
而且之後沒有改過的檔案；其他檔案都屬於使用者：會被當成新執行的文件的，以 BACK-E003 拒絕寫入，其餘原樣保留。

**[EN]** ``files`` in the manifest records every file QCSOPE wrote into the folder, with its SHA-256. Saving
another run deletes or replaces only files that are on record and unchanged since. All others are the user's:
one that would pass for a document of the new run makes the save fail with BACK-E003, the rest stay as they are.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

import numpy as np
import yaml

from qcsope.errors import BackendError, is_critical
from qcsope.frontend.circuit import QuantumCircuit
from qcsope.frontend.ir import LogicalIR
from qcsope.hardware import Device, RealizedDevice
from qcsope.hardware.binding import DATA_PACK_KEY, NOTHING_BOUND
from qcsope.jsontypes import JSONObject, as_list
from qcsope.provenance.manifest import RUN_MANIFEST_SCHEMA
from qcsope.provenance.trace import ProvenanceTrace
from qcsope.results.decode import DecodedShots
from qcsope.results.events import EventBatch

if TYPE_CHECKING:
    from qcsope.results.result import Result

__all__ = [
    "BUNDLE_LAYOUT",
    "DOCUMENTS",
    "QEC_DOCUMENTS",
    "RUN_FILES",
    "SCHEMA",
    "check_replaceable",
    "check_schema",
    "check_target",
    "load_result",
    "log_entry",
    "migrate_bundle",
    "read_provenance",
    "record_files",
    "save_document_run",
    "save_result",
    "write_run_files",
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
#: 程式庫的 T2 bundle（``QECOptions(run_dir=…)``）中儀表板會讀的文件 / the documents of the library's T2 bundles
#: that the dashboard reads
QEC_DOCUMENTS = ("qec/memory.json", "qec/block.json")
#: 只要存在就會被當成這次執行的一部分讀回或顯示的檔案 / the files that load and are shown as part of the run
#: whenever they are there
DOCUMENTS = (BUNDLE_LAYOUT["manifest"], *(f for f in RUN_FILES if "*" not in f), *QEC_DOCUMENTS)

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


def _bundled_device_doc(device: Device, folder: _Folder) -> tuple[dict[str, Any], dict[str, bytes]]:
    """裝置文件，所引用的 overlay 檔（製程、實體、校正）改指向 bundle 的 ``overlays/<種類>/``，讓
    ``device.qhdl.yaml`` 讀回時不依賴原始目錄（spec §21.1）；另回傳要寫入的檔案（相對路徑 → 內容）。先全部讀進
    記憶體：來源可能就在要覆寫的 bundle 中。不同資料夾的同名檔案各有自己的名稱（不分大小寫，Windows 相同）；
    ``folder`` 中使用者自己的檔案不覆寫：內容相同就直接引用，不同就換一個名稱。
    The device document whose overlay files (fabrication, instance, calibration) point into the bundle's
    ``overlays/<kind>/``, so ``device.qhdl.yaml`` reloads without the original directory, and the files to
    write (relative path → content). They are read first, because their source may be the very bundle that is
    overwritten. Files of the same name from different folders get names of their own (ignoring case, as
    Windows does). A file of the user's in ``folder`` is not overwritten: it is referred to when it has the
    same content, else the overlay gets another name.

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
            data = src.read_bytes()
            name, k = src.name, 1
            while True:
                rel = f"overlays/{kind}/{name}"
                theirs = folder.has_users_copy(rel, data)
                if name.casefold() not in used and (theirs or not folder.is_users(rel)):
                    break
                k += 1
                name = f"{k}-{src.name}"
            used.add(name.casefold())
            if not theirs:
                files[rel] = data
            moved.append(rel)
        out[kind] = moved
    doc["overlays"] = out
    return doc, files


# --------------------------------------------------------------------- whose files are in the folder
#: manifest 中記錄 QCSOPE 寫入的檔案的欄位：相對路徑 → SHA-256 / the manifest field that records the files
#: QCSOPE wrote: relative path → SHA-256
_RECORD = "files"
#: 一次執行的身分：每次執行都不同的實際時間，加上裝置、seed 與 shots；其他欄位（備註、名稱…）可以改 / the identity
#: of a run: its wall time, which differs from run to run, with the device, seed and shots; every other field
#: (a note, a name…) may be edited
_IDENTITY = ("wall_time_s", "device_hash", "seed", "shots_completed")


def _digest(d: Path, rel: str) -> str:
    """檔案內容的 SHA-256；manifest 是 ``files`` 以外的內容，因為記錄本身就在其中 / SHA-256 of a file; of the
    manifest, everything but ``files``, since the record is kept there."""
    if rel == BUNDLE_LAYOUT["manifest"]:
        doc = json.loads((d / rel).read_text(encoding="utf-8-sig"))
        body = {k: v for k, v in doc.items() if k != _RECORD}
        return "sha256:" + hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    with (d / rel).open("rb") as f:
        return "sha256:" + hashlib.file_digest(f, "sha256").hexdigest()


def _inside(rel: str) -> bool:
    """記錄中的路徑確實在資料夾之內（bundle 可能來自別處）/ a recorded path that stays inside the folder (the
    bundle may come from elsewhere)."""
    p = PurePosixPath(rel)
    return bool(p.parts) and not p.is_absolute() and ".." not in p.parts and not {"\\", ":"} & set(rel)


@dataclass(frozen=True, slots=True)
class _Folder:
    """寫入之前，資料夾裡有什麼 / what a folder holds before it is written to."""

    path: Path
    #: 其中的 manifest（沒有時為 None）/ the manifest in it, or None
    manifest: JSONObject | None
    #: 有記錄的檔案 / the files on record
    record: Mapping[str, str]

    @staticmethod
    def open(d: Path) -> _Folder:
        """讀取 ``d`` 的 manifest / read the manifest of ``d``.

        Raises:
            BackendError: BACK-E003，``manifest.json`` 損壞或不是 QCSOPE 執行的 / a ``manifest.json`` that is
                damaged or not of a QCSOPE run.
        """
        f = d / BUNDLE_LAYOUT["manifest"]
        if not f.is_file():
            return _Folder(d, None, {})
        try:
            doc = json.loads(f.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            doc = None
        family = SCHEMA["manifest"].rpartition("/")[0]
        if not isinstance(doc, dict) or not (
            str(doc.get("schema")).rpartition("/")[0] == family or ("schema" not in doc and _is_legacy(d))
        ):
            raise BackendError(
                "BACK-E003",
                f"{f} 不是 QCSOPE 執行的 manifest（或已損壞），不寫入這個資料夾",
                f"{f} is not the manifest of a QCSOPE run (or is damaged); nothing is written to this folder",
                "使用另一個資料夾",
                "use another folder",
            )
        rec = doc.get(_RECORD)
        return _Folder(d, doc, {str(k): str(v) for k, v in rec.items()} if isinstance(rec, dict) else {})

    @property
    def from_older_version(self) -> bool:
        """執行由沒有記錄檔案的舊版寫出：之後加入的文件有記錄，其餘的無從分辨是不是使用者改過的 / the run was
        written by an older version, which kept no record: documents added later are on record, and of the others
        nobody can tell whether the user changed them."""
        return self.manifest is not None and BUNDLE_LAYOUT["manifest"] not in self.record

    def is_ours(self, rel: str) -> bool:
        """QCSOPE 寫的，而且之後沒有改過 / written by QCSOPE and unchanged since."""
        want = self.record.get(rel)
        return want is not None and (self.path / rel).is_file() and _digest(self.path, rel) == want

    def is_users(self, rel: str) -> bool:
        """已有檔案，但沒有記錄或改過 / there is a file, but not on record or changed since."""
        return (self.path / rel).exists() and not self.is_ours(rel)

    def has_users_copy(self, rel: str, data: bytes | Path) -> bool:
        """已有使用者的檔案，內容正是 ``data`` / there is a file of the user's with exactly the content
        ``data``."""
        f = self.path / rel
        if not self.is_users(rel) or not f.is_file():
            return False
        return f.read_bytes() == (data if isinstance(data, bytes) else data.read_bytes())

    def refuse(self, rels: Iterable[str]) -> None:
        """``rels`` 中有使用者的檔案時拒絕 / refuse when any of ``rels`` is a file of the user's.

        Raises:
            BackendError: BACK-E003。
        """
        found = sorted({r for r in rels if self.is_users(r)})
        if not found:
            return
        names = ", ".join(found[:5]) + (", …" if len(found) > 5 else "")
        raise BackendError(
            "BACK-E003",
            f"{self.path} 中有 {len(found)} 個檔案沒有 QCSOPE 寫入的記錄，或寫入後改過，不覆寫也不刪除：{names}",
            f"{self.path} holds {len(found)} file(s) that QCSOPE has no record of writing or that were changed "
            f"since; they are neither overwritten nor deleted: {names}",
            "使用另一個資料夾，或先移走或刪除這些檔案（舊版 QCSOPE 寫的資料夾沒有這份記錄）",
            "use another folder, or move or delete these files first (a folder written by an older QCSOPE version "
            "has no such record)",
        )


def _is_same_run(folder: _Folder, manifest: Mapping[str, Any], result: Result | None = None) -> bool:
    """``folder`` 存著 ``manifest`` 這次執行，或是它自己的檢查點目錄 / ``folder`` holds the run of
    ``manifest``, or is that run's own checkpoint directory."""
    d, old, new = folder.path, folder.manifest, _clean(manifest)
    own = new.get("checkpoint_bundle")
    if own is not None and Path(str(own)).resolve() == d.resolve():
        # 續跑同一個工作的實際時間不同；資料夾也可能已換成別的工作 / resuming the same job takes another wall
        # time, and the folder may hold another job by now
        job = _read_dict(d / "job.json")
        if (job.get("seed"), job.get("shots"), job.get("pir_sha256")) == (
            new.get("seed"),
            new.get("shots_completed"),
            new.get("pir_sha256"),
        ):
            return True
    if old is None:
        return False
    if new.get("id") is not None:  # 由物理設定決定的 id / an id derived from the physical setup
        return bool(old.get("id") == new["id"])
    if any(old.get(k) != new.get(k) for k in _IDENTITY):
        return False
    # 沒有實際時間（例如 Result.from_probabilities）時，內容也要相同 / without a wall time, e.g.
    # Result.from_probabilities, the content must be the same too
    return new.get("wall_time_s") is not None or (result is not None and _same_content(d, result))


def _same_content(d: Path, result: Result) -> bool:
    """``d`` 的結果有相同的計數與精確機率 / the results in ``d`` have the same counts and exact probabilities."""
    try:
        name = "result.json" if _is_legacy(d) else BUNDLE_LAYOUT["results"]
        old = json.loads((d / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(old, dict) and (old.get("counts"), old.get("exact")) == (
        result.counts,
        _clean(result.exact),
    )


def _refuse_other_run(folder: _Folder, writes: Iterable[str] = ()) -> None:
    """不能以另一次執行取代 ``folder`` 的內容時拒絕 / refuse when another run may not replace what ``folder``
    holds.

    Raises:
        BackendError: BACK-E003，還沒跑完的可續跑工作，或使用者的檔案 / an unfinished resumable job, or files of
            the user's.
    """
    d = folder.path
    if (d / "job.json").exists():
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
    folder.refuse((*DOCUMENTS, *writes))


def check_target(path: str | Path) -> None:
    """在執行之前確認結果可以存到 ``path``。拒絕：不是 QCSOPE 執行的 manifest、還沒跑完的可續跑工作（進度無法
    重建），以及會被當成新執行的文件、但不是 QCSOPE 寫的或之後改過的檔案。
    Check before a run that its result can be saved to ``path``. Refused are a manifest that is not of a
    QCSOPE run, a resumable job that has not finished (its progress could not be recovered), and files that
    would pass for documents of the new run but that QCSOPE did not write or that were changed since.

    Raises:
        BackendError: BACK-E003。
    """
    _refuse_other_run(_Folder.open(Path(path)))


def check_replaceable(bundle: str | Path, files: Iterable[str]) -> None:
    """確認可以在 bundle 中加入或取代它自己的 ``files``：使用者的檔案不覆寫。舊版寫的 bundle 沒有記錄，無從分辨，
    照指示取代。
    Check that ``files`` may be added to a bundle or replaced in it: a file of the user's is not overwritten.
    A bundle of an older version has no record to tell by; there the file is replaced as asked.

    Raises:
        BackendError: BACK-E003。
    """
    folder = _Folder.open(Path(bundle))
    if not folder.from_older_version:
        folder.refuse(files)


def record_files(bundle: str | Path, files: Iterable[str]) -> None:
    """把剛寫入 bundle 的 ``files``（相對路徑）記在 manifest 中，之後存入另一次執行時才能刪除 / record ``files``
    (relative paths), just written into a bundle, in its manifest, so that saving another run may delete them.
    """
    d = Path(bundle)
    f = d / BUNDLE_LAYOUT["manifest"]
    doc = json.loads(f.read_text(encoding="utf-8-sig"))
    new = {rel: _digest(d, rel) for rel in files if (d / rel).is_file()}
    _dump(f, {**doc, _RECORD: {**(doc.get(_RECORD) or {}), **new}})


def _loses_nothing(old: Mapping[str, Any], new: Mapping[str, Any]) -> bool:
    """手改過的文件的每個欄位都在新內容中（例如讀回後原樣存回）/ every field of a document edited by hand is in the
    new content, e.g. after loading it and saving it back."""
    new = _clean(new)
    return all(k == _RECORD or (k in new and new[k] == v) for k, v in old.items())


def write_run_files(
    path: str | Path,
    manifest: Mapping[str, Any],
    files: Mapping[str, Callable[[Path], object]],
    *,
    result: Result | None = None,
    documents: Mapping[str, Mapping[str, Any]] | None = None,
) -> None:
    """把一次執行寫入資料夾並記錄它的檔案；另一次執行的檔案先移除，使用者的檔案不動。
    Write a run into a folder and record its files; the files of another run are removed first, and those of
    the user are left alone.

    Args:
        manifest: 寫入 ``manifest.json`` 的內容 / the content of ``manifest.json``.
        files: 相對路徑 → 寫出該檔案的函式 / relative path → function that writes the file.
        result: 用來辨認同一次執行 / tells whether the folder holds the same run.
        documents: ``files`` 中 JSON 文件的內容；手改過的檔案若每個欄位都還在其中，就可以取代 / contents of JSON
            documents among ``files``; one that was edited by hand is replaced only if every field is kept.
    Raises:
        BackendError: BACK-E003，見 :func:`check_target`；在寫入任何東西之前 / see :func:`check_target`; raised
            before anything is written.
    """
    d, name = Path(path), BUNDLE_LAYOUT["manifest"]
    folder = _Folder.open(d)
    docs = {name: manifest, **(documents or {})}
    keep = {r: h for r, h in folder.record.items() if r != name}
    done = [name]
    if not _is_same_run(folder, manifest, result):
        _refuse_other_run(folder, files)
        for rel in [r for r in keep if r not in files]:
            del keep[rel]
            if _inside(rel) and folder.is_ours(rel):
                _retry(partial((d / rel).unlink, missing_ok=True))
    elif folder.from_older_version:
        done = []  # 仍是舊版的 bundle / it stays a bundle of an older version
    else:
        edited = [r for r in (name, *files) if folder.is_users(r)]
        folder.refuse(r for r in edited if r not in docs or not _loses_nothing(_read_dict(d / r), docs[r]))
    d.mkdir(parents=True, exist_ok=True)
    _dump(d / name, {**manifest, _RECORD: keep})
    try:
        for rel, write in files.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            done.append(rel)  # 寫到一半的也是 QCSOPE 的 / a half-written file is QCSOPE's too
            write(d / rel)
    finally:  # 中斷時也記下已寫入的 / also what was written before an interruption
        record_files(d, done)


def _read_dict(path: Path) -> dict[str, Any]:
    """JSON 物件；損壞時是新內容不可能涵蓋的物件 / a JSON object; when damaged, one that no new content covers."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        doc = None
    return doc if isinstance(doc, dict) else {"": path}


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


def _channel_files(result: Result) -> dict[str, str]:
    """instrument 雜湊 → ``channels/`` 中的檔名 / instrument hash → file name in ``channels/``."""
    return {h: f"{h.split(':', 1)[-1]}.npz" for h in sorted(result.instruments)}


def _channels(result: Result) -> dict[str, Any]:
    used: dict[str, list[int]] = {}
    for t in result.op_traces:
        for h in t.instrument_hashes:
            used.setdefault(h, [])
            if t.logical_op_index is not None:
                used[h].append(int(t.logical_op_index))
    files = _channel_files(result)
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
    folder = _Folder.open(d)
    origin = result.origin
    role = "instance"
    if origin is not None:
        circuit = circuit if circuit is not None else origin.circuit
        backend = origin.backend
        if device is None:
            # 與 manifest 的 device_hash 相同的裝置 / the device whose hash the manifest holds
            device = backend.device if backend.realized is None else backend.realized.device
        if realized is None:
            realized = backend.realized
            if realized is None and origin.noise_backend is not None:
                # 真實機器的實體參數未知：寫出控制系統所用的模型（數位分身：已知設計 + calibration
                # overlay），並標明角色（SPEC-ENG-012）/ the real machine's instance is unknown: write the
                # model the control system uses (the digital twin) and mark its role
                realized = origin.noise_backend.realized
                role = "control_model"
    #: 相對路徑 → 寫出該檔案的函式，先全部備妥再動資料夾 / relative path → its writer, all ready before the
    #: folder is touched
    files: dict[str, Callable[[Path], object]] = {}
    if device is not None:
        _device_files(files, device, folder)
    if realized is not None:
        files[BUNDLE_LAYOUT["realized_device"]] = partial(_dump, doc={**realized.to_json(), "role": role})
    if circuit is not None:
        ir = circuit.to_ir() if isinstance(circuit, QuantumCircuit) else circuit
        files[BUNDLE_LAYOUT["circuit"]] = partial(_dump, doc=ir.to_json())
    if result.physical_ir_json is not None:
        text = json.dumps(result.physical_ir_json, sort_keys=True, indent=1, ensure_ascii=False)
        files[BUNDLE_LAYOUT["program"]] = partial(write_text_atomic, text=text)
    # 讀回的結果（Result.load）本身沒有的文件，由它的 bundle 複製 / the documents a loaded result does not
    # hold itself are copied from its bundle
    source = result.source if _source_holds(result) else None
    if source is None or result.instruments:
        for h, name in _channel_files(result).items():
            files[f"channels/{name}"] = result.instruments[h].save_npz
        files[BUNDLE_LAYOUT["channels"]] = partial(_dump, doc=_channels(result))
    if isinstance(result.events, EventBatch):
        files[BUNDLE_LAYOUT["events"]] = result.events.save
    files[BUNDLE_LAYOUT["decoded"]] = partial(
        np.savez_compressed, shot_class=result.decoded.shot_class, bits=result.decoded.bits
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
    same = _is_same_run(folder, result.manifest, result)
    if source is not None:
        files.update(_copies(source, folder, same, files, with_device=device is None))
        # 理想分布、TVD… / the ideal distribution, TVD…
        summary = {**json.loads((source / BUNDLE_LAYOUT["results"]).read_text(encoding="utf-8")), **summary}
    files[BUNDLE_LAYOUT["results"]] = partial(_dump, doc=summary)
    files[BUNDLE_LAYOUT["provenance"]] = partial(_dump_traces, traces=result.op_traces)
    # 同一次執行的由 longrun 自己維護 / longrun maintains the one of the same run
    if not (same and (d / BUNDLE_LAYOUT["progress"]).exists()):
        files[BUNDLE_LAYOUT["progress"]] = partial(
            _dump, doc={"schema": SCHEMA["progress"], "status": "done", "shots_completed": result.n_shots}
        )
    files[BUNDLE_LAYOUT["log"]] = partial(_dump_lines, records=(*_log(result), *log), sort_keys=True)
    write_run_files(
        d,
        {"schema": RUN_MANIFEST_SCHEMA, **result.manifest, **dict(manifest_extra or {})},
        files,
        result=result,
        documents={BUNDLE_LAYOUT["results"]: summary},
    )
    return d


def _device_files(files: dict[str, Callable[[Path], object]], device: Device, folder: _Folder) -> None:
    """加入裝置文件與它的 overlay / add the device document and its overlays."""
    doc, overlays = _bundled_device_doc(device, folder)
    files.update({rel: partial(Path.write_bytes, data=data) for rel, data in overlays.items()})
    files[BUNDLE_LAYOUT["device"]] = partial(
        write_text_atomic, text=yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)
    )


def _source_holds(result: Result) -> bool:
    """結果讀自的 bundle 現在仍存著同一次執行 / the bundle the result was loaded from still holds that run."""
    if result.source is None:
        return False
    try:
        folder = _Folder.open(result.source)
    except BackendError:
        return False
    return _is_same_run(folder, result.manifest, result) and _same_content(result.source, result)


def _copies(
    source: Path, folder: _Folder, same: bool, writes: Iterable[str], *, with_device: bool
) -> dict[str, Callable[[Path], object]]:
    """要由 ``source`` 的執行複製到 ``folder`` 的檔案：``writes`` 以外、``folder`` 還沒有的；續跑的工作與進度只屬於
    原本的資料夾。
    The run files of ``source`` to copy to ``folder``: those not in ``writes`` that it does not have yet; a
    resumable job and its progress belong to their own folder only."""
    skip = {"job.json", BUNDLE_LAYOUT["progress"], *writes}
    out: dict[str, Callable[[Path], object]] = {}
    for pattern in RUN_FILES:
        for f in source.glob(pattern):
            rel = f.relative_to(source).as_posix()
            device = rel == BUNDLE_LAYOUT["device"] or rel.startswith("overlays/")
            if not f.is_file() or rel in skip or (device and not with_device):
                continue
            if (folder.path / rel).exists() and (same or folder.has_users_copy(rel, f)):
                continue
            out[rel] = partial(shutil.copyfile, f)
    return out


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
    files: dict[str, Callable[[Path], object]] = {}
    if realized is not None:
        _device_files(files, realized.device, _Folder.open(d))
        files[BUNDLE_LAYOUT["realized_device"]] = partial(
            _dump, doc={**realized.to_json(), "role": "instance"}
        )
    files[BUNDLE_LAYOUT["results"]] = partial(_dump, doc={"schema": SCHEMA["results"], **results})
    files[BUNDLE_LAYOUT["provenance"]] = partial(_dump_traces, traces=traces)
    shots = manifest.get("shots_completed")
    files[BUNDLE_LAYOUT["progress"]] = partial(
        _dump, doc={"schema": SCHEMA["progress"], "status": "done", "shots_completed": shots}
    )
    files[BUNDLE_LAYOUT["log"]] = partial(_dump_lines, records=log, sort_keys=True)
    for rel, doc in (documents or {}).items():
        text = json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False)
        files[rel] = partial(write_text_atomic, text=text)
    write_run_files(d, {"schema": RUN_MANIFEST_SCHEMA, **manifest}, files)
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
    manifest.pop(_RECORD, None)  # 資料夾的記錄，不屬於執行 / a record of the folder, not of the run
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
