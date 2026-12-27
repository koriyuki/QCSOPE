"""下載並核對期刊的公開原始數據 / fetch and verify the public raw data of journal papers.

清單在 ``data/journal/manifest.yaml``。每個檔案都有來源網址與 SHA-256；檔案內容從不修改。授權允許再散布且夠小的
檔案（``committed: true``）放在 repo 內，其餘由本程式下載到 ``runs/journal/``（不進版控）。
The list is ``data/journal/manifest.yaml``. Every file has its source URL and SHA-256 and is never modified. Small
files whose licence allows redistribution (``committed: true``) live in the repository; this script downloads
the others to ``runs/journal/`` (not under version control).

    python tools/journal_data.py verify            # 核對 repo 內的檔案 / check the committed files
    python tools/journal_data.py fetch [dataset]   # 下載其餘檔案並核對 / download and check the others
"""

from __future__ import annotations

import argparse
import hashlib
import io
import pickle
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
COMMITTED = ROOT / "data" / "journal"
RAW = ROOT / "runs" / "journal"

#: 還原 numpy 物件陣列所需的全部名稱；其他名稱一律拒絕（下載的檔案不可信）/ every name needed to restore a numpy
#: object array; any other name is refused, because downloads are not trusted
_PICKLE_NAMES = {
    ("numpy", "dtype"),
    ("numpy", "ndarray"),
    ("numpy.core.multiarray", "_reconstruct"),
    ("numpy._core.multiarray", "_reconstruct"),
    ("numpy.core.multiarray", "scalar"),
    ("numpy._core.multiarray", "scalar"),
}


class _ArrayUnpickler(pickle.Unpickler):
    def find_class(self, module: str, name: str) -> Any:
        if (module, name) in _PICKLE_NAMES:
            return super().find_class(module, name)
        raise pickle.UnpicklingError(f"refused {module}.{name}")


def load_object_npy(path: Path) -> Any:
    """讀取內含 dict 的 .npy，不執行任意程式 / read a .npy that holds a dict without running arbitrary code."""
    with path.open("rb") as f:
        version = np.lib.format.read_magic(f)
        read = (
            np.lib.format.read_array_header_1_0 if version == (1, 0) else np.lib.format.read_array_header_2_0
        )
        read(f)
        return _ArrayUnpickler(io.BytesIO(f.read())).load().item()


def manifest() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((COMMITTED / "manifest.yaml").read_text(encoding="utf-8"))
    return data


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def location(dataset: str, entry: dict[str, Any]) -> Path:
    return (COMMITTED if entry.get("committed") else RAW) / dataset / entry["path"]


def path_of(dataset: str, name: str) -> Path:
    """資料檔的本機路徑；沒有下載時 FileNotFoundError / local path of a data file."""
    for entry in manifest()["datasets"][dataset]["files"]:
        if entry["path"] == name:
            p = location(dataset, entry)
            if not p.exists():
                raise FileNotFoundError(f"{p}: run `python tools/journal_data.py fetch {dataset}`")
            return p
    raise KeyError(f"{dataset}/{name} is not in the manifest / 不在清單中")


def _download(url: str) -> bytes:
    if not url.startswith("https://"):
        raise ValueError(f"only https is allowed: {url}")
    with urllib.request.urlopen(url, timeout=600) as r:
        body: bytes = r.read()
    return body


def _member(archive: bytes, name: str) -> bytes:
    if archive[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            return z.read(name)
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as t:
        f = t.extractfile(name)
        if f is None:
            raise ValueError(f"{name} is not a file in the archive")
        return f.read()


def fetch(only: str | None) -> int:
    archives: dict[str, bytes] = {}
    bad = 0
    for name, ds in manifest()["datasets"].items():
        if only not in (None, name):
            continue
        for e in ds["files"]:
            p = location(name, e)
            if e.get("committed") or (p.exists() and sha256(p) == e["sha256"]):
                continue
            url = e.get("url")
            if url is None:  # 我們的縮減檔必在 repo / our reductions are always committed
                raise ValueError(f"{name}/{e['path']} has no URL")
            if url not in archives:
                archives[url] = _download(url)
            body = archives[url]
            if "member" in e:  # 壓縮檔中的一個成員；路徑由清單決定 / one member; the manifest sets the path
                body = _member(body, e["member"])
            else:
                del archives[url]
            if hashlib.sha256(body).hexdigest() != e["sha256"]:
                print(f"MISMATCH {name}/{e['path']}")
                bad += 1
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(body)
            print(f"ok {name}/{e['path']}")
    return bad


def verify(committed_only: bool = True) -> list[str]:
    """雜湊值不符或缺少的檔案 / files that are missing or whose hash differs."""
    out = []
    for name, ds in manifest()["datasets"].items():
        for e in ds["files"]:
            if committed_only and not e.get("committed"):
                continue
            p = location(name, e)
            if not p.exists() or sha256(p) != e["sha256"]:
                out.append(f"{name}/{e['path']}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=["verify", "fetch"])
    ap.add_argument("dataset", nargs="?")
    a = ap.parse_args()
    if a.command == "fetch":
        return 1 if fetch(a.dataset) else 0
    bad = verify()
    print("\n".join(f"BAD {b}" for b in bad) or "all committed files match the manifest")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
