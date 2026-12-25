"""命令列介面 ``qcsope``（spec §19.3）。

Command-line interface ``qcsope`` (spec §19.3).

目前的子命令 / subcommands so far:

* ``qcsope validate <file.qhdl.yaml>``：列出 QHDL 診斷與雜湊；有錯誤時結束碼為 1。
  List QHDL diagnostics and hashes; exit code 1 on errors.
* ``qcsope resume <bundle>``：由 ``job.json`` 與 ``progress.json`` 續跑並寫出 run bundle。
  Resume from ``job.json`` and ``progress.json`` and write the run bundle.
* ``qcsope compile <circuit.py|.qasm> --device D --out prog.pir.json``：編譯並寫出 Physical IR。
  Compile and write the Physical IR.
* ``qcsope run <circuit.py|.qasm> --device D --shots N --preset P --tier auto --seed S --out runs/X``：
  執行並寫出 run bundle（含 ``circuit.json``、``device.qhdl.yaml``）/ run and write the run bundle.
  FBQC 裝置可加 ``--multiplexing M``（``compile`` 也有）/ ``--multiplexing M`` for FBQC devices (also ``compile``).
* ``qcsope qec --device D --d 3 --rounds 3 --shots 1e6 --decoder uf --out runs/qec_d3``：FBQC 記憶實驗。
  FBQC memory experiment (T2).
* ``qcsope budget runs/X --method ablation``：由 bundle 的電路與裝置重跑 noise budget，寫入
  ``noise_budget.json`` / re-run the noise budget from the bundle's circuit and device.
* ``qcsope calibrate --device D [--dry-run] [--save-data DIR] --out runs/cal``：在資料包指定的儀器上校正
  （內建資料包是模擬器）；``--mocklab`` 直接使用 MockLab。Calibrate on the data pack's instruments (simulators
  in the built-in pack); ``--mocklab`` uses a MockLab directly.
* ``qcsope lab check|drivers``、``qcsope twin fit``、``qcsope loop run|status|rollback``：儀器連線、數位分身與閉環
  校正 / instruments, digital twins and closed-loop calibration.
* ``qcsope dashboard [--port 8765] [--runs runs/] [--devices devices/] [--demo]``：啟動本機儀表板（http://127.0.0.1:8765）。
  Start the local dashboard (needs the ``dashboard`` extra).
* ``qcsope bench``：效能預算 / performance budgets (§24.6).
* ``qcsope data|parts|bom|suggest|layout``：真實硬體資料（資料包切換、零件、BOM、版圖），見
  :mod:`qcsope.cli_hardware` / real-hardware data (data packs, parts, BOM, layout).

電路檔 / circuit files: ``.qasm`` 以 ``qs.from_qasm3`` 讀取（spec §19.2）；``.py`` 執行後取模組層級的
``QuantumCircuit``（名為 ``circuit`` 或 ``qc`` 者優先，否則須恰好一個）。``.qasm`` is read with
``qs.from_qasm3``; a ``.py`` file is executed and its module-level ``QuantumCircuit`` is used (``circuit``
or ``qc`` first, otherwise there must be exactly one).
"""

from __future__ import annotations

import argparse
import contextlib
import io
import runpy
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from qcsope import __version__
from qcsope.cli_hardware import (
    add_device_options,
    add_parsers,
    add_routines_option,
    nothing_calibrated,
    open_device,
    seed_value,
)
from qcsope.errors import BackendError, QCSOPEError
from qcsope.jsontypes import as_int

if TYPE_CHECKING:
    from qcsope.frontend import QuantumCircuit

__all__ = ["main"]


def _safe_stdout() -> None:
    """Windows 主控台可能無法編碼中文；以替代字元輸出而不是崩潰。
    The Windows console may not encode Chinese; replace characters instead of crashing."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        with contextlib.suppress(OSError, ValueError):  # 已關閉或不支援 / closed or unsupported
            sys.stdout.reconfigure(errors="replace")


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


#: 終端機最多列出的警告數 / the most warnings listed in the terminal
_MAX_WARNINGS = 10


def _print_warnings(manifest: Mapping[str, Any]) -> None:
    """列出 run 的警告（:func:`~qcsope.provenance.manifest.notable_warnings`）/ list a run's warnings."""
    from qcsope.provenance.manifest import notable_warnings

    lines = notable_warnings(manifest)
    for w in lines[:_MAX_WARNINGS]:
        print(f"  ⚠ {w}")
    if len(lines) > _MAX_WARNINGS:
        more = len(lines) - _MAX_WARNINGS
        print(f"  ⚠ 其餘 {more} 項見 manifest.json / {more} more in manifest.json")


def _print_result(path: Path, res: Any) -> None:
    """一次執行的摘要：接受率、（被接受的 shot 之中）最可能的結果與警告 / a run's summary: the accepted
    fraction, the most likely outcomes (among accepted shots) and the warnings."""
    man = res.manifest
    print(
        f"✓ {path}: tier {man.get('tier')}, {man.get('shots')} shots, "
        f"accepted_fraction = {res.accepted_fraction:.4g}"
    )
    probs = res.probabilities()
    if probs:
        top = sorted(probs.items(), key=lambda kv: -kv[1])[:4]
        print("  " + ", ".join(f"P({k}) = {v:.4g}" for k, v in top))
    else:
        classes = ", ".join(f"{k} {n}" for k, n in res.shot_classes.items() if n)
        print(
            f"  沒有任何 shot 被接受，無法估計機率 / no shot was accepted, so there are no probabilities ({classes})"
        )
    _print_warnings(man)


def _cmd_resume(args: argparse.Namespace) -> int:
    from qcsope.backends.longrun import resume
    from qcsope.dashboard.bundle import write_run_bundle

    bundle = Path(args.bundle)
    res = resume(bundle, checkpoint_every_s=args.checkpoint_every_s)
    if res is None:  # pragma: no cover - 只在 stop_after_chunks 時發生 / only with stop_after_chunks
        print("已中斷 / interrupted")
        return 1
    write_run_bundle(bundle.parent, res, run_id=bundle.name, **_page_data(res))
    _print_result(bundle, res)
    return 0


def _dashboard_report(runs: Path, devices: Path) -> list[str]:
    """啟動前檢查資料夾並給出建議 / check the folders before starting and suggest fixes."""
    from qcsope.dashboard import DeviceStore, RunStore
    from qcsope.dashboard.server import HINTS

    lines: list[str] = []
    found, damaged = RunStore(runs).scan()
    n_runs = len(found)
    lines.append(f"  runs:    {runs}  ({n_runs} 個 run / runs)")
    for err in damaged[:5]:
        lines.append(f"    ✗ 略過 / skipped {err['id']}: {err['error']}")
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
    results = run_bench(args.mode, keys, progress=print, time_limit_s=args.time_limit_s)
    path = write_report(results, args.out, args.mode)
    # 外推（quick）不是達標證明，但外推估計超標時也失敗（SPEC-API-011）/ an extrapolation proves no
    # pass, but an extrapolated estimate over budget fails as well
    over = [r.key for r in results if r.within_budget is False or r.predicted_over_budget]
    unverified = [r.key for r in results if r.within_budget is None and not r.predicted_over_budget]
    if unverified:
        print(f"? 未驗證（外推）/ unverified (extrapolated): {', '.join(unverified)}")
    print(f"{'✗' if over else '✓'} report → {path}")
    return 1 if over else 0


class _UsageError(Exception):
    """命令列輸入錯誤（結束碼 2）/ command-line input error (exit code 2)."""


def load_circuit(path: str | Path) -> QuantumCircuit:
    """讀取電路檔（``.qasm`` 或 ``.py``）/ load a circuit file (``.qasm`` or ``.py``).

    Raises:
        QASMUnsupported: ``.qasm`` 含子集以外的語法 / unsupported OpenQASM syntax.
        ValueError: 副檔名不支援，或 ``.py`` 找不到唯一的電路 / unsupported suffix or no unique circuit.
    """
    from qcsope.frontend import QuantumCircuit, from_qasm3

    p = Path(path)
    if not p.is_file():
        raise ValueError(f"找不到電路檔 / circuit file not found: {p}")
    if p.suffix.lower() in (".qasm", ".qasm3"):
        return from_qasm3(p.read_text(encoding="utf-8"), name=p.stem)
    if p.suffix.lower() != ".py":
        raise ValueError(f"電路檔必須是 .py 或 .qasm / circuit files are .py or .qasm: {p}")
    folder = str(
        p.resolve().parent
    )  # 如同 python 檔.py：可以 import 同資料夾的模組 / as `python file.py` does
    sys.path.insert(0, folder)
    try:
        ns = runpy.run_path(str(p), run_name="__qcsope_circuit__")
    finally:
        with contextlib.suppress(ValueError):  # 電路檔自己移除了 / removed by the circuit file itself
            sys.path.remove(folder)
    for key in ("circuit", "qc"):
        if isinstance(ns.get(key), QuantumCircuit):
            return ns[key]  # type: ignore[no-any-return]
    found = [v for k, v in ns.items() if not k.startswith("_") and isinstance(v, QuantumCircuit)]
    if len(found) != 1:
        raise ValueError(
            f"{p} 須在模組層級定義恰好一個 QuantumCircuit（或名為 circuit／qc）；找到 {len(found)} 個 / "
            f"must define exactly one module-level QuantumCircuit (or one named circuit / qc); found "
            f"{len(found)}"
        )
    return found[0]


def _device(path: str, preset: str | None) -> Any:
    if not Path(path).is_file():
        raise _UsageError(f"找不到裝置檔 / device file not found: {path}")
    return open_device(path, preset)


def _bundle_target(out: str) -> tuple[Path, str]:
    from qcsope.dashboard.bundle import valid_run_id
    from qcsope.results.bundle import check_target

    p = Path(out)
    if not valid_run_id(p.name):
        raise _UsageError(
            f"--out 的最後一段必須是合法 run id / the last part of --out must be a run id: {out}"
        )
    check_target(p)  # 執行之前就檢查，結果才不會存不下 / before the run, so its result is not lost
    return p.parent, p.name


def _port(text: str) -> int:
    """TCP 連接埠 1–65535 / a TCP port 1–65535."""
    if text.isascii() and text.isdigit() and 1 <= int(text) <= 65535:
        return int(text)
    raise argparse.ArgumentTypeError(f"必須是 1–65535 的整數 / must be an integer 1–65535: {text!r}")


def _multiplexing(text: str) -> int | str:
    """``--multiplexing`` 的值：``auto`` 或 ≥ 1 的整數 / the value: ``auto`` or an integer ≥ 1."""
    if text == "auto":
        return text
    if text.isascii() and text.isdigit() and int(text) >= 1:
        return int(text)
    raise argparse.ArgumentTypeError(f"必須是 auto 或 ≥ 1 的整數 / must be auto or an integer ≥ 1: {text!r}")


def _compile(backend: Any, circuit: Any, multiplexing: int | str | None) -> Any:
    """編譯；``--multiplexing`` 只用於 FBQC 路線，其他路線直接報錯而不是忽略它。
    Compile; ``--multiplexing`` applies to the FBQC route only and is refused, not ignored, elsewhere."""
    if multiplexing is None:
        return backend.compile(circuit)
    from qcsope.compiler.compile import CompileOptions
    from qcsope.compiler.mbqc import MBQCProgram

    prog = backend.compile(circuit, CompileOptions(multiplexing=multiplexing))  # type: ignore[arg-type]
    if not isinstance(prog, MBQCProgram):
        raise _UsageError(
            BackendError(
                "BACK-E003",
                "--multiplexing 只適用於 FBQC 路線（T1 的多 qubit 電路）",
                "--multiplexing applies only to the FBQC route (multi-qubit circuits at T1)",
                "拿掉 --multiplexing，或使用含 fbqc 區塊的裝置，例如 devices/photonic/p2_fbqc_small.qhdl.yaml",
                "leave out --multiplexing, or use a device with an fbqc section, e.g. "
                "devices/photonic/p2_fbqc_small.qhdl.yaml",
            )
        )
    return prog


def _cmd_compile(args: argparse.Namespace) -> int:
    from qcsope.backends import VirtualBackend
    from qcsope.compiler.entry import program_physical_ir

    qc = load_circuit(args.circuit)
    backend = VirtualBackend(_device(args.device, args.preset), tier=args.tier, seed=args.seed)
    prog = _compile(backend, qc, args.multiplexing)
    pir = program_physical_ir(prog)
    if pir is None:
        raise _UsageError(
            BackendError(
                "BACK-E003",
                f"tier {backend.tier} 不產生 Physical IR（T3 執行邏輯電路）",
                f"tier {backend.tier} has no Physical IR (T3 runs the logical circuit)",
                "以 --tier T0 或 T1 編譯；邏輯電路直接以 qcsope run --tier T3 執行",
                "compile with --tier T0 or T1; run a logical circuit directly with qcsope run --tier T3",
            )
        )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(pir.dumps(), encoding="utf-8")
    print(f"✓ {args.circuit} → {out}  ({type(prog).__name__}, {len(pir.instructions)} instructions)")
    return 0


def _page_data(res: Any) -> dict[str, Any]:
    """儀表板 Run、Results、Failure rates 頁需要的資料（spec §20.2）：已編譯的程式、小型電路的理想分布、FBQC
    的失敗率。
    What the dashboard's Run, Results and Failure-rates pages need (spec §20.2): the compiled program, the
    ideal distribution of a small circuit, and the failure rates of an FBQC run."""
    from qcsope.analysis.fbqc import fbqc_failure_rates
    from qcsope.compiler.mbqc import MBQCProgram
    from qcsope.frontend import QuantumCircuit
    from qcsope.validation.ideal import ideal_distribution

    run = res.origin
    data: dict[str, Any] = {"program": run.program}
    ir = run.circuit.to_ir() if isinstance(run.circuit, QuantumCircuit) else run.circuit
    # 理想分布以稠密矩陣計算；約 1 秒內算得完的才算 / dense matrices: only what takes about a second at most
    if ir.n_qubits <= 8 and ir.n_qubits + sum(o.name in ("measure", "reset") for o in ir.ops) <= 16:
        data["ideal"] = ideal_distribution(ir)
    # 執行時另有 overrides 的 run，裝置本身的失敗率不適用 / a run with extra overrides had other rates
    if isinstance(run.program, MBQCProgram) and not res.manifest.get("execution_settings"):
        mods = run.backend.module_instruments()
        data["failure_rates"] = fbqc_failure_rates(run.program, run.backend.realized, mods)
    return data


def _cmd_run(args: argparse.Namespace) -> int:
    from qcsope.backends import VirtualBackend
    from qcsope.dashboard.bundle import write_run_bundle

    root, rid = _bundle_target(args.out)
    qc = load_circuit(args.circuit)
    dev = _device(args.device, args.preset)
    backend = VirtualBackend(dev, tier=args.tier, seed=args.seed)
    # T3 執行邏輯電路本身 / T3 runs the logical circuit itself
    circuit_only = backend.tier == "T3" and args.multiplexing is None
    program = qc if circuit_only else _compile(backend, qc, args.multiplexing)
    res = backend.run(program, int(args.shots)).result()
    path = write_run_bundle(root, res, run_id=rid, circuit=qc, device=dev, **_page_data(res))
    _print_result(path, res)
    return 0


#: ``LookupDecoder`` 只能用於 E ≤ 16 的測試圖（spec §14.4）；最小的 FBQC 晶格已有 48 條邊 / only for test
#: graphs with E ≤ 16 (spec §14.4); the smallest FBQC lattice already has 48 edges
_DECODERS = ("uf", "mwpm")


def _cmd_qec(args: argparse.Namespace) -> int:
    from qcsope.dashboard.bundle import write_document_bundle
    from qcsope.dashboard.reports import qec_doc
    from qcsope.physics.literature import literature_manifest_fields
    from qcsope.qec import MWPMDecoder, UnionFindDecoder
    from qcsope.qec.decoders import Decoder

    curve = _fractions(args.curve)
    if args.curve_shots < 1:
        raise _UsageError(
            f"--curve-shots 必須是正整數 / --curve-shots must be a positive integer: {args.curve_shots}"
        )
    root, rid = _bundle_target(args.out)
    try:
        count = float(args.shots)  # 可寫成 1e5 / may be written as 1e5
    except ValueError:
        count = 0.0
    if count < 1 or not count.is_integer():  # inf 與 nan 也不是整數 / neither inf nor nan is an integer
        raise _UsageError(
            BackendError(
                "BACK-E003",
                "--shots 必須是正整數",
                f"--shots must be a positive integer: {args.shots}",
                "例如 --shots 10000 或 --shots 1e5",
                "e.g. --shots 10000 or --shots 1e5",
            )
        )
    shots = int(count)
    decoder: Decoder = UnionFindDecoder() if args.decoder == "uf" else MWPMDecoder()
    rd = _device(args.device, args.preset).realize(args.seed)
    doc = qec_doc(
        rd,
        args.d,
        args.rounds,
        shots,
        args.seed,
        decoder=decoder,
        detail_shots=args.detail_shots,
        curve_fractions=curve,
        curve_shots=args.curve_shots,
    )
    manifest = {
        **rd.manifest_fields(),
        **literature_manifest_fields(rd.device, doc["result"]["warnings"]),
        "tier": "T2",
        "abstraction_level": "syndrome",
        "shots": shots,
        "seed": int(args.seed),
    }
    path = write_document_bundle(
        root,
        rid,
        "qec",
        manifest,
        {"qec": doc},
        name=f"qec memory d={args.d}",
    )
    pl = doc["result"]["p_logical"]
    print(f"✓ {path}: d = {args.d}, rounds = {args.rounds}, {shots} shots, decoder {args.decoder}")
    print(f"  p_L = {pl['value']:.4g}  [{pl['low']:.4g}, {pl['high']:.4g}]")
    for pt in doc["curve"]:
        c = pt["p_logical"]
        print(
            f"  {pt['label']}, d = {pt['d']}: p = {pt['p']:.4g}, p_L = {c['value']:.4g}  "
            f"[{c['low']:.4g}, {c['high']:.4g}]"
        )
    _print_warnings(manifest)
    return 0


def _fractions(text: str | None) -> tuple[float, ...]:
    """``--curve`` 的值：0 與 1 之間、以逗號分隔的數字 / the value of ``--curve``: comma-separated numbers
    between 0 and 1."""
    if text is None:
        return ()
    try:
        xs = tuple(float(x) for x in text.split(","))
    except ValueError:
        xs = ()
    if not xs or not all(0.0 <= x <= 1.0 for x in xs):
        raise _UsageError(
            f"--curve 必須是 0 與 1 之間、以逗號分隔的數字 / --curve takes comma-separated numbers between 0 and "
            f"1: {text!r}"
        )
    return xs


def _cmd_budget(args: argparse.Namespace) -> int:
    from qcsope.analysis import noise_budget
    from qcsope.analysis.what_if import load_bundle_run, result_key
    from qcsope.dashboard.bundle import BUNDLE_FILES, write_bundle_document
    from qcsope.results.bundle import check_replaceable

    bundle = Path(args.bundle)
    try:
        run = load_bundle_run(bundle)
    except FileNotFoundError as exc:
        raise _UsageError(str(exc)) from exc
    check_replaceable(bundle, [BUNDLE_FILES["noise_budget"]])  # 先於計算 / before the computation
    man, qc, backend = run.manifest, run.program, run.backend
    try:
        key = result_key(run, args.metric)
    except ValueError as exc:
        raise _UsageError(f"--metric: {exc}") from exc
    if not key:
        raise _UsageError("results.json 沒有計數，請用 --metric 指定位元串 / no counts; pass --metric")

    def metric(r: Any) -> float:
        return float(r.probabilities(include_rejected=True).get(key, 0.0))

    from qcsope.compiler.mbqc import MBQCProgram

    if args.exact and isinstance(qc, MBQCProgram):
        raise _UsageError(
            BackendError(
                "BACK-E003",
                "FBQC 的 run 沒有精確機率",
                "FBQC runs have no exact probabilities",
                "拿掉 --exact，並以 --shots 決定抽樣數",
                "drop --exact and choose the number of samples with --shots",
            )
        )
    shots = None if args.exact else int(args.shots or as_int(man.get("shots", 10_000)))
    nb = noise_budget(
        backend, qc, metric, args.method, shots, seed=as_int(man.get("seed", 0)), metric_name=f"P({key})"
    )
    path = write_bundle_document(bundle, "noise_budget", nb.to_json())
    print(f"✓ {path}: {args.method}, P({key}) = {nb.total.value:.4g} (ideal {nb.ideal.value:.4g})")
    for g, est in sorted(nb.contributions.items(), key=lambda kv: -abs(kv[1].value)):
        sym = "∂/∂ln" if args.method == "sensitivity" else "Δ"
        print(f"  {g:<24} {sym} = {est.value:+.4g} ± {est.std_error:.2g}")
    for g, why in nb.excluded.items():
        print(f"  {g:<24} —  {why}")
    return 0


def _cmd_calibrate(args: argparse.Namespace) -> int:
    from qcsope.backends.mocklab import MockLab, reveal
    from qcsope.calibration import run_calibration
    from qcsope.cli_hardware import calibrate_with_lab
    from qcsope.dashboard.bundle import write_calibration_overlay, write_document_bundle
    from qcsope.dashboard.reports import calibration_report

    if args.mocklab and (args.dry_run or args.save_data):
        raise _UsageError(
            "--dry-run 與 --save-data 用於資料包的實驗室，不能與 --mocklab 併用 / --dry-run and --save-data "
            "belong to the data pack's lab and cannot be combined with --mocklab"
        )
    root, rid = _bundle_target(args.out)
    # 量測資料也有自己的 manifest.json / the measurements have a manifest.json of their own
    if args.save_data and Path(args.save_data).resolve() == (root / rid).resolve():
        raise _UsageError(
            f"--save-data 與 --out 必須是不同的資料夾 / --save-data and --out need different folders: {args.out}"
        )
    dev = _device(args.device, args.preset)
    if not args.mocklab:
        return calibrate_with_lab(args, dev, root, rid)
    lab = MockLab(dev, seed=args.lab_seed)
    model = dev.realize(args.seed).known()
    common = {} if args.shots is None else {"shots": args.shots}
    cal = run_calibration(lab.drivers, model, args.routines, seed=args.seed, **common)
    if nothing_calibrated(cal):
        return 1
    path = write_document_bundle(
        root,
        rid,
        "calibration",
        {
            **model.as_mock().manifest_fields(),
            "tier": "T0",
            "seed": int(args.seed),
            "lab_seed": int(args.lab_seed),
        },
        {"calibration": calibration_report(cal, model, reveal(lab).realized)},
        name=f"MockLab calibration {dev.id}",
    )
    overlay = write_calibration_overlay(path, cal, model)
    print(f"✓ {path}: {len(cal.results)} routine(s), {len(cal.entries())} parameter(s) → {overlay.name}")
    for w in cal.warnings():
        print(f"  ⚠ {w}")
    if cal.skipped:
        print(f"  略過（裝置沒有對應元件）/ skipped (not applicable): {', '.join(cal.skipped)}")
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
    p_res = sub.add_parser("resume", help="續跑中斷的執行 / resume an interrupted run")
    p_res.add_argument("bundle", help="run bundle 目錄（含 job.json、progress.json）/ run-bundle directory")
    p_res.add_argument("--checkpoint-every-s", type=float, default=600.0, dest="checkpoint_every_s")
    p_res.set_defaults(func=_cmd_resume)
    p_comp = sub.add_parser("compile", help="編譯電路為 Physical IR / compile a circuit to Physical IR")
    p_comp.add_argument("circuit", help="circuit.py 或 / or circuit.qasm")
    _device_args(p_comp)
    p_comp.add_argument("--tier", choices=("auto", "T0", "T1"), default="auto")
    _multiplexing_arg(p_comp)
    p_comp.add_argument("--out", required=True, help="prog.pir.json")
    p_comp.set_defaults(func=_cmd_compile)
    p_run = sub.add_parser("run", help="執行電路並寫出 run bundle / run a circuit, write a run bundle")
    p_run.add_argument("circuit", help="circuit.py 或 / or circuit.qasm")
    _device_args(p_run)
    p_run.add_argument("--shots", type=int, required=True)
    p_run.add_argument("--tier", choices=("auto", "T0", "T1", "T3"), default="auto")
    _multiplexing_arg(p_run)
    p_run.add_argument("--out", required=True, help="runs/<run id>")
    p_run.set_defaults(func=_cmd_run)
    p_qec = sub.add_parser("qec", help="FBQC 表面碼記憶實驗 / FBQC surface-code memory experiment")
    _device_args(p_qec)
    p_qec.add_argument("--d", type=int, default=3)
    p_qec.add_argument("--rounds", type=int, default=3)
    p_qec.add_argument("--shots", default="10000", help="可寫 1e6 / accepts 1e6")
    p_qec.add_argument("--decoder", choices=_DECODERS, default="uf")
    p_qec.add_argument(
        "--detail-shots",
        type=int,
        default=2000,
        dest="detail_shots",
        help="逐 shot 解碼取延遲分布的 shot 數 / shots decoded one by one for the latency histogram",
    )
    p_qec.add_argument(
        "--curve",
        nargs="?",
        const="0,0.5,0.9,0.95,0.98,1",
        metavar="X,X,…",
        help="另外模擬 p_L 對 p 曲線（d = 3、5）：每個 x 是所有誤差朝理想值改善的比例（預設 0,0.5,0.9,0.95,0.98,1）/ also "
        "simulate p_L against p (d = 3, 5): each x is the fraction by which all errors move towards their "
        "ideal values (default 0,0.5,0.9,0.95,0.98,1)",
    )
    p_qec.add_argument(
        "--curve-shots",
        type=int,
        default=300,
        dest="curve_shots",
        help="曲線每一點的 shot 數 / shots per point of the curve",
    )
    p_qec.add_argument("--out", required=True, help="runs/<run id>")
    p_qec.set_defaults(func=_cmd_qec)
    p_bud = sub.add_parser("budget", help="計算 run 的 noise budget / noise budget of a run")
    p_bud.add_argument("bundle", help="runs/<run id>（由 qcsope run 產生 / written by qcsope run）")
    p_bud.add_argument("--method", choices=("ablation", "inclusion", "sensitivity"), default="ablation")
    p_bud.add_argument("--metric", default="", help="位元串，指標 = 其機率（預設最常見者）/ bitstring")
    p_bud.add_argument("--shots", type=int, default=0, help="預設沿用 run 的 shots / default: the run's")
    p_bud.add_argument("--exact", action="store_true", help="精確機率（不抽樣）/ exact probabilities")
    p_bud.set_defaults(func=_cmd_budget)
    p_cal = sub.add_parser("calibrate", help="校正流程 / calibration routines")
    _device_args(p_cal)
    p_cal.add_argument(
        "--mocklab",
        action="store_true",
        help="直接在 MockLab 上校正，不經資料包的儀器 / on MockLab, bypassing the pack's instruments",
    )
    p_cal.add_argument(
        "--lab-seed", type=seed_value, default=1, dest="lab_seed", help="MockLab 隱藏實體 / hidden lab"
    )
    p_cal.add_argument(
        "--dry-run",
        action="store_true",
        dest="dry_run",
        help="檢查並列出每次寫入，不連線任何儀器 / check and list every write without connecting",
    )
    p_cal.add_argument(
        "--save-data",
        default="",
        dest="save_data",
        help="把量測存成資料集 / save the measurements as a dataset",
    )
    p_cal.add_argument("--instance", default="chip", help="資料集的實體編號 / instance id of the dataset")
    p_cal.add_argument(
        "--shots", type=int, default=None, help="每個取樣點的 shot 數（預設依流程）/ shots per point"
    )
    add_routines_option(p_cal)
    p_cal.add_argument("--out", default="runs/calibration", help="runs/<run id>")
    p_cal.set_defaults(func=_cmd_calibrate)
    p_dash = sub.add_parser("dashboard", help="啟動本機儀表板 / start the local dashboard")
    p_dash.add_argument("--port", type=_port, default=8765)
    p_dash.add_argument("--runs", default="runs", help="run bundle 目錄 / run-bundle directory")
    p_dash.add_argument(
        "--devices",
        default=None,
        help="QHDL 裝置目錄（預設 ./devices，否則用隨套件附上的）/ QHDL device directory (default ./devices, else "
        "the devices that come with the package)",
    )
    p_dash.add_argument(
        "--demo", action="store_true", help="先產生示範 run（每頁都有內容）/ write demo runs first"
    )
    p_dash.set_defaults(func=_cmd_dashboard)
    p_bench = sub.add_parser("bench", help="效能預算 bench（spec §24.6）/ performance-budget benchmarks")
    p_bench.add_argument("--mode", choices=("quick", "full"), default="quick")
    p_bench.add_argument("--only", default="", help="逗號分隔的工作負載 / comma-separated workload keys")
    p_bench.add_argument("--out", default="bench-report.json")
    p_bench.add_argument(
        "--time-limit-s",
        type=float,
        default=None,
        help="執行環境的時間上限；預算更長的工作負載只跑可完成的比例並標為外推 / the environment's time "
        "limit; workloads with longer budgets run the share that fits and are reported as extrapolations",
    )
    p_bench.set_defaults(func=_cmd_bench)
    add_parsers(sub)
    args = parser.parse_args(argv)
    if "func" not in args:
        parser.print_help()
        return 0
    try:
        result: int = args.func(args)
    except _UsageError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2
    except (QCSOPEError, ValueError, OSError, yaml.YAMLError) as exc:
        # 只接預期的錯誤：引數、資料與檔案；其他例外是程式的錯誤，保留 traceback / expected errors only:
        # arguments, data and files; anything else is a bug in the program and keeps its traceback
        print(f"✗ {_file_error(exc) if isinstance(exc, OSError) else exc}", file=sys.stderr)
        with contextlib.suppress(AttributeError):  # 沒有附註時不存在 / absent without notes
            for note in exc.__notes__:  # 例如沒有還原的控制量 / e.g. controls not restored
                print(f"  {note}", file=sys.stderr)
        return 1
    return result


def _file_error(exc: OSError) -> str:
    """檔案錯誤的說明 / describe a file error."""
    names = " → ".join(str(f) for f in (exc.filename, exc.filename2) if f is not None)
    zh, en = {
        FileNotFoundError: ("找不到檔案或資料夾", "no such file or folder"),
        PermissionError: ("沒有權限，或檔案被其他程式開啟", "permission denied, or open in another program"),
        IsADirectoryError: ("這是資料夾，不是檔案", "this is a folder, not a file"),
        NotADirectoryError: ("路徑中有一段不是資料夾", "part of the path is not a folder"),
        FileExistsError: ("已經存在", "already exists"),
    }.get(type(exc), ("檔案或系統錯誤", "file or system error"))
    return f"{zh} / {en}: {names or exc}" + (f" ({exc.strerror})" if names and exc.strerror else "")


def _multiplexing_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--multiplexing",
        type=_multiplexing,
        default=None,
        metavar="M",
        help="FBQC 每個資源態位置的多工度 M，或 auto（預設；達不到目標成功率時為 COMP-E030）/ FBQC multiplexing M "
        "per resource-state site, or auto (default; COMP-E030 when the target success is out of reach)",
    )


def _device_args(p: argparse.ArgumentParser) -> None:
    add_device_options(p)
    p.add_argument("--seed", type=seed_value, default=0)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
