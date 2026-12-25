"""晶片熱串擾網路的資料（spec §7.4）：由 QHDL ``thermal`` 區塊與加熱功率求鄰近相移器的溫升。

Chip thermal-crosstalk network (spec §7.4): temperature rise of neighbouring shifters from the QHDL
``thermal`` block and the heater powers::

    ΔT_target = Σ_heater R_th[target, heater] · P_heater          (off-diagonal R_th only)

QHDL（design 層，計入 design hash）/ QHDL (design layer, part of the design hash)::

    thermal:
      crosstalk:
        - {heater: mzi_a.internal_phase, target: mzi_b.internal_phase, r_th: {value: 400, unit: K/W}}

calibration overlay 可用相同格式的 ``thermal`` 區塊覆蓋 R_th（``thermal_crosstalk`` 校正流程的輸出）。
A calibration overlay may override R_th with a ``thermal`` block of the same format (the output of the
``thermal_crosstalk`` routine). 自身 R_th（對角元素）屬於相移器 template / the diagonal belongs to
the shifter template.

結果以環境鍵 ``<target>.crosstalk_delta_T`` 交給相移器模型（L2 起生效）。
The result reaches the shifter models as ``<target>.crosstalk_delta_T`` (effective from L2).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from qcsope.errors import QHDLError, choices
from qcsope.hardware.model import ComponentDecl
from qcsope.units import parse_quantity

__all__ = ["CrosstalkLink", "crosstalk_environment", "parse_crosstalk"]


@dataclass(frozen=True, slots=True)
class CrosstalkLink:
    """一條熱串擾 / one crosstalk link.

    Attributes:
        heater: 加熱的相移器 ``元件.相移器`` / heated shifter.
        target: 受影響的相移器 / affected shifter.
        r_th: 互熱阻 R_th[target, heater]（K/W）/ mutual thermal resistance.
        uncertainty: 不確定度（K/W）/ uncertainty.
        source_layer: ``design`` 或 ``calibration`` / layer of origin.
    """

    heater: str
    target: str
    r_th: float
    uncertainty: float | None = None
    source_layer: str = "design"

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "heater": self.heater,
            "target": self.target,
            "r_th": {"value": self.r_th, "unit": "K/W"},
        }
        if self.uncertainty is not None:
            out["r_th"]["uncertainty"] = self.uncertainty
        return out


def _is_shifter(path: str, components: Mapping[str, ComponentDecl]) -> bool:
    """``path`` 是裝置上可加熱的相移器：有 ``power`` 控制的元件或 MZI 臂 / a heated shifter on the device:
    a component, or an MZI's shifter, that has a ``power`` control."""
    cid, _, shifter = path.partition(".")
    comp = components.get(cid)
    return comp is not None and (f"{shifter}.power" if shifter else "power") in comp.spec.layer_fields(
        "runtime"
    )


def _shifters(components: Mapping[str, ComponentDecl]) -> list[str]:
    """裝置上所有可加熱的相移器 / every heated shifter of the device."""
    return [
        f"{cid}.{name}".removesuffix(".power")
        for cid, comp in components.items()
        for name in comp.spec.layer_fields("runtime")
        if name == "power" or name.endswith(".power")
    ]


def _r_th(raw: Any, source_layer: str) -> tuple[float, float | None]:
    if not isinstance(raw, Mapping):
        raise QHDLError(
            "QHDL-E011",
            f"r_th 必須是 {{value, unit: K/W}}：{raw!r}",
            f"r_th must be {{value, unit: K/W}}, got {raw!r}",
            "寫成例如 r_th: {value: 120, unit: K/W}",
            "write e.g. r_th: {value: 120, unit: K/W}",
        )
    r = parse_quantity(raw, "K/W")
    unc = None
    if "uncertainty" in raw:
        unc = parse_quantity({"value": raw["uncertainty"], "unit": raw.get("unit", "1")}, "K/W")
    # 量測值在雜訊內可略小於 0；設計值不可 / a measured value may lie below 0 within its noise, a design
    # value may not
    floor = -5.0 * (unc or 0.0) if source_layer == "calibration" else 0.0
    if not floor <= r < math.inf or (unc is not None and not 0.0 <= unc < math.inf):
        raise QHDLError(
            "QHDL-E006",
            f"r_th = {r:g} K/W 不合物理",
            f"r_th = {r:g} K/W is not physical",
            "r_th 與 uncertainty 都必須是有限的非負值；校正得到的 r_th 最多可低於 0 五個 uncertainty",
            "r_th and its uncertainty must be finite and non-negative; a calibrated r_th may lie below 0 "
            "by at most 5 uncertainties",
        )
    return r, unc


def parse_crosstalk(
    block: Any, source_layer: str, components: Mapping[str, ComponentDecl]
) -> tuple[CrosstalkLink, ...]:
    """解析 ``thermal`` 區塊 / parse a ``thermal`` block.

    Raises:
        QHDLError: QHDL-E012，參照不存在的元件或相移器、或格式錯誤；QHDL-E010／E011，``r_th`` 的單位或寫法；
            QHDL-E006，負的 ``r_th`` / unknown component or shifter, or malformed entry (E012); unit or
            form of ``r_th`` (E010 / E011); negative ``r_th`` (E006).
    """
    if block is None:
        return ()
    items = block.get("crosstalk", []) if isinstance(block, Mapping) else None
    if not isinstance(items, list):
        raise QHDLError(
            "QHDL-E012",
            "thermal.crosstalk 必須是清單",
            "thermal.crosstalk must be a list",
            "寫成 crosstalk: 底下以 - 開頭的項目，每項為 {heater, target, r_th}",
            "write items that start with - under crosstalk:, each {heater, target, r_th}",
        )
    out = []
    for it in items:
        if not isinstance(it, Mapping) or not {"heater", "target", "r_th"} <= set(it):
            raise QHDLError(
                "QHDL-E012",
                "每條 crosstalk 需要 heater、target、r_th",
                "each crosstalk entry needs heater, target and r_th",
                "例如 {heater: mzi_q0.internal_phase, target: mzi_q0.external_phase, r_th: {value: 120, "
                "unit: K/W}}",
                "e.g. {heater: mzi_q0.internal_phase, target: mzi_q0.external_phase, r_th: {value: 120, "
                "unit: K/W}}",
            )
        for key in ("heater", "target"):
            # <元件>.<相移器>（MZI 內的相移器）或獨立相移器的 <元件> / <component>.<shifter> (a shifter
            # inside an MZI) or the <component> id of a standalone phase shifter
            if not _is_shifter(str(it[key]), components):
                raise QHDLError(
                    "QHDL-E012",
                    f"thermal.crosstalk 的 {key} '{it[key]}' 不是 <元件>.<相移器> 或獨立相移器 <元件>",
                    f"thermal.crosstalk {key} '{it[key]}' is not <component>.<shifter> or a standalone "
                    "shifter <component>",
                    f"可用的相移器：{choices(_shifters(components), it[key])}",
                    f"available shifters: {choices(_shifters(components), it[key])}",
                )
        r, unc = _r_th(it["r_th"], source_layer)
        out.append(CrosstalkLink(str(it["heater"]), str(it["target"]), r, unc, source_layer))
    return tuple(out)


def crosstalk_environment(links: Sequence[CrosstalkLink], power_of: Mapping[str, float]) -> dict[str, float]:
    """``<target>.crosstalk_delta_T`` = Σ R_th · P_heater / environment keys from heater powers.

    Args:
        links: 串擾鏈 / crosstalk links.
        power_of: 相移器 → 加熱功率（W）/ shifter → heater power (W).
    """
    out: dict[str, float] = {}
    for ln in links:
        key = f"{ln.target}.crosstalk_delta_T"
        out[key] = out.get(key, 0.0) + ln.r_th * float(power_of.get(ln.heater, 0.0))
    return out
