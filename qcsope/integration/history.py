"""閉環校正的版本紀錄（spec §12.6.6，AC-19.3）/ versioned calibration history (spec §12.6.6, AC-19.3).

資料夾格式；已寫出的版本不再修改 / folder layout; a written version is never changed::

    history.jsonl          每行一個事件：commit 或 rollback / one event per line: commit or rollback
    0001/overlay_0.yaml    該版本的 calibration overlay（依套用順序）/ that version's overlays, in order
    0001/report.json       該次循環的報告 / the report of that loop
    0001/data/             量測資料集 / the measurement dataset
"""

from __future__ import annotations

import datetime as _dt
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from qcsope.errors import HardwareError
from qcsope.hardware.overlays import Overlay, load_overlay
from qcsope.integration.dataset import MeasurementDataset
from qcsope.integration.twin import Estimate, FitReport, attestation, overlay_text

__all__ = ["CalibrationHistory", "HistoryEntry", "utc_text"]

HISTORY_SCHEMA = "1.0"


def utc_text(when: _dt.datetime) -> str:
    """ISO 8601（UTC，含微秒以下捨去）/ ISO 8601 in UTC, whole seconds."""
    return when.astimezone(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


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
    """

    version: int
    at: str
    status: str
    applied: bool
    overlays: tuple[Overlay, ...]
    parameters: Mapping[str, Estimate] = field(default_factory=dict)

    @property
    def when(self) -> _dt.datetime:
        return _dt.datetime.fromisoformat(self.at.replace("Z", "+00:00"))


class CalibrationHistory:
    """校正版本與回復 / calibration versions and rollback.

    Args:
        folder: 儲存位置；None 只留在記憶體 / where to keep it; None keeps it in memory only.
    Raises:
        HardwareError: HW-E008，資料夾內容損毀 / the folder's content is damaged.
    """

    def __init__(self, folder: str | Path | None = None) -> None:
        self.folder = None if folder is None else Path(folder)
        self._entries: dict[int, HistoryEntry] = {}
        self._active: int | None = None
        if self.folder is not None and (self.folder / "history.jsonl").is_file():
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
            )
        return self._entries[version]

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
        entry = HistoryEntry(version, utc_text(at), status, applied, tuple(overlays), params)
        if self.folder is not None:
            root = self.folder / f"{version:04d}"
            root.mkdir(parents=True, exist_ok=version == 0)
            for i, ov in enumerate(entry.overlays):
                last = fit is not None and i == len(entry.overlays) - 1
                text = overlay_text(ov, attestation(fit) if last and fit is not None else None)
                (root / f"overlay_{i}.yaml").write_text(text, encoding="utf-8")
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
                    "origins": [ov.origin for ov in entry.overlays],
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
        with (self.folder / "history.jsonl").open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"history_schema": HISTORY_SCHEMA, **event}, ensure_ascii=False) + "\n")

    def _read(self, root: Path) -> None:
        for n, line in enumerate((root / "history.jsonl").read_text(encoding="utf-8").splitlines(), 1):
            try:
                e = json.loads(line)
                if e["history_schema"] != HISTORY_SCHEMA:
                    raise ValueError(f"history_schema {e['history_schema']}")
                version = int(e["version"])
                if e["event"] == "rollback":
                    self._active = self.entry(version).version
                    continue
                overlays = tuple(
                    replace(load_overlay(root / f"{version:04d}" / f"overlay_{i}.yaml"), origin=str(o))
                    for i, o in enumerate(e["origins"])
                )
                params = {
                    k: Estimate(float(v), float(s), u, str(r)) for k, (v, s, u, r) in e["parameters"].items()
                }
                self._entries[version] = HistoryEntry(
                    version, str(e["at"]), str(e["status"]), bool(e["applied"]), overlays, params
                )
                if e["applied"]:
                    self._active = version
            except (KeyError, TypeError, ValueError) as exc:
                raise _bad(
                    f"history.jsonl 第 {n} 行無法讀取（{exc}）",
                    f"history.jsonl line {n} is unreadable ({exc})",
                ) from exc


def _bad(zh: str, en: str) -> HardwareError:
    return HardwareError("HW-E008", f"校正紀錄：{zh}", f"calibration history: {en}")
