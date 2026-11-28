"""命令列介面 ``qcsope``（spec §19.3）。

Command-line interface ``qcsope`` (spec §19.3).

目前的子命令 / subcommands so far:

* ``qcsope validate <file.qhdl.yaml>``：列出 QHDL 診斷與雜湊；有錯誤時結束碼為 1。
  List QHDL diagnostics and hashes; exit code 1 on errors.
* ``qcsope dashboard [--port 8765] [--runs runs/]``：啟動本機儀表板（http://127.0.0.1:8765）。
  Start the local dashboard (needs the ``dashboard`` extra).
"""

from __future__ import annotations

import argparse
import contextlib
import sys
from collections.abc import Sequence
from pathlib import Path

from qcsope import __version__

__all__ = ["main"]


def _safe_stdout() -> None:
    """Windows 主控台可能無法編碼中文；以替代字元輸出而不是崩潰。
    The Windows console may not encode Chinese; replace characters instead of crashing."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        with contextlib.suppress(OSError, ValueError):  # 已關閉或不支援 / closed or unsupported
            reconfigure(errors="replace")


def _cmd_validate(args: argparse.Namespace) -> int:
    from qcsope.hardware import load_device, validate_qhdl

    path = Path(args.file)
    diags = validate_qhdl(path)
    errors = [d for d in diags if d.severity == "error"]
    for d in diags:
        print(d.render())
    if errors:
        print(f"✗ {len(errors)} 個錯誤 / error(s), {len(diags) - len(errors)} 個警告 / warning(s)")
        return 1
    dev = load_device(path)
    print(f"✓ {path}: {len(dev.components)} components, {len(diags)} warning(s)")
    print(f"  design_hash: {dev.design_hash()}")
    print(f"  device_hash: {dev.hash()}")
    rd = dev.realize(0)
    print(f"  twin_level:  {rd.twin_level}  (instance {rd.instance_id})")
    return 0


def _cmd_dashboard(args: argparse.Namespace) -> int:  # pragma: no cover - 互動 / interactive
    from qcsope.dashboard import HOST, serve

    print(f"QCSOPE dashboard: http://{HOST}:{args.port}  (runs: {args.runs})")
    serve(args.runs, args.port)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 進入點 / CLI entry point.

    Args:
        argv: 引數（預設為 ``sys.argv[1:]``）/ arguments (default ``sys.argv[1:]``).
    Returns:
        結束碼 / exit code.
    """
    _safe_stdout()
    parser = argparse.ArgumentParser(
        prog="qcsope",
        description="QCSOPE 以物理為基礎的量子電腦模擬器 / physics-based quantum computer simulator",
    )
    parser.add_argument("--version", action="version", version=f"qcsope {__version__}")
    sub = parser.add_subparsers(dest="command")
    p_val = sub.add_parser("validate", help="驗證 QHDL 檔 / validate a QHDL file")
    p_val.add_argument("file", help="*.qhdl.yaml")
    p_val.set_defaults(func=_cmd_validate)
    p_dash = sub.add_parser("dashboard", help="啟動本機儀表板 / start the local dashboard")
    p_dash.add_argument("--port", type=int, default=8765)
    p_dash.add_argument("--runs", default="runs", help="run bundle 目錄 / run-bundle directory")
    p_dash.set_defaults(func=_cmd_dashboard)
    args = parser.parse_args(argv)
    if getattr(args, "func", None) is None:
        parser.print_help()
        return 0
    result: int = args.func(args)
    return result


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
