"""依序執行 examples/NN_*.py（spec §24.4 e2e，``QCSOPE_SMOKE=1``）。

Run every ``examples/NN_*.py`` in order (spec §24.4 e2e job, with ``QCSOPE_SMOKE=1``).

用法 / usage: ``python tools/run_examples.py [--full] [NN ...]``；任何範例失敗時回傳 1 / exits 1 when
any example fails.
"""

from __future__ import annotations

import argparse
import io
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


def example_files() -> list[Path]:
    """依編號排序的範例檔 / the example scripts sorted by number."""
    return sorted(p for p in EXAMPLES.glob("[0-9][0-9]_*.py"))


def main(argv: list[str] | None = None) -> int:
    # Windows 重導輸出用系統編碼：編不出的字元改為「?」/ redirected output on Windows uses the system encoding:
    # print "?" for characters it lacks
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--full", action="store_true", help="完整 shot 數 / full shot counts (no smoke)")
    ap.add_argument("only", nargs="*", help="只執行這些編號 / only these numbers, e.g. 01 05")
    args = ap.parse_args(argv)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    if not args.full:
        env["QCSOPE_SMOKE"] = "1"
    failed: list[str] = []
    for path in example_files():
        if args.only and path.name[:2] not in args.only:
            continue
        t0 = time.perf_counter()
        proc = subprocess.run(
            [sys.executable, path.name],
            cwd=EXAMPLES,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        dt = time.perf_counter() - t0
        status = "ok" if proc.returncode == 0 else "FAIL"
        print(f"[{status}] {path.name} ({dt:.1f} s)")
        if proc.returncode != 0:
            failed.append(path.name)
            print(proc.stdout[-2000:])
            print(proc.stderr[-4000:])
    if failed:
        print("failed / 失敗:", ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
