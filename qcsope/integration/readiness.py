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
from qcsope.hardware.binding import ORIGIN_REAL
from qcsope.hardware.registry import get_spec
from qcsope.integration.assembly import check_assembly_file
from qcsope.integration.datapack import PACK_FILE, DataPack, DeviceEntry, load_pack
from qcsope.integration.mechanical import load_cad, parse_mechanical
from qcsope.integration.profiles import CapabilityProfile, builtin_profiles

__all__ = ["REFERENCE_ITEMS", "ReadinessItem", "check_pack", "init_pack", "readiness"]

Status = Literal["real", "stand_in", "missing"]

#: 只有真實資料才能驗證的項目：鍵 → (中文, 英文, 檔案格式) / items only real data can verify
REFERENCE_ITEMS: Mapping[str, tuple[str, str, str]] = {
    "chen2024_chip_unitary": (
        "C12：GHZ-3 論文晶片的實測么正矩陣",
        "C12: measured unitary of the GHZ-3 paper's chip",
        "CSV：每列 row,col,re,im / one row,col,re,im per line",
    ),
    "cz_chip_dataset": (
        "Test C：CZ 晶片 7 個校正流程的實驗數據",
        "Test C: lab data of the seven calibration routines on a CZ chip",
        "量測資料夾（manifest.json + CSV）/ a measurement folder (manifest.json + CSV)",
    ),
}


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
    twins = [e.twin for e in entries if e.twin]
    out.append(
        ReadinessItem(
            "twin", "measurements", "real" if twins and pack.is_real else "missing",
            "真實晶片的量測資料與數位孿生", "measurements of a real chip and its digital twin", ", ".join(twins),
        )
    )  # fmt: skip
    for key, zh, en in (
        ("safety", "儀器安全限制", "instrument safety limits"),
        ("drivers", "儀器連線設定", "instrument connection settings"),
    ):
        have_it = bool(pack.doc.get(key)) and pack.is_real
        out.append(
            ReadinessItem(key, "lab", "real" if have_it else "missing", zh, en, str(pack.doc.get(key) or ""))
        )
    ref = pack.doc.get("reference") or {}
    for key, (zh, en, fmt) in REFERENCE_ITEMS.items():
        out.append(
            ReadinessItem(
                key, "validation", "real" if ref.get(key) and pack.is_real else "missing", zh, en,
                str(ref.get(key) or fmt),
            )
        )  # fmt: skip
    return out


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
            part = pack.catalog.get(str(b.get("part")))
            if sel.startswith("type:") and part.component_type != sel[5:]:
                raise HardwareError(
                    "HW-E005",
                    f"devices['{pat}'] 把 {part.ref}（{part.component_type}）綁定到 {sel}",
                    f"devices['{pat}'] binds {part.ref} ({part.component_type}) to {sel}",
                )
            if part.lifecycle == "obsolete":
                warnings.append(f"{part.ref}: 已停產 / obsolete")
        pdk = pack.pdk_for(entry)
        if pdk is not None:
            pdk[0].process_variation(pdk[1])
        if entry.twin:
            pack.path(entry.twin)
        if (d or {}).get("assembly"):
            check_assembly_file(pack, str(d["assembly"]))
    if pack.doc.get("assembly"):
        check_assembly_file(pack, str(pack.doc["assembly"]))
    for part in pack.catalog.parts.values():
        if part.origin == pack.origin and part.mechanical:
            spec = parse_mechanical(part.mechanical, part.ref)
            if spec.model is not None:
                load_cad(pack.path(spec.model), spec)
    for ref in (pack.doc.get("shapes") or {}).values():
        pack.catalog.get(str(ref))
    for key in ("safety", "drivers"):
        if pack.doc.get(key):
            pack.path(str(pack.doc[key]))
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
# drivers: drivers.yaml
# reference:
#   chen2024_chip_unitary: reference/chen2024_unitary.csv
#   cz_chip_dataset: measurements/cz_chip
"""

_README = """\
# {name}

[中] 這個資料夾放一台機器的全部真實資料；QCSOPE 的程式與 QHDL 檔都不需要修改。NDA 資料只留在本機：
`datapacks/` 已列在 .gitignore。

1. 從 `templates/` 複製零件範本到 `parts/<廠商>/<型號>@<版本>.part.yaml`，依資料表填寫。
2. 在 `datapack.yaml` 的 `bindings` 指定每種元件用哪個零件；有 PDK、量測資料時一併填入。
3. `qcsope data check {name}`：檢查格式、單位，並列出仍缺少的真實資料。
4. `qcsope data use {name}`：一次切換。`qcsope data use standin` 可切回替代資料。

[EN] This folder holds all real data of a machine; no QCSOPE code or QHDL file changes. Keep NDA data local:
`datapacks/` is git-ignored.

1. Copy part templates from `templates/` to `parts/<vendor>/<pn>@<rev>.part.yaml` and fill them in.
2. Name the part of each component type under `bindings` in `datapack.yaml`; add the PDK and measurements.
3. `qcsope data check {name}` checks formats and units and lists the real data still missing.
4. `qcsope data use {name}` switches everything at once; `qcsope data use standin` switches back.
"""


def init_pack(name: str, base: str | Path) -> Path:
    """建立資料包範本 / create a pack template.

    Raises:
        HardwareError: HW-E010 名稱不合法或資料夾已存在 / invalid name, or the folder exists.
    """
    if not name.replace("_", "").replace("-", "").isalnum() or not name.isascii():
        raise HardwareError(
            "HW-E010",
            f"資料包名稱 {name!r} 只能含英數字、'-' 與 '_'",
            f"pack name {name!r} may only hold letters, digits, '-' and '_'",
        )
    root = Path(base) / name
    if root.exists():
        raise HardwareError("HW-E010", f"{root} 已存在", f"{root} already exists")
    (root / "parts").mkdir(parents=True)
    (root / "templates").mkdir()
    (root / PACK_FILE).write_text(_PACK_TEMPLATE.format(name=name), encoding="utf-8")
    (root / "README.md").write_text(_README.format(name=name), encoding="utf-8")
    profiles = builtin_profiles()
    for t in profiles.types():
        (root / "templates" / f"{t}.part.yaml.txt").write_text(
            part_template(profiles.latest(t)), encoding="utf-8"
        )
    demo = Path(__file__).parent / "datapacks" / "standin" / "pdk" / "demo_sin.pdk.yaml"
    (root / "templates" / "foundry.pdk.yaml.txt").write_text(demo.read_text("utf-8"), encoding="utf-8")
    return root
