"""資料包的檢查、待補清單與範本（``qcsope data check``、``qcsope data init``）。

Checking a data pack, listing what is still missing, and writing a template (``qcsope data check``,
``qcsope data init``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from qcsope.errors import HardwareError
from qcsope.hardware.binding import ORIGIN_REAL, ORIGIN_STAND_IN
from qcsope.hardware.overlays import load_overlay
from qcsope.hardware.registry import get_spec
from qcsope.hardware.yamlio import load_file
from qcsope.integration.assembly import check_assembly_file
from qcsope.integration.catalog import PartBinding
from qcsope.integration.datapack import PACK_FILE, DataPack, DeviceEntry, builtin_packs, load_pack
from qcsope.integration.drivers.lab import load_lab_file, simulated
from qcsope.integration.drivers.plugin import find_plugin
from qcsope.integration.drivers.safety import load_safety_file
from qcsope.integration.drivers.transport import split_address
from qcsope.integration.mechanical import load_cad, parse_mechanical
from qcsope.integration.profiles import CapabilityProfile, builtin_profiles, check_fields

__all__ = ["REFERENCE_ITEMS", "ReadinessItem", "check_pack", "init_pack", "readiness"]

Status = Literal["real", "stand_in", "missing"]

#: 只有真實資料才能驗證的項目：鍵 → (中文, 英文, 檔案格式) / items only real data can verify
REFERENCE_ITEMS: Mapping[str, tuple[str, str, str]] = {
    "chen2024_chip_unitary": (
        "C12：GHZ-3 論文晶片的實測么正矩陣",
        "C12: measured unitary of the GHZ-3 paper's chip",
        "YAML + CSV，格式見 qcsope/integration/reference.py / format in qcsope/integration/reference.py",
    ),
    "cz_chip_dataset": (
        "Test C：CZ 晶片 7 個校正流程的實驗數據",
        "Test C: lab data of the seven calibration routines on a CZ chip",
        "量測資料夾（manifest.json + CSV）/ a measurement folder (manifest.json + CSV)",
    ),
}


_SAFETY = Path(__file__).parent / "datapacks" / "standin" / "safety.yaml"
_SAFETY_NOTE = """\
# 換成你的儀器的範圍後刪除下一行；在那之前 `qcsope data check` 把它們列為替代資料
# Delete the next line once these are the ranges of your instruments; until then `qcsope data check` lists them
# as stand-in data
origin: stand_in
"""


@dataclass(frozen=True)
class ReadinessItem:
    """一項外部資料的狀態 / the status of one piece of external data."""

    key: str
    group: str
    status: Status
    title_zh: str
    title_en: str
    detail: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "key": self.key, "group": self.group, "status": self.status, "title_zh": self.title_zh,
            "title_en": self.title_en, "detail": self.detail,
        }  # fmt: skip


def readiness(pack: DataPack) -> list[ReadinessItem]:
    """哪些資料已是真實的，哪些仍是替代或缺少 / which data is real, and which is still stand-in or missing."""
    out: list[ReadinessItem] = []
    devices = pack.doc.get("devices") or {}
    entries = [DeviceEntry((d or {}).get("bindings") or {}, (d or {}).get("pdk"), (d or {}).get("twin"))
               for d in devices.values()]  # fmt: skip
    bound: dict[str, set[str]] = {}
    for e in entries:
        for b in e.bindings.values():
            part = pack.catalog.get(str(b["part"]))
            if part.origin == ORIGIN_REAL:
                bound.setdefault(part.component_type, set()).add(part.ref)
    for ctype in pack.catalog.profiles.types():
        refs = sorted(bound.get(ctype, ()))
        have = [p.ref for p in pack.catalog.find(ctype) if p.origin == ORIGIN_REAL]
        detail = ", ".join(refs) or (
            f"已有零件但未綁定 / parts present, not bound: {', '.join(have)}" if have else ""
        )
        out.append(
            ReadinessItem(
                f"part:{ctype}", "parts", "real" if refs else "stand_in", f"{ctype} 的廠商資料表",
                f"vendor datasheet for {ctype}", detail,
            )
        )  # fmt: skip
    # 晶片上的元件由版圖決定外型，不需要 CAD / on-chip parts take their shape from the layout
    used = [pack.catalog.get(r) for refs in bound.values() for r in refs]
    boxes = [p.ref for p in used if p.mechanical]
    cads = [p.ref for p in used if p.mechanical.get("model")]
    out.append(
        ReadinessItem(
            "shapes", "shapes", "real" if boxes else "stand_in", "零件的真實外型尺寸或 CAD（3D 整機）",
            "real dimensions or CAD of the parts (3D machine)",
            f"{len(boxes)}/{len(used)} 個零件有尺寸 / with dimensions, {len(cads)} CAD" if used else "",
        )
    )  # fmt: skip
    pdks = [p for e in entries if (p := pack.pdk_for(e)) is not None and p[0].origin == ORIGIN_REAL]
    out.append(
        ReadinessItem(
            "pdk", "pdk", "real" if pdks else "stand_in", "晶圓廠 PDK（層堆疊、元件模型、製程變異）",
            "foundry PDK (layer stack, cell models, process variation)", ", ".join(p.ref for p, _ in pdks),
        )
    )  # fmt: skip
    twins = {e.twin: _twin_origins(pack, e.twin) for e in entries if e.twin}
    measured = bool(twins) and pack.is_real and all(o == {"hardware"} for o in twins.values())
    out.append(
        ReadinessItem(
            "twin", "measurements", "real" if measured else "stand_in" if twins else "missing",
            "真實晶片的量測資料與數位孿生", "measurements of a real chip and its digital twin",
            ", ".join(f"{t} ({'/'.join(sorted(o))})" for t, o in twins.items()),
        )
    )  # fmt: skip
    safety = pack.doc.get("safety")
    template = bool(safety) and _is_safety_template(pack.path(str(safety)))
    out.append(
        ReadinessItem(
            "safety", "lab", "missing" if not safety else "real" if pack.is_real and not template else "stand_in",
            "儀器安全限制", "instrument safety limits",
            f"{safety}: 範本的範圍 / the ranges of the template" if template else str(safety or ""),
        )
    )  # fmt: skip
    lab = pack.doc.get("drivers")
    fakes, total = _lab_instruments(pack, str(lab)) if lab else (0, 0)
    # 連到模擬器的儀器不算真實 / instruments that are simulators do not count as real
    out.append(
        ReadinessItem(
            "drivers", "lab", "missing" if not lab else "real" if pack.is_real and not fakes else "stand_in",
            "儀器連線設定", "instrument connection settings",
            f"{lab}: {total} 台儀器 / instruments, {fakes} 台模擬 / simulated" if lab else "",
        )
    )  # fmt: skip
    ref = pack.doc.get("reference") or {}
    for key, (zh, en, fmt) in REFERENCE_ITEMS.items():
        out.append(
            ReadinessItem(
                key, "validation", "real" if ref.get(key) and pack.is_real else "missing", zh, en,
                str(ref.get(key) or fmt),
            )
        )  # fmt: skip
    return out


def _is_safety_template(path: Path) -> bool:
    """範圍是否仍是範本的替代值 / whether the ranges are still the placeholders of the template."""
    ours, shipped = ({k: (v.lo, v.hi) for k, v in load_safety_file(f).items()} for f in (path, _SAFETY))
    return ours == shipped or load_file(path).get("origin") == ORIGIN_STAND_IN


def _twin_origins(pack: DataPack, rel: str) -> set[str]:
    folder = pack.path(rel)
    files = [folder / n for n in ("instance.yaml", "calibration.yaml") if (folder / n).is_file()]
    return {load_overlay(f).origin for f in files}


def _lab_instruments(pack: DataPack, rel: str) -> tuple[int, int]:
    """(模擬的儀器數, 儀器總數) / (simulated instruments, all instruments)."""

    def fake(i: Mapping[str, Any]) -> bool:
        try:
            return simulated(find_plugin(i.get("driver"), i.get("part")), str(i["address"]))
        except HardwareError:  # 驅動還沒安裝 / the driver is not installed yet
            return split_address(str(i["address"]))[0] == "sim"

    every = [i for ins in load_lab_file(pack.path(rel)).values() for i in ins]
    return sum(map(fake, every)), len(every)


def check_pack(root: str | Path) -> tuple[DataPack, list[str]]:
    """完整檢查資料包的每個檔案 / check every file of a pack.

    Returns:
        (資料包, 警告) / (the pack, warnings).
    Raises:
        HardwareError: 第一個錯誤 / the first error.
    """
    pack = load_pack(root)
    warnings = [
        f"{p.ref}: {w}" for p in pack.catalog.parts.values() if p.origin == pack.origin for w in p.warnings
    ]
    for pat, d in (pack.doc.get("devices") or {}).items():
        entry = DeviceEntry((d or {}).get("bindings") or {}, (d or {}).get("pdk"), (d or {}).get("twin"))
        for sel, b in entry.bindings.items():
            where = f"{pack.name}/{PACK_FILE} devices['{pat}'].bindings['{sel}']"
            binding = PartBinding.parse(b, where)
            part = pack.catalog.get(binding.part)
            if sel.startswith("type:") and part.component_type != sel[5:]:
                raise HardwareError(
                    "HW-E005",
                    f"devices['{pat}'] 把 {part.ref}（{part.component_type}）綁定到 {sel}",
                    f"devices['{pat}'] binds {part.ref} ({part.component_type}) to {sel}",
                    f"改用 {sel[5:]} 的零件，或把選擇器改成 type:{part.component_type}",
                    f"use a {sel[5:]} part, or change the selector to type:{part.component_type}",
                )
            # 與載入裝置時相同的檢查 / the same checks a device load applies
            values = pack.catalog.values(binding)
            for layer in ("design", "fabrication"):
                fields = {v.field: v.value for v in values if v.layer == layer}
                check_fields(part.component_type, layer, fields, f"{where} {part.ref}", "HW-E005")
            warnings += [f"{sel}: {part.ref} {v.field}: {v.note}" for v in values if v.note]
            if part.lifecycle == "obsolete":
                warnings.append(f"{part.ref}: 已停產 / obsolete")
        pdk = pack.pdk_for(entry)
        if pdk is not None:
            pdk[0].process_variation(pdk[1])
        if entry.twin and not _twin_origins(pack, entry.twin):
            raise HardwareError(
                "HW-E010",
                f"{pack.name}/{entry.twin} 沒有 instance.yaml 或 calibration.yaml",
                f"{pack.name}/{entry.twin} has neither instance.yaml nor calibration.yaml",
                "把數位孿生的 instance.yaml 或 calibration.yaml 放進該資料夾（由 qcsope twin fit --out 寫"
                "出），或移除 twin",
                "put the instance.yaml or calibration.yaml written by qcsope twin fit --out into that "
                "folder, or remove twin",
            )
        if (d or {}).get("assembly"):
            check_assembly_file(pack, str(d["assembly"]))
    if pack.doc.get("assembly"):
        check_assembly_file(pack, str(pack.doc["assembly"]))
    for part in pack.catalog.parts.values():
        if part.origin == pack.origin and part.mechanical:
            spec = parse_mechanical(part.mechanical, f"{Path(part.source).name}: mechanical")
            if spec.model is not None:
                load_cad(pack.path(spec.model), spec)
    for ref in (pack.doc.get("shapes") or {}).values():
        pack.catalog.get(str(ref))
    if pack.doc.get("safety"):
        load_safety_file(pack.path(str(pack.doc["safety"])))
    if pack.doc.get("drivers"):
        for instruments in load_lab_file(pack.path(str(pack.doc["drivers"]))).values():
            for ins in instruments:
                name, ref = ins.get("driver"), ins.get("part")
                find_plugin(str(name) if name else None, str(ref) if ref else None)
    for key, rel in (pack.doc.get("reference") or {}).items():
        if key not in REFERENCE_ITEMS:
            warnings.append(f"reference.{key}: 不認得的項目 / unknown item")
        pack.path(str(rel))
    return pack, warnings


# ---------------------------------------------------------------------------- template
def part_template(profile: CapabilityProfile) -> str:
    """某型別的空白零件檔 / an empty part file for a component type."""
    lines = [
        f"# {profile.component_type} 的零件檔範本：依廠商資料表填寫，存成 parts/<廠商>/<型號>@<版本>.part.yaml",
        f"# Part-file template for {profile.component_type}: fill in from the vendor datasheet and save as",
        "# parts/<vendor>/<part number>@<revision>.part.yaml",
        'part_schema: "1.0"',
        "manufacturer: ExampleVendor",
        "part_number: XYZ-1234",
        'datasheet: {revision: "A", date: "2027-01-01", url: "", sha256: ""}',
        "lifecycle: active            # active | nrnd | obsolete",
        f"profile: {profile.name}",
        "# 廠商用的名稱不同時：廠商名稱 → 標準名稱 / vendor names → standard names",
        "alias: {}",
        "specs:                       # typ / min / max + unit",
        '  # 資料表沒有直接寫、由你推算的值請加 derived: "怎麼算的" / add derived: "how" to values you computed',
    ]
    spec = get_spec(profile.component_type)
    assert spec is not None
    for required in (True, False):
        for name, f in profile.fields.items():
            if f.required != required:
                continue
            tag = "必填 required" if required else "選填 optional"
            if f.dimension == "enum":
                body = f"{f.choices[0]}   # {tag}: {' | '.join(f.choices)}"
            elif f.dimension == "bool":
                body = f"false   # {tag}"
            else:
                unit = "" if f.dimension in ("dimensionless", "integer") else f", unit: {f.dimension}"
                cond = (
                    f", conditions: {{{', '.join(f'{c}: ' for c in f.conditions)}}}" if f.conditions else ""
                )
                body = f"{{typ: , min: , max: {unit}{cond}}}   # {tag}"
            lines.append(f"  # {name}: {body}" if not required else f"  {name}: {body}")
    lines += [
        "interfaces: {}",
        "# 外型（3D 整機組裝用）：不填則沿用替代外型 / shape for the 3D machine; omit to keep the stand-in shape",
        "# mechanical:",
        "#   mount: rack               # rack | floor | cold | chip | table | shelf",
        "#   size: {value: [440, 400, 88], unit: mm}      # 寬、深、高 / width, depth, height",
        "#   model: cad/XYZ-1234.step  # .step / .stl / .glb，選填 / optional",
        "#   model_unit: mm            # STL 沒有單位，必填 / STL files carry no unit",
        "#   model_up: z               # 模型的上方 / the model's up axis: y | z",
        "extra: {}                    # 其他資料，不影響模擬 / other data, not simulated",
    ]
    return "\n".join(lines) + "\n"


_PACK_TEMPLATE = """\
# {name}：真實資料包。填好後執行 `qcsope data check {name}`，再以 `qcsope data use {name}` 一次切換。
# {name}: a real data pack. Fill it in, run `qcsope data check {name}`, then switch with
# `qcsope data use {name}`.
datapack_schema: "1.0"
name: {name}
origin: real
description: ""
# 沒有真實資料的元件：stand_in 沿用替代或文獻值（結果會標明）；error 直接報錯
# components without real data: stand_in keeps placeholder or literature values (results say so); error refuses
fallback: stand_in

devices:
  "*":                                   # QHDL device.id 的樣式 / glob on device.id
    bindings: {{}}
    #  "type:snspd": {{part: "Vendor:PN@Rev", spec_point: typ}}     # typ | min | max | distribution
    #  "det_q0_*":   {{part: "Vendor:PN2@Rev"}}
    # pdk: {{file: pdk/foundry.pdk.yaml, corner: statistical}}
    # twin: twins/chip_0001
    # assembly: assembly/machine.yaml      # 機架、固定位置、實際晶片版圖 / racks, fixed places, the real GDS

# shapes: {{snspd: "Vendor:PN@Rev"}}       # 3D 外型 / 3D shapes
# safety: safety.yaml
# drivers: lab.yaml
# reference:
#   chen2024_chip_unitary: reference/chen2024.yaml     # qcsope data verify {name}
#   cz_chip_dataset: measurements/cz_chip
"""

_LAB_TEMPLATE = """\
# 儀器連線：存成資料包的 lab.yaml，並在 datapack.yaml 寫 drivers: lab.yaml
# Instrument connections: save as lab.yaml in the pack and set drivers: lab.yaml in datapack.yaml
#
# 位址 / addresses: tcp://主機:埠 host:port、visa://<resource>、serial:///dev/ttyUSB0?baud=115200（Windows: serial://COM3）、
#   sdk://<序號 serial number>（廠商 SDK 的外掛 / plug-ins on a vendor's SDK）
# 已安裝的驅動 / installed drivers: qcsope lab drivers；選項與更多範例 / options and more examples: docs/hardware.md
# 序列器（TimingController）與時間標記器各需要恰好一台 / exactly one sequencer and one time tagger are needed
lab_schema: "1.0"
devices:
  my_chip:                                 # QHDL device.id
    instruments:
      - id: heaters
        driver: qcodes-heater              # 需要 / needs: pip install "qcsope[lab]"
        address: tcp://192.168.0.20:5025
        channels: {mzi_a.internal_phase: 1, mzi_a.external_phase: 2}   # 元件通道 → 儀器通道 / component → instrument
        options:                           # 手冊上的指令，或 QCoDeS 的參數 / commands of the manual, or QCoDeS parameters
          timeout_s: 5
          power: {set: "SOUR{ch}:POW {value:.6f}", get: "SOUR{ch}:POW?", unit: mW}
        readback_tolerance: 0.01           # 讀回值可差安全範圍的 1 %，超過為嚴重警告 / critical beyond 1 % of the range
      # 時間標記器與序列器：填入你安裝的外掛名稱 / time tagger and sequencer: the names of the plug-ins you installed
      - {id: tagger, driver: my-time-tagger, address: "sdk://1947000ABC", channels: {det_a0: 1, det_a1: 2}}
      - {id: fpga, driver: my-sequencer, address: "tcp://192.168.0.22:5025"}
"""

_README = """\
# {name}

[中] 這個資料夾放一台機器的全部真實資料；QCSOPE 的程式與 QHDL 檔都不需要修改。NDA 資料只留在本機：
`datapacks/` 已列在 .gitignore。

1. 從 `templates/` 複製零件範本到 `parts/<廠商>/<型號>@<版本>.part.yaml`，依資料表填寫。
2. 在 `datapack.yaml` 的 `bindings` 指定每種元件用哪個零件；有 PDK、量測資料時一併填入。
3. `qcsope data check {name}`：檢查格式、單位，並列出仍缺少的真實資料。
4. `qcsope data use {name}`：一次切換。`qcsope data use standin` 可切回替代資料。
5. 接上儀器：由 `templates/` 複製 `lab.yaml.txt`、`safety.yaml.txt`，填入位址、通道與安全範圍（並刪除
   `origin: stand_in`），再執行
   `qcsope lab check --device <裝置>`；`qcsope calibrate --device <裝置> --dry-run` 先列出所有寫入。
6. 建立數位分身：`qcsope calibrate --device <裝置> --save-data <資料夾>`，再執行
   `qcsope twin fit --device <裝置> --data <資料夾> --out {root}/twins/chip_0001`，並在 `datapack.yaml` 填
   `twin: twins/chip_0001`。

[EN] This folder holds all real data of a machine; no QCSOPE code or QHDL file changes. Keep NDA data local:
`datapacks/` is git-ignored.

1. Copy part templates from `templates/` to `parts/<vendor>/<pn>@<rev>.part.yaml` and fill them in.
2. Name the part of each component type under `bindings` in `datapack.yaml`; add the PDK and measurements.
3. `qcsope data check {name}` checks formats and units and lists the real data still missing.
4. `qcsope data use {name}` switches everything at once; `qcsope data use standin` switches back.
5. Instruments: copy `lab.yaml.txt` and `safety.yaml.txt` from `templates/`, fill in addresses, channels and
   safe ranges (and delete `origin: stand_in`), then run `qcsope lab check --device <device>`; `qcsope calibrate --device <device> --dry-run`
   lists every write first.
6. Digital twin: `qcsope calibrate --device <device> --save-data <folder>`, then
   `qcsope twin fit --device <device> --data <folder> --out {root}/twins/chip_0001`, and set
   `twin: twins/chip_0001` in `datapack.yaml`.
"""


def init_pack(name: str, base: str | Path) -> Path:
    """建立資料包範本 / create a pack template.

    Raises:
        HardwareError: HW-E010 名稱不合法、是內建資料包的名稱，或資料夾已存在 / invalid name, the name of a
            built-in pack, or the folder exists.
    """
    if not name.replace("_", "").replace("-", "").isalnum() or not name.isascii():
        raise HardwareError(
            "HW-E010",
            f"資料包名稱 {name!r} 只能含英數字、'-' 與 '_'",
            f"pack name {name!r} may only hold letters, digits, '-' and '_'",
            "例如 "
            f"{''.join(c if c.isascii() and (c.isalnum() or c in '-_') else '-' for c in name).strip('-') or 'my-lab'}",
            "e.g. "
            f"{''.join(c if c.isascii() and (c.isalnum() or c in '-_') else '-' for c in name).strip('-') or 'my-lab'}",
        )
    if name in builtin_packs():
        raise HardwareError(
            "HW-E010",
            f"'{name}' 是內建資料包的名稱，請換一個",
            f"'{name}' is the name of a built-in pack; choose another one",
            f"例如 my-{name}",
            f"e.g. my-{name}",
        )
    root = Path(base) / name
    if root.exists():
        raise HardwareError(
            "HW-E010",
            f"{root} 已存在",
            f"{root} already exists",
            "換一個名稱；要重建範本時先移走這個資料夾",
            "choose another name, or move this folder away to create the template anew",
        )
    (root / "parts").mkdir(parents=True)
    (root / "templates").mkdir()
    (root / PACK_FILE).write_text(_PACK_TEMPLATE.format(name=name), encoding="utf-8")
    (root / "README.md").write_text(_README.format(name=name, root=root.as_posix()), encoding="utf-8")
    profiles = builtin_profiles()
    for t in profiles.types():
        (root / "templates" / f"{t}.part.yaml.txt").write_text(
            part_template(profiles.latest(t)), encoding="utf-8"
        )
    demo = Path(__file__).parent / "datapacks" / "standin" / "pdk" / "demo_sin.pdk.yaml"
    (root / "templates" / "foundry.pdk.yaml.txt").write_text(demo.read_text("utf-8"), encoding="utf-8")
    (root / "templates" / "lab.yaml.txt").write_text(_LAB_TEMPLATE, encoding="utf-8")
    (root / "templates" / "safety.yaml.txt").write_text(
        _SAFETY_NOTE + _SAFETY.read_text("utf-8"), encoding="utf-8"
    )
    return root
