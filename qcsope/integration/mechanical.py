"""零件的機械外型：尺寸、安裝方式、接點與 CAD 模型（spec §12.6）。

Mechanical shape of a part: dimensions, mounting, anchors and CAD models (spec §12.6).

零件檔的 ``mechanical:`` 區塊 / the ``mechanical:`` block of a part file::

    mechanical:
      mount: rack                                   # rack | floor | cold | chip | table | shelf（可列多個 / or a list）
      size: {value: [440, 400, 88], unit: mm}       # 寬、深、高 / width, depth, height
      shape: instrument                             # 沒有 CAD 時的簡化外型 / simplified look without CAD
      capacity: 16                                  # 一台可容納的元件數 / components one unit serves
      element: {value: [12, 12, 8], unit: mm}       # 內部的每個元件 / each component inside
      cavity: {value: [280, 280, 200], unit: mm, base: 900}   # 可用空間與其底部高度 / usable space, its floor
      cavity_shape: cylinder                        # box | cylinder
      anchors: {fiber: {value: [0, -200, 40], unit: mm}}      # 相對於底面中心 / from the base centre
      model: cad/detector.step                      # .glb | .stl | .step（相對於資料包 / relative to the pack）
      model_unit: mm                                # STL 必填 / needed for STL
      model_up: z                                   # 模型的向上軸 / the model's up axis

所有長度在載入後都是 SI（m）。CAD 的外框必須與 ``size`` 相符，藉此抓出單位或原點錯誤。
All lengths are SI (m) after loading. The CAD bounding box must match ``size``, which catches unit errors.
"""

from __future__ import annotations

import hashlib
import json
import math
import struct
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from qcsope.errors import HardwareError, QHDLUnitError
from qcsope.integration.profiles import as_mapping
from qcsope.units import parse_quantity

__all__ = ["MOUNTS", "CadModel", "Cavity", "MechanicalSpec", "load_cad", "parse_mechanical", "parse_vector"]

MOUNTS = ("rack", "floor", "cold", "chip", "table", "shelf")
Vec3 = tuple[float, float, float]
_KEYS = frozenset(
    {
        "mount", "size", "shape", "capacity", "element", "cavity", "cavity_shape", "anchors", "model",
        "model_unit", "model_up", "mass",
    }
)  # fmt: skip
#: CAD 外框與資料表尺寸的容差 / tolerance between the CAD bounding box and the datasheet size
_CAD_REL, _CAD_ABS_M = 0.02, 1e-3


@dataclass(frozen=True)
class Cavity:
    """容器的可用空間（底面中心為原點）/ usable space of a container, centred on its base.

    Attributes:
        base_m: 空間底部離容器底面的高度 / height of its floor above the container's base.
        cylinder: 圓柱形時直徑為 ``size[0]`` / a cylinder of diameter ``size[0]``.
    """

    size: Vec3
    base_m: float = 0.0
    cylinder: bool = False


@dataclass(frozen=True)
class MechanicalSpec:
    """一個零件的外型（SI）/ the mechanical shape of a part (SI)."""

    mounts: tuple[str, ...]
    size: Vec3
    shape: str = "box"
    capacity: int = 1
    element: Vec3 | None = None
    cavity: Cavity | None = None
    anchors: Mapping[str, Vec3] = field(default_factory=dict)
    model: str | None = None
    model_unit: str = "m"
    model_up: str = "y"


@dataclass(frozen=True)
class CadModel:
    """可直接顯示的 CAD 模型 / a CAD model ready to display.

    Attributes:
        glb: glTF 二進位內容（公尺）/ binary glTF in metres.
        lo / hi: 外框，已轉成 z 向上 / bounding box with z up.
    """

    glb: bytes
    sha256: str
    up: str
    lo: Vec3
    hi: Vec3

    @property
    def size(self) -> Vec3:
        return (self.hi[0] - self.lo[0], self.hi[1] - self.lo[1], self.hi[2] - self.lo[2])


def parse_vector(raw: Any, where: str) -> Vec3:
    """``{value: [x, y, z], unit: mm}`` → 公尺 / → metres. Raises: HardwareError (HW-E006)."""
    try:
        vals, unit = raw["value"], raw["unit"]
        x, y, z = (parse_quantity({"value": float(v), "unit": unit}, "length") for v in vals)
    except (KeyError, TypeError, ValueError, QHDLUnitError) as exc:
        raise HardwareError(
            "HW-E006",
            f"{where} 必須寫成 {{value: [x, y, z], unit: mm}}",
            f"{where} must be written as {{value: [x, y, z], unit: mm}}",
            "給三個數字與長度單位，例如 {value: [100, 50, 30], unit: mm}",
            "give three numbers and a unit of length, e.g. {value: [100, 50, 30], unit: mm}",
        ) from exc
    return (x, y, z)


def cavity_flaw(cav: Cavity, size: Vec3) -> tuple[str, str] | None:
    """可用空間為何不可能在 ``size`` 的外殼內 (中文, 英文)；合理時為 None / why the usable space cannot lie
    inside a housing of ``size``, or None when it can."""
    if min(cav.size) <= 0 or cav.base_m < 0:
        return (
            "cavity 的尺寸須大於 0，base 不可為負",
            "the cavity needs positive sizes and a base of at least 0",
        )
    if any(a > b + 1e-9 for a, b in zip(cav.size, size, strict=True)):
        return "cavity 比 size 大", "the cavity is larger than the part"
    if cav.base_m + cav.size[2] > size[2] + 1e-9:
        top, height = (cav.base_m + cav.size[2]) * 1e3, size[2] * 1e3
        return (
            f"cavity 的頂端（base + 高 = {top:g} mm）高於外殼（{height:g} mm）",
            f"the cavity ends at {top:g} mm (base + height), above the {height:g} mm high part",
        )
    return None


def parse_mechanical(raw: Mapping[str, Any], where: str) -> MechanicalSpec:
    """解析 ``mechanical`` 區塊 / parse a ``mechanical`` block. Raises: HardwareError (HW-E006)."""

    def bad(zh: str, en: str, hint_zh: str, hint_en: str) -> HardwareError:
        return HardwareError("HW-E006", f"{where}：{zh}", f"{where}: {en}", hint_zh, hint_en)

    raw = as_mapping(raw, where, "HW-E006")
    extra = sorted(set(raw) - _KEYS)
    if extra:
        raise bad(
            f"mechanical 含未知鍵 {extra}",
            f"unknown mechanical keys {extra}",
            f"可用的鍵：{', '.join(sorted(_KEYS))}",
            f"available keys: {', '.join(sorted(_KEYS))}",
        )
    m = raw.get("mount")
    mounts = tuple(str(x) for x in m) if isinstance(m, list) else (str(m),)
    if not mounts or any(x not in MOUNTS for x in mounts):
        raise bad(
            f"mount 必須是 {MOUNTS}",
            f"mount must be one of {MOUNTS}",
            f"目前為 {m!r}；選零件裝設的位置，可以是清單，例如 mount: [table]",
            f"got {m!r}; name where the part is mounted, as a list if there are several, e.g. mount: [table]",
        )
    if raw.get("size") is None and mounts == ("chip",):
        # 晶片上的元件由版圖決定大小 / on-chip parts take their size from the layout
        return MechanicalSpec(mounts, (0.0, 0.0, 0.0), str(raw.get("shape", "chip")))
    size = parse_vector(raw.get("size"), f"{where}.size")
    if min(size) <= 0:
        raise bad(
            "size 必須為正",
            "size must be positive",
            "寫出資料表的外尺寸 [寬, 深, 高]",
            "give the outer dimensions of the datasheet as [width, depth, height]",
        )
    cavity = None
    if raw.get("cavity") is not None:
        c = raw["cavity"]
        room = parse_vector(c, f"{where}.cavity")
        try:
            base = parse_quantity({"value": c.get("base", 0), "unit": c["unit"]}, "length")
        except QHDLUnitError as exc:
            raise bad(
                f"cavity.base：{exc.message_zh}",
                f"cavity.base: {exc.message_en}",
                "base 與 cavity 使用同一個 unit，寫成單一數字，例如 base: 5",
                "base shares the unit of the cavity: write one number, e.g. base: 5",
            ) from exc
        cavity = Cavity(room, base, raw.get("cavity_shape", "box") == "cylinder")
        flaw = cavity_flaw(cavity, size)
        if flaw is not None:
            raise bad(
                *flaw,
                hint_zh="cavity 是內部可用空間，size 是外尺寸；改正其中之一",
                hint_en="the cavity is the usable room inside and size the outer dimensions; correct one of them",
            )
    capacity = raw.get("capacity", 1)
    if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity < 1:
        raise bad(
            "capacity 必須是正整數",
            "capacity must be a positive integer",
            f"目前為 {capacity!r}；填此零件能裝的元件數，例如 capacity: 8",
            f"got {capacity!r}; give the number of components it holds, e.g. capacity: 8",
        )
    model = raw.get("model")
    suffix = Path(str(model)).suffix.lower() if model else ""
    if model and suffix not in (".glb", ".stl", ".step", ".stp"):
        raise bad(
            "model 支援 .glb、.stl、.step",
            "model may be .glb, .stl or .step",
            f"目前為 '{suffix}'；由 CAD 軟體匯出成其中一種",
            f"got '{suffix}'; export the model from the CAD program in one of these formats",
        )
    if suffix == ".stl" and "model_unit" not in raw:
        raise bad(
            "STL 沒有單位，請填 model_unit",
            "STL files carry no unit: state model_unit",
            "加上 CAD 檔繪圖的單位，例如 model_unit: mm",
            "add the unit the CAD file was drawn in, e.g. model_unit: mm",
        )
    anchors = as_mapping(raw.get("anchors"), f"{where}.anchors", "HW-E006")
    up = str(raw.get("model_up", "y" if suffix in (".glb", ".gltf") else "z"))
    if up not in ("y", "z"):
        raise bad(
            "model_up 必須是 y 或 z",
            "model_up must be y or z",
            f"目前為 {up!r}；GLB 通常是 y，STL 與 STEP 通常是 z",
            f"got {up!r}; GLB files usually have y up, STL and STEP files z",
        )
    return MechanicalSpec(
        mounts,
        size,
        str(raw.get("shape", "box")),
        capacity,
        parse_vector(raw["element"], f"{where}.element") if raw.get("element") else None,
        cavity,
        {k: parse_vector(v, f"{where}.anchors.{k}") for k, v in anchors.items()},
        str(model) if model else None,
        str(raw.get("model_unit", "m")),
        up,
    )


# ---------------------------------------------------------------------------- CAD files
def _cad_error(path: Path, zh: str, en: str, hint_zh: str = "", hint_en: str = "") -> HardwareError:
    return HardwareError("HW-E007", f"{path.name}：{zh}", f"{path.name}: {en}", hint_zh, hint_en)


_CACHE: dict[tuple[str, str, str], CadModel] = {}


def load_cad(path: Path, spec: MechanicalSpec) -> CadModel:
    """載入 CAD，轉成 glTF，並與資料表尺寸比對 / load a CAD file as glTF and compare it with the datasheet.

    Raises:
        HardwareError: HW-E007，檔案無法讀取、缺少 STEP 轉換器，或外框與 ``size`` 不符 / unreadable, no
            STEP converter, or the bounding box disagrees with ``size``.
    """
    data = path.read_bytes()
    key = (hashlib.sha256(data).hexdigest(), spec.model_unit, spec.model_up)
    cad = _CACHE.get(key)
    if cad is None:
        suffix = path.suffix.lower()
        try:
            if suffix == ".stl":
                scale = parse_quantity({"value": 1.0, "unit": spec.model_unit}, "length")
                glb = _stl_to_glb(data, scale)
            elif suffix in (".step", ".stp"):
                glb = _step_to_glb(path)
            else:
                glb = data
            lo, hi = _glb_bounds(glb)
        except (ValueError, KeyError, IndexError, TypeError, struct.error, QHDLUnitError) as exc:
            raise _cad_error(
                path,
                f"無法讀取 CAD：{exc}",
                f"cannot read the CAD file: {exc}",
                "確認副檔名與內容相符，並由 CAD 軟體重新匯出成 .glb 或二進位 .stl",
                "make sure that the suffix fits the content, and export the model again as .glb or binary "
                ".stl",
            ) from exc
        if spec.model_up == "y":  # (x, y, z) → (x, −z, y)
            lo, hi = (lo[0], -hi[2], lo[1]), (hi[0], -lo[2], hi[1])
        cad = CadModel(glb, hashlib.sha256(glb).hexdigest(), spec.model_up, lo, hi)
        _CACHE[key] = cad
    off = [abs(a - b) > max(_CAD_ABS_M, _CAD_REL * b) for a, b in zip(cad.size, spec.size, strict=True)]
    if any(off):
        got, want = _mm(cad.size), _mm(spec.size)
        ratio = math.prod(cad.size) / math.prod(spec.size)
        factor = ratio ** (1 / 3) if ratio > 0 else 0.0
        raise _cad_error(
            path,
            f"CAD 外框 {got} mm 與資料表尺寸 {want} mm 不符（比例約 {factor:.3g}）",
            f"the CAD bounding box is {got} mm but the datasheet says {want} mm (ratio about {factor:.3g})",
            "檢查 model_unit、model_up，或模型是否含多餘零件",
            "check model_unit, model_up, and whether the model holds extra bodies",
        )
    return cad


def _mm(v: Sequence[float]) -> str:
    return " × ".join(f"{x * 1e3:.4g}" for x in v)


def _step_to_glb(path: Path) -> bytes:
    import importlib
    import tempfile

    try:
        cascadio = importlib.import_module("cascadio")
    except ImportError as exc:
        raise _cad_error(
            path,
            "讀 STEP 需要轉換器",
            "reading STEP files needs a converter",
            "pip install 'qcsope[cad]'，或先匯出成 .glb / .stl",
            "pip install 'qcsope[cad]', or export the model as .glb / .stl",
        ) from exc
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "model.glb"
        cascadio.step_to_glb(str(path), str(out), 0.1, 0.5)
        if not out.is_file():
            raise ValueError("STEP conversion failed / STEP 轉換失敗")
        return out.read_bytes()


def _stl_to_glb(data: bytes, scale: float) -> bytes:
    tri = _stl_triangles(data) * scale
    if tri.size == 0:
        raise ValueError("no triangles / 沒有三角形")
    pos = tri.reshape(-1, 3).astype("<f4")
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    nrm = np.repeat(np.divide(n, ln, out=np.zeros_like(n), where=ln > 0), 3, axis=0).astype("<f4")
    blob = pos.tobytes() + nrm.tobytes()
    size = pos.nbytes
    doc = {
        "asset": {"version": "2.0", "generator": "qcsope"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1}}]}],
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": size},
            {"buffer": 0, "byteOffset": size, "byteLength": size},
        ],
        "accessors": [
            {
                "bufferView": 0, "componentType": 5126, "count": len(pos), "type": "VEC3",
                "min": pos.min(axis=0).tolist(), "max": pos.max(axis=0).tolist(),
            },
            {"bufferView": 1, "componentType": 5126, "count": len(pos), "type": "VEC3"},
        ],
    }  # fmt: skip
    text = json.dumps(doc, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    total = 12 + 8 + len(text) + 8 + len(blob)
    return b"".join(
        [
            struct.pack("<4sII", b"glTF", 2, total),
            struct.pack("<I4s", len(text), b"JSON"),
            text,
            struct.pack("<I4s", len(blob), b"BIN\0"),
            blob,
        ]
    )


def _stl_triangles(data: bytes) -> NDArray[np.float64]:
    if len(data) >= 84:
        n = struct.unpack_from("<I", data, 80)[0]
        if len(data) == 84 + 50 * n:
            rec = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
            return np.asarray(np.frombuffer(data, rec, count=n, offset=84)["v"], dtype=np.float64)
    if not data.lstrip().startswith(b"solid"):
        raise ValueError("not an STL file / 不是 STL 檔")
    nums = [
        [float(x) for x in ln.split()[1:4]]
        for ln in data.decode("ascii", "replace").splitlines()
        if ln.strip().startswith("vertex")
    ]
    return np.asarray(nums, dtype=np.float64).reshape(-1, 3, 3)


def _glb_bounds(data: bytes) -> tuple[Vec3, Vec3]:
    """glTF 場景的外框（含節點變換）/ bounds of a glTF scene, node transforms included."""
    magic, version, _ = struct.unpack_from("<4sII", data, 0)
    size, kind = struct.unpack_from("<I4s", data, 12)
    if magic != b"glTF" or version != 2 or kind != b"JSON":
        raise ValueError("not a glTF 2.0 binary / 不是 glTF 2.0 二進位檔")
    doc = json.loads(data[20 : 20 + size])
    nodes = doc.get("nodes") or []
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    scene = (doc.get("scenes") or [{"nodes": list(range(len(nodes)))}])[doc.get("scene", 0)]
    stack = [(i, np.eye(4)) for i in scene.get("nodes") or []]
    seen = 0
    while stack:
        i, parent = stack.pop()
        seen += 1
        if seen > 200_000:
            raise ValueError("too many nodes / 節點太多")
        node = nodes[i]
        m = parent @ _node_matrix(node)
        stack += [(c, m) for c in node.get("children") or []]
        if "mesh" not in node:
            continue
        for prim in doc["meshes"][node["mesh"]]["primitives"]:
            acc = doc["accessors"][prim["attributes"]["POSITION"]]
            box = np.array([acc["min"], acc["max"]], dtype=np.float64)
            corners = np.array([[box[a, 0], box[b, 1], box[c, 2], 1.0] for a, b, c in np.ndindex(2, 2, 2)])
            w = (corners @ m.T)[:, :3]
            lo, hi = np.minimum(lo, w.min(axis=0)), np.maximum(hi, w.max(axis=0))
    if not np.all(np.isfinite(lo)):
        raise ValueError("the model has no geometry / 模型沒有幾何")
    return (float(lo[0]), float(lo[1]), float(lo[2])), (float(hi[0]), float(hi[1]), float(hi[2]))


def _node_matrix(node: Mapping[str, Any]) -> NDArray[np.float64]:
    if "matrix" in node:
        return np.asarray(node["matrix"], dtype=np.float64).reshape(4, 4).T
    m = np.eye(4)
    x, y, z, w = node.get("rotation", (0.0, 0.0, 0.0, 1.0))
    rot = np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )
    m[:3, :3] = rot * np.asarray(node.get("scale", (1.0, 1.0, 1.0)), dtype=np.float64)
    m[:3, 3] = node.get("translation", (0.0, 0.0, 0.0))
    return m
