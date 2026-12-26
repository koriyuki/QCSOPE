"""整機 3D 組裝：由 QHDL、零件外型與晶片版圖排出整台機器，並嚴格檢查裝得起來（spec §12.6）。

3D assembly of the whole machine from the QHDL, the part shapes and the chip layout, with strict checks
that it can physically be put together (spec §12.6).

座標 / coordinates: 公尺；x 向右、y 向後、z 向上；機架正面朝 −y。位置是底面中心。
Metres; x right, y to the back, z up; rack fronts face −y. A position is the centre of a body's base.

規則（使用者決定）/ rules (decided by the user):

* 只有自動擺放的物件與光纖走線可以自動調整，且每次調整都記在 ``log``；使用者固定的位置互相重疊、光纖太短、
  零件放不進容器，一律回報 HW-E007，不強行組裝也不默默修正。
  Only automatically placed bodies and fibre routes may be adjusted, and every adjustment is logged.
  Overlapping fixed positions, fibres that are too short and parts that do not fit are reported as HW-E007;
  nothing is forced together or silently fixed.
* 貼合（重疊 ≤ 0.1 mm）與「零件在容器內」不是碰撞，但零件必須完全在容器的可用空間內。
  Mated faces (overlap ≤ 0.1 mm) and parts inside a container are not collisions, but a part must lie fully
  inside the container's usable cavity.
"""

from __future__ import annotations

import copy
import itertools
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml

from qcsope.errors import HardwareError, QHDLUnitError, choices
from qcsope.hardware import Device
from qcsope.hardware.binding import ORIGIN_REAL, ORIGIN_STAND_IN, bound_parts
from qcsope.hardware.diagnostics import Diagnostic
from qcsope.hardware.registry import get_spec
from qcsope.hardware.yamlio import load_file
from qcsope.integration.catalog import PartDefinition
from qcsope.integration.datapack import (
    DataPack,
    DeviceEntry,
    active_pack,
    device_entry,
    device_pdk,
    open_pack,
)
from qcsope.integration.layout_io import LayoutGraph, LayoutIO
from qcsope.integration.mechanical import (
    CadModel,
    Cavity,
    MechanicalSpec,
    Vec3,
    cavity_flaw,
    load_cad,
    parse_mechanical,
    parse_vector,
)
from qcsope.integration.profiles import as_mapping
from qcsope.units import parse_quantity

__all__ = ["Assembly", "Body", "Conflict", "Link", "assemble", "check_assembly_file"]

#: 貼合面的容差 / tolerance for mated faces
CONTACT_M = 1e-4
_U = 0.04445  # 1U
#: 光學桌上通光面朝 −y、要轉向光束的外型 / table shapes whose aperture faces −y and is turned to the beam
_FACING = ("waveplate", "rotation_stage", "fiber_coupler")
_BEAM = 0.087  # 光學桌上的光束高度 / beam height above the table
_TRAY = 0.18  # 走線架高出機架的高度 / cable tray height above the racks


@dataclass(frozen=True)
class Body:
    """組裝中的一個物件 / one body of the assembly.

    Attributes:
        kind: ``rack``、``unit``、``system``（自帶冷凍機等的落地設備）、``cryostat``、``element``（容器內的
            元件）、``chip``、``table``、``optic`` 或 ``support``（不參與模擬）/ ``support``: not simulated.
        components: 對應的 QHDL 元件 / the QHDL components it holds.
        data_origin: 規格資料來源；``shape_origin``：外型來源（``real``／``stand_in``）/ where the specs and
            the shape come from.
        fixed: 位置由使用者指定 / the user fixed its position.
    """

    id: str
    kind: str
    label: str
    size: Vec3
    position: Vec3
    shape: str = "box"
    yaw_deg: float = 0.0
    parent: str | None = None
    components: tuple[str, ...] = ()
    part: str = ""
    data_origin: str = ""
    shape_origin: str = ORIGIN_STAND_IN
    fixed: bool = False
    cavity: Cavity | None = None
    anchors: Mapping[str, Vec3] = field(default_factory=dict)
    model: str | None = None

    def world(self, p: Vec3) -> Vec3:
        """物件座標 → 世界座標 / body coordinates → world coordinates."""
        c, s = math.cos(math.radians(self.yaw_deg)), math.sin(math.radians(self.yaw_deg))
        x, y, z = self.position
        return (x + c * p[0] - s * p[1], y + s * p[0] + c * p[1], z + p[2])

    def corners(self) -> list[tuple[float, float]]:
        w, d = self.size[0] / 2, self.size[1] / 2
        pts = [self.world((x, y, 0.0)) for x, y in ((-w, -d), (w, -d), (w, d), (-w, d))]
        return [(p[0], p[1]) for p in pts]


@dataclass(frozen=True)
class Link:
    """光纖、電纜、氦氣管或自由空間光束 / a fibre, cable, helium hose or free-space beam.

    Attributes:
        allowed_m: QHDL 寫明的長度；沒寫為 None / the length stated in the QHDL, or None.
    """

    kind: str
    source: str
    target: str
    points: tuple[Vec3, ...]
    label: str = ""
    allowed_m: float | None = None

    @property
    def length_m(self) -> float:
        return math.fsum(math.dist(a, b) for a, b in itertools.pairwise(self.points))


@dataclass(frozen=True)
class Conflict:
    """一項裝不起來的地方 / one thing that cannot be assembled.

    Attributes:
        kind: ``overlap``、``outside``、``fiber_short``、``no_space`` 或 ``cad``。
        amount_mm: 重疊、超出或缺少的長度（mm）/ overlap, excess or shortage in mm.
    """

    kind: str
    bodies: tuple[str, ...]
    amount_mm: float
    message_zh: str
    message_en: str
    hint_zh: str = ""
    hint_en: str = ""

    def diagnostic(self) -> Diagnostic:
        return Diagnostic(
            "HW-E007", self.message_zh, self.message_en, " ↔ ".join(self.bodies), self.hint_zh, self.hint_en
        )


@dataclass(frozen=True)
class Assembly:
    """整台機器 / the whole machine."""

    device_id: str
    bodies: tuple[Body, ...]
    links: tuple[Link, ...]
    conflicts: tuple[Conflict, ...]
    log: tuple[str, ...]
    chip: LayoutGraph | None = None
    models: Mapping[str, CadModel] = field(default_factory=dict)

    @property
    def valid(self) -> bool:
        """是否裝得起來 / whether it can be assembled."""
        return not self.conflicts

    def body(self, body_id: str) -> Body:
        """Raises: KeyError."""
        for b in self.bodies:
            if b.id == body_id:
                return b
        raise KeyError(body_id)

    def to_json(self) -> dict[str, Any]:
        """3D 畫面用的文件（長度為公尺）/ the document for the 3D view (metres)."""
        bad = {b for c in self.conflicts for b in c.bodies}

        def rnd(v: Sequence[float]) -> list[float]:
            return [round(x, 5) for x in v]

        return {
            "schema": "qcsope.assembly/0.1",
            "device": self.device_id,
            "valid": self.valid,
            "stand_in": any(b.shape_origin != ORIGIN_REAL for b in self.bodies),
            "bodies": [
                {
                    "id": b.id,
                    "kind": b.kind,
                    "label": b.label,
                    "shape": b.shape,
                    "size": rnd(b.size),
                    "position": rnd(b.position),
                    "yaw_deg": b.yaw_deg,
                    "parent": b.parent,
                    "components": list(b.components),
                    "part": b.part,
                    "data_origin": b.data_origin,
                    "shape_origin": b.shape_origin,
                    "fixed": b.fixed,
                    "cavity": None
                    if b.cavity is None
                    else {"size": rnd(b.cavity.size), "base": b.cavity.base_m, "cylinder": b.cavity.cylinder},
                    "model": b.model,
                    "conflict": b.id in bad,
                }
                for b in self.bodies
            ],
            "links": [
                {
                    "kind": ln.kind,
                    "from": ln.source,
                    "to": ln.target,
                    "label": ln.label,
                    "points": [rnd(p) for p in ln.points],
                    "length_m": round(ln.length_m, 4),
                    "allowed_m": ln.allowed_m,
                }
                for ln in self.links
            ],
            "chip": None if self.chip is None else _chip_json(self.chip),
            "models": {
                sha: {"up": m.up, "lo": rnd(m.lo), "hi": rnd(m.hi)} for sha, m in sorted(self.models.items())
            },
            "conflicts": [
                {
                    "kind": c.kind,
                    "code": "HW-E007",
                    "bodies": list(c.bodies),
                    "amount_mm": round(c.amount_mm, 3),
                    "message_zh": c.message_zh,
                    "message_en": c.message_en,
                    "hint_zh": c.hint_zh,
                    "hint_en": c.hint_en,
                }
                for c in self.conflicts
            ],
            "log": list(self.log),
        }

    def raise_if_invalid(self) -> None:
        """嚴格模式：有任何衝突就拋出 HW-E007 / strict mode: raise HW-E007 on any conflict."""
        if self.conflicts:
            c = self.conflicts[0]
            more = len(self.conflicts) - 1
            raise HardwareError(
                "HW-E007",
                f"機器裝不起來：{c.message_zh}" + (f"（另有 {more} 項）" if more else ""),
                f"the machine cannot be assembled: {c.message_en}" + (f" (and {more} more)" if more else ""),
                c.hint_zh,
                c.hint_en,
            )


def _chip_json(g: LayoutGraph) -> dict[str, Any]:
    """晶片圖形（µm）/ the drawing of the chip (µm)."""

    def path(p: Any) -> list[list[float]]:
        return [[round(x, 2), round(y, 2)] for x, y in p.points]

    comps = [g.components[k] for k in sorted(g.components)]
    return {
        "size_um": [round(v, 2) for v in g.size_um],
        "waveguides": [path(p) for c in comps for p in c.paths] + [path(p) for p in g.routes],
        "heaters": [[round(v, 2) for v in r] for c in comps for r in c.heaters],
        "electrodes": [[round(v, 2) for v in r] for c in comps for r in c.electrodes],
        "facets": {k: [round(v, 2) for v in p] for k, p in sorted(g.facets.items())},
        "components": {c.id: [[round(x, 2), round(y, 2)] for x, y in c.ports.values()] for c in comps},
    }


# ---------------------------------------------------------------------------- settings
def _merge(base: Mapping[str, Any], own: Mapping[str, Any], where: str) -> dict[str, Any]:
    """只換掉寫出來的鍵；一個數量（含 ``value``）與清單視為整體 / replace only the keys that are given; a
    quantity (with ``value``) and a list count as one piece."""
    out = dict(base)
    for k, v in own.items():
        old = base.get(k)
        if not isinstance(old, Mapping) or "value" in old:
            out[k] = copy.deepcopy(v)
            continue
        new = as_mapping(v, f"{where}{k}", "HW-E007")
        extra = sorted(set(new) - set(old))
        if extra:
            raise HardwareError(
                "HW-E007",
                f"{where}{k} 含未知鍵 {extra}（可用：{sorted(old)}）",
                f"{where}{k}: unknown keys {extra} (known: {sorted(old)})",
                f"改正拼字或移除 {', '.join(extra)}；只寫要改的欄位，其他沿用內建值",
                f"correct the spelling or remove {', '.join(extra)}; state only what you change, the rest "
                "keeps its built-in value",
            )
        out[k] = _merge(old, new, f"{where}{k}.")
    return out


def _settings(pack: DataPack, entry: DeviceEntry) -> dict[str, Any]:
    """內建的組裝設定，加上資料包自己的（只需寫要改的鍵），並檢查結果
    The built-in settings overlaid with the pack's own, which only need the keys they change; checked.

    Raises:
        HardwareError: HW-E006／E007，組裝檔讀不出來、有未知的鍵或不合法的值 / the assembly file cannot be
            read, holds unknown keys or values that make no sense.
    """
    base = Path(str(files("qcsope.integration") / "datapacks" / "standin" / "assembly" / "machine.yaml"))
    out: dict[str, Any] = load_file(base)
    out["_origin"] = dict.fromkeys(out, ORIGIN_STAND_IN)
    rel = entry.assembly or pack.doc.get("assembly")
    if not rel:
        return out
    p = pack.path(str(rel))
    try:
        doc = load_file(p)
    except (OSError, yaml.YAMLError) as exc:
        raise HardwareError(
            "HW-E007",
            f"{p.name}：組裝檔無法讀取（{exc}）",
            f"{p.name}: cannot read the assembly file ({exc})",
            "確認 datapack.yaml 中 assembly 的路徑，以及檔案是合法的 YAML",
            "check the assembly path in datapack.yaml and that the file is valid YAML",
        ) from exc
    doc = as_mapping(doc, p.name, "HW-E007")
    extra = sorted(set(doc) - ({*out, "fixed", "layout"} - {"_origin"}))
    if extra:
        raise HardwareError(
            "HW-E007",
            f"{p.name}：組裝檔含未知鍵 {extra}",
            f"{p.name}: unknown assembly keys {extra}",
            f"可用的鍵：{choices({*out, 'fixed', 'layout'} - {'_origin'}, extra[0], 20)}",
            f"available keys: {choices({*out, 'fixed', 'layout'} - {'_origin'}, extra[0], 20)}",
        )
    origin = dict(out.pop("_origin"))
    for k, v in doc.items():
        # 只改了其他鍵、尺寸仍是替代值時，外型仍標為替代 / a block whose size is still the stand-in one stays
        # labelled as stand-in
        if not (isinstance(out.get(k), Mapping) and "size" in out[k] and "size" not in (v or {})):
            origin[k] = pack.origin
    out = _merge(out, doc, f"{p.name}: ")
    _check_settings(out, f"{p.name}: ")
    out["_origin"] = origin
    if out.get("layout"):
        pack.path(str(out["layout"]))
    return out


def check_assembly_file(pack: DataPack, rel: str) -> None:
    """檢查資料包的組裝檔 / check a pack's assembly file. Raises: HardwareError (HW-E006, HW-E007, HW-E010)."""
    _settings(pack, DeviceEntry(assembly=rel))


def _mm(size: Vec3) -> str:
    return " × ".join(f"{x * 1e3:g}" for x in size)


def _bad(where: str, zh: str, en: str, hint_zh: str, hint_en: str) -> HardwareError:
    return HardwareError("HW-E007", f"{where} {zh}", f"{where} {en}", hint_zh, hint_en)


_SUPPORT_KEYS = frozenset({"id", "label", "mount", "size", "shape", "per", "every", "link"})


def _check_settings(cfg: Mapping[str, Any], where: str) -> None:
    """檢查合併後的組裝設定 / check the merged settings."""
    for key in ("rack", "table", "chip_package", "shelf"):
        if min(parse_vector(cfg[key]["size"], f"{where}{key}.size")) <= 0:
            raise _bad(
                f"{where}{key}.size",
                "必須大於 0",
                "must be positive",
                "給三邊的外尺寸，例如 {value: [600, 800, 2000], unit: mm}",
                "give the three outer dimensions, e.g. {value: [600, 800, 2000], unit: mm}",
            )
    usable = parse_vector(cfg["rack"]["usable"], f"{where}rack.usable")
    size = parse_vector(cfg["rack"]["size"], f"{where}rack.size")
    if min(usable) <= 0 or any(u > s + CONTACT_M for u, s in zip(usable, size, strict=True)):
        raise _bad(
            f"{where}rack.usable",
            "必須大於 0 且不大於 size",
            "must be positive and fit inside size",
            f"size 為 {_mm(size)}、usable 為 {_mm(usable)} mm；usable 是扣掉門板與支柱後的內部空間",
            f"size is {_mm(size)} and usable {_mm(usable)} mm; usable is the room inside, without doors "
            "and posts",
        )
    _whole(cfg["rack"]["units"], f"{where}rack.units")
    for key in ("chip_package", "shelf"):
        room = _cavity(cfg[key]["cavity"], f"{where}{key}.cavity")
        flaw = cavity_flaw(room, parse_vector(cfg[key]["size"], f"{where}{key}.size"))
        if flaw is not None:
            raise _bad(
                f"{where}{key}",
                *flaw,
                hint_zh=f"改正 {key}.cavity（內部可用空間）或加大 {key}.size（外尺寸）",
                hint_en=(
                    f"correct {key}.cavity (the usable room inside) or enlarge {key}.size (the outer "
                    "dimensions)"
                ),
            )
    for name, raw in (
        ("table.margin", cfg["table"]["margin"]),
        ("chip_package.carrier_margin", cfg["chip_package"]["carrier_margin"]),
        ("gap", cfg["gap"]),
        ("fiber_slack", cfg["fiber_slack"]),
    ):
        try:
            low = _len(raw) < 0
        except QHDLUnitError as exc:
            raise _bad(
                f"{where}{name}",
                f"：{exc.message_zh}",
                f"- {exc.message_en}",
                "寫成長度，例如 {value: 20, unit: mm}",
                "write a length, e.g. {value: 20, unit: mm}",
            ) from exc
        if low:
            raise _bad(
                f"{where}{name}",
                "不可為負",
                "must not be negative",
                "給 0 或正的長度；它是零件之間的距離或預留量",
                "give zero or a positive length: it is a distance or an allowance",
            )
    support = cfg.get("support") or []
    if not isinstance(support, list):
        raise _bad(
            f"{where}support",
            "必須是清單",
            "must be a list",
            "每項以 - 開頭，例如 - {id: pump, mount: floor, size: {value: [400, 400, 500], unit: mm}}",
            "start every item with -, e.g. - {id: pump, mount: floor, size: {value: [400, 400, 500], "
            "unit: mm}}",
        )
    seen: set[str] = set()
    for i, raw in enumerate(support, 1):
        s = as_mapping(raw, f"{where}support[{i}]", "HW-E007")
        name = f"{where}support[{s.get('id') or i}]"
        extra = sorted(set(s) - _SUPPORT_KEYS)
        if extra or not s.get("id") or str(s["id"]) in seen:
            raise _bad(
                name,
                f"需要不重複的 id；未知鍵 {extra}",
                f"needs a unique id; unknown keys {extra}",
                f"給每個設備不同的 id；可用的鍵：{', '.join(sorted(_SUPPORT_KEYS))}",
                f"give every unit an id of its own; available keys: {', '.join(sorted(_SUPPORT_KEYS))}",
            )
        seen.add(str(s["id"]))
        if min(parse_vector(s.get("size"), f"{name}.size")) <= 0:
            raise _bad(
                f"{name}.size",
                "必須大於 0",
                "must be positive",
                "給設備三邊的外尺寸，例如 {value: [400, 400, 500], unit: mm}",
                "give the three outer dimensions of the unit, e.g. {value: [400, 400, 500], unit: mm}",
            )
        if s.get("mount") not in ("rack", "floor"):
            raise _bad(
                f"{name}.mount",
                "必須是 rack 或 floor",
                "must be rack or floor",
                f"目前為 {s.get('mount')!r}；裝在機架裡寫 rack，放在地上寫 floor",
                f"got {s.get('mount')!r}; write rack for a rack unit and floor for one that stands on the "
                "floor",
            )
        per = s.get("per", "machine")
        if per not in ("machine", "chip", "cryostat", "rack") and not (
            isinstance(per, list) and per and all(get_spec(str(t)) is not None for t in per)
        ):
            raise _bad(
                f"{name}.per",
                f"必須是 machine、chip、cryostat、rack 或元件型別的清單，得到 {per!r}",
                f"must be machine, chip, cryostat, rack or a list of component types, got {per!r}",
                "每台機器一個寫 machine；每個元件一個則寫型別清單，例如 per: [snspd]",
                "write machine for one per machine, or a list of types for one per component, e.g. per: "
                "[snspd]",
            )
        _whole(s.get("every", 1), f"{name}.every")
    for bid, raw in as_mapping(cfg.get("fixed"), f"{where}fixed", "HW-E007").items():
        name = f"{where}fixed.{bid}"
        f = as_mapping(raw, name, "HW-E007")
        if "position" in f and set(f) <= {"position", "yaw"}:
            parse_vector(f["position"], f"{name}.position")
            yaw = f.get("yaw", 0.0)
            if isinstance(yaw, bool) or not isinstance(yaw, int | float) or not math.isfinite(yaw):
                raise _bad(
                    f"{name}.yaw",
                    f"必須是角度（度），得到 {yaw!r}",
                    f"must be an angle in degrees, got {yaw!r}",
                    "寫成不加單位的數字，例如 yaw: 90",
                    "write a number without unit, e.g. yaw: 90",
                )
        elif set(f) == {"rack", "u"}:
            _whole(f["rack"], f"{name}.rack")
            _whole(f["u"], f"{name}.u")
        else:
            raise _bad(
                name,
                f"必須是 {{position, yaw}} 或 {{rack, u}}，得到 {sorted(f)}",
                f"must be {{position, yaw}} or {{rack, u}}, got {sorted(f)}",
                "地面設備寫 {position: {value: [1, 0, 0], unit: m}, yaw: 90}，機架設備寫 {rack: 1, u: 10}",
                "write {position: {value: [1, 0, 0], unit: m}, yaw: 90} for the floor, or {rack: 1, u: "
                "10} for a rack unit",
            )
    if cfg.get("layout") is not None and not isinstance(cfg["layout"], str):
        raise _bad(
            f"{where}layout",
            "必須是 GDS 檔的路徑",
            "must be the path of a GDS file",
            "寫成資料包內的檔名，例如 layout: chip.gds；沒有版圖時移除 layout",
            "write a file name inside the pack, e.g. layout: chip.gds, or remove layout when there is none",
        )


def _whole(v: Any, where: str) -> None:
    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
        raise _bad(
            where,
            f"必須是 1 以上的整數，得到 {v!r}",
            f"must be an integer of at least 1, got {v!r}",
            "編號與數量都由 1 起算，例如 1",
            "numbers and counts start at 1, e.g. 1",
        )


def _len(raw: Any) -> float:
    return parse_quantity(raw, "length")


def _cavity(raw: Mapping[str, Any], where: str) -> Cavity:
    room = parse_vector(raw, where)
    try:
        return Cavity(room, _len({"value": raw.get("base", 0), "unit": raw["unit"]}))
    except QHDLUnitError as exc:
        raise _bad(
            f"{where}.base",
            f"：{exc.message_zh}",
            f"- {exc.message_en}",
            "base 與 cavity 使用同一個 unit，寫成單一數字，例如 base: 5",
            "base shares the unit of the cavity: write one number, e.g. base: 5",
        ) from exc


# ---------------------------------------------------------------------------- geometry
def _overlap(a: Body, b: Body) -> float:
    """兩個物件的重疊深度（m；≤ 0 表示沒有重疊）/ penetration depth of two bodies (≤ 0: apart).

    以分離軸定理處理繞 z 軸旋轉的方塊 / separating-axis test for boxes rotated about z.
    """
    dz = min(a.position[2] + a.size[2], b.position[2] + b.size[2]) - max(a.position[2], b.position[2])
    if dz <= 0:
        return dz
    ca, cb = a.corners(), b.corners()
    depth = dz
    for yaw in (a.yaw_deg, a.yaw_deg + 90, b.yaw_deg, b.yaw_deg + 90):
        ux, uy = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
        pa = [x * ux + y * uy for x, y in ca]
        pb = [x * ux + y * uy for x, y in cb]
        depth = min(depth, min(max(pa) - min(pb), max(pb) - min(pa)))
        if depth <= 0:
            return depth
    return depth


def _excess(child: Body, parent: Body) -> float:
    """子物件超出容器可用空間的長度（m；≤ 0 表示在內）/ how far a child sticks out of the cavity."""
    cav = parent.cavity
    if cav is None:
        return 0.0
    floor = parent.position[2] + cav.base_m
    out = max(floor - child.position[2], child.position[2] + child.size[2] - floor - cav.size[2])
    c, s = math.cos(math.radians(-parent.yaw_deg)), math.sin(math.radians(-parent.yaw_deg))
    for x, y in child.corners():
        dx, dy = x - parent.position[0], y - parent.position[1]
        u, v = c * dx - s * dy, s * dx + c * dy
        if cav.cylinder:
            out = max(out, math.hypot(u, v) - cav.size[0] / 2)
        else:
            out = max(out, abs(u) - cav.size[0] / 2, abs(v) - cav.size[1] / 2)
    return out


def _slots(item: Vec3, cav: Cavity, gap: float = 0.004) -> list[Vec3]:
    """可用空間底面上能放下的格位（由中心往外）/ grid slots on the cavity floor, centre first."""
    w, d = item[0] + gap, item[1] + gap
    if item[2] > cav.size[2] + CONTACT_M:
        return []
    nx, ny = int((cav.size[0] + gap) / w + 1e-9), int((cav.size[1] + gap) / d + 1e-9)
    out = []
    for i in range(nx):
        for j in range(ny):
            x, y = (i - (nx - 1) / 2) * w, (j - (ny - 1) / 2) * d
            far = math.hypot(abs(x) + item[0] / 2, abs(y) + item[1] / 2)
            if not cav.cylinder or far <= cav.size[0] / 2:
                out.append((x, y, cav.base_m))
    return sorted(out, key=lambda p: (round(math.hypot(p[0], p[1]), 6), p))


def _spread(item: Vec3, cav: Cavity, n: int) -> list[Vec3]:
    """放得下 ``n`` 個時盡量拉開間距 / the widest spacing that still holds ``n`` items."""
    for gap in (0.04, 0.03, 0.02, 0.01):
        slots = _slots(item, cav, gap)
        if len(slots) >= n:
            return slots
    return _slots(item, cav)


# ---------------------------------------------------------------------------- the assembler
@dataclass(frozen=True)
class _Shape:
    spec: MechanicalSpec
    part: PartDefinition
    origin: str
    model: str | None


class _Builder:
    """逐步排出整台機器 / builds the machine step by step."""

    def __init__(self, device: Device, pack: DataPack, prefer: Mapping[str, float] | None = None) -> None:
        self.prefer = dict(prefer or {})  # 機架設備 → 希望的高度（m）/ rack unit → preferred height
        self.dev, self.pack = device, pack
        self.entry = device_entry(pack, device.id)
        self.cfg = _settings(pack, self.entry)
        self.records = bound_parts(device.raw)
        self.bodies: dict[str, Body] = {}
        self.links: list[Link] = []
        self.conflicts: list[Conflict] = []
        self.log: list[str] = []
        self.models: dict[str, CadModel] = {}
        self.host: dict[str, str] = {}  # 元件 → 所在的物件 / component → the body that holds it
        self.gap = _len(self.cfg["gap"])
        self.fixed: Mapping[str, Mapping[str, Any]] = self.cfg.get("fixed") or {}
        self._shape_cache: dict[tuple[str, str], _Shape] = {}
        self._not_real: dict[str, None] = {}  # 用到的替代外型 / the stand-in shapes in use
        self._cryo_ids: list[str] = []
        self._n_racks = 0

    # -- shapes ----------------------------------------------------------------------------------
    def shape(self, cid: str) -> _Shape:
        """元件的外型：綁定的零件 ≻ 資料包的型別外型 ≻ 內建替代外型 / bound part ≻ the pack's shape for the
        type ≻ the built-in stand-in shape."""
        ctype = self.dev.components[cid].type
        ref = str(self.records.get(cid, {}).get("part", ""))
        key = (ctype, ref)
        if key not in self._shape_cache:
            self._shape_cache[key] = self._find_shape(ctype, ref)
        return self._shape_cache[key]

    def _find_shape(self, ctype: str, ref: str) -> _Shape:
        cat = self.pack.catalog
        bound = cat.parts.get(ref)
        standin = open_pack("standin").shape_part(ctype)
        for part in (bound, self.pack.shape_part(ctype), standin):
            if part is None or not part.mechanical:
                continue
            if bound is not None and bound.origin == ORIGIN_REAL and part is not bound:
                self.log.append(
                    f"{bound.ref} 沒有 mechanical 資料，外型改用 {part.ref} / has no mechanical data; shape "
                    f"taken from {part.ref}"
                )
            spec = parse_mechanical(part.mechanical, f"{Path(part.source).name}: mechanical")
            if part.origin != ORIGIN_REAL and spec.mounts != (
                "chip",
            ):  # 晶片上的由版圖決定 / from the layout
                real = bound is not None and bound.origin == ORIGIN_REAL
                self._not_real[bound.ref if bound is not None and real else f"type:{ctype}"] = None
            return _Shape(spec, bound or part, part.origin, self._model(part, spec))
        raise HardwareError(
            "HW-E007",
            f"型別 {ctype} 沒有外型資料",
            f"no mechanical shape for component type {ctype}",
            f"在資料包的 shapes: 為 {ctype} 指定一個有 mechanical 區塊的零件",
            f"name a part with a mechanical block for {ctype} under shapes: in the data pack",
        )

    def _block(self, key: str) -> str:
        """組裝檔某個區塊的來源 / the origin of a block of the assembly file."""
        origin = str(self.cfg["_origin"][key])
        if origin != ORIGIN_REAL:
            self._not_real[f"assembly.{key}"] = None
        return origin

    def _need_real(self) -> None:
        """不許退回替代資料時，列出所有沒有真實外型的項目（spec §12.6.7）/ when stand-in data are not allowed,
        list everything whose shape is not real (spec §12.6.7). Raises: HardwareError (HW-E010)."""
        if self.pack.strict and self._not_real:
            names = ", ".join(self._not_real)
            raise HardwareError(
                "HW-E010",
                f"{self.pack.name} → {self.dev.id}：{len(self._not_real)} 項沒有真實外型：{names}",
                f"{self.pack.name} → {self.dev.id}: {len(self._not_real)} items have no real shape: {names}",
                "在零件檔填 mechanical、在 assembly 檔填對應的區塊，或把 fallback 設為 stand_in",
                "add mechanical to the part files and the blocks to the assembly file, or set fallback: stand_in",
            )

    def _model(self, part: PartDefinition, spec: MechanicalSpec) -> str | None:
        if spec.model is None:
            return None
        root = open_pack("standin") if part.origin == ORIGIN_STAND_IN else self.pack
        try:
            cad = load_cad(root.path(spec.model), spec)
        except HardwareError as exc:
            self.conflicts.append(
                Conflict("cad", (part.ref,), 0.0, exc.message_zh, exc.message_en, exc.hint_zh, exc.hint_en)
            )
            return None
        self.models[cad.sha256] = cad
        return cad.sha256

    def _origin(self, cid: str) -> str:
        return str(self.records.get(cid, {}).get("origin", "literature"))

    # -- placing ---------------------------------------------------------------------------------
    def add(self, b: Body) -> Body:
        self.bodies[b.id] = b
        for c in b.components:
            self.host.setdefault(c, b.id)
        return b

    def _fixed_floor(self, b: Body) -> Body | None:
        f = self.fixed.get(b.id)
        if f is None or "position" not in f:
            return None
        p = parse_vector(f["position"], f"fixed.{b.id}.position")
        return replace(b, position=p, yaw_deg=float(f.get("yaw", 0.0)), fixed=True)

    def floor(self, b: Body, x: float, y: float, step: float) -> Body:
        """落地設備：固定位置照放；否則從 (x, y) 沿 ``step`` 方向找第一個不碰撞的位置 / a floor-standing
        body: at its fixed position, or at the first free place from (x, y) in the direction of ``step``."""
        pinned = self._fixed_floor(b)
        if pinned is not None:
            return self.add(pinned)
        here = replace(b, position=(x, y, 0.0))
        pad = self.gap - CONTACT_M
        others = [o for o in self._roots() if o.id != b.id]
        moved = 0
        while True:
            grown = replace(here, size=(b.size[0] + 2 * pad, b.size[1], b.size[2]))
            if all(_overlap(grown, o) <= CONTACT_M for o in others):
                break
            moved += 1
            if moved > 2000:
                raise HardwareError(
                    "HW-E007",
                    f"{b.id} 找不到空位",
                    f"no free floor space for {b.id}",
                    f"移除或移開附近以 fixed 固定的設備；{b.id} 需要 {_mm(b.size)} mm 的空間",
                    f"remove or move the fixed units near it; {b.id} needs {_mm(b.size)} mm of room",
                )
            here = replace(here, position=(here.position[0] + step, y, 0.0))
        return self.add(here)

    def _roots(self) -> list[Body]:
        return [b for b in self.bodies.values() if b.parent is None]

    # -- groups ----------------------------------------------------------------------------------
    def run(self) -> Assembly:
        dev = self.dev
        by_mount: dict[str, list[str]] = {}
        shapes = {c: self.shape(c) for c in dev.components}
        has_table = any(s.spec.mounts == ("table",) for s in shapes.values())
        for cid in sorted(dev.components):
            mounts = shapes[cid].spec.mounts
            m = (
                "table"
                if has_table and "table" in mounts
                else next((x for x in mounts if x != "table"), "table")
            )
            by_mount.setdefault(m, []).append(cid)
        pinned = [i for i in self.fixed if "position" in self.fixed[i]]
        cryo = self._cryostats(by_mount)
        chip = self._layout(by_mount.get("chip", []))
        rack_units = self._rack_units(by_mount, chip, cryo)
        systems = self._systems(
            [c for c in by_mount.get("floor", []) if c not in self.host and c not in cryo]
        )
        # 先放所有固定的，再放自動的 / every fixed body first, automatic ones around them
        standing = [
            *systems,
            *(k for k in cryo.values() if k.parent is None and k.kind == "cryostat"),
            *(b for b, _ in self._support_floor(cryo, chip is not None)),
            *([self._table_body()] if by_mount.get("table") else []),
        ]
        for b in standing:
            if b.id in pinned:
                self._fill(self.floor(b, 0.0, 0.0, 0.05))
        floor: list[tuple[Body, float, float, float]] = []
        x0, x1 = self._place_racks(rack_units)
        front = -parse_vector(self.cfg["rack"]["size"], "rack.size")[1] / 2 if rack_units else 0.0
        for s in systems:
            y = front + s.size[1] / 2
            floor.append((s, x0 - self.gap - s.size[0] / 2, y, -0.05))
        for k in cryo.values():
            if k.parent is None and k.kind == "cryostat":
                floor.append((k, x1 + self.gap + k.size[0] / 2, front + k.size[1] / 2, 0.05))
        for b, x, y, step in floor:
            if b.id not in self.bodies:
                self._fill(self.floor(b, x, y, step))
        for b, host in self._support_floor(cryo, chip is not None):
            if b.id in self.bodies:
                continue
            h = self.bodies.get(host or "")
            x, y = (h.position[0], h.position[1] + h.size[1] / 2 + 0.35 + b.size[1] / 2) if h else (0.0, 1.5)
            self.floor(b, x, y, 0.05)
        if by_mount.get("table"):
            self._table(by_mount["table"], x0, bool(rack_units))
        self._links(chip)
        self._check()
        unknown = sorted(set(self.fixed) - set(self.bodies))
        if unknown:
            self.conflicts.append(
                Conflict(
                    "no_space", tuple(unknown), 0.0,
                    f"fixed 指定了不存在的物件 {unknown}", f"fixed names unknown bodies {unknown}",
                    f"可用：{sorted(self.bodies)[:20]}", f"available: {sorted(self.bodies)[:20]}",
                )
            )  # fmt: skip
        self._unused_places()
        self._need_real()
        return Assembly(
            dev.id, tuple(self.bodies.values()), tuple(self.links), tuple(self.conflicts), tuple(self.log),
            chip, self.models,
        )  # fmt: skip

    def _unused_places(self) -> None:
        """固定位置沒有用到的，說明該怎麼寫 / report fixed places that could not be used, and what would work."""
        for bid in self.fixed:
            b = self.bodies.get(bid)
            if b is None or b.fixed:
                continue
            home = self.bodies.get(b.parent or "")
            if home is None:
                zh, en = "落地設備，請寫 position", "it stands on the floor: give a position"
            elif home.kind == "rack":
                zh = "機架內的設備，請寫 rack 與 u（每架一台的支援設備只能寫自己的機架）"
                en = "it is mounted in a rack: give rack and u (support equipment with per: rack stays in its own rack)"
            else:
                zh, en = (
                    f"在 {home.id} 內，位置由 {home.id} 決定",
                    f"it sits inside {home.id}, which decides its place",
                )
            self.conflicts.append(
                Conflict(
                    "no_space", (bid,), 0.0, f"fixed.{bid} 的位置無法使用：{zh}",
                    f"the place given in fixed.{bid} cannot be used: {en}",
                    "修正或刪除這一項", "correct or remove this entry",
                )
            )  # fmt: skip

    def _groups(self, ids: Sequence[str]) -> list[tuple[_Shape, list[str]]]:
        """同一種零件依 ``capacity`` 分台 / split the components of one part into units by ``capacity``."""
        by_part: dict[str, list[str]] = {}
        for c in ids:
            by_part.setdefault(self.shape(c).part.ref + "|" + self.dev.components[c].type, []).append(c)
        out: list[tuple[_Shape, list[str]]] = []
        for members in by_part.values():
            s = self.shape(members[0])
            n = s.spec.capacity
            out += [(s, members[i : i + n]) for i in range(0, len(members), n)]
        return out

    def _systems(self, ids: Sequence[str]) -> list[Body]:
        out = []
        for i, (s, members) in enumerate(self._groups(ids), 1):
            bid = members[0] if s.spec.capacity == 1 else f"system:{i}"
            out.append(self._body(bid, "system", s, members))
        return out

    def _body(self, bid: str, kind: str, s: _Shape, members: Sequence[str]) -> Body:
        return Body(
            bid, kind, s.part.description or s.part.ref, s.spec.size, (0.0, 0.0, 0.0), s.spec.shape,
            components=tuple(members), part=s.part.ref, data_origin=self._origin(members[0]) if members else "",
            shape_origin=s.origin, cavity=s.spec.cavity, anchors=s.spec.anchors, model=s.model,
        )  # fmt: skip

    def _cryostats(self, by_mount: Mapping[str, list[str]]) -> dict[str, Body]:
        """冷凍機：QHDL 宣告的冷台，加上容納所有低溫元件所需的其他台數 / the declared cryostat stages plus
        as many more units as the cold components need."""
        stages = [c for c in sorted(self.dev.components) if self.dev.components[c].type == "cryostat_stage"]
        cold = list(by_mount.get("cold", []))
        units: dict[str, Body] = {c: self._body(c, "cryostat", self.shape(c), [c]) for c in stages}
        if cold and not units:
            s = self._find_shape("cryostat_stage", "")
            units["cryostat:1"] = replace(
                self._body("cryostat:1", "cryostat", s, []), data_origin="literature"
            )
            self.log.append(
                "QHDL 沒有宣告冷凍機，由低溫元件推得 / no cryostat is declared; one is implied by the cold parts"
            )
        self._cold: dict[str, list[tuple[str, Vec3]]] = {}
        if not cold:
            return units
        first = next(iter(units))
        template = units[first]
        cap = (
            self.shape(first).spec.capacity
            if first in stages
            else self._find_shape("cryostat_stage", "").spec.capacity
        )
        left = cold
        queue = list(units)
        while left:
            if not queue:
                bid = f"cryostat:{len(units) + 1}"
                units[bid] = replace(template, id=bid, components=())
                queue = [bid]
            unit = units[queue.pop(0)]
            assert unit.cavity is not None or template.cavity is None
            if unit.cavity is None:
                self._no_space(left, unit, "冷凍機沒有 cavity 資料", "the cryostat states no cavity")
                break
            size = self.shape(left[0]).spec.size
            same = [c for c in left if self.shape(c).spec.size == size]
            slots = _spread(size, unit.cavity, min(len(same), cap))[:cap]
            if not slots:
                mm = " × ".join(f"{v * 1e3:g}" for v in size)
                self._no_space(
                    same,
                    unit,
                    f"{mm} mm 的元件放不進冷凍機的可用空間",
                    f"a {mm} mm part does not fit the cavity",
                )
                left = [c for c in left if c not in same]
                queue.insert(0, unit.id)
                continue
            take = same[: len(slots)]
            self._cold[unit.id] = list(zip(take, slots, strict=False))
            units[unit.id] = replace(unit, components=(*unit.components, *take))
            left = [c for c in left if c not in take]
        if len(units) > max(len(stages), 1):
            self.log.append(
                f"{len(cold)} 個低溫元件需要 {len(units)} 台冷凍機（每台最多 {cap} 個）/ {len(cold)} cold parts "
                f"need {len(units)} cryostats (at most {cap} each)"
            )
        return units

    def _no_space(self, ids: Sequence[str], host: Body, zh: str, en: str) -> None:
        self.conflicts.append(
            Conflict(
                "no_space", (host.id, *ids[:4]), 0.0,
                f"{host.id}：{zh}（{len(ids)} 個元件）", f"{host.id}: {en} ({len(ids)} components)",
                "換較大的容器，或減少元件", "use a larger container or fewer components",
            )
        )  # fmt: skip

    def _fill(self, host: Body) -> None:
        """把元件放進容器 / put the components into their container."""
        placed = self._cold.get(host.id)
        if placed is None and host.kind == "system" and host.cavity is not None and host.components:
            el = self.shape(host.components[0]).spec.element
            if el is None:
                return
            slots = _spread(el, host.cavity, len(host.components))
            if len(slots) < len(host.components):
                self._no_space(host.components, host, "內部空間不足", "not enough room inside")
            placed = list(zip(host.components, slots, strict=False))
        for cid, slot in placed or ():
            s = self.shape(cid)
            size = s.spec.element or s.spec.size
            self.add(
                Body(
                    cid, "element", s.part.description or s.part.ref, size, host.world(slot),
                    "qd_chip" if host.kind == "system" else s.spec.shape, host.yaw_deg, host.id, (cid,), s.part.ref,
                    self._origin(cid), s.origin, model=s.model if host.kind == "cryostat" else None,
                )
            )  # fmt: skip

    # -- chip ------------------------------------------------------------------------------------
    def _layout(self, ids: Sequence[str]) -> LayoutGraph | None:
        if not ids:
            return None
        pdk = device_pdk(self.pack, self.dev.id)
        rel = self.cfg.get("layout")
        if rel:
            g = LayoutIO().import_gds(self.pack.path(str(rel)), pdk)
            self.log.append(f"晶片幾何取自 {rel} / chip geometry from {rel}")
            missing = sorted(set(ids) - set(g.components))
            if missing:
                self.conflicts.append(
                    Conflict(
                        "no_space", tuple(missing[:6]), 0.0, f"{rel} 沒有元件 {missing[:6]}",
                        f"{rel} lacks components {missing[:6]}", "執行 qcsope layout check", "run qcsope layout check",
                    )
                )  # fmt: skip
            return g
        self.log.append(
            "晶片版圖由 QHDL 自動產生，不是晶圓廠的版圖 / the chip layout is generated from the QHDL, not a tape-out"
        )
        return LayoutIO().draw(self.dev, pdk)

    # -- racks -----------------------------------------------------------------------------------
    def _rack_units(
        self, by_mount: Mapping[str, list[str]], chip: LayoutGraph | None, cryo: Mapping[str, Body]
    ) -> list[tuple[Body, list[Body]]]:
        """要放進機架的設備與其內容物（由下往上的順序）/ rack units with their contents, bottom to top."""
        out: list[tuple[int, Body, list[Body]]] = []
        order = {"server": 1, "laser": 2, "driver": 3, "instrument": 4, "fpga": 5, "tagger": 6, "switch": 8}
        for s, members in self._groups(by_mount.get("rack", [])):
            b = self._body(members[0], "unit", s, members)
            out.append((order.get(b.shape, 4), b, []))
        out += [(7, b, inner) for b, inner in self._shelves(by_mount.get("shelf", []))]
        if chip is not None:
            out.append((6, *self._chip_drawer(by_mount["chip"], chip)))
        for b, prio in self._support_units(cryo, chip is not None):
            out.append((prio if prio else order.get(b.shape, 4), b, []))
        return [(b, inner) for _, b, inner in sorted(out, key=lambda t: t[0])]

    def _shelves(self, ids: Sequence[str]) -> list[tuple[Body, list[Body]]]:
        cfg = self.cfg["shelf"]
        size, cav = parse_vector(cfg["size"], "shelf.size"), _cavity(cfg["cavity"], "shelf.cavity")
        out: list[tuple[Body, list[Body]]] = []
        left = list(ids)
        while left:
            s = self.shape(left[0])
            slots = _slots(s.spec.size, cav)
            bid = f"shelf:{len(out) + 1}"
            shelf = Body(
                bid, "unit", "光纖延遲線層架 / fibre delay shelf", size, (0.0, 0.0, 0.0), "shelf", cavity=cav,
                shape_origin=self._block("shelf"),
            )  # fmt: skip
            if not slots:
                self._no_space([left[0]], shelf, "線圈放不進層架", "the spool does not fit the shelf")
                left = left[1:]
                continue
            take = [c for c in left if self.shape(c).spec.size == s.spec.size][: len(slots)]
            inner = [
                replace(self._body(c, "element", self.shape(c), [c]), parent=bid, position=p)
                for c, p in zip(take, slots, strict=False)
            ]
            out.append((replace(shelf, components=tuple(take)), inner))
            left = [c for c in left if c not in take]
        return out

    def _chip_drawer(self, ids: Sequence[str], chip: LayoutGraph) -> tuple[Body, list[Body]]:
        cfg = self.cfg["chip_package"]
        cav = _cavity(cfg["cavity"], "chip_package.cavity")
        margin = _len(cfg["carrier_margin"])
        w, d = chip.size_um[0] * 1e-6, chip.size_um[1] * 1e-6
        drawer = Body(
            "chip_drawer", "unit", "光子晶片模組 / photonic chip module",
            parse_vector(cfg["size"], "chip_package.size"), (0.0, 0.0, 0.0), "chip_drawer",
            components=tuple(ids), cavity=cav, shape_origin=self._block("chip_package"),
        )  # fmt: skip
        carrier = Body(
            "chip_carrier", "element", "溫控載板 / temperature-controlled carrier",
            (w + 2 * margin, d + 2 * margin, 0.012), (0.0, 0.0, cav.base_m), "carrier", parent="chip_drawer",
        )  # fmt: skip
        die = Body(
            "chip", "chip", "光子晶片 / photonic chip", (w, d, 0.0007), (0.0, 0.0, cav.base_m + 0.012), "die",
            parent="chip_drawer", components=tuple(ids), data_origin=self._origin(ids[0]),
        )  # fmt: skip
        return drawer, [carrier, die]

    def _support_count(self, s: Mapping[str, Any], cryo: Mapping[str, Body], chip: bool) -> int:
        per = s.get("per", "machine")
        if isinstance(per, list):
            n = sum(c.type in per for c in self.dev.components.values())
            return math.ceil(n / int(s.get("every", 1)))
        if per == "cryostat":
            return sum(b.kind == "cryostat" for b in cryo.values())
        return int(chip) if per == "chip" else 1

    def _support(self, mount: str) -> list[Mapping[str, Any]]:
        return [s for s in self.cfg.get("support") or [] if s.get("mount") == mount]

    def _support_body(self, s: Mapping[str, Any], k: int) -> Body:
        return Body(
            f"support:{s['id']}:{k}", "support", str(s.get("label", s["id"])),
            parse_vector(s["size"], f"support.{s['id']}.size"), (0.0, 0.0, 0.0), str(s.get("shape", "instrument")),
            shape_origin=self._block("support"),
        )  # fmt: skip

    def _support_units(self, cryo: Mapping[str, Body], chip: bool) -> list[tuple[Body, int]]:
        self._cryo_ids = [b.id for b in cryo.values() if b.kind == "cryostat"]
        return [
            (self._support_body(s, k), 0)
            for s in self._support("rack")
            if s.get("per") != "rack"
            for k in range(1, self._support_count(s, cryo, chip) + 1)
        ]

    def _place_racks(self, units: list[tuple[Body, list[Body]]]) -> tuple[float, float]:
        """依序裝入機架；回傳整排機架左右端的 x / fill the racks; returns the x of both ends of the row."""
        if not units:
            return 0.0, 0.0
        cfg = self.cfg["rack"]
        size, usable = parse_vector(cfg["size"], "rack.size"), parse_vector(cfg["usable"], "rack.usable")
        n_u = cfg["units"]
        cav = Cavity(usable, (size[2] - usable[2]) / 2)
        per_rack = [self._support_body(s, 0) for s in self._support("rack") if s.get("per") == "rack"]
        taken: list[list[bool]] = []
        placed: list[tuple[int, int, Body, list[Body]]] = []  # (機架, 起始 U, 設備, 內容物)

        def height(b: Body) -> int:
            return math.ceil(b.size[2] / _U - 1e-6)

        def place(b: Body) -> tuple[int, int] | None:
            """使用者指定的 (機架, 起始 U) / the (rack, first unit) the user fixed."""
            f = self.fixed.get(b.id) or {}
            return (f["rack"] - 1, f["u"] - 1) if "rack" in f else None

        fixed = [(*at, b, inner) for b, inner in units if (at := place(b)) is not None]

        def new_rack() -> None:
            taken.append([False] * n_u)
            r = len(taken) - 1
            own = [replace(b, id=f"{b.id[:-1]}{r + 1}") for b in per_rack]
            pins = [(u, b, inner) for i, u, b, inner in fixed if i == r]
            pins += [(pin[1], b, []) for b in own if (pin := place(b)) and pin[0] == r]
            for u, b, inner in pins:  # 重疊由 _check 回報 / overlaps: see _check
                placed.append((r, u, replace(b, fixed=True), inner))
                for i in range(u, min(u + height(b), n_u)):
                    taken[r][i] = True
            for b in own:  # 每架一台的設備由下往上，避開固定的 / one per rack: bottom up, around fixed ones
                if any(p[2].id == b.id for p in placed):
                    continue
                k = height(b)
                spot = next((u for u in range(n_u) if free(r, u, k)), None)
                if spot is None:
                    self._no_space(
                        [b.id],
                        Body(f"rack:{r + 1}", "rack", "", size, (0, 0, 0)),
                        "機架已滿",
                        "the rack is full",
                    )
                    continue
                placed.append((r, spot, b, []))
                taken[r][spot : spot + k] = [True] * k

        def free(r: int, u: int, k: int) -> bool:
            return u + k <= n_u and not any(taken[r][u : u + k])

        room = n_u  # 空機架扣掉每架一台的設備 / an empty rack less the units every rack has
        for b in per_rack:
            room -= height(b) if height(b) <= room else 0
        new_rack()
        auto = []
        for b, inner in units:
            if place(b) is not None:
                continue
            if height(b) <= room:
                auto.append((b, inner))
                continue
            host = Body("rack:1", "rack", "", size, (0, 0, 0))
            if height(b) > n_u:
                self._no_space([b.id], host, "設備比機架高", "taller than a rack")
            else:
                self._no_space(
                    [b.id],
                    host,
                    f"設備高 {height(b)}U，機架扣掉每架必備的設備後只剩 {room}U",
                    f"the unit is {height(b)}U high; a rack has {room}U left beside the units every rack holds",
                )
        while len(taken) <= max((r for r, *_ in fixed), default=-1):
            new_rack()
        for b, inner in [a for a in auto if a[0].id in self.prefer]:
            k = height(b)
            aim = (self.prefer[b.id] - cav.base_m - b.size[2] / 2) / _U
            open_u = [u for u in range(n_u) if free(0, u, k)]
            if open_u:
                u0 = min(open_u, key=lambda u: abs(u - aim))
                taken[0][u0 : u0 + k] = [True] * k
                placed.append((0, u0, b, inner))
                auto = [a for a in auto if a[0].id != b.id]
        need = sum(height(b) + 1 for b, _ in auto)
        while sum(t.count(False) for t in taken) < need:
            new_rack()
        r = 0
        cursor = 0
        for b, inner in auto:
            k = height(b)
            spot: int | None = None
            while spot is None:
                # 留 1U 走線與散熱空間；放不下時才緊貼 / keep 1U for cables and air, else pack tightly
                spot = next(
                    (i for i in range(cursor, n_u) if free(r, i, k + (1 if i + k < n_u else 0))), None
                )
                if spot is None:
                    r, cursor = r + 1, 0
                    if r >= len(taken):
                        new_rack()
            for i in range(spot, spot + k):
                taken[r][i] = True
            cursor = spot + k + 1
            placed.append((r, spot, b, inner))
        width = size[0] * len(taken)
        row = [
            Body(f"rack:{i + 1}", "rack", "19 吋機架 / 19-inch rack", size,
                 ((i + 0.5) * size[0] - width / 2, 0.0, 0.0), "rack", cavity=cav,
                 shape_origin=self._block("rack"))
            for i in range(len(taken))
        ]  # fmt: skip
        for rack in row:
            pinned = self._fixed_floor(rack)
            if pinned is not None:
                self.add(pinned)
        dx = self._row_shift([r for r in row if r.id not in self.bodies])
        for rack in row:
            if rack.id not in self.bodies:
                self.add(replace(rack, position=(rack.position[0] + dx, 0.0, 0.0)))
        for i, u, b, inner in placed:
            rack = self.bodies[f"rack:{i + 1}"]
            # 面板與機架前緣切齊 / panels flush with the front of the rack's usable space
            front = rack.world((0.0, -usable[1] / 2 + b.size[1] / 2, cav.base_m + u * _U))
            b = self.add(replace(b, position=front, yaw_deg=rack.yaw_deg, parent=rack.id))
            for e in inner:
                self.add(replace(e, position=b.world(e.position), yaw_deg=rack.yaw_deg))
        self._n_racks = len(taken)
        return dx - width / 2, dx + width / 2

    def _row_shift(self, racks: Sequence[Body]) -> float:
        """整排自動擺放的機架左右平移多少，才不會碰到固定的設備 / how far the row of automatic racks has to
        move sideways to clear the fixed bodies."""
        others = self._roots()
        for i in range(4000):
            dx = 0.05 * ((i + 1) // 2) * (1 if i % 2 else -1)
            moved = [replace(r, position=(r.position[0] + dx, 0.0, 0.0)) for r in racks]
            if all(_overlap(r, o) <= CONTACT_M for r in moved for o in others):
                return dx
        raise HardwareError(
            "HW-E007",
            "機架找不到空位",
            "no free floor space for the racks",
            "左右 100 m 內都被 fixed 固定的設備擋住；移開它們，或也以 {rack, u} 固定機架內的設備",
            "fixed units block every place within 100 m on both sides; move some of them away from the "
            "row of racks",
        )

    # -- floor-standing support, table -------------------------------------------------------------
    def _support_floor(self, cryo: Mapping[str, Body], chip: bool) -> list[tuple[Body, str | None]]:
        """落地的支援設備與它服務的冷凍機 / floor-standing support bodies and the cryostat each one serves."""
        out: list[tuple[Body, str | None]] = []
        for s in self._support("floor"):
            if s.get("per") == "cryostat":
                hosts: list[str | None] = list(self._cryo_ids)
            else:
                n = self._n_racks if s.get("per") == "rack" else self._support_count(s, cryo, chip)
                hosts = [None] * n
            out += [(self._support_body(s, k), h) for k, h in enumerate(hosts, 1)]
        return out

    def _table_body(self) -> Body:
        size = parse_vector(self.cfg["table"]["size"], "table.size")
        return Body("table", "table", "光學桌 / optical table", size, (0.0, 0.0, 0.0), "table",
                    cavity=Cavity((size[0], size[1], 1.0), size[2]),
                    shape_origin=self._block("table"))  # fmt: skip

    def _raw(self, cid: str) -> Mapping[str, Any]:
        """元件在 QHDL 中的原始內容 / the component as written in the QHDL."""
        for raw in self.dev.raw.get("components") or []:
            if isinstance(raw, Mapping) and raw.get("id") == cid:
                return raw
        return {}

    def _table(self, ids: Sequence[str], x0: float, racks: bool) -> None:
        """光學桌：依光路順序排列，間距取自自由空間光路的長度 / the optical table: parts in optical order,
        spaced by the free-space path lengths of the QHDL."""
        margin = _len(self.cfg["table"]["margin"])
        table = self._table_body()
        size = table.size
        table = self.bodies.get("table") or self.floor(
            table, x0 - 0.8 - size[0] / 2 if racks else 0.0, 0.0, -0.05
        )
        rd = self.dev.realize(0).known()
        seat: dict[str, str] = {}  # 旋轉台 → 它承載的波片 / rotation stage → the plate it carries
        for c in ids:
            ref = str((self._raw(c).get("design") or {}).get("mount") or "")
            if ref in self.dev.components:
                seat[ref] = c
        real = [c for c in ids if self.dev.components[c].type != "free_space_path" and c not in seat]
        succ: dict[str, list[tuple[str, float]]] = {c: [] for c in ids}
        indeg = dict.fromkeys(ids, 0)
        free = {c for c in ids if self.dev.components[c].type == "free_space_path"}
        fibred: dict[str, str] = {}  # 以光纖接收光的元件 → 上游 / parts fed by a fibre → their source
        for link in self.dev.connections:
            a, b = link.src.partition(".")[0], link.dst.partition(".")[0]
            if a not in succ or b not in succ:
                continue
            if link.medium == "fiber":
                fibred[b] = a
                continue
            length = (link.length_m or 0.0) + (rd.resolve(f"{a}.length").value_si if a in free else 0.0)
            succ[a].append((b, length))
            indeg[b] += 1
        carried = {plate: st for st, plate in seat.items()}

        def width(c: str) -> float:
            """沿光路的長度 / extent along the beam."""
            both = [self.shape(i).spec for i in (c, carried.get(c)) if i is not None]
            return max(sp.size[1 if sp.shape in _FACING else 0] for sp in both)

        x: dict[str, float] = {}
        row: dict[str, float] = {}
        turn: dict[str, float] = {}  # 面向 / facing
        todo = [c for c in ids if indeg[c] == 0 and c not in seat and c not in fibred]
        for i, c in enumerate(todo):
            x[c], row[c] = 0.0, -0.35 * i
        while todo:
            a = todo.pop(0)
            for j, (b, length) in enumerate(succ[a]):
                touch = 0.0 if a in free or b in free else (width(a) + width(b)) / 2 + 0.06
                if j > 0 and self.dev.components[a].type == "polarizing_beam_splitter":
                    # 反射埠與入射光垂直 / the reflected port leaves at a right angle
                    x[b], row[b], turn[b] = x[a], row[a] + 0.2, 0.0
                else:
                    x[b] = max(x.get(b, 0.0), x[a] + max(length, touch))
                    row[b] = row[a] - 0.2 * j
                indeg[b] -= 1
                if indeg[b] == 0:
                    todo.append(b)
        # 光纖耦合的元件不受光路限制，靠桌子後緣排成一列 / fibre-coupled parts are free of the beam line and
        # stand in a row along the back of the table
        edge = min((x[c] for c in x if c not in free), default=0.0)
        for i, c in enumerate(sorted(fibred, key=lambda c: (x.get(fibred[c], 0.0), c))):
            x[c], row[c] = edge + 0.25 * i + 0.3, size[1] / 2 - margin
        if not real:
            return
        mid = max(min(row.values()), margin - size[1] / 2) if row else 0.0
        shift = mid - min(row.values())
        for c in row:
            if c not in fibred:
                row[c] += shift
        lo = min(x[c] - width(c) / 2 for c in real)
        for c in real:
            s = self.shape(c)
            for cid in (c, carried.get(c)):
                if cid is None:
                    continue
                sp = self.shape(cid)
                # 光束高度一致：波片放在旋轉台的孔中 / one beam height; plates sit in their stage's bore
                lift = (
                    0.0
                    if cid != c or c not in carried
                    else self.shape(carried[c]).spec.size[2] * 0.62 - s.spec.size[2] / 2
                )
                p = (x[c] - lo + margin - size[0] / 2, row[c], size[2] + lift)
                item = replace(self._body(cid, "optic", sp, [cid]), parent="table", position=table.world(p),
                            yaw_deg=table.yaw_deg + (turn.get(c, -90.0) if sp.spec.shape in _FACING else 0.0)
                            )  # fmt: skip
                f = self.fixed.get(cid)
                if f is not None and "position" in f:
                    q = parse_vector(f["position"], f"fixed.{cid}.position")
                    yaw = table.yaw_deg + float(f["yaw"]) if "yaw" in f else item.yaw_deg
                    at = table.world((q[0], q[1], size[2] + q[2]))
                    item = replace(item, position=at, yaw_deg=yaw, fixed=True)
                if c in carried:
                    item = replace(item, anchors={**item.anchors, "holder": (0.0, 0.0, 0.0)})
                self.add(item)
        for path in ids:
            if self.dev.components[path].type == "free_space_path":
                self.host[path] = "table"

    # -- links -----------------------------------------------------------------------------------
    def _anchor(self, bid: str, name: str, k: int) -> tuple[Vec3, Vec3]:
        """(接點, 離開設備後的第一個點) / (the anchor, the first point clear of the body)."""
        b = self.bodies[bid]
        _, d, h = b.size
        off = (k % 24 - 11.5) * 0.008
        if b.kind in ("unit", "support") and b.parent is not None:
            p = b.anchors.get(name, (off, -d / 2, h * 0.5))
            return b.world(p), b.world((p[0], -d / 2 - 0.05, p[2]))
        if b.kind == "optic":
            return b.world((0.0, 0.0, h * 0.62)), b.world((0.0, -d / 2 - 0.05, h * 0.62))
        p = b.anchors.get(name, (0.0, 0.0, h))
        if p[2] >= h * 0.95:  # 由頂部引出 / leaves through the top
            q = (p[0] + off * 0.6, p[1], p[2])
            return b.world(q), b.world((q[0], q[1], h + 0.06))
        q = (p[0], p[1], p[2] + (k % 24) * 0.008)
        return b.world(q), b.world((q[0], q[1] - 0.05, q[2]))

    def _channel(self, bid: str, kind: str, lane: float, x: float) -> float:
        """設備所在機架的側邊理線槽（光纖在左、電纜在右）；不在機架上則為原位置 / the x of the cable channel
        of the rack holding a unit (fibres left, cables right), or ``x`` outside a rack."""
        rack = self.bodies.get(self.bodies[bid].parent or "")
        if rack is None or rack.kind != "rack" or rack.yaw_deg % 360 != 0:
            return x
        side = rack.size[0] / 2 - 0.052 + lane * 0.3
        return rack.position[0] + (-side if kind == "fiber" else side)

    def _route(self, a: str, b: str, kind: str, k: int, label: str, allowed: float | None = None) -> None:
        name = "fiber" if kind == "fiber" else "cable"
        (p0, p1), (q0, q1) = self._anchor(a, name, k), self._anchor(b, name, k)
        lane = (k % 24) * 0.006
        racks = [r for r in self.bodies.values() if r.kind == "rack"]
        tray_z = max((r.size[2] for r in racks), default=1.6) + _TRAY + lane
        ys = min(p1[1], q1[1]) - 0.02 - lane
        # 正面理線：沿設備正面走到機架側邊的理線槽；光纖太短時才直接拉過去 / front patching via the cable
        # channel at the side of the rack; straight across only when a fibre would be too short otherwise
        straight: tuple[Vec3, ...] = (
            p0,
            p1,
            (p1[0], ys, p1[2]),
            (q1[0], ys, p1[2]),
            (q1[0], ys, q1[2]),
            q1,
            q0,
        )
        ca, cb = self._channel(a, kind, lane, p1[0]), self._channel(b, kind, lane, q1[0])
        front: tuple[Vec3, ...] = (
            p0,
            p1,
            (p1[0], ys, p1[2]),
            (ca, ys, p1[2]),
            (ca, ys, q1[2]),
            (q1[0], ys, q1[2]),
            q1,
            q0,
        )
        # 機架設備經理線槽上到走線架；其他設備直接往上 / rack units reach the tray through the cable
        # channel, everything else rises straight up
        up = [
            ((p[0], ys, p[2]), (c, ys, p[2]), (c, ys, tray_z))
            if c != p[0]
            else ((p[0], p[1], tray_z), (p[0], ys, tray_z))
            for p, c in ((p1, ca), (q1, cb))
        ]
        tray: tuple[Vec3, ...] = (p0, p1, *up[0], *reversed(up[1]), q1, q0)
        if self.bodies[a].kind == self.bodies[b].kind == "optic":
            z = self.bodies["table"].size[2] + 0.004  # 沿桌面走 / along the table top
            front = tray = straight = (p0, (p1[0], p1[1], z), (q1[0], q1[1], z), q0)
        # 同一機架內走正面；跨設備走上方走線架，除非 QHDL 限定了長度 / within a rack along the front;
        # between units over the tray, unless the QHDL limits the length
        home = self.bodies[a].parent
        same = home is not None and home == self.bodies[b].parent
        route = front if same or allowed is not None else tray
        link = Link(kind, a, b, _dedupe(route), label, allowed)
        if allowed is not None:
            slack = _len(self.cfg["fiber_slack"])
            if link.length_m + slack > allowed:
                direct = replace(link, points=_dedupe(min((front, straight, tray), key=_polyline)))
                if direct.points != link.points:
                    self.log.append(f"{label}：改走較短的路徑 / rerouted along the shorter path")
                link = direct
            short = link.length_m + slack - allowed
            if short > 1e-9:
                self.conflicts.append(
                    Conflict(
                        "fiber_short", (a, b), short * 1e3,
                        f"光纖 {label} 長 {allowed:.2f} m，但至少需要 {link.length_m + slack:.2f} m（短 {short * 1e3:.0f} mm）",
                        f"fibre {label} is {allowed:.2f} m long but needs at least {link.length_m + slack:.2f} m "
                        f"({short * 1e3:.0f} mm short)",
                        "改用較長的光纖（QHDL medium.length），或把兩端設備移近（assembly 的 fixed）",
                        "use a longer fibre (medium.length in the QHDL) or move the two units closer (fixed in the assembly file)",
                    )
                )  # fmt: skip
        self.links.append(link)

    def _outer(self, cid: str) -> str | None:
        """元件對外接線的設備 / the unit through which a component is wired."""
        bid = self.host.get(cid)
        while bid is not None and self.bodies[bid].kind in ("element", "chip"):
            bid = self.bodies[bid].parent
        return bid

    def _links(self, chip: LayoutGraph | None) -> None:
        count: dict[tuple[str, str], int] = {}
        implied = 0

        def lane(a: str, b: str) -> int:
            count[(a, b)] = count.get((a, b), 0) + 1
            return count[(a, b)] - 1

        dev = self.dev
        for c in dev.connections:
            ca, cb = c.src.partition(".")[0], c.dst.partition(".")[0]
            if ca not in dev.components or cb not in dev.components:
                continue
            a, b = self._outer(ca), self._outer(cb)
            if a is None or b is None or a == b:
                continue
            ports = {p.name: p.kind for p in dev.components[ca].ports}
            electrical = str(ports.get(c.src.partition(".")[2], "")).startswith("electrical")
            both = {self.bodies[x].kind for x in (a, b)}
            if both <= {"optic", "table"} and c.medium != "fiber" and not electrical:
                continue
            if not electrical and c.medium is None:
                implied += 1
            kind = "cable" if electrical else "fiber"
            allowed = c.length_m if c.medium == "fiber" else None
            self._route(a, b, kind, lane(a, b), f"{c.src} → {c.dst}", allowed)
        if implied:
            self.log.append(
                f"{implied} 條跨設備的光路在 QHDL 沒有寫介質，以光纖畫出 / {implied} optical links between units "
                "state no medium in the QHDL and are drawn as fibres"
            )
        self._beams()
        taggers = [i for i, b in self.bodies.items() if b.shape == "tagger"]
        for s in self.cfg.get("support") or []:
            if s.get("per") != "cryostat" or not s.get("link"):
                continue
            for i, h in enumerate(self._cryo_ids, 1):
                bid = f"support:{s['id']}:{i}"
                if bid not in self.bodies:
                    continue
                if s["link"] == "hose":
                    for k in range(2):
                        self._hose(h, bid, k)
                    continue
                n = sum(self.dev.components[c].type != "cryostat_stage" for c in self.bodies[h].components)
                for k in range(n):
                    self._route(h, bid, "cable", k, f"{h} → {bid}")
                if taggers:
                    for k in range(n):
                        self._route(bid, taggers[0], "cable", k, f"{bid} → {taggers[0]}")

    def _hose(self, cryostat: str, compressor: str, k: int) -> None:
        a, b = self.bodies[cryostat], self.bodies[compressor]
        dx = 0.05 * (k - 0.5) * 2
        p = a.world((dx, a.size[1] / 2, a.size[2] * 0.82))
        q = b.world((dx, -b.size[1] / 2, b.size[2] * 0.7))
        mid = (p[1] + q[1]) / 2
        self.links.append(
            Link("hose", cryostat, compressor, (p, (p[0], mid, p[2]), (q[0], mid, q[2]), q), "氦氣 / helium")
        )

    def _beams(self) -> None:
        """光學桌上的自由空間光束 / free-space beams on the optical table."""
        dev = self.dev
        nxt: dict[str, list[str]] = {}
        for c in dev.connections:
            a, b = c.src.partition(".")[0], c.dst.partition(".")[0]
            if c.medium != "fiber" and self.host.get(a) and self.host.get(b):
                nxt.setdefault(a, []).append(b)

        def ends(c: str) -> Iterable[str]:
            for b in nxt.get(c, []):
                if dev.components[b].type == "free_space_path":
                    yield from ends(b)
                else:
                    yield b

        for a, body in list(self.bodies.items()):
            if body.kind != "optic" or a not in dev.components:
                continue
            for b in ends(a):
                t = self.bodies.get(b)
                if t is None or t.kind != "optic" or dev.components[b].type == "time_tagger":
                    continue
                za = self.bodies["table"].size[2] + _BEAM
                p, q = body.position, t.position
                if dev.components[a].type in ("spad",):
                    continue
                self.links.append(Link("beam", a, b, ((p[0], p[1], za), (q[0], q[1], za)), f"{a} → {b}"))

    # -- checks ----------------------------------------------------------------------------------
    def _check(self) -> None:
        groups: dict[str | None, list[Body]] = {}
        for b in self.bodies.values():
            groups.setdefault(b.parent, []).append(b)
        for parent, members in groups.items():
            for a, b in itertools.combinations(members, 2):
                if "holder" in a.anchors and "holder" in b.anchors and a.position[:2] == b.position[:2]:
                    continue  # 波片裝在旋轉台裡 / a plate mounted in its rotation stage
                depth = _overlap(a, b)
                if depth > CONTACT_M:
                    self.conflicts.append(
                        Conflict(
                            "overlap", (a.id, b.id), depth * 1e3,
                            f"{a.id} 與 {b.id} 重疊 {depth * 1e3:.1f} mm",
                            f"{a.id} and {b.id} overlap by {depth * 1e3:.1f} mm",
                            f"把其中一個移開至少 {depth * 1e3:.1f} mm，或刪除 fixed 讓程式自動擺放",
                            f"move one of them by at least {depth * 1e3:.1f} mm, or drop its fixed position",
                        )
                    )  # fmt: skip
            if parent is None:
                for b in members:
                    if b.position[2] < -CONTACT_M:
                        self.conflicts.append(
                            Conflict(
                                "outside",
                                (b.id,),
                                -b.position[2] * 1e3,
                                f"{b.id} 低於地面 {-b.position[2] * 1e3:.1f} mm",
                                f"{b.id} is {-b.position[2] * 1e3:.1f} mm below the floor",
                                f"把 fixed 中的 z 提高 {-b.position[2] * 1e3:.1f} mm；position 是底面中心，"
                                "z = 0 為地面",
                                f"raise z in its fixed position by {-b.position[2] * 1e3:.1f} mm; position "
                                "is the centre of the base and z = 0 the floor",
                            )
                        )
                continue
            host = self.bodies[parent]
            for b in members:
                out = _excess(b, host)
                if out > CONTACT_M:
                    self.conflicts.append(
                        Conflict(
                            "outside", (b.id, host.id), out * 1e3,
                            f"{b.id} 超出 {host.id} 的可用空間 {out * 1e3:.1f} mm",
                            f"{b.id} sticks out of the usable space of {host.id} by {out * 1e3:.1f} mm",
                            "換較大的容器或較小的零件，或改變位置",
                            "use a larger container, a smaller part, or another position",
                        )
                    )  # fmt: skip


def _polyline(pts: Sequence[Vec3]) -> float:
    return math.fsum(math.dist(a, b) for a, b in itertools.pairwise(pts))


def _dedupe(pts: Sequence[Vec3]) -> tuple[Vec3, ...]:
    out = [pts[0]]
    for p in pts[1:]:
        if math.dist(p, out[-1]) > 1e-6:
            out.append(p)
    return tuple(out)


def assemble(device: Device, pack: DataPack | None = None) -> Assembly:
    """把裝置組成整台機器（預覽：衝突列在 ``conflicts``；嚴格模式呼叫 ``raise_if_invalid``）。

    Assemble a device into a whole machine (preview: conflicts are listed; call ``raise_if_invalid`` for
    strict mode).

    Args:
        pack: 預設為作用中的資料包 / default: the active data pack.
    Raises:
        HardwareError: HW-E005／E006／E007，零件檔或組裝檔格式錯誤；HW-E010，資料包不許退回替代資料而缺少真實的
            外型或 PDK / a malformed part or assembly file; a missing real shape or PDK when the pack does not
            allow stand-in data.
    """
    pack = pack if pack is not None else active_pack()
    first = _Builder(device, pack).run()
    # 光纖不夠長時，先試著把自動擺放的機架設備移到接點的高度 / when a fibre is too short, first try moving
    # automatically placed rack units to the height of the port they connect to
    prefer = {}
    for c in first.conflicts:
        if c.kind != "fiber_short":
            continue
        for me, other in (c.bodies, c.bodies[::-1]):
            b, o = first.body(me), first.body(other)
            if b.kind == "unit" and not b.fixed and o.kind == "system":
                prefer[me] = o.world(o.anchors.get("fiber", (0.0, 0.0, o.size[2])))[2]
    if not prefer:
        return first
    second = _Builder(device, pack, prefer).run()
    if len(second.conflicts) >= len(first.conflicts):
        return first
    moved = ", ".join(sorted(prefer))
    note = f"為了讓光纖夠長，把 {moved} 移到接點的高度 / moved {moved} to the port height so the fibres reach"
    return replace(second, log=(*second.log, note))
