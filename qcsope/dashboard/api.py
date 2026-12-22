"""儀表板 JSON API（spec §20.2；與 web 框架無關的部分）。

Dashboard JSON API (spec §20.2; the framework-independent part).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from qcsope.dashboard.bundle import BUNDLE_FILES, EVENTS_PAGE_MAX, SCHEMAS, read_json, valid_run_id
from qcsope.results import platform_label_for

__all__ = ["RunNotFoundError", "RunStore"]


class RunNotFoundError(LookupError):
    """沒有這個 run 或檔案 / no such run or file."""


class RunStore:
    """讀取 ``runs/`` 目錄中的 run bundle / reads run bundles under a ``runs/`` directory."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()

    def _dir(self, run_id: str) -> Path:
        if not valid_run_id(run_id):
            raise RunNotFoundError(run_id)
        d = (self.root / run_id).resolve()
        if d.parent != self.root or not (d / BUNDLE_FILES["manifest"]).is_file():
            raise RunNotFoundError(run_id)
        return d

    def list_runs(self) -> list[dict[str, Any]]:
        """``[{id, name, created, kind, status}]``，新的在前 / newest first."""
        out: list[dict[str, Any]] = []
        if not self.root.is_dir():
            return out
        for d in self.root.iterdir():
            f = d / BUNDLE_FILES["manifest"]
            if not (d.is_dir() and valid_run_id(d.name) and f.is_file()):
                continue
            m = read_json(f)
            out.append(
                {
                    "id": d.name,
                    "name": m.get("name", d.name),
                    "created": m.get("created", ""),
                    "kind": m.get("kind", "run"),
                    "status": m.get("status", "done"),
                    # B1 驗證平台的標籤（spec §5.3.1）/ the B1 validation-bench label
                    "platform_label": m.get("platform_label") or platform_label_for(m.get("device_platform")),
                    "has": self._has(d),
                }
            )
        return sorted(out, key=lambda r: (str(r["created"]), r["id"]), reverse=True)

    @staticmethod
    def _has(d: Path) -> list[str]:
        has = {k for k, fn in BUNDLE_FILES.items() if k != "provenance" and (d / fn).is_file()}
        prov = d / BUNDLE_FILES["provenance"]
        if (prov.is_file() and prov.stat().st_size > 0) or "qec" in has:
            has.add("provenance")
        if (d / "events" / "part-0000.npz").is_file():
            has.add("events")  # GET /api/runs/{id}/events
        return sorted(has)

    def document(self, run_id: str, kind: str) -> dict[str, Any]:
        """讀取 manifest / results / noise_budget / failure_rates / read one bundle document."""
        if kind not in BUNDLE_FILES:
            raise RunNotFoundError(kind)
        d = self._dir(run_id)
        if kind == "provenance":
            return self._provenance(d, run_id)
        f = d / BUNDLE_FILES[kind]
        if not f.is_file():
            raise RunNotFoundError(f"{run_id}/{kind}")
        return read_json(f)

    def bundle_dir(self, run_id: str) -> Path:
        """run bundle 目錄（what-if 重建後端用）/ the run-bundle directory (for what-if rebuilds)."""
        return self._dir(run_id)

    def events(self, run_id: str, offset: int = 0, limit: int = 1000) -> dict[str, Any]:
        """``GET /api/runs/{id}/events?offset&limit``：分頁的 EventBatch（欄式 JSON，spec §20.2）。
        Paged EventBatch as columnar JSON.

        Raises:
            RunNotFoundError: 沒有這個 run 或沒有事件 / no such run or no events.
            ValueError: offset／limit 不合法 / invalid offset or limit.
        """
        import numpy as np

        from qcsope.results.bundle import BUNDLE_LAYOUT
        from qcsope.results.events import EventBatch

        if offset < 0 or not 1 <= limit <= EVENTS_PAGE_MAX:
            raise ValueError(f"offset ≥ 0, 1 ≤ limit ≤ {EVENTS_PAGE_MAX}")
        f = self._dir(run_id) / BUNDLE_LAYOUT["events"]
        if not f.is_file():
            raise RunNotFoundError(f"{run_id}/events")
        ev = EventBatch.load(f)
        total = int(ev.shot.size)
        sl = slice(offset, min(total, offset + limit))
        det = ev.detector[sl]
        names = np.array(ev.detector_table, dtype=object)
        clicks = np.bincount(ev.detector, minlength=len(ev.detector_table)) if total else np.zeros(0)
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
                "detector": [str(x) for x in names[det]] if det.size else [],
                "t_click_s": ev.t_click_s[sl].tolist(),
                "true_cause": ev.true_cause[sl].tolist(),
            },
        }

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
        """
        import numpy as np

        from qcsope.results.bundle import BUNDLE_LAYOUT, read_provenance
        from qcsope.results.decode import SHOT_CLASSES
        from qcsope.results.events import EventBatch

        d = self._dir(run_id)
        f = d / BUNDLE_LAYOUT["decoded"]
        if not f.is_file():
            raise RunNotFoundError(f"{run_id}/shots")
        with np.load(f, allow_pickle=False) as z:
            cls = np.asarray(z["shot_class"])
            bits = np.asarray(z["bits"])
        n = int(cls.size)
        if not 0 <= shot < n:
            raise ValueError(f"shot 0 ≤ k < {n}")
        events: list[dict[str, Any]] = []
        ef = d / BUNDLE_LAYOUT["events"]
        if ef.is_file():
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
        from qcsope.dashboard.reports import qec_provenance_doc, traces_provenance_doc
        from qcsope.results.bundle import read_provenance

        man = read_json(d / BUNDLE_FILES["manifest"])
        doc = traces_provenance_doc(read_provenance(d / BUNDLE_FILES["provenance"]), man.get("tier"))
        if doc is None and (d / BUNDLE_FILES["qec"]).is_file():
            doc = qec_provenance_doc(read_json(d / BUNDLE_FILES["qec"]))
        if doc is None:
            raise RunNotFoundError(f"{run_id}/provenance")
        # 有逐 shot 解碼資料時頁面提供 shot 選擇器 / the page offers a shot selector when per-shot data exists
        from qcsope.results.bundle import BUNDLE_LAYOUT

        dec = d / BUNDLE_LAYOUT["decoded"]
        n_shots = None
        if dec.is_file():
            import numpy as np

            with np.load(dec, allow_pickle=False) as z:
                n_shots = int(np.asarray(z["shot_class"]).size)
        return {"schema": SCHEMAS["provenance"], **doc, "n_shots": n_shots}
