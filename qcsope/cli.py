"""命令列介面 ``qcsope``（spec §19.3）。CP0 只提供 ``--version``。

Command-line interface ``qcsope`` (spec §19.3). CP0 provides ``--version`` only.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from qcsope import __version__

__all__ = ["main"]


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 進入點 / CLI entry point.

    Args:
        argv: 引數（預設為 ``sys.argv[1:]``）/ arguments (default ``sys.argv[1:]``).
    Returns:
        結束碼 / exit code.
    """
    parser = argparse.ArgumentParser(
        prog="qcsope",
        description="QCSOPE 以物理為基礎的量子電腦模擬器 / physics-based quantum computer simulator",
    )
    parser.add_argument("--version", action="version", version=f"qcsope {__version__}")
    parser.parse_args(argv)
    parser.print_help()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
