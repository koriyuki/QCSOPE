"""寫入前的安全限制（spec §12.6.4 規則 3）/ safety limits checked before every write (spec §12.6.4 rule 3).

限制來自 design 層：MZI 與相移器的加熱器 ``range``、雷射的 ``average_power``（上限）、EO 調變器的
±1.5 V_π。資料包的 ``safety`` 檔補上 design 沒有的項目（Stark 電壓、平移台行程、旋轉台角度），也可以
收緊 design 的範圍，但不能放寬。沒有任何限制的欄位一律拒絕寫入。
Limits come from the design layer: heater ``range`` of MZIs and phase shifters, the laser's
``average_power`` (upper bound) and ±1.5 V_π of EO modulators. The data pack's ``safety`` file supplies
what the design lacks (Stark voltage, stage travel, mount angle) and may tighten, never widen, a design
range. A field without any limit is refused.

``safety`` 檔 / file::

    safety_schema: "1.0"
    limits:
      "type:qd_single_photon_source.stark_voltage": {min: -1.5, max: 1.5, unit: V}
      "path_h1.delay_stage": {min: -20, max: 20, unit: mm}

鍵是 ``type:<元件型別>.<欄位>`` 或 ``<元件 id>.<欄位>``（後者優先），欄位見 :data:`WRITABLE`。對不到任何可寫入欄位的鍵是
錯誤：默默忽略等於以為有保護。Keys are ``type:<component type>.<field>`` or ``<component id>.<field>`` (the
latter wins); :data:`WRITABLE` lists the fields. A key that matches no writable field is an error, since
ignoring it would leave a protection that is believed to exist.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from qcsope.errors import HardwareError, QCSOPEError, choices
from qcsope.hardware import Device
from qcsope.hardware.yamlio import load_file
from qcsope.units import parse_quantity, unit_example

__all__ = [
    "EO_V_PI_FACTOR",
    "WRITABLE",
    "Limit",
    "SafetyLimits",
    "is_control",
    "load_safety_file",
    "range_text",
    "with_unit",
]

#: 沒有另外指定時 EO 驅動電壓的上限（V_π 的倍數）；eo_vpi 掃描到 1.3 V_π / the EO drive limit in units of
#: V_π unless stated otherwise; eo_vpi sweeps to 1.3 V_π
EO_V_PI_FACTOR = 1.5
SAFETY_SCHEMA = "1.0"
_DIMENSION = {
    "stark_voltage": "V",
    "voltage": "V",
    "delay_stage": "m",
    "fast_axis_angle": "rad",
    "average_power": "W",
    "power": "W",
}
#: 顯示用的單位，與 ``safety`` 檔常用的相同 / units for display, those usual in a ``safety`` file
_SHOWN = {"V": (1.0, "V"), "m": (1e3, "mm"), "rad": (180.0 / math.pi, "deg"), "W": (1e3, "mW")}
#: 元件型別 → 驅動可寫入的類比欄位 / component type → the analogue fields a driver can write
WRITABLE: Mapping[str, tuple[str, ...]] = {
    "mzi": ("internal_phase.power", "external_phase.power"),
    "thermo_optic_phase_shifter": ("power",),
    "eo_phase_modulator": ("voltage",),
    "qd_single_photon_source": ("stark_voltage",),
    "free_space_path": ("delay_stage",),
    "half_wave_plate": ("fast_axis_angle",),
    "quarter_wave_plate": ("fast_axis_angle",),
    "pulsed_laser": ("average_power",),
}


@dataclass(frozen=True, slots=True)
class Limit:
    """允許範圍（SI）與來源 / the allowed range (SI) and where it comes from."""

    lo: float
    hi: float
    source: str

    def within(self, other: Limit) -> Limit:
        """兩個範圍的交集 / the intersection of two ranges."""
        return Limit(max(self.lo, other.lo), min(self.hi, other.hi), f"{self.source} ∩ {other.source}")


class SafetyLimits:
    """每個可寫入欄位的限制 / the limit of every writable field.

    Args:
        limits: ``元件.欄位`` → 限制 / ``component.field`` → limit.
    """

    def __init__(self, limits: Mapping[str, Limit]) -> None:
        self.limits = dict(limits)

    @staticmethod
    def from_device(device: Device, file_limits: Mapping[str, Limit] | None = None) -> SafetyLimits:
        """由 design 層與 ``safety`` 檔建立 / build from the design layer and the ``safety`` file.

        Raises:
            HardwareError: HW-E001，兩個來源的範圍沒有交集；HW-E010，檔案的鍵對不到可寫入的欄位 / the two
                sources do not overlap; a key of the file matches no writable field.
        """
        design = _design_limits(device)
        extra: dict[str, Limit] = {}
        for selector, lim in sorted(
            (file_limits or {}).items(), key=lambda kv: not kv[0].startswith("type:")
        ):
            head, _, fld = selector.partition(".")
            if head.startswith("type:"):
                ctype = head[5:]
                ids = [c for c, d in device.components.items() if d.type == ctype]
            elif head in device.components:
                ctype, ids = device.components[head].type, [head]
            else:
                raise HardwareError(
                    "HW-E010",
                    f"安全限制 '{selector}'（{lim.source}）沒有作用：裝置 '{device.id}' 沒有元件 '{head}'",
                    f"the safety limit '{selector}' ({lim.source}) has no effect: device '{device.id}' has no "
                    f"component '{head}'",
                    "更正元件 id，或以 type:<型別> 涵蓋同型的全部元件（不支援萬用字元）；別的裝置的限制請放在它自己的資料包",
                    "correct the id, or cover every component of a type with type:<type> (globs are not supported); "
                    "limits of another device belong in that device's data pack",
                )
            _check_field(selector, ctype, fld, lim.source)
            extra.update({f"{cid}.{fld}": lim for cid in ids})
        out = dict(design)
        for path, lim in extra.items():
            derived = design.get(path)
            if derived is not None and not derived.source.startswith("default:"):
                lim = derived.within(lim)
            if lim.lo > lim.hi:
                raise HardwareError(
                    "HW-E001",
                    f"{path} 的安全範圍是空的（{lim.source}）",
                    f"the safety range of {path} is empty ({lim.source})",
                    "資料包的安全檔與 QHDL 的 range 沒有交集；放寬其中之一，使兩者重疊",
                    "the safety file of the data pack and the range in the QHDL do not overlap; correct "
                    "one of them",
                )
            out[path] = lim
        return SafetyLimits(out)

    def check(self, component: str, field: str, value_si: float) -> None:
        """檢查一次寫入 / check one write.

        Raises:
            HardwareError: HW-E001，超出範圍、不是有限值，或沒有已知的限制 / out of range, not finite, or no
                known limit.
        """
        path = f"{component}.{field}"
        lim = self.limits.get(path)
        if lim is None:
            raise HardwareError(
                "HW-E001",
                f"{path} 沒有安全限制，拒絕寫入",
                f"{path} has no safety limit; the write is refused",
                "在資料包的 safety 檔加入這個欄位",
                "add this field to the data pack's safety file",
            )
        # 掃描端點的捨入誤差不算超出 / rounding at a sweep's end point is not a violation
        tol = 1e-9 * max(abs(lim.lo), abs(lim.hi))
        if not math.isfinite(value_si) or not lim.lo - tol <= value_si <= lim.hi + tol:
            raise HardwareError(
                "HW-E001",
                f"{path} = {value_si:.6g} 超出安全範圍 [{lim.lo:.6g}, {lim.hi:.6g}]（{lim.source}）",
                f"{path} = {value_si:.6g} is outside the safe range [{lim.lo:.6g}, {lim.hi:.6g}] ({lim.source})",
                f"改用範圍內的值；確認硬體能承受後，才放寬 {lim.source} 的限制",
                f"use a value inside the range; widen the limit in {lim.source} only after confirming that "
                "the hardware can take it",
            )


def is_control(path: str) -> bool:
    """``元件.欄位`` 是否為驅動可寫入的類比控制量 / whether ``component.field`` is an analogue control that a driver
    writes."""
    return path.rsplit(".", 1)[-1] in _DIMENSION


def range_text(path: str, lo: float, hi: float) -> str:
    """給人確認的一行：控制量與範圍 / one line for a person to approve: a control and its range."""
    what = "關／開 off/on" if path.endswith(".emission") else f"{with_unit(path, lo)} … {with_unit(path, hi)}"
    return f"  {path:<40} {what}"


def with_unit(path: str, value_si: float) -> str:
    """``元件.欄位`` 的值與單位 / a value of ``component.field`` with its unit, e.g. ``10 mW``."""
    scale, unit = _SHOWN[_DIMENSION[path.rsplit(".", 1)[-1]]]
    return f"{value_si * scale:.6g} {unit}"


def _check_field(selector: str, ctype: str, fld: str, source: str) -> None:
    fields = WRITABLE.get(ctype, ())
    if fld not in fields:
        raise HardwareError(
            "HW-E010",
            f"安全限制 '{selector}'（{source}）沒有作用：{ctype} 沒有可寫入的欄位 '{fld}'",
            f"the safety limit '{selector}' ({source}) has no effect: {ctype} has no writable field '{fld}'",
            f"可寫入：{', '.join(fields) or '無'}",
            f"writable: {', '.join(fields) or 'none'}",
        )


def _design_limits(device: Device) -> dict[str, Limit]:
    out: dict[str, Limit] = {}
    for cid, comp in device.components.items():
        design = comp.layer("design")
        for name, fv in design.items():
            rng = fv.range_si
            if rng is None:
                continue
            fld = f"{name.removeprefix('control.')}.power" if fv.kind == "control" else name
            out[f"{cid}.{fld}"] = Limit(rng[0], rng[1], fv.source_ref or "design")
        power = design.get("average_power")
        if comp.type == "pulsed_laser" and power is not None and power.value_si is not None:
            out[f"{cid}.average_power"] = Limit(0.0, power.value_si, power.source_ref or "design")
        v_pi = design.get("v_pi")
        if comp.type == "eo_phase_modulator" and v_pi is not None and v_pi.value_si is not None:
            v = EO_V_PI_FACTOR * abs(v_pi.value_si)
            out[f"{cid}.voltage"] = Limit(-v, v, f"default: ±{EO_V_PI_FACTOR:g} v_pi")
    return out


def load_safety_file(path: str | Path) -> dict[str, Limit]:
    """讀取 ``safety`` 檔 / read a ``safety`` file.

    Raises:
        HardwareError: HW-E010，格式錯誤 / malformed.
    """
    p = Path(path)

    def bad(zh: str, en: str, hint_zh: str, hint_en: str) -> HardwareError:
        return HardwareError("HW-E010", f"{p.name}：{zh}", f"{p.name}: {en}", hint_zh, hint_en)

    try:
        doc: Any = load_file(p)
    except (OSError, yaml.YAMLError) as exc:
        raise bad(
            f"無法讀取（{exc}）",
            f"cannot be read ({exc})",
            "確認 datapack.yaml 中 safety 的路徑，以及檔案是合法的 YAML",
            "check the safety path in datapack.yaml and that the file is valid YAML",
        ) from exc
    if not isinstance(doc, Mapping) or str(doc.get("safety_schema")) != SAFETY_SCHEMA:
        raise bad(
            f'需要 safety_schema: "{SAFETY_SCHEMA}"',
            f'needs safety_schema: "{SAFETY_SCHEMA}"',
            "在檔案最上層加上這一行；舊格式的檔案要先改寫",
            "add this line at the top level of the file, and convert a file in an older format first",
        )
    limits = doc.get("limits") or {}
    if not isinstance(limits, Mapping):
        raise bad(
            "limits 必須是對應表",
            "limits must be a mapping",
            "寫成 limits: 底下縮排的 <元件>.<欄位>: {min: 0, max: 60, unit: mW}",
            "write indented <component>.<field>: {min: 0, max: 60, unit: mW} lines under limits:",
        )
    out: dict[str, Limit] = {}
    for key, raw in limits.items():
        head, _, fld = str(key).partition(".")
        leaf = fld.rsplit(".", 1)[-1]
        if leaf not in _DIMENSION:
            raise bad(
                f"'{key}' 不是可寫入的欄位",
                f"'{key}' is not a writable field",
                f"鍵的格式為 <元件>.<欄位>，欄位以這些結尾：{choices(_DIMENSION, leaf)}",
                f"keys read <component>.<field>, and the field ends in one of {choices(_DIMENSION, leaf)}",
            )
        try:
            unit = raw["unit"]
            lo, hi = (
                parse_quantity({"value": raw[k], "unit": unit}, _DIMENSION[leaf]) for k in ("min", "max")
            )
        except (KeyError, TypeError, QCSOPEError) as exc:
            raise bad(
                f"'{key}' 需要 min、max 與 {_DIMENSION[leaf]} 類的 unit（{exc}）",
                f"'{key}' needs min, max and a unit of kind {_DIMENSION[leaf]} ({exc})",
                f"寫成例如 '{key}': {{min: 0, max: 1, unit: {unit_example(_DIMENSION[leaf])}}}",
                f"write e.g. '{key}': {{min: 0, max: 1, unit: {unit_example(_DIMENSION[leaf])}}}",
            ) from exc
        if not (math.isfinite(lo) and math.isfinite(hi) and lo <= hi):
            raise bad(
                f"'{key}' 的範圍不合法",
                f"'{key}' has an invalid range",
                f"目前 min 為 {raw['min']}、max 為 {raw['max']}；給有限且 min ≤ max 的值",
                f"min is {raw['min']} and max is {raw['max']}; give finite values with min ≤ max",
            )
        if head.startswith("type:"):  # 元件 id 要有裝置才能檢查 / ids can only be checked with a device
            _check_field(str(key), head[5:], fld, p.name)
        out[str(key)] = Limit(lo, hi, f"{p.name}:{key}")
    return out
