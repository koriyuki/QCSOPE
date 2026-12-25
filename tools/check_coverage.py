"""CI 的行覆蓋率下限（spec §24.5 (4)）/ the line-coverage floor of the CI (spec §24.5 (4)).

讀取 ``coverage.xml``，行覆蓋率低於下限時以狀態碼 1 結束。``--cov-fail-under`` 比較的是行與分支合併的百分比
，不是 spec 所說的行覆蓋率，所以不用它。

Reads ``coverage.xml`` and exits with status 1 when the line coverage is below the floor.
``--cov-fail-under`` compares the combined line and branch percentage, not the line coverage the spec names,
so it is not used.

用法 Usage: python tools/check_coverage.py coverage.xml --floor 93.9
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from pathlib import Path


def line_coverage(path: Path) -> float:
    """整份報告的行覆蓋率（%）/ line coverage of the whole report (%)."""
    root = ET.parse(path).getroot()
    valid = int(root.get("lines-valid", "0"))
    if valid == 0:
        raise ValueError(
            f"{path} 沒有任何可執行的行：不是 coverage.py 的報告，或沒有量測到程式 / "
            f"{path} has no executable lines: not a coverage.py report, or nothing was measured"
        )
    return 100.0 * int(root.get("lines-covered", "0")) / valid


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    ap.add_argument("report", type=Path)
    ap.add_argument("--floor", type=float, required=True, help="下限（%%）/ floor (%%)")
    a = ap.parse_args(argv)
    got = line_coverage(a.report)
    ok = got >= a.floor
    print(
        f"行覆蓋率 line coverage {got:.2f} % {'>=' if ok else '<'} 下限 floor {a.floor:g} %"
        + ("" if ok else "：補上測試 / add tests (spec §24.5 (4))")
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
