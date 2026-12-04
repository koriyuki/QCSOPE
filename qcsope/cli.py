"""命令列介面 ``qcsope``（spec §19.3）。

Command-line interface ``qcsope`` (spec §19.3).

目前的子命令 / subcommands so far:

* ``qcsope validate <file.qhdl.yaml>``：列出 QHDL 診斷與雜湊；有錯誤時結束碼為 1。
  List QHDL diagnostics and hashes; exit code 1 on errors.
* ``qcsope resume <bundle>``：由 ``job.json`` 與 ``progress.json`` 續跑並寫出 run bundle。
  Resume from ``job.json`` and ``progress.json`` and write the run bundle.
* ``qcsope dashboard [--port 8765] [--runs runs/] [--devices devices/] [--demo]``：啟動本機儀表板（http://127.0.0.1:8765）。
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


def _cmd_resume(args: argparse.Namespace) -> int:
    from qcsope.backends.longrun import resume
    from qcsope.dashboard.bundle import write_run_bundle

    bundle = Path(args.bundle)
    res = resume(bundle, checkpoint_every_s=args.checkpoint_every_s)
    if res is None:  # pragma: no cover - 只在 stop_after_chunks 時發生 / only with stop_after_chunks
        print("已中斷 / interrupted")
        return 1
    write_run_bundle(bundle.parent, res, run_id=bundle.name)
    print(f"✓ {bundle}: {res.manifest['shots']} shots, accepted_fraction = {res.accepted_fraction:.4g}")
    return 0


def _dashboard_report(runs: Path, devices: Path) -> list[str]:
    """啟動前檢查資料夾並給出建議 / check the folders before starting and suggest fixes."""
    from qcsope.dashboard import DeviceStore, RunStore
    from qcsope.dashboard.server import HINTS

    lines: list[str] = []
    n_runs = len(RunStore(runs).list_runs())
    lines.append(f"  runs:    {runs}  ({n_runs} 個 run / runs)")
    if n_runs == 0:
        lines.append(
            f"    ⚠ 沒有 run，多數頁面會是空的 / no runs, most pages will be empty → {HINTS['runs']}"
        )
    st = DeviceStore(devices, presets=(None,)).status()
    lines.append(f"  devices: {devices}  ({st['n_devices']} 個裝置 / devices)")
    if not st["exists"]:
        lines.append(f"    ⚠ 資料夾不存在 / folder not found → {HINTS['devices']}")
    elif st["n_devices"] == 0:
        lines.append(f"    ⚠ 沒有可載入的 *.qhdl.yaml / no loadable *.qhdl.yaml → {HINTS['devices']}")
    for err in st["errors"][:5]:
        lines.append(f"    ✗ {err['file']}: {err['error']}")
    return lines


def _cmd_dashboard(args: argparse.Namespace) -> int:  # pragma: no cover - 互動 / interactive
    from qcsope.dashboard import HOST, serve
    from qcsope.dashboard.server import resolve_devices

    devices = resolve_devices(args.devices)
    runs = Path(args.runs).expanduser().resolve()
    if args.demo:
        from qcsope.dashboard.demo import write_demo_runs

        print(f"產生示範 run（約 1–2 分鐘）/ writing demo runs (about 1–2 minutes) → {runs}")
        write_demo_runs(runs, progress=lambda m: print("  " + m))
    print(f"QCSOPE dashboard: http://{HOST}:{args.port}")
    print("\n".join(_dashboard_report(runs, devices)))
    serve(runs, args.port, devices)
    return 0


def _cmd_bench(args: argparse.Namespace) -> int:
    from qcsope.bench import WORKLOADS, run_bench, write_report

    keys = tuple(args.only.split(",")) if args.only else None
    unknown = set(keys or ()) - {w.key for w in WORKLOADS}
    if unknown:
        print(f"未知的工作負載 / unknown workloads: {', '.join(sorted(unknown))}")
        return 2
    results = run_bench(args.mode, keys, progress=print)
    path = write_report(results, args.out, args.mode)
    # 外推（quick）不是達標證明；只有完整量測超標才失敗 / an extrapolation proves nothing; only a
    # full measurement over budget fails
    over = [r.key for r in results if r.within_budget is False]
    unverified = [r.key for r in results if r.within_budget is None]
    if unverified:
        print(f"? 未驗證（外推）/ unverified (extrapolated): {', '.join(unverified)}")
    print(f"{'✗' if over else '✓'} report → {path}")
    return 1 if over else 0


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
    p_res = sub.add_parser("resume", help="續跑中斷的執行 / resume an interrupted run")
    p_res.add_argument("bundle", help="run bundle 目錄（含 job.json、progress.json）/ run-bundle directory")
    p_res.add_argument("--checkpoint-every-s", type=float, default=600.0, dest="checkpoint_every_s")
    p_res.set_defaults(func=_cmd_resume)
    p_dash = sub.add_parser("dashboard", help="啟動本機儀表板 / start the local dashboard")
    p_dash.add_argument("--port", type=int, default=8765)
    p_dash.add_argument("--runs", default="runs", help="run bundle 目錄 / run-bundle directory")
    p_dash.add_argument(
        "--devices",
        default=None,
        help="QHDL 裝置目錄（預設 ./devices，否則為套件旁的 devices/）/ QHDL device directory",
    )
    p_dash.add_argument(
        "--demo", action="store_true", help="先產生示範 run（每頁都有內容）/ write demo runs first"
    )
    p_dash.set_defaults(func=_cmd_dashboard)
    p_bench = sub.add_parser("bench", help="效能預算 bench（spec §24.6）/ performance-budget benchmarks")
    p_bench.add_argument("--mode", choices=("quick", "full"), default="quick")
    p_bench.add_argument("--only", default="", help="逗號分隔的工作負載 / comma-separated workload keys")
    p_bench.add_argument("--out", default="bench-report.json")
    p_bench.set_defaults(func=_cmd_bench)
    args = parser.parse_args(argv)
    if getattr(args, "func", None) is None:
        parser.print_help()
        return 0
    result: int = args.func(args)
    return result


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
