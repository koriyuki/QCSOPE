"""儀表板 JSON API（spec §20.2；與 web 框架無關的部分）。

Dashboard JSON API (spec §20.2; the framework-independent part).
"""

from __future__ import annotations

import zipfile
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from qcsope.dashboard.bundle import (
    BUNDLE_FILES,
    CALIBRATION_OVERLAY,
    EVENTS_PAGE_MAX,
    SCHEMAS,
    BundleFileError,
    read_json,
    read_object,
    valid_run_id,
    with_schema,
)
from qcsope.errors import QCSOPEError
from qcsope.hardware.overlays import Overlay, load_overlay
from qcsope.results import platform_label_for

__all__ = ["RunNotFoundError", "RunStore"]


#: 程式庫寫出的 T2 bundle（``QECOptions(run_dir=…)``）的 QEC 文件（spec §21.1 ``qec/``）/ the QEC document
#: of T2 bundles written by the library (spec §21.1 ``qec/``)
_LIBRARY_QEC = ("qec/memory.json", "qec/block.json")


class RunNotFoundError(LookupError):
    """沒有這個 run 或檔案 / no such run or file."""


@contextmanager
def _reading(path: Path) -> Iterator[None]:
    """讀壞掉的檔案時拋出 :class:`BundleFileError` / turn a damaged file into :class:`BundleFileError`."""
    try:
        yield
    except BundleFileError:
        raise
    except (
        OSError,
        ValueError,
        LookupError,
        TypeError,
        AttributeError,
        EOFError,
        zipfile.BadZipFile,
        zlib.error,
        QCSOPEError,
    ) as e:
        raise BundleFileError(f"無法讀取 {path} / cannot read it: {type(e).__name__}: {e}") from e


class RunStore:
    """讀取 ``runs/`` 目錄中的 run bundle / reads run bundles under a ``runs/`` directory."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()

    def _dir(self, run_id: str) -> Path:
        if not valid_run_id(run_id):
            raise RunNotFoundError(run_id)
        # 名稱已驗證（不能含路徑）；run 資料夾本身可以是符號連結 / the id is checked (it holds no path); the
        # run folder itself may be a symbolic link
        d = self.root / run_id
        if not (d / BUNDLE_FILES["manifest"]).is_file():
            raise RunNotFoundError(run_id)
        return d

    def list_runs(self) -> list[dict[str, Any]]:
        """``[{id, name, created, kind, status}]``，新的在前 / newest first."""
        return self.scan()[0]

    def scan(self) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
        """可讀的 run（新的在前），以及 manifest 壞掉的資料夾 ``[{id, error}]``；一個壞的不影響其他的。
        量測資料集（``calibrate --save-data``）也有 ``manifest.json``，但不是 run，略過。
        The readable runs (newest first) and the folders whose manifest is damaged; one bad folder does
        not affect the others. Measurement datasets also have a ``manifest.json`` but are no runs."""
        runs: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        if not self.root.is_dir():
            return runs, errors
        for d in sorted(self.root.iterdir()):
            f = d / BUNDLE_FILES["manifest"]
            try:
                with _reading(f):
                    if not (valid_run_id(d.name) and f.is_file()):
                        continue
                    man = read_object(f)
                    if "dataset_schema" not in man:
                        runs.append(self._summary(d, with_schema(man, f, SCHEMAS["manifest"])))
            except BundleFileError as e:
                errors.append({"id": d.name, "error": str(e)})
        return sorted(runs, key=lambda r: (r["created"], r["id"]), reverse=True), errors

    def _summary(self, d: Path, m: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": d.name,
            # 程式庫寫出的 T2 bundle 沒有 name，用實驗名稱 / T2 bundles of the library have no name
            "name": str(m.get("name") or m.get("experiment") or d.name),
            "created": str(m.get("created") or ""),
            "kind": str(m.get("kind") or "run"),
            "status": str(m.get("status") or "done"),
            # B1 驗證平台的標籤（spec §5.3.1）/ the B1 validation-bench label
            "platform_label": m.get("platform_label") or platform_label_for(m.get("device_platform")),
            "has": self._has(d),
        }

    @staticmethod
    def _has(d: Path) -> list[str]:
        has = {k for k, fn in BUNDLE_FILES.items() if k != "provenance" and (d / fn).is_file()}
        prov = d / BUNDLE_FILES["provenance"]
        if (prov.is_file() and prov.stat().st_size > 0) or "qec" in has:
            has.add("provenance")
        if any((d / fn).is_file() for fn in _LIBRARY_QEC):
            has.add("qec")
        if (d / "events" / "part-0000.npz").is_file():
            has.add("events")  # GET /api/runs/{id}/events
        return sorted(has)

    def document(self, run_id: str, kind: str) -> dict[str, Any]:
        """讀取 manifest / results / noise_budget / failure_rates / read one bundle document.

        Raises:
            RunNotFoundError: 沒有這個 run 或文件 / no such run or document.
            BundleFileError: 檔案損壞 / a damaged file.
        """
        if kind not in BUNDLE_FILES:
            raise RunNotFoundError(kind)
        d = self._dir(run_id)
        if kind == "provenance":
            return self._provenance(d, run_id)
        f = d / BUNDLE_FILES[kind]
        if f.is_file():
            return read_json(f, SCHEMAS[kind])
        if kind == "qec":
            from qcsope.dashboard.reports import library_qec_doc

            for fn in _LIBRARY_QEC:
                if (d / fn).is_file():
                    man = read_json(d / BUNDLE_FILES["manifest"], SCHEMAS["manifest"])
                    with _reading(d / fn):
                        return {"schema": SCHEMAS["qec"], **library_qec_doc(man, read_json(d / fn))}
        raise RunNotFoundError(f"{run_id}/{kind}")

    def bundle_dir(self, run_id: str) -> Path:
        """run bundle 目錄（what-if 重建後端用）/ the run-bundle directory (for what-if rebuilds)."""
        return self._dir(run_id)

    def events(self, run_id: str, offset: int = 0, limit: int = 1000) -> dict[str, Any]:
        """``GET /api/runs/{id}/events?offset&limit``：分頁的 EventBatch（欄式 JSON，spec §20.2）。
        Paged EventBatch as columnar JSON.

        Raises:
            RunNotFoundError: 沒有這個 run 或沒有事件 / no such run or no events.
            ValueError: offset／limit 不合法 / invalid offset or limit.
            BundleFileError: 事件檔損壞 / a damaged events file.
        """
        import numpy as np

        from qcsope.results.bundle import BUNDLE_LAYOUT
        from qcsope.results.events import EventBatch

        if offset < 0 or not 1 <= limit <= EVENTS_PAGE_MAX:
            raise ValueError(f"offset ≥ 0, 1 ≤ limit ≤ {EVENTS_PAGE_MAX}")
        f = self._dir(run_id) / BUNDLE_LAYOUT["events"]
        if not f.is_file():
            raise RunNotFoundError(f"{run_id}/events")
        with _reading(f):
            ev = EventBatch.load(f)
            total = int(ev.shot.size)
            sl = slice(offset, min(total, offset + limit))
            det = ev.detector[sl]
            names = np.array(ev.detector_table, dtype=object)
            clicks = np.bincount(ev.detector, minlength=len(ev.detector_table)) if total else np.zeros(0)
            shown = [str(x) for x in names[det]] if det.size else []
        return {
            "schema": "qcsope.event_batch/0.1",
            "offset": offset,
            "limit": limit,
            "total": total,
            "n_shots": ev.n_shots,
            "slot_s": ev.slot_s,
            "detector_table": list(ev.detector_table),
            "clicks_per_detector": {n: int(c) for n, c in zip(ev.detector_table, clicks, strict=False)},
            "columns": {
                "shot": ev.shot[sl].tolist(),
                "detector": shown,
                "t_click_s": ev.t_click_s[sl].tolist(),
                "true_cause": ev.true_cause[sl].tolist(),
            },
        }

    def calibration(self, run_id: str) -> Overlay | None:
        """run 自己量到的校正（``qcsope calibrate`` 寫的 overlay），沒有時為 None / the calibration a run made
        (the overlay ``qcsope calibrate`` writes), or None.

        Raises:
            RunNotFoundError: 沒有這個 run / no such run.
            BundleFileError: 檔案損壞 / a damaged file.
        """
        f = self._dir(run_id) / CALIBRATION_OVERLAY
        if not f.is_file():
            return None
        with _reading(f):
            return load_overlay(f)

    def shot(self, run_id: str, shot: int) -> dict[str, Any]:
        """``GET /api/runs/{id}/shots/{k}``：一個 shot 的溯源（Provenance 頁的 shot 選擇器，spec §20.2）：
        分類、解碼位元、該 shot 的探測器事件（含只有模擬才有的 true_cause）與決定它的每個邏輯操作
        trace 的摘要。
        One shot's provenance (the Provenance page's shot selector): its class, decoded bits, its
        detector events (with the simulation-only true_cause) and a summary of every logical-op trace
        that determined it.

        Raises:
            RunNotFoundError: 沒有這個 run 或沒有逐 shot 的解碼資料 / no such run or no per-shot data.
            ValueError: shot 超出範圍 / shot out of range.
            BundleFileError: 檔案損壞 / a damaged file.
        """
        import numpy as np

        from qcsope.results.bundle import BUNDLE_LAYOUT, read_provenance
        from qcsope.results.decode import SHOT_CLASSES
        from qcsope.results.events import EventBatch

        d = self._dir(run_id)
        f = d / BUNDLE_LAYOUT["decoded"]
        if not f.is_file():
            raise RunNotFoundError(f"{run_id}/shots")
        with _reading(f), np.load(f, allow_pickle=False) as z:
            cls = np.asarray(z["shot_class"])
            bits = np.asarray(z["bits"])
        n = int(cls.size)
        if not 0 <= shot < n:
            raise ValueError(f"shot 0 ≤ k < {n}")
        events: list[dict[str, Any]] = []
        ef = d / BUNDLE_LAYOUT["events"]
        if ef.is_file():
            with _reading(ef):
                ev = EventBatch.load(ef)
                sel = np.flatnonzero(ev.shot == shot)
                events = [
                    {
                        "detector": ev.detector_table[int(ev.detector[i])],
                        "t_click_s": float(ev.t_click_s[i]),
                        "t_in_slot_s": float(ev.t_click_s[i] - shot * ev.slot_s),
                        "true_cause": str(ev.true_cause[i]),
                    }
                    for i in sel.tolist()
                ]
        c = int(cls[shot])
        with _reading(d / BUNDLE_LAYOUT["provenance"]):
            traces = read_provenance(d / BUNDLE_LAYOUT["provenance"])
        return {
            "schema": "qcsope.shot_provenance/0.1",
            "shot": shot,
            "n_shots": n,
            "shot_class": SHOT_CLASSES[c] if 0 <= c < len(SHOT_CLASSES) else str(c),
            "bits": "".join(str(int(b)) for b in bits[shot]) if c == 0 else None,
            "events": events,
            "ops": [
                {
                    "index": t.logical_op_index,
                    "op": t.logical_op,
                    "tier": t.tier,
                    "components": list(t.components),
                    "discarded": sorted({x for a in t.approximations for x in a.discarded}),
                }
                for t in traces
            ],
        }

    def _provenance(self, d: Path, run_id: str) -> dict[str, Any]:
        """Provenance 頁：``provenance.jsonl`` 的 trace，或 QEC 記憶實驗的近似鏈（spec §20.2）。
        Provenance page: the traces of ``provenance.jsonl`` or the QEC memory approximation chain."""
        import numpy as np

        from qcsope.dashboard.reports import qec_provenance_doc, traces_provenance_doc
        from qcsope.results.bundle import BUNDLE_LAYOUT, read_provenance

        man = read_json(d / BUNDLE_FILES["manifest"], SCHEMAS["manifest"])
        with _reading(d / BUNDLE_FILES["provenance"]):
            doc = traces_provenance_doc(read_provenance(d / BUNDLE_FILES["provenance"]), man.get("tier"))
        if doc is None and (d / BUNDLE_FILES["qec"]).is_file():
            with _reading(d / BUNDLE_FILES["qec"]):
                doc = qec_provenance_doc(read_json(d / BUNDLE_FILES["qec"], SCHEMAS["qec"]))
        if doc is None:
            raise RunNotFoundError(f"{run_id}/provenance")
        # 有逐 shot 解碼資料時頁面提供 shot 選擇器 / the page offers a shot selector when per-shot data exists
        dec = d / BUNDLE_LAYOUT["decoded"]
        n_shots = None
        if dec.is_file():
            with _reading(dec), np.load(dec, allow_pickle=False) as z:
                n_shots = int(np.asarray(z["shot_class"]).size)
        return {"schema": SCHEMAS["provenance"], **doc, "n_shots": n_shots}
