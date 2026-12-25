"""狀態層 overlay 檔（spec §6.1、§6.3）：``*.fab.yaml``、``*.instance.yaml``、``*.cal.yaml``。

State-layer overlay files (spec §6.1, §6.3): ``*.fab.yaml``, ``*.instance.yaml``, ``*.cal.yaml``.

格式 / Format::

    layer: calibration                       # fabrication | instance | calibration
    applies_to: {design_hash: "sha256:…", instance_id: chip_0042}
    instance_id: chip_0042                   # instance overlays only / 只用於 instance overlay
    lot: sin_lot_2027A                       # fabrication overlays only (optional)
    entries:
      wg_003.loss: {value: 0.52, unit: dB/cm, uncertainty: 0.02,
                    calibrated_at: "2027-03-01T09:00:00Z", routine: cutback}
      mzi_q0.internal_phase: {offset: {value: 0.12, unit: rad, uncertainty: 0.01},
                              calibrated_at: "2027-03-01T09:00:00Z", routine: mzi_fringe}
    thermal:                                 # calibration overlays only / 只用於 calibration overlay
      crosstalk:
        - {heater: mzi_a.internal_phase, target: mzi_b.internal_phase,
           r_th: {value: 410, unit: K/W, uncertainty: 12}}

    attestation:                             # 由量測資料擬合時（TwinBuilder 寫入）/ written by TwinBuilder
      {origin: hardware, dataset_sha256: "…", routines: [cutback]}

``entries`` 的鍵為 ``<元件 id>.<欄位路徑>``，值與 QHDL 中該層的寫法相同。
Entry keys are ``<component id>.<field path>``; values are written exactly as in that layer of a
QHDL file.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml

from qcsope.hardware.diagnostics import DiagnosticList
from qcsope.hardware.yamlio import load_file
from qcsope.jsontypes import JSONObject

__all__ = [
    "CalibrationOverlay",
    "FabricationOverlay",
    "InstanceOverlay",
    "Overlay",
    "load_overlay",
    "overlay_from_mapping",
]

OverlayLayer = Literal["fabrication", "instance", "calibration"]
_OVERLAY_KEYS = frozenset(
    {
        "qhdl_overlay",
        "layer",
        "applies_to",
        "instance_id",
        "lot",
        "entries",
        "description",
        "thermal",
        "attestation",
    }
)


@dataclass(frozen=True, slots=True)
class Overlay:
    """一份 overlay 檔 / one overlay file.

    Attributes:
        layer: 狀態層 / state layer.
        entries: ``元件.欄位`` → 原始 YAML 值 / ``component.field`` → raw YAML value.
        design_hash: ``applies_to.design_hash``（可省略）/ optional.
        applies_to_instance: ``applies_to.instance_id``（可省略）/ optional.
        instance_id: instance overlay 定義的實體 id / instance id defined by an instance overlay.
        lot: 製程批次 / process lot.
        source: 檔案路徑 / file path.
        origin: 資料來源：``"file"``（從 overlay 檔載入，沒有實測證明）、或由
            ``RealBackend.calibrate`` 在 ``"hardware"`` / ``"simulation"`` / ``"mocklab"`` 實驗室上量得
            （spec §4.5：只有真實硬體的量測可聲稱 V3）/ where the data came from: an overlay file (no
            attestation of measurement), or a calibration run on hardware, a simulated lab or MockLab
            (spec §4.5: only measurements of real hardware may claim V3). ``"example"`` 是隨附的示意值，
            使用真實資料包時略過 / ``"example"`` marks shipped illustrative values, left out when a real
            data pack is in use.
    """

    layer: OverlayLayer
    entries: JSONObject
    design_hash: str | None = None
    applies_to_instance: str | None = None
    instance_id: str | None = None
    lot: str | None = None
    source: str = ""
    extra: JSONObject = field(default_factory=dict)
    origin: str = "file"


# 型別別名，與 spec §6.3 的名稱一致 / aliases matching spec §6.3 names
FabricationOverlay = Overlay
InstanceOverlay = Overlay
CalibrationOverlay = Overlay


def overlay_from_mapping(doc: Any, source: str, diags: DiagnosticList) -> Overlay | None:
    """由已載入的 YAML 物件建立 overlay；錯誤寫入 ``diags``。
    Build an overlay from a loaded YAML object; errors go to ``diags``."""
    if not isinstance(doc, Mapping):
        diags.add(
            "QHDL-E011",
            "overlay 檔必須是對應表",
            "an overlay file must be a mapping",
            source,
            f"第一層要有 layer: 與 entries:，目前是 {type(doc).__name__}",
            f"the outermost level holds layer: and entries:, but here it is a {type(doc).__name__}",
        )
        return None
    extra = sorted(set(doc) - _OVERLAY_KEYS)
    if extra:
        diags.add(
            "QHDL-E013",
            f"overlay 含未知鍵 {extra}",
            f"overlay has unknown keys {extra}",
            source,
            f"元件的值要放在 entries: 之下；可用的鍵：{', '.join(sorted(_OVERLAY_KEYS))}",
            f"component values belong under entries:; available keys: {', '.join(sorted(_OVERLAY_KEYS))}",
        )
    layer = doc.get("layer")
    if layer not in ("fabrication", "instance", "calibration"):
        diags.add(
            "QHDL-E011",
            "overlay 的 layer 必須是 fabrication、instance 或 calibration",
            "overlay layer must be fabrication, instance or calibration",
            source,
            f"目前為 {layer!r}；製程抽樣用 fabrication，單一晶片的量測用 instance，校正結果用 calibration",
            f"got {layer!r}; use fabrication for process spreads, instance for measurements of one chip, "
            "calibration for calibration results",
        )
        return None
    entries = doc.get("entries", {})
    if not isinstance(entries, Mapping) or not all(isinstance(k, str) and "." in k for k in entries):
        diags.add(
            "QHDL-E011",
            "entries 必須是 {<元件>.<欄位>: 值}",
            "entries must be {<component>.<field>: value}",
            source,
            "例如 entries: {wg_003.loss: {value: 0.5, unit: dB/cm}}",
            "e.g. entries: {wg_003.loss: {value: 0.5, unit: dB/cm}}",
        )
        return None
    applies = doc.get("applies_to", {}) or {}
    if not isinstance(applies, Mapping):
        diags.add(
            "QHDL-E011",
            "applies_to 必須是對應表",
            "applies_to must be a mapping",
            source,
            "寫成例如 applies_to: {design_hash: <Device.design_hash() 的值>}",
            "write e.g. applies_to: {design_hash: <the value of Device.design_hash()>}",
        )
        return None
    instance_id = doc.get("instance_id")
    if layer == "instance" and not isinstance(instance_id, str):
        diags.add(
            "QHDL-E011",
            "instance overlay 需要 instance_id",
            "an instance overlay needs instance_id",
            source,
            "加上這片晶片的名稱，例如 instance_id: chip-07；同片晶片的校正 overlay 以 "
            "applies_to.instance_id 指向它",
            "add the name of the chip, e.g. instance_id: chip-07; a calibration overlay of that chip "
            "names it in applies_to.instance_id",
        )
        return None
    dh = applies.get("design_hash")
    ai = applies.get("instance_id")
    return Overlay(
        layer=layer,
        entries=dict(entries),
        design_hash=str(dh) if dh is not None else None,
        applies_to_instance=str(ai) if ai is not None else None,
        instance_id=str(instance_id) if instance_id is not None else None,
        lot=str(doc["lot"]) if doc.get("lot") is not None else None,
        source=source,
        extra={"thermal": doc["thermal"]} if doc.get("thermal") is not None else {},
        origin=_attested_origin(doc.get("attestation"), source, diags),
    )


def _attested_origin(att: Any, source: str, diags: DiagnosticList) -> str:
    """``attestation`` 說明 overlay 由哪一份量測資料擬合而得；沒有時為 ``"file"``（最多 V2）。
    ``attestation`` names the measurement dataset the overlay was fitted to; without it the origin is
    ``"file"`` (at most V2)."""
    if att is None:
        return "file"
    if isinstance(att, Mapping) and att.get("origin") == "example":
        return (
            "example"  # 隨附的示意值，不是任何晶片的量測 / shipped illustrative values, measured on no chip
        )
    sha = att.get("dataset_sha256") if isinstance(att, Mapping) else None
    origin = att.get("origin") if isinstance(att, Mapping) else None
    if origin not in ("hardware", "simulation", "mocklab") or not (
        isinstance(sha, str) and re.fullmatch(r"[0-9A-Fa-f]{64}", sha)
    ):
        diags.add(
            "QHDL-E011",
            "attestation 需要 origin（hardware／simulation／mocklab）與 dataset_sha256（64 位十六進位）",
            "attestation needs origin (hardware / simulation / mocklab) and dataset_sha256 (64 hex digits)",
            source,
            "attestation 由校正流程寫入，請勿手改；手寫的 overlay 移除整個 attestation 區塊",
            "the calibration routines write this block, so do not edit it; remove the whole attestation "
            "from a hand-written overlay",
        )
        return "file"
    return str(origin)


def load_overlay(path: str | Path) -> Overlay:
    """載入 overlay 檔；格式錯誤時拋出 QHDLValidationError。
    Load an overlay file; raises QHDLValidationError on malformed input."""
    p = Path(path)
    diags = DiagnosticList()
    try:
        doc = load_file(p)
    except (OSError, yaml.YAMLError) as exc:
        diags.add(
            "QHDL-E011",
            f"無法讀取 overlay：{exc}",
            f"cannot read overlay: {exc}",
            str(p),
            "確認路徑存在、可讀取，且內容是合法的 YAML（以空格縮排）",
            "make sure the path exists and can be read, and that the file is valid YAML (indented with "
            "spaces)",
        )
        diags.raise_if_errors()
        raise AssertionError("unreachable") from exc  # pragma: no cover
    ov = overlay_from_mapping(doc, str(p), diags)
    diags.raise_if_errors()
    assert ov is not None
    return ov
