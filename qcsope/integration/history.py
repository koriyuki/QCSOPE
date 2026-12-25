"""閉環校正的版本紀錄（spec §12.6.6，AC-19.3）/ versioned calibration history (spec §12.6.6, AC-19.3).

一份紀錄只屬於一顆晶片與一種資料來源；晶片之間的差異不是漂移 / a history belongs to one chip and one kind of
lab: a difference between chips is not a drift.

資料夾格式；已寫出的版本不再修改，overlay 以 sha256 核對 / folder layout; a written version is never changed, and
its overlays are checked by sha256::

    history.jsonl          每行一個事件：commit 或 rollback / one event per line: commit or rollback
    0001/overlay_0.yaml    該版本的 calibration overlay（依套用順序）/ that version's overlays, in order
    0001/report.json       該次循環的報告 / the report of that loop
    0001/data/             量測資料集 / the measurement dataset
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from qcsope.errors import HardwareError, QCSOPEError
from qcsope.hardware.overlays import Overlay, load_overlay
from qcsope.integration.dataset import MeasurementDataset
from qcsope.integration.twin import Estimate, FitReport, attestation, overlay_text

__all__ = [
    "HISTORY_FILE",
    "UNKNOWN_CHIP",
    "CalibrationHistory",
    "HistoryEntry",
    "as_utc",
    "chip_folder",
    "utc_text",
]

HISTORY_SCHEMA = "1.0"
HISTORY_FILE = "history.jsonl"
#: 沒有指定晶片編號 / no chip id given
UNKNOWN_CHIP = "unknown"


def as_utc(when: _dt.datetime | str) -> _dt.datetime:
    """有時區的時間；沒寫時區的視為 UTC，與 QHDL 相同 / a time with its zone; without one it is UTC, as in QHDL.

    Raises:
        ValueError: 不是 ISO 8601 / not ISO 8601.
    """
    t = _dt.datetime.fromisoformat(when.replace("Z", "+00:00")) if isinstance(when, str) else when
    return t if t.tzinfo is not None else t.replace(tzinfo=_dt.UTC)


def utc_text(when: _dt.datetime) -> str:
    """ISO 8601（UTC，含微秒以下捨去）/ ISO 8601 in UTC, whole seconds."""
    return as_utc(when).astimezone(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def chip_folder(root: str | Path, instance_id: str) -> Path:
    """``root`` 下屬於這顆晶片的資料夾；編號含檔名不能用的字元時加上雜湊 / the folder of one chip under
    ``root``; an id with characters that file names cannot hold gets a hash added."""
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", instance_id)[:60].strip("._-")
    if not safe or safe != instance_id:
        safe = f"{safe or 'chip'}-{hashlib.sha256(instance_id.encode()).hexdigest()[:8]}"
    return Path(root) / safe


@dataclass(frozen=True)
class HistoryEntry:
    """一個版本 / one version.

    Attributes:
        version: 從 1 開始的編號；0 是閉環開始前的狀態 / number from 1; 0 is the state before the loop.
        at: 量測時間（ISO 8601）/ time of the measurement.
        status: ``"initial"``、``"accepted"`` 或 ``"alert"``。
        applied: 是否成為使用中的校正 / whether it became the active calibration.
        overlays: 該版本完整的 calibration overlay / the complete calibration overlays of that version.
        parameters: 該次量測的參數 / the parameters measured in that loop.
        instance_id, source: 晶片編號與資料來源；較早的紀錄可能沒有 / the chip's id and the kind of lab; empty when
            an older history does not say.
    """

    version: int
    at: str
    status: str
    applied: bool
    overlays: tuple[Overlay, ...]
    parameters: Mapping[str, Estimate] = field(default_factory=dict)
    instance_id: str = ""
    source: str = ""

    @property
    def when(self) -> _dt.datetime:
        return as_utc(self.at)


class CalibrationHistory:
    """校正版本與回復 / calibration versions and rollback.

    Args:
        folder: 儲存位置；None 只留在記憶體 / where to keep it; None keeps it in memory only.
    Attributes:
        warnings: 讀取時發現的事，例如中斷的寫入 / remarks made while reading, such as an interrupted write.
    Raises:
        HardwareError: HW-E008，資料夾內容損毀 / the folder's content is damaged.
    """

    def __init__(self, folder: str | Path | None = None) -> None:
        self.folder = None if folder is None else Path(folder)
        self._entries: dict[int, HistoryEntry] = {}
        self._active: int | None = None
        self._owner = ("", "")
        # 下次寫入前要修好的檔尾：(保留的位元組數, 補上的內容) / the end of the file to repair before the next
        # write: (bytes to keep, what to add)
        self._repair: tuple[int, bytes] | None = None
        self.warnings: tuple[str, ...] = ()
        if self.folder is not None and (self.folder / HISTORY_FILE).is_file():
            self._read(self.folder)

    @property
    def entries(self) -> tuple[HistoryEntry, ...]:
        return tuple(self._entries[v] for v in sorted(self._entries))

    @property
    def active(self) -> HistoryEntry | None:
        """使用中的版本 / the active version."""
        return None if self._active is None else self._entries[self._active]

    def entry(self, version: int) -> HistoryEntry:
        """某個版本 / one version.

        Raises:
            HardwareError: HW-E008，沒有這個版本 / there is no such version.
        """
        if version not in self._entries:
            raise _bad(
                f"沒有版本 {version}（現有 {sorted(self._entries)}）",
                f"there is no version {version} (known: {sorted(self._entries)})",
                f"使用列出的版本；最新的是 {max(self._entries, default='-')}",
                f"use one of the listed versions; the latest is {max(self._entries, default='-')}",
            )
        return self._entries[version]

    @property
    def chips(self) -> frozenset[tuple[str, str]]:
        """紀錄中的 (晶片編號, 資料來源) / the (chip id, kind of lab) pairs in this history."""
        return frozenset((e.instance_id, e.source) for e in self._entries.values() if e.instance_id)

    def claim(self, instance_id: str, source: str) -> str:
        """之後的版本都屬於這顆晶片；紀錄已屬於別的晶片或別種資料來源時拒絕 / later versions belong to this chip;
        refused when the history already belongs to another chip or another kind of lab.

        Args:
            instance_id: 晶片編號；``"unknown"`` 沿用紀錄的晶片 / the chip's id; ``"unknown"`` takes over the
                chip of the history.
        Returns:
            使用的晶片編號 / the chip id in use.
        Raises:
            HardwareError: HW-E008。
        """
        named = {i for i, _ in self.chips} - {UNKNOWN_CHIP}
        if instance_id == UNKNOWN_CHIP and len(named) == 1:
            instance_id = next(iter(named))
        others = sorted(c for c in self.chips if c[1] != source or c[0] not in (instance_id, UNKNOWN_CHIP))
        if others:
            known = ", ".join(f"{i} ({s})" for i, s in others)
            where = "" if self.folder is None else f" [{self.folder}]"
            raise HardwareError(
                "HW-E008",
                f"校正紀錄{where} 屬於 {known}，不能接續 {instance_id} ({source}) 的校正",
                f"the calibration history{where} belongs to {known} and cannot continue with "
                f"{instance_id} ({source})",
                "每顆晶片使用自己的紀錄：指定正確的 --instance，或以 --history 換一個資料夾",
                "keep one history per chip: give the right --instance, or another folder with --history",
            )
        self._owner = (instance_id, source)
        return instance_id

    def next_version(self) -> int:
        used = set(self._entries)
        if self.folder is not None and self.folder.is_dir():
            # 中斷時留下的資料夾也不重用 / folders left by an interruption are not reused either
            used |= {int(p.name) for p in self.folder.iterdir() if p.is_dir() and p.name.isdigit()}
        return max(used, default=0) + 1

    def commit(
        self,
        at: _dt.datetime,
        status: str,
        applied: bool,
        overlays: Sequence[Overlay],
        fit: FitReport | None = None,
        data: MeasurementDataset | None = None,
        report: Callable[[int], Mapping[str, Any]] | None = None,
    ) -> HistoryEntry:
        """加入一個版本；最後一個 overlay 是 ``fit`` 的結果 / add a version; the last overlay is what ``fit``
        produced."""
        version = 0 if status == "initial" else self.next_version()
        params = {} if fit is None else dict(fit.parameters)
        chip, source = (data.instance_id, data.source) if data is not None else self._owner
        entry = HistoryEntry(version, utc_text(at), status, applied, tuple(overlays), params, chip, source)
        if self.folder is not None:
            root = self.folder / f"{version:04d}"
            root.mkdir(parents=True, exist_ok=version == 0)
            digests = []
            for i, ov in enumerate(entry.overlays):
                last = fit is not None and i == len(entry.overlays) - 1
                text = overlay_text(ov, attestation(fit) if last and fit is not None else None)
                (root / f"overlay_{i}.yaml").write_text(text, encoding="utf-8")
                digests.append(_digest(text))
            if data is not None:
                data.save(root / "data")
            if report is not None:
                body = json.dumps(report(version), indent=1, ensure_ascii=False)
                (root / "report.json").write_text(body + "\n", encoding="utf-8")
            self._log(
                {
                    "event": "commit",
                    "version": version,
                    "at": entry.at,
                    "status": status,
                    "applied": applied,
                    "instance_id": chip,
                    "source": source,
                    "origins": [ov.origin for ov in entry.overlays],
                    "overlay_sha256": digests,
                    "parameters": {k: [e.value, e.sigma, e.unit, e.routine] for k, e in params.items()},
                }
            )
        self._entries[version] = entry
        if applied:
            self._active = version
        return entry

    def rollback(self, version: int, at: _dt.datetime) -> HistoryEntry:
        """把某個版本設回使用中；紀錄只增不減 / make a version active again; the log only ever grows."""
        entry = self.entry(version)
        if self.folder is not None:
            self._log({"event": "rollback", "version": version, "at": utc_text(at)})
        self._active = version
        return entry

    # -- files -------------------------------------------------------------------------------------
    def _log(self, event: Mapping[str, Any]) -> None:
        assert self.folder is not None
        path = self.folder / HISTORY_FILE
        if self._repair is not None:
            keep, add = self._repair
            with path.open("r+b") as raw:
                raw.truncate(keep)
                raw.seek(keep)
                raw.write(add)
            self._repair = None
        with path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"history_schema": HISTORY_SCHEMA, **event}, ensure_ascii=False) + "\n")

    def _read(self, root: Path) -> None:
        body = (root / HISTORY_FILE).read_bytes()
        *lines, last = body.split(b"\n")
        if last.strip():
            # 每個事件連同換行一次寫入；最後一行不完整就是中斷的寫入，那次校正沒有完成 / an event is written together
            # with its line end: an incomplete last line is an interrupted write, never committed
            try:
                json.loads(last)
            except ValueError:
                self._repair = (len(body) - len(last), b"")
                self.warnings = (
                    f"{HISTORY_FILE} 的最後一筆寫入中斷，略過 / the last write to {HISTORY_FILE} was interrupted; "
                    "it is left out",
                )
            else:
                lines.append(last)
                self._repair = (len(body), b"\n")
        for n, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                self._event(root, json.loads(line.decode("utf-8")))
            except (KeyError, TypeError, ValueError, OSError, QCSOPEError) as exc:
                raise _bad(
                    f"{HISTORY_FILE} 第 {n} 行無法使用（{exc}）",
                    f"{HISTORY_FILE} line {n} cannot be used ({exc})",
                    f"從備份還原 {HISTORY_FILE}；中間的紀錄不可刪除，否則無法追溯校正",
                    f"restore {HISTORY_FILE} from a backup; a record in the middle must not be deleted, or "
                    "the calibrations lose their history",
                ) from exc

    def _event(self, root: Path, e: Any) -> None:
        if not isinstance(e, dict) or e["history_schema"] != HISTORY_SCHEMA:
            raise ValueError(f"needs history_schema {HISTORY_SCHEMA}")
        version = int(e["version"])
        if e["event"] == "rollback":
            self._active = self.entry(version).version
            return
        folder = root / f"{version:04d}"
        overlays = []
        # 較早的紀錄沒有 sha256 / an older history has no sha256
        digests = e.get("overlay_sha256") or [None] * len(e["origins"])
        for i, (origin, digest) in enumerate(zip(e["origins"], digests, strict=True)):
            path = folder / f"overlay_{i}.yaml"
            if digest is not None and _digest(path.read_text(encoding="utf-8")) != digest:
                raise ValueError(f"{path} 寫出後被改過 / was changed after it was written")
            overlays.append(replace(load_overlay(path), origin=str(origin)))
        params = {
            k: Estimate(float(v), float(s), u, str(r)) for k, (v, s, u, r) in dict(e["parameters"]).items()
        }
        chip, source = _owner(folder, e)
        self._entries[version] = HistoryEntry(
            version, str(e["at"]), str(e["status"]), bool(e["applied"]), tuple(overlays), params, chip, source
        )
        if e["applied"]:
            self._active = version


def _owner(folder: Path, e: Mapping[str, Any]) -> tuple[str, str]:
    """這個版本的 (晶片編號, 資料來源)；較早的紀錄寫在資料集裡 / (chip id, kind of lab) of a version; an older
    history has them only in the dataset."""
    if "instance_id" in e:
        return str(e["instance_id"]), str(e["source"])
    manifest = folder / "data" / "manifest.json"
    if not manifest.is_file():
        return "", ""
    doc = dict(json.loads(manifest.read_text(encoding="utf-8")))
    return str(doc.get("instance_id", "")), str(doc.get("source", ""))


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _bad(zh: str, en: str, hint_zh: str, hint_en: str) -> HardwareError:
    return HardwareError("HW-E008", f"校正紀錄：{zh}", f"calibration history: {en}", hint_zh, hint_en)
