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

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from qcsope.errors import QHDLError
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


def parse_crosstalk(block: Any, source_layer: str, components: Sequence[str]) -> tuple[CrosstalkLink, ...]:
    """解析 ``thermal`` 區塊 / parse a ``thermal`` block.

    Raises:
        QHDLError: QHDL-E012，參照不存在的元件或格式錯誤 / unknown component or malformed entry.
    """
    if block is None:
        return ()
    items = block.get("crosstalk", []) if isinstance(block, Mapping) else None
    if not isinstance(items, list):
        raise QHDLError("QHDL-E012", "thermal.crosstalk 必須是清單", "thermal.crosstalk must be a list")
    out = []
    for it in items:
        if not isinstance(it, Mapping) or not {"heater", "target", "r_th"} <= set(it):
            raise QHDLError(
                "QHDL-E012",
                "每條 crosstalk 需要 heater、target、r_th",
                "each crosstalk entry needs heater, target and r_th",
            )
        for key in ("heater", "target"):
            # <元件>.<相移器>（MZI 內的相移器）或獨立相移器的 <元件> / <component>.<shifter> (a shifter
            # inside an MZI) or the <component> id of a standalone phase shifter
            cid = str(it[key]).split(".", 1)[0]
            if cid not in components:
                raise QHDLError(
                    "QHDL-E012",
                    f"thermal.crosstalk 的 {key} '{it[key]}' 不是 <元件>.<相移器> 或獨立相移器 <元件>",
                    f"thermal.crosstalk {key} '{it[key]}' is not <component>.<shifter> or a standalone "
                    "shifter <component>",
                )
        r = it["r_th"]
        unc = (
            parse_quantity({"value": r["uncertainty"], "unit": r["unit"]}, "K/W")
            if "uncertainty" in r
            else None
        )
        out.append(
            CrosstalkLink(
                str(it["heater"]),
                str(it["target"]),
                parse_quantity({"value": r["value"], "unit": r["unit"]}, "K/W"),
                unc,
                source_layer,
            )
        )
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
