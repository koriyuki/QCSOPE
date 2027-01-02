"""真實硬體資料的子命令（spec §12.6、§19.3）/ subcommands for real-hardware data (spec §12.6, §19.3).

* ``qcsope data list|status|use|check|verify|init``：資料包的切換與檢查 / switch and check data packs.
* ``qcsope parts <型別> [--where 規格>=值單位]``：搜尋零件 / search the part catalog.
* ``qcsope bom --device D [--format csv|json] [--out F]``：物料清單 / bill of materials.
* ``qcsope suggest --device D --objective success_probability``：零件替換建議 / part suggestions.
* ``qcsope assemble --device D``：整機組裝檢查，有衝突時結束碼為 1 / assembly check; exit code 1 on conflicts.
* ``qcsope lab check --device D``、``qcsope lab drivers``：儀器連線與驅動檢查；``lab drivers`` 以 ``○`` 標示缺少選配套件的
  驅動 / instrument and driver checks; ``lab drivers`` marks drivers whose optional package is missing with ``○``.
* ``qcsope twin fit --device D --data DIR --out DIR``：由量測資料建立數位分身，模型差異超過門檻時結束碼為 1 /
  digital twin from measurement data; exit code 1 when the model may be missing physics.
* ``qcsope loop run|status|rollback --device D [--history DIR]``：閉環校正。真實儀器一律由人在終端機確認每次寫入；
  ``--auto`` 只能用在模擬的實驗室 / closed-loop calibration. On real instruments a person confirms every write at
  the terminal; ``--auto`` works on simulated labs only.
* ``qcsope layout export|check --device D --gds F``：晶片版圖 / chip layout.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import math
import re
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from qcsope.errors import BackendError, HardwareError, QCSOPEError, choices
from qcsope.hardware import DEFAULT_PRESET, QHDLValidationError

if TYPE_CHECKING:
    from qcsope.calibration import CalibrationSet
    from qcsope.hardware import Device
    from qcsope.integration.dataset import MeasurementDataset
    from qcsope.integration.drivers.guard import WriteRecord

__all__ = [
    "add_device_options",
    "add_parsers",
    "add_routines_option",
    "calibrate_with_lab",
    "nothing_calibrated",
    "open_device",
    "seed_value",
]

_STATUS = {"real": "✓ 真實 real", "stand_in": "○ 替代 stand-in", "missing": "– 缺少 missing"}


def seed_value(text: str) -> int:
    """``--seed`` 的值：非負整數 / the value of ``--seed``: a non-negative integer."""
    if text.isascii() and text.isdigit():
        return int(text)
    raise argparse.ArgumentTypeError(
        str(
            BackendError(
                "BACK-E003",
                "必須是非負整數",
                f"must be a non-negative integer: {text!r}",
                "例如 0；同一個 seed 得到相同的亂數",
                "e.g. 0; the same seed gives the same random numbers",
            )
        )
    )


def _at_least_one(text: str) -> int:
    """≥ 1 的整數引數 / an argument that is an integer ≥ 1."""
    if text.isascii() and text.isdigit() and int(text) >= 1:
        return int(text)
    raise argparse.ArgumentTypeError(f"必須是 ≥ 1 的整數 / must be an integer ≥ 1: {text!r}")


def _routines(text: str) -> str | tuple[str, ...]:
    """``--routines`` 的值：``all`` 或流程名稱 / the value of ``--routines``: ``all`` or routine names."""
    names = tuple(filter(None, (part.strip() for part in text.split(","))))
    if not names:
        raise argparse.ArgumentTypeError(
            "至少要有一個流程名稱，或 all / at least one routine name, or all, is needed"
        )
    return "all" if names == ("all",) else names


def add_routines_option(p: argparse.ArgumentParser) -> None:
    """``--routines``：校正流程 / the calibration routines."""
    p.add_argument(
        "--routines", type=_routines, default="all", help="all 或逗號分隔 / all or comma-separated"
    )


def nothing_calibrated(cal: CalibrationSet) -> bool:
    """沒有任何流程適用於裝置時告知並回傳 True / tell the user, and return True, when no routine applied."""
    if cal.results:
        return False
    print(
        "✗ 沒有校正任何東西，也沒有寫出檔案：裝置沒有這些流程需要的元件 / nothing was calibrated and no file was "
        f"written: the device has no component for {', '.join(cal.skipped)}",
        file=sys.stderr,
    )
    return True


def add_device_options(p: argparse.ArgumentParser, required: bool = True) -> None:
    """``--device`` 與 ``--preset``；每個命令的預設都相同 / the same defaults in every command."""
    p.add_argument("--device", required=required, default="", help="*.qhdl.yaml")
    p.add_argument(
        "--preset",
        default=None,
        help=f"preset 名稱；none = 不套用（預設 {DEFAULT_PRESET}）/ none: no preset (default {DEFAULT_PRESET})",
    )


def open_device(path: str | Path, preset: str | None) -> Device:
    """命令列的裝置；沒有指定 ``--preset`` 時用共同的預設，檔案沒有定義它時不套用並告知。
    The command line's device. Without ``--preset`` it uses the shared default; a file that does not define
    that preset is used as written, and the user is told."""
    from qcsope.hardware import load_device

    p = Path(path)
    if not p.is_file():
        raise ValueError(f"找不到裝置檔 / device file not found: {p}")
    if preset is not None:
        return load_device(p, preset=None if preset == "none" else preset)
    try:
        return load_device(p, preset=DEFAULT_PRESET)
    except QHDLValidationError:
        dev = load_device(p)
        if DEFAULT_PRESET in dev.presets:
            raise
    print(
        f"  {p.name} 沒有定義 preset '{DEFAULT_PRESET}'，使用檔案本身的值 / "
        f"{p.name} defines no preset '{DEFAULT_PRESET}'; using the values as written",
        file=sys.stderr,
    )
    return dev


def _load(args: argparse.Namespace) -> Device:
    return open_device(args.device, args.preset)


def _cmd_data(args: argparse.Namespace) -> int:
    from qcsope.integration.datapack import (
        STANDIN,
        activate,
        active_name,
        active_pack,
        discover,
        env_choice,
        open_pack,
    )
    from qcsope.integration.readiness import check_pack, init_pack, readiness

    if args.action == "init":
        root = init_pack(_required(args.name, "data init"), args.dir or "datapacks")
        print(
            f"✓ {root}\n  下一步 / next: 依 README.md 填入資料 / fill in the data, see {root / 'README.md'}"
        )
        return 0
    if args.action == "use":
        env = env_choice()
        pack = activate(_required(args.name, "data use"))
        print(f"✓ 目前資料包 / active data pack: {pack.name} ({_origin(pack.origin)})")
        print(f"  {pack.root}")
        if env is not None and env not in (pack.name, str(pack.root)):
            print(
                f"⚠ 環境變數 QCSOPE_DATAPACK={env} 優先，取消該變數後這個選擇才會生效 / the environment "
                f"variable QCSOPE_DATAPACK={env} wins; this choice takes effect once it is unset",
                file=sys.stderr,
            )
        if pack.name != STANDIN:
            left = sum(i.status != "real" for i in readiness(pack))
            print(f"  仍待真實資料 / still without real data: {left}  → qcsope data check {pack.name}")
        return 0
    name, by = active_name()
    if args.action == "list":
        for known, root in sorted(discover().items()):
            mark = "*" if known == name else " "
            try:
                p = open_pack(known)
            except QCSOPEError as exc:  # 壞的資料包不影響其他的 / a broken pack does not hide the others
                print(f"{mark} {known:<20} {'✗ 無法載入 broken':<24} {root}\n    {exc}")
                continue
            print(f"{mark} {known:<20} {_origin(p.origin):<24} {p.root}")
        return 0
    pack = open_pack(args.name) if args.name else active_pack()
    if args.action == "check":
        pack, warnings = check_pack(pack.root)
        for w in warnings:
            print(f"⚠ {w}")
    else:
        how = {"env": "QCSOPE_DATAPACK", "file": "qcsope data use", "default": "預設 default"}[by]
        print(f"目前資料包 / active data pack: {name}（{how}）")
    if args.action == "verify":
        from qcsope.experiment.presets import device_path
        from qcsope.integration.reference import verify_references

        found = verify_references(pack, device_path("p1_postselected_cz"))
        marks = {"passed": "✓ 通過 passed", "failed": "✗ 不符 failed", "missing": "– 尚未驗證 not verified"}
        for v in found:
            print(f"  {marks[v.status]:<22} {v.key}: {v.text}")
        return 1 if any(v.status == "failed" for v in found) else 0
    items = readiness(pack)
    print(f"{pack.name}: {_origin(pack.origin)}, sha256 {pack.sha256[:12]}")
    for it in items:
        print(f"  {_STATUS[it.status]:<18} {it.key:<32} {it.title_zh} / {it.title_en}")
        if it.detail:
            print(f"  {'':<18} {it.detail}")
    n = sum(i.status == "real" for i in items)
    print(f"{n}/{len(items)} 項為真實資料 / items use real data")
    return 0


def _origin(origin: str) -> str:
    return "真實資料 real" if origin == "real" else "替代資料 stand-in"


def _required(name: str | None, what: str) -> str:
    if not name:
        from qcsope.integration.datapack import discover

        raise HardwareError(
            "HW-E010",
            "請指定資料包名稱",
            f"name the data pack: qcsope {what} <name>",
            f"目前有：{choices(discover())}；以 qcsope data init <名稱> 建立新的",
            f"now present: {choices(discover())}; make a new one with qcsope data init <name>",
        )
    return name


_WHERE = re.compile(r"^(?P<k>[A-Za-z0-9_]+)\s*(?P<op>>=|<=|=)\s*(?P<v>.+)$")
_NUMBER = re.compile(r"^(?P<v>[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(?P<u>.*)$")
_WORDS = {"true": True, "false": False}


def parse_where(items: list[str]) -> dict[str, Any]:
    """``system_efficiency>=0.9``、``reset_time<=30ns``、``manufacturer=Acme-*`` → ``PartCatalog.find`` 的
    條件 / constraints.

    Raises:
        ValueError: 無法解析 / cannot parse.
    """
    out: dict[str, Any] = {}
    for text in items:
        m = _WHERE.match(text.strip())
        if m is None:
            raise ValueError(f"無法解析條件 / cannot parse condition: {text!r} (e.g. 'reset_time<=30ns')")
        key, op, text = m["k"], m["op"], m["v"].strip()
        bound = {">=": "min", "<=": "max"}.get(op)
        limits = out.get(key)
        if limits is not None and (bound is None or not isinstance(limits, dict) or bound in limits):
            raise ValueError(f"'{key}' 的條件重複 / the conditions on '{key}' repeat: {items}")
        if op == "=" and key in ("manufacturer", "part_number", "lifecycle", "origin"):
            out[key] = text
            continue
        num = _NUMBER.match(text)
        if num is None:
            if bound is not None:
                raise ValueError(f"{key}{op} 需要數值 / {key}{op} needs a number: {text!r}")
            out[key] = _WORDS.get(text.lower(), text)
            continue
        v, unit = float(num["v"]), num["u"]
        if bound is None:
            out[key] = v if not unit else {"min": v, "max": v, "unit": unit}
            continue
        if limits is not None and limits.get("unit", "") != unit:
            raise ValueError(
                f"'{key}' 的上下限請用同一個單位 / give both limits of '{key}' in the same unit: {items}"
            )
        out[key] = {**(limits or {}), str(bound): v, **({"unit": unit} if unit else {})}
    return out


def _cmd_parts(args: argparse.Namespace) -> int:
    from qcsope.integration import active_pack

    found = active_pack().catalog.find(args.type, parse_where(args.where))
    for p in found:
        vals = []
        for name, f in p.profile.fields.items():
            if f.required and f.numeric and (v := p.value_si(name)) is not None:
                vals.append(
                    f"{name}={v:.4g}{'' if f.dimension in ('dimensionless', 'integer') else ' ' + f.dimension}"
                )
        print(f"{p.ref:<36} {_origin(p.origin):<20} {p.lifecycle:<9} {', '.join(vals)}")
    print(f"{len(found)} 個零件 / part(s)")
    return 0


def _cmd_bom(args: argparse.Namespace) -> int:
    from qcsope.integration import active_pack, bom_lines, bom_warnings, export_bom

    dev, catalog = _load(args), active_pack().catalog
    text = export_bom(dev, catalog, args.format, scale_modules=args.scale_modules)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        # utf-8-sig 讓 Excel 正確顯示中文 / the BOM lets Excel read non-ASCII text
        out.write_text(text, encoding="utf-8-sig" if args.format == "csv" else "utf-8", newline="")
        print(f"✓ {out}")
    else:
        print(text, end="" if text.endswith("\n") else "\n")
    for w in bom_warnings(bom_lines(dev, catalog, scale_modules=args.scale_modules)):
        print(f"⚠ {w}", file=sys.stderr)
    return 0


def _cmd_suggest(args: argparse.Namespace) -> int:
    from qcsope.integration import active_pack, suggest_parts

    subs = suggest_parts(_load(args), active_pack().catalog, args.objective)
    for s in subs[: args.top]:
        why = ", ".join(
            f"{k} {v:+.3g}" for k, v in sorted(s.contributions.items(), key=lambda kv: -abs(kv[1]))
        )
        print(
            f"{s.predicted_change:+.4g}  {s.component_type} ×{len(s.components)}: {s.current or '—'} → {s.candidate}"
        )
        print(f"          {why}{'  （替代零件，不可採購 / stand-in）' if s.origin != 'real' else ''}")
    if not subs:
        print("目錄中沒有預期會改善的零件 / no catalog part is predicted to improve the objective")
    return 0


def _write_json(path: str, data: Any, indent: int | None = None) -> None:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=indent), encoding="utf-8")


def _cmd_layout(args: argparse.Namespace) -> int:
    from qcsope.integration import (
        LayoutIO,
        active_pack,
        check_design_rules,
        check_layout_vs_qhdl,
        export_gdsfactory,
    )
    from qcsope.integration.datapack import device_pdk

    dev = _load(args)
    pdk = device_pdk(active_pack(), dev.id)
    io = LayoutIO()
    if args.action == "export":
        export = export_gdsfactory if args.engine == "gdsfactory" else io.export_gds
        export(dev, pdk, args.gds)
    layout = io.import_gds(args.gds, pdk)
    diags = [*check_layout_vs_qhdl(layout, dev), *check_design_rules(layout, pdk)]
    for d in diags:
        print(d.render())
    w, h = layout.size_um
    print(
        f"{'✗' if diags else '✓'} {args.gds}: {len(layout.components)} 個元件 / components, "
        f"{len(layout.edges)} 條連線 / connections, {w / 1000:.2f} × {h / 1000:.2f} mm, {pdk.ref}"
    )
    if args.adopt:
        overrides = layout.design_overrides()
        _write_json(args.adopt, overrides, indent=1)
        print(f"  版圖尺寸 / as-drawn dimensions → {args.adopt}")
        # 採用後仍不一致的，逐項說明 / say what still differs once these values are used
        for d in check_layout_vs_qhdl(layout, dev.with_overrides(overrides)) if diags else []:
            print(f"  ✗ 採用後仍未解決 / not settled by adopting them: {d.render()}")
    return 1 if diags else 0


def _cmd_assemble(args: argparse.Namespace) -> int:
    from qcsope.integration import assemble

    asm = assemble(_load(args))
    roots = [b for b in asm.bodies if b.parent is None]
    for b in roots:
        inner = sum(1 for x in asm.bodies if x.parent == b.id)
        w, d, h = (round(v * 1e3) for v in b.size)
        x, y, _ = b.position
        print(f"  {b.id:<22} {w} × {d} × {h} mm @ ({x:+.2f}, {y:+.2f}) m  [{inner}]  {b.label}")
    fibres = [ln for ln in asm.links if ln.kind == "fiber"]
    total = sum(ln.length_m for ln in fibres)
    print(f"  光纖 fibres: {len(fibres)}, {total:.1f} m；設備 bodies: {len(asm.bodies)}")
    for line in asm.log:
        print(f"  · {line}")
    for c in asm.conflicts:
        print(c.diagnostic().render())
    if args.out:
        _write_json(args.out, asm.to_json())
    ok = "✓ 裝得起來 / can be assembled" if asm.valid else f"✗ {len(asm.conflicts)} 項衝突 / conflicts"
    print(ok)
    return 0 if asm.valid else 1


def calibrate_with_lab(args: argparse.Namespace, dev: Device, root: Path, rid: str) -> int:
    """在資料包的儀器上校正 / calibrate on the data pack's instruments."""
    from qcsope.calibration import run_calibration
    from qcsope.dashboard.bundle import write_calibration_overlay, write_document_bundle
    from qcsope.dashboard.reports import calibration_report
    from qcsope.integration.dataset import MeasurementDataset, Recorder
    from qcsope.integration.drivers import open_lab

    model = dev.realize(args.seed).known()
    common = {} if args.shots is None else {"shots": args.shots}
    if args.save_data:  # 量測無法重來，先確認存得下 / measurements cannot be repeated: check the target first
        MeasurementDataset.check_target(args.save_data)
    with open_lab(dev, dry_run=args.dry_run) as lab:
        lab.approve()
        rec = Recorder(lab.drivers)
        try:
            cal = run_calibration(
                lab.drivers, model, args.routines, seed=args.seed, session_factory=rec.session, **common
            )
        except BaseException as exc:  # 含 Ctrl-C / including Ctrl-C
            if args.save_data and not args.dry_run and rec.scans:
                exc.add_note(
                    _save_data(rec.dataset(dev, lab.source, args.instance), args.save_data, root / rid)
                )
            raise
        finally:
            if args.dry_run:
                _print_writes(lab.log)
        if args.dry_run:
            print("✓ 預演完成，沒有連線任何儀器 / rehearsal done; no instrument was contacted")
            return int(nothing_calibrated(cal))
        if nothing_calibrated(cal):
            return 1
        if args.save_data:
            print(f"  {_save_data(rec.dataset(dev, lab.source, args.instance), args.save_data, root / rid)}")
    overlay = replace(cal.to_overlay(model), origin=lab.source)
    after = model.with_calibration(overlay, dev.reference_time)
    path = write_document_bundle(
        root,
        rid,
        "calibration",
        {
            **after.manifest_fields(),
            "tier": "lab",
            "seed": int(args.seed),
            "source": lab.source,
            "warnings": list(cal.warnings()),
        },
        {"calibration": calibration_report(cal, model, None, lab.source)},
        name=f"Calibration {dev.id} ({lab.source})",
    )
    write_calibration_overlay(path, cal, model)
    n = len(cal.results)
    print(f"✓ {path}: {n} routine(s), {len(cal.entries())} parameter(s), {lab.source}, {after.twin_level}")
    if lab.missing:
        print(f"  沒有接儀器的通道 / channels without an instrument: {', '.join(lab.missing)}")
    for w in cal.warnings():
        print(f"  ⚠ {w}")
    if cal.skipped:
        print(f"  略過（裝置沒有對應元件）/ skipped (not applicable): {', '.join(cal.skipped)}")
    return 0


def _save_data(data: MeasurementDataset, folder: str, bundle: Path) -> str:
    """存下量測；目標不能用時改存到 run bundle 旁，不丟掉資料 / save the measurements; when the target turns out
    to be unusable they go next to the run bundle instead of being lost."""
    try:
        saved, where = data.save(folder), Path(folder)
        why = ""
    except (HardwareError, OSError) as exc:
        stamp = _dt.datetime.now(_dt.UTC).strftime("%Y%m%dT%H%M%S%f")
        where = bundle.with_name(f"{bundle.name}-data-{stamp}")
        saved = data.save(where)
        why = f"⚠ 不能存到指定的資料夾 / the given folder could not be used: {exc}\n  "
    return f"{why}資料集 / dataset ({len(saved.scans)} scans) → {where} (sha256 {saved.sha256[:12]}…, {saved.source})"


def _print_writes(log: Sequence[WriteRecord]) -> None:
    """每個欄位的寫入次數與範圍 / number and range of writes per field."""
    by_path: dict[str, list[float]] = {}
    for r in log:
        by_path.setdefault(r.path, []).append(0.0 if r.value is None else r.value)
    for path, v in sorted(by_path.items()):
        print(f"  {path:<40} × {len(v):<5} [{min(v):.6g}, {max(v):.6g}]")


def _cmd_lab(args: argparse.Namespace) -> int:
    from qcsope.integration.drivers import check_plugin, driver_plugins, find_plugin, open_lab

    if args.action == "drivers":
        failed = 0
        for name in driver_plugins():
            absent = False
            try:
                plugin = find_plugin(name)
                problems = check_plugin(plugin)
                kinds = ", ".join(k.__name__ for k in plugin.implements)
                print(
                    f"{'✗' if problems else '✓'} {name} {plugin.version} (driver_api {plugin.driver_api}) — {kinds}"
                )
            except QCSOPEError as exc:
                problems = [str(exc)]
                # 沒有安裝選配套件不算驅動有問題 / an optional package that is not installed is no fault of the driver
                absent = exc.code == "HW-E003" and isinstance(exc.__cause__, ImportError)
                print(f"{'○' if absent else '✗'} {name}")
            for p in problems:
                print(f"    {p}")
            failed += bool(problems) and not absent
        return 1 if failed else 0
    if not args.device:
        raise HardwareError(
            "HW-E010",
            "lab check 需要 --device",
            "lab check needs --device",
            "加上裝置檔，例如 qcsope lab check --device devices/photonic/p1_single_qubit.qhdl.yaml",
            "add the device file, e.g. qcsope lab check --device devices/photonic/p1_single_qubit.qhdl.yaml",
        )
    with open_lab(_load(args)) as lab:
        for i in lab.instruments:
            kind = "模擬 simulated" if i.simulated else "真實 real"
            print(f"  {i.id:<12} {i.plugin:<14} {i.address:<32} {kind}, {len(i.channels)} ch")
        print(f"  身分 / identity: {dict(lab.drivers.timing.identify())}")
        print(f"  安全限制 / safety limits: {len(lab.guard.limits.limits)}")
        for name, value in lab.drivers.readings().items():
            print(f"  讀值 / reading: {name} = {value:.6g} (SI)")
        for c in lab.missing:
            print(f"  ⚠ 沒有儀器 / no instrument: {c}")
        print(f"✓ 連線正常，沒有寫入任何設定 / connected; nothing was written ({lab.source})")
    return 0


def _cmd_twin(args: argparse.Namespace) -> int:
    from qcsope.integration.dataset import MeasurementDataset
    from qcsope.integration.twin import TwinBuilder, write_twin

    data = MeasurementDataset.load(args.data)
    # 沒有指定時用錄製資料時的 preset：校正與擬合要用同一個模型 / by default the preset the data were taken
    # with, so that the fit starts from the model that controlled the measurement
    dev = open_device(args.device, args.preset or data.preset)
    fit = TwinBuilder(threshold=args.threshold).fit(
        dev.realize(args.seed).known(), data, args.routines, args.method
    )
    if not fit[2].parameters:
        print(
            "✗ 這些流程沒有從資料得到任何參數，沒有寫出分身 / the routines got no parameter from the data; no twin "
            "was written",
            file=sys.stderr,
        )
        return 1
    out = write_twin(args.out, *fit)
    print(fit[2].text(), end="")
    print(f"✓ → {out}")
    return 0 if fit[2].model_is_adequate else 1


def _history_folder(args: argparse.Namespace, device_id: str) -> Path:
    """校正紀錄的資料夾：每顆晶片一個 / the history folder: one per chip.

    Raises:
        ValueError: 有多顆晶片的紀錄而沒有指定 ``--instance`` / several chips and no ``--instance``.
    """
    from qcsope.integration.history import HISTORY_FILE, UNKNOWN_CHIP, CalibrationHistory, chip_folder

    if args.history:
        return Path(args.history)
    root = Path("runs") / "loops" / device_id
    chip = args.instance or UNKNOWN_CHIP
    own = chip_folder(root, chip)
    # 較早的版本把紀錄直接放在裝置的資料夾 / earlier versions kept the history in the device's folder itself
    old = {c for c, _ in CalibrationHistory(root).chips} if (root / HISTORY_FILE).is_file() else None
    if args.instance or args.action == "run":
        if old is None or own.exists():
            return own
        if old <= {chip}:
            return root
        print(f"⚠ {root} 的紀錄屬於 / the history there belongs to {', '.join(sorted(old))}", file=sys.stderr)
        return own
    known = [p.parent for p in sorted(root.glob(f"*/{HISTORY_FILE}"))]
    known += [root] if old is not None else []
    if len(known) > 1:
        names = ", ".join(sorted({c for p in known for c, _ in CalibrationHistory(p).chips}))
        raise ValueError(
            f"有多顆晶片的紀錄，請指定 --instance / several chips have a history; give --instance: {names}"
        )
    return known[0] if known else own


def _cmd_loop(args: argparse.Namespace) -> int:
    from qcsope.backends.real import RealBackend
    from qcsope.frontend import QuantumCircuit
    from qcsope.integration.closed_loop import ClosedLoopCalibrator
    from qcsope.integration.drift import DriftTracker
    from qcsope.integration.drivers import ask_at_terminal, open_lab
    from qcsope.integration.history import UNKNOWN_CHIP, CalibrationHistory

    dev = _load(args)
    folder = _history_folder(args, dev.id)
    history = CalibrationHistory(folder)
    for w in history.warnings:
        print(f"⚠ {w}", file=sys.stderr)
    now = _dt.datetime.now(_dt.UTC)
    if args.action == "rollback":
        if args.version is None:
            raise ValueError("rollback 需要 --version / rollback needs --version")
        entry = history.rollback(args.version, now)
        print(f"✓ 使用版本 {entry.version}（{entry.at}）/ now using version {entry.version}")
        print("  儀器沒有被改變；下一次執行才會使用 / no instrument was touched; the next run uses it")
        return 0
    if args.action == "status":
        active = history.active
        for chip, source in sorted(history.chips):
            print(f"晶片 / chip: {chip} ({source})  {folder}")
        for e in history.entries:
            mark = "*" if active is not None and e.version == active.version else " "
            print(f"{mark} {e.version:>4}  {e.at}  {e.status:<9} {len(e.parameters)} 個參數 / parameters")
        if not history.entries:
            print(f"沒有校正紀錄 / no calibration history: {folder}")
        print(DriftTracker(dev.calibration_validity_s, args.tvd).schedule(history, now).text())
        return 0
    circuits = []
    for name, theta in (("ry_pi_2", math.pi / 2), ("ry_pi_3", math.pi / 3)):
        c = QuantumCircuit(1, 1, name=name)
        c.ry(theta, 0)
        c.measure(0, 0)
        circuits.append(c)
    with open_lab(dev) as lab:
        told: set[str] = set()

        def once(warnings: Sequence[str]) -> tuple[str, ...]:
            """讀回值的提醒在整個工作階段只印一次；報告檔每次都有 / a read-back warning is printed once per
            session; the report files carry it every time."""
            new = tuple(w for w in warnings if w not in told)
            told.update(set(new) & set(lab.warnings))
            return new

        active = history.active
        backend = RealBackend(dev, lab.drivers, calibration=() if active is None else active.overlays)
        loop = ClosedLoopCalibrator(
            backend,
            backend.twin(),
            args.routines,
            circuits,
            args.tvd,
            not args.auto,
            approver=lambda request: ask_at_terminal(
                replace(request, warnings=once(request.warnings)).text()
            ),
            history=history,
            shots=args.shots,
            instance_id=args.instance or UNKNOWN_CHIP,
        )
        reports = loop.run(lambda r: r.accepted, args.max_loops)
    for r in reports:
        # 詢問的內容已印出 / the request was printed when asking
        print(replace(r, request=None, warnings=once(r.warnings)).text())
    if not backend.touched:
        print("  儀器輸出已回到初始值 / the outputs of the instruments are back at their initial values")
    print(f"  紀錄 / history → {folder} ({lab.source})")
    return 0 if reports[-1].accepted else 1


def add_parsers(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """登錄子命令 / register the subcommands."""
    p = sub.add_parser("data", help="切換或檢查資料包（替代↔真實）/ switch or check data packs")
    p.add_argument("action", choices=("status", "list", "use", "check", "verify", "init"))
    p.add_argument("name", nargs="?", help="資料包名稱 / pack name")
    p.add_argument(
        "--dir", default=None, help="init：建立位置（預設 datapacks/）/ where init creates the pack"
    )
    p.set_defaults(func=_cmd_data)
    p = sub.add_parser("parts", help="搜尋零件目錄 / search the part catalog")
    p.add_argument("type", help="元件型別，例如 snspd / component type")
    p.add_argument("--where", action="append", default=[], help="例如 / e.g. 'reset_time<=30ns'")
    p.set_defaults(func=_cmd_parts)
    p = sub.add_parser("bom", help="匯出物料清單 / export the bill of materials")
    add_device_options(p)
    p.add_argument("--format", choices=("csv", "json"), default="csv")
    p.add_argument("--out", default="")
    p.add_argument("--scale-modules", action="store_true", help="乘上 fbqc 模組的 count / multiply by counts")
    p.set_defaults(func=_cmd_bom)
    p = sub.add_parser("suggest", help="零件替換建議 / part-substitution suggestions")
    add_device_options(p)
    p.add_argument("--objective", choices=("success_probability", "fidelity"), default="success_probability")
    p.add_argument("--top", type=_at_least_one, default=10)
    p.set_defaults(func=_cmd_suggest)
    p = sub.add_parser("assemble", help="整機 3D 組裝檢查 / check the 3D assembly of the machine")
    add_device_options(p)
    p.add_argument("--out", default="", help="寫出 JSON / write the assembly as JSON")
    p.set_defaults(func=_cmd_assemble)
    p = sub.add_parser("lab", help="儀器連線與驅動檢查 / check instrument connections and drivers")
    p.add_argument("action", choices=("check", "drivers"))
    add_device_options(p, required=False)
    p.set_defaults(func=_cmd_lab)
    p = sub.add_parser("twin", help="由量測資料建立數位分身 / build a digital twin from measurement data")
    p.add_argument("action", choices=("fit",))
    add_device_options(p)
    p.add_argument("--data", required=True, help="資料集資料夾 / dataset folder")
    p.add_argument("--out", required=True, help="分身資料夾，例如 datapacks/real/twins/chip1 / twin folder")
    add_routines_option(p)
    p.add_argument("--method", choices=("least_squares", "bayesian"), default="least_squares")
    p.add_argument("--threshold", type=float, default=0.03, help="模型差異門檻 / model-discrepancy threshold")
    p.add_argument("--seed", type=seed_value, default=0)
    p.set_defaults(func=_cmd_twin)
    p = sub.add_parser("loop", help="閉環校正 / closed-loop calibration")
    p.add_argument("action", choices=("run", "status", "rollback"))
    add_device_options(p)
    p.add_argument(
        "--history",
        default="",
        help="版本紀錄的資料夾（預設 runs/loops/<裝置>/<晶片>）/ version history folder (default: one per chip)",
    )
    p.add_argument("--version", type=int, default=None, help="rollback 的版本 / version to return to")
    add_routines_option(p)
    p.add_argument("--tvd", type=float, default=0.01, help="接受門檻 / acceptance threshold")
    p.add_argument("--shots", type=int, default=100_000, help="每個基準電路的 shot 數 / shots per benchmark")
    p.add_argument("--max-loops", type=_at_least_one, default=5)
    p.add_argument(
        "--instance", default="", help="晶片編號；每顆晶片有自己的紀錄 / chip id; each has its own history"
    )
    p.add_argument(
        "--auto", action="store_true", help="不詢問；只限模擬的實驗室 / do not ask; simulated labs only"
    )
    p.set_defaults(func=_cmd_loop)
    p = sub.add_parser("layout", help="晶片版圖（GDS）/ chip layout (GDS)")
    p.add_argument("action", choices=("export", "check"))
    add_device_options(p)
    p.add_argument("--gds", required=True)
    p.add_argument(
        "--engine",
        choices=("gdstk", "gdsfactory"),
        default="gdstk",
        help="產生版圖的套件；gdsfactory 需要 qcsope[layout-gdsfactory] / the package that makes the layout; "
        "gdsfactory needs qcsope[layout-gdsfactory]",
    )
    p.add_argument("--adopt", default="", help="把版圖尺寸寫成 overrides JSON / write as-drawn overrides")
    p.set_defaults(func=_cmd_layout)
