"""範例共用設定 / settings shared by the examples.

``QCSOPE_SMOKE=1`` 時以很少的 shot 執行（CI 用）/ with ``QCSOPE_SMOKE=1`` the examples use very few shots (CI).
"""

from __future__ import annotations

import io
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEVICES = ROOT / "devices"
SMOKE = os.environ.get("QCSOPE_SMOKE") == "1"

# Windows 上把輸出重導到檔案時用系統編碼（例如 cp950）：編不出的字元改為「?」，而不是當掉 / redirected output
# on Windows uses the system encoding (e.g. cp950): print "?" for what it lacks instead of crashing
if isinstance(sys.stdout, io.TextIOWrapper):
    sys.stdout.reconfigure(errors="replace")


def shots(full: int, smoke: int) -> int:
    """完整或 smoke 模式的 shot 數 / shot count for the full or smoke run."""
    return smoke if SMOKE else full
