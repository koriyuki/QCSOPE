"""儀表板 JSON API（spec §20.2；與 web 框架無關的部分）。

Dashboard JSON API (spec §20.2; the framework-independent part).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from qcsope.dashboard.bundle import BUNDLE_FILES, SCHEMAS, read_json, valid_run_id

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
        return {"schema": SCHEMAS["provenance"], **doc}
