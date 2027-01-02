"""儀表板的裝置資料：3D 佈局、元件參數與 Digital Twin 狀態（spec §20.2 Device / Twin 頁）。

Device data for the dashboard: 3D layout, component parameters and digital-twin status (spec §20.2,
Device and Twin pages).

QHDL v0.2 沒有幾何座標，所以佈局由光路拓樸自動產生（``auto_layout = true``）：x = 沿光路的深度，
y = 同一深度內的序號，z = 溫區（低溫 −1、晶片 0、室溫 +1）。CP17 的版圖資料到位後改用實際座標。
QHDL v0.2 has no geometry, so the layout is generated from the optical topology (``auto_layout``):
x = depth along the optical path, y = index within a depth, z = thermal zone (cryo −1, chip 0, room
+1). CP17 layout data will replace it with real coordinates.
"""

from __future__ import annotations

import contextlib
import datetime as _dt
import threading
from collections import Counter, deque
from collections.abc import Mapping
from dataclasses import asdict
from pathlib import Path
from typing import Any

from qcsope.errors import HardwareError, QHDLError
from qcsope.hardware import DEFAULT_PRESET, Device, RealizedDevice, load_device
from qcsope.hardware.binding import bound_parts, data_pack_summary
from qcsope.hardware.overlays import Overlay
from qcsope.hardware.s_parameters import S_PARAMETERS
from qcsope.integration import PartCatalog, active_pack, bom_lines, bom_warnings, open_pack
from qcsope.integration.assembly import assemble
from qcsope.integration.datapack import active_name, discover
from qcsope.integration.readiness import readiness
from qcsope.physics.base import C_LIGHT
from qcsope.physics.components.file_parts import FileModel
from qcsope.physics.models import build_component
from qcsope.results import platform_label_for

__all__ = [
    "DeviceNotFoundError",
    "DeviceStore",
    "data_packs_doc",
    "device_assembly",
    "device_layout",
    "device_model",
    "device_twin",
]

_CRYO = {"qd_single_photon_source", "snspd", "cryostat_stage"}
_ROOM = {
    "spdc_source",
    "pump_laser",
    "fiber_delay_line",
    "fiber_coupler",
    "free_space_path",
    "half_wave_plate",
    "quarter_wave_plate",
    "polarizing_beam_splitter",
    "rotation_stage",
    "spad",
    "time_tagger",
    "fpga_controller",
    "realtime_decoder",
}


class DeviceNotFoundError(LookupError):
    """沒有這個裝置雜湊或元件 / unknown device hash or component."""


def _zone(ctype: str) -> tuple[str, float]:
    if ctype in _CRYO:
        return "cryo", -1.0
    if ctype in _ROOM:
        return "room", 1.0
    return "chip", 0.0


def device_layout(rd: RealizedDevice) -> dict[str, Any]:
    """``{components:[{id,type,geometry,ports}], connections:[…]}``（spec §20.2 API）。"""
    dev = rd.device
    ids = sorted(dev.components)
    succ: dict[str, set[str]] = {c: set() for c in ids}
    indeg: Counter[str] = Counter()
    conns: list[dict[str, Any]] = []
    for conn in dev.connections:
        a, b = conn.src.split(".", 1)[0], conn.dst.split(".", 1)[0]
        conns.append({"from": conn.src, "to": conn.dst, "medium": conn.medium, "length_m": conn.length_m})
        if a in succ and b in succ and b not in succ[a] and a != b:
            succ[a].add(b)
            indeg[b] += 1
    depth = {c: 0 for c in ids}
    q = deque(c for c in ids if indeg[c] == 0)
    seen: set[str] = set()
    while q:
        c = q.popleft()
        if c in seen:
            continue
        seen.add(c)
        for n in sorted(succ[c]):
            depth[n] = max(depth[n], depth[c] + 1)
            indeg[n] -= 1
            if indeg[n] <= 0:
                q.append(n)
    rows: Counter[tuple[int, str]] = Counter()
    comps: list[dict[str, Any]] = []
    for cid in sorted(ids, key=lambda c: (depth[c], c)):
        decl = dev.components[cid]
        zone, z = _zone(decl.type)
        row = rows[(depth[cid], zone)]
        rows[(depth[cid], zone)] += 1
        comps.append(
            {
                "id": cid,
                "type": decl.type,
                "fidelity": decl.fidelity,
                "zone": zone,
                "geometry": {"position": [2.0 * depth[cid], 1.5 * row, 3.0 * z], "size": [1.2, 0.8, 0.8]},
                "ports": [{"name": p.name, "kind": p.kind} for p in decl.ports],
            }
        )
    return {
        "device_id": dev.id,
        "device_hash": dev.hash(),
        "auto_layout": True,
        "components": comps,
        "connections": conns,
    }


def component_info(rd: RealizedDevice, cid: str) -> dict[str, Any]:
    """元件參數（含狀態層與來源）、精度層級、文獻，以及模型使用的 S 參數檔 / parameters with layers, fidelity,
    references, and the S-parameter files its model uses.

    Raises:
        DeviceNotFoundError: 沒有此元件 / no such component.
    """
    decl = rd.device.components.get(cid)
    if decl is None:
        raise DeviceNotFoundError(cid)
    params = []
    for name, p in rd.params(cid).items():
        params.append(
            {
                "name": name,
                "value_si": p.value_si,
                "uncertainty_si": p.uncertainty_si,
                "source_layer": p.source_layer,
                "source_ref": p.source_ref,
            }
        )
    spec = decl.spec
    model = build_component(rd, cid) if spec.design_fields.get(S_PARAMETERS) is not None else None
    files = [
        {
            "part": head.rstrip("."),
            "file": t.file,
            "sha256": t.sha256,
            "points": len(t.frequency_hz),
            "band_m": [C_LIGHT / float(t.frequency_hz[-1]), C_LIGHT / float(t.frequency_hz[0])],
        }
        for head, t in (model.files.tables if isinstance(model, FileModel) else {}).items()
    ]
    return {
        "id": cid,
        "type": decl.type,
        "fidelity": decl.fidelity,
        "fidelity_levels": list(spec.fidelity_levels),
        "principle_zh": spec.principle_zh,
        "principle_en": spec.principle_en,
        "references": list(spec.references),
        "limitations": list(spec.limitations),
        "params": params,
        "s_parameter_files": files,
    }


def device_twin(
    rd: RealizedDevice, now: _dt.datetime | None = None, calibration: Overlay | None = None
) -> dict[str, Any]:
    """Twin 頁：等級、零件綁定、BOM、校正歷史與過期警告（spec §4.5、§20.2）。
    The Twin page: level, part bindings, BOM, calibration history and staleness warnings.

    Args:
        calibration: 所選 run 自己量到的校正，不在裝置檔裡 / the calibration the selected run made itself, which
            is not part of the device file.
    """
    dev = rd.device
    checked = now or dev.reference_time or _dt.datetime.now(_dt.UTC)
    overlays = [(ov, Path(ov.source).name in {Path(s).name for s in rd.calibration_sources})
                for ov in dev.calibration_overlays]  # fmt: skip
    found = [*dev.diagnostics, *rd.diagnostics]
    if calibration is not None:
        overlays.append((calibration, True))
        # 裝置檔改過之後就對不上，無法檢查期限 / a device file changed since no longer matches: nothing to check
        with contextlib.suppress(QHDLError):
            found += rd.with_calibration(calibration, checked).diagnostics
    records = bound_parts(dev.raw)
    bindings = []
    for cid in sorted(dev.components):
        rec = records.get(cid)
        bindings.append(
            {
                "id": cid,
                "type": dev.components[cid].type,
                "part": str(rec["part"]) if rec else None,
                "origin": str(rec["origin"]) if rec else None,
                "revision": str(rec.get("revision", "")) if rec else None,
                "sha256": str(rec.get("sha256", "")) if rec else None,
            }
        )
    lines = bom_lines(dev, active_pack().catalog if records else PartCatalog())
    history = []
    for ov, applied in overlays:
        stamps = sorted(
            {
                str(v.get("calibrated_at"))
                for v in ov.entries.values()
                if isinstance(v, Mapping) and v.get("calibrated_at")
            }
        )
        history.append(
            {
                "source": Path(ov.source).name,
                "instance": ov.applies_to_instance,
                "entries": len(ov.entries),
                "calibrated_at": stamps,
                "applied": applied,
            }
        )
    stale = [
        {"code": d.code, "message_zh": d.message_zh, "message_en": d.message_en, "location": d.location}
        for d in found
        if d.code == "QHDL-W003"
    ]
    uniq = {(s["code"], s["location"]): s for s in stale}
    return {
        "device_id": dev.id,
        "device_hash": dev.hash(),
        "twin_level": rd.twin_level,
        "instance_id": rd.instance_id,
        "fabrication_overlays": [Path(o.source).name for o in dev.fabrication_overlays],
        "instance_overlays": [Path(o.source).name for o in dev.instance_overlays],
        "bindings": bindings,
        "data_pack": data_pack_summary(dev.raw),
        "bom": [asdict(ln) for ln in lines],
        "bom_warnings": bom_warnings(lines),
        "calibration_history": history,
        "calibration_validity_s": dev.calibration_validity_s,
        "staleness_warnings": list(uniq.values()),
        "checked_at": checked.isoformat(),
    }


class DeviceStore:
    """``devices/`` 目錄中的 QHDL 裝置（依裝置雜湊索引）/ QHDL devices under a directory, by hash.

    Args:
        root: 目錄（遞迴尋找 ``*.qhdl.yaml``）/ directory searched recursively.
        presets: 每個裝置載入的 preset（None = 無 preset）/ presets loaded per device.
        seed: ``realize`` 的 seed / realization seed.
    """

    def __init__(
        self, root: str | Path | None, presets: tuple[str | None, ...] = (DEFAULT_PRESET,), seed: int = 0
    ) -> None:
        self.root = Path(root).resolve() if root is not None else None
        self.presets = presets
        self.seed = int(seed)
        #: 載入失敗的檔案（檔名、錯誤）/ files that failed to load (name, error)
        self.errors: list[dict[str, str]] = []
        self._loaded: tuple[str, dict[str, tuple[Device, RealizedDevice, str]]] | None = None
        self._lock = threading.RLock()

    @property
    def _devices(self) -> dict[str, tuple[Device, RealizedDevice, str]]:
        """目前資料包下的裝置；切換資料包或改動其檔案後重新載入 / the devices under the active data pack,
        reloaded once the pack is switched or its files change."""
        try:
            key = active_pack().sha256
        except HardwareError as e:  # 資料包壞掉：每個裝置都會回報同一個錯誤 / every device reports it
            key = str(e)
        with self._lock:
            if self._loaded is None or self._loaded[0] != key:
                self.errors.clear()
                self._loaded = (key, self._load())
            return self._loaded[1]

    def _load(self) -> dict[str, tuple[Device, RealizedDevice, str]]:
        out: dict[str, tuple[Device, RealizedDevice, str]] = {}
        if self.root is None or not self.root.is_dir():
            return out
        for f in sorted(self.root.rglob("*.qhdl.yaml")):
            for preset in self.presets:
                try:
                    dev = load_device(f, preset=preset)
                    rd = dev.realize(self.seed)
                except Exception as e:
                    if preset is None or preset == self.presets[0]:
                        self.errors.append({"file": str(f.relative_to(self.root)), "error": str(e)[:300]})
                    continue
                out.setdefault(dev.hash(), (dev, rd, f.name))
        return out

    def status(self) -> dict[str, Any]:
        """搜尋路徑、找到的檔案數、可載入的裝置數與錯誤 / searched path, files, devices and errors."""
        exists = self.root is not None and self.root.is_dir()
        n_files = len(list(self.root.rglob("*.qhdl.yaml"))) if exists and self.root is not None else 0
        n_devices = len(self._devices)
        return {
            "dir": str(self.root) if self.root is not None else None,
            "exists": exists,
            "n_files": n_files,
            "n_devices": n_devices,
            "errors": list(self.errors),
        }

    def list_devices(self) -> list[dict[str, Any]]:
        return [
            {
                "hash": h,
                "id": dev.id,
                "file": name,
                "preset": dev.preset,
                "platform": str((dev.raw.get("device") or {}).get("platform", "")),
                # B1 驗證平台的標示（spec §5.3.1）/ the B1 validation-bench label
                "platform_label": platform_label_for(str((dev.raw.get("device") or {}).get("platform", ""))),
                "n_components": len(dev.components),
                "twin_level": rd.twin_level,
            }
            for h, (dev, rd, name) in sorted(self._devices.items(), key=lambda kv: kv[1][2])
        ]

    def realized(self, device_hash: str) -> RealizedDevice:
        """Raises: DeviceNotFoundError."""
        hit = self._devices.get(device_hash)
        if hit is None:
            raise DeviceNotFoundError(device_hash)
        return hit[1]

    def by_file(self, name: str) -> RealizedDevice:
        """以檔名（不含 ``.qhdl.yaml`` 亦可）取得 / by file name. Raises: DeviceNotFoundError."""
        want = name if name.endswith(".qhdl.yaml") else f"{name}.qhdl.yaml"
        for _dev, rd, fname in self._devices.values():
            if fname == want:
                return rd
        raise DeviceNotFoundError(name)


def device_assembly(device: Device) -> dict[str, Any]:
    """``GET /api/devices/{hash}/assembly``：整機 3D 組裝 / the 3D assembly of the whole machine."""
    return {**assemble(device).to_json(), "data_pack": active_name()[0]}


def device_model(device: Device, sha: str) -> bytes:
    """組裝中某個 CAD 模型的 glTF / the glTF of one CAD model of the assembly. Raises: KeyError."""
    return assemble(device).models[sha].glb


def data_packs_doc() -> dict[str, Any]:
    """``GET /api/datapacks``：可用的資料包、目前使用的，以及哪些資料仍是替代或缺少。
    The available data packs, the active one, and which data is still stand-in or missing."""
    active, by = active_name()
    packs: list[dict[str, Any]] = []
    for name in sorted(discover()):
        try:
            p = open_pack(name)
            packs.append(
                {
                    "name": name,
                    "origin": p.origin,
                    "description": p.description,
                    "sha256": p.sha256,
                    "error": None,
                }
            )
        except HardwareError as e:
            packs.append({"name": name, "origin": None, "description": "", "sha256": None, "error": str(e)})
    items: list[dict[str, Any]] = []
    if any(p["name"] == active and p["error"] is None for p in packs):
        items = [it.to_json() for it in readiness(open_pack(active))]
    return {
        "schema": "qcsope.datapacks/0.1",
        "active": active,
        "decided_by": by,
        "packs": packs,
        "readiness": items,
        "n_real": sum(it["status"] == "real" for it in items),
    }
