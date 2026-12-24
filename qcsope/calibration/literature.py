"""文獻校準資料（spec §22，``data/literature/``）/ literature calibration data.

每筆數據 / each datum: ``{key, doi, quantity, value, uncertainty, conditions, verified, verified_by,
verified_on}``。只有 ``verified`` 的數據可作為 CI 閘門 / only verified data may gate CI.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from qcsope.hardware.yamlio import safe_load
from qcsope.jsontypes import JSONObject
from qcsope.resources import data_dir

__all__ = [
    "DEFAULT_LITERATURE_DIR",
    "LiteratureDatum",
    "LiteraturePaper",
    "ModelLimitation",
    "load_literature",
]

DEFAULT_LITERATURE_DIR = data_dir("data") / "literature"
#: 只要求量級的容差文字 / tolerance texts that ask only for the order of magnitude
_ORDER = ("order", "order_of_magnitude")


@dataclass(frozen=True, slots=True)
class ModelLimitation:
    """已知且已量化的模型偏差（§22：誠實呈現，不用 xfail）/ a known, quantified model deviation.

    Attributes:
        applies_to: ``{"component_type", "fidelity"}`` 或 ``{"primitive"}`` / where it applies.
        predicted: 模型在論文條件下的預測（測試鎖定此值）/ the model's prediction under the paper's
            conditions (pinned by a test).
        reason_zh / reason_en: 偏差的物理原因 / physical reason for the deviation.
    """

    applies_to: Mapping[str, str]
    predicted: float
    reason_zh: str
    reason_en: str


@dataclass(frozen=True, slots=True)
class LiteratureDatum:
    """一筆文獻數據 / one literature datum."""

    key: str
    paper: str
    doi: str
    quantity: str
    value: float
    uncertainty: float | None
    tolerance: float | str | None
    conditions: JSONObject
    source: str
    verified: bool
    verified_by: str | None
    verified_on: str | None
    limitation: ModelLimitation | None = None

    def bound(self, sim_std: float = 0.0) -> float:
        """允許的偏差：2σ(文獻 ⊕ 模擬)，或註明的容差（取較大者）；只要求量級的數據沒有不確定度時為 0
        / allowed deviation; 0 for an order-of-magnitude datum without an uncertainty."""
        sigma = ((self.uncertainty or 0.0) ** 2 + sim_std**2) ** 0.5
        tol = self.tolerance if isinstance(self.tolerance, int | float) else 0.0
        return float(max(2.0 * sigma, float(tol)))

    def deviation(self, predicted: float) -> float:
        """預測與文獻之差，以允許偏差為單位（絕對值 > 1 即超出 §22 容差）/ deviation in units of the bound.

        只要求量級、又沒有不確定度的數據（容差 ``order``／``order_of_magnitude``）允許一個數量級：回傳
        log₁₀(預測／文獻)。An order-of-magnitude datum without an uncertainty (tolerance ``order`` or
        ``order_of_magnitude``) allows one decade: the result is log₁₀(predicted / literature).

        Raises:
            ValueError: 量級比較的數值不是正的，或這筆數據沒有不確定度也沒有可用的容差 / a non-positive
                value in an order-of-magnitude comparison, or a datum with neither an uncertainty nor a
                usable tolerance.
        """
        bound = self.bound()
        if bound > 0.0:
            return (predicted - self.value) / bound
        name = f"{self.paper} {self.key}"
        if self.tolerance not in _ORDER:
            raise ValueError(
                f"{name} 沒有不確定度也沒有可用的容差（{self.tolerance!r}），無法評估偏差 / {name} has neither "
                f"an uncertainty nor a usable tolerance ({self.tolerance!r}) to judge a deviation by"
            )
        if not (predicted > 0.0 and self.value > 0.0):
            raise ValueError(
                f"{name}：量級比較需要正值 / an order-of-magnitude comparison needs positive values "
                f"(got {predicted!r} vs {self.value!r})"
            )
        return math.log10(predicted / self.value)


@dataclass(frozen=True, slots=True)
class LiteraturePaper:
    """一篇論文：數據與重現條件 / one paper: data and model conditions."""

    name: str
    doi: str
    data: Mapping[str, LiteratureDatum]
    from_paper: JSONObject = field(default_factory=dict)
    fitted: JSONObject = field(default_factory=dict)
    # L2 重現條件：``scheme``（激發方案）、``from_paper``、``fitted``，鍵為 QHDL 參數名 /
    # L2 reproduction conditions: ``scheme``, ``from_paper`` and ``fitted``, keyed by QHDL parameter
    l2: JSONObject = field(default_factory=dict)


def _limitation(raw: Mapping[str, Any] | None) -> ModelLimitation | None:
    if not raw:
        return None
    return ModelLimitation(
        {str(k): str(v) for k, v in (raw.get("applies_to") or {}).items()},
        float(raw["predicted"]),
        str(raw["reason_zh"]),
        str(raw["reason_en"]),
    )


def load_literature(directory: Path | None = None) -> dict[str, LiteraturePaper]:
    """讀取所有 YAML（論文名稱 → 內容）/ load every YAML file (paper name → content)."""
    out: dict[str, LiteraturePaper] = {}
    for path in sorted((directory or DEFAULT_LITERATURE_DIR).glob("*.yaml")):
        doc = safe_load(path.read_text(encoding="utf-8"))
        name, doi = str(doc["paper"]), str(doc["doi"])
        data = {}
        for d in doc.get("data", []):
            data[str(d["key"])] = LiteratureDatum(
                key=str(d["key"]),
                paper=name,
                doi=doi,
                quantity=str(d["quantity"]),
                value=float(d["value"]),
                uncertainty=None if d.get("uncertainty") is None else float(d["uncertainty"]),
                tolerance=d.get("tolerance"),
                conditions=dict(d.get("conditions") or {}),
                source=str(d.get("source", "")),
                verified=bool(d.get("verified", False)),
                verified_by=d.get("verified_by"),
                verified_on=None if d.get("verified_on") is None else str(d["verified_on"]),
                limitation=_limitation(d.get("model_limitation")),
            )
        model = doc.get("model") or {}
        out[name] = LiteraturePaper(
            name,
            doi,
            data,
            dict(model.get("from_paper") or {}),
            dict(model.get("fitted") or {}),
            dict(model.get("l2") or {}),
        )
    return out
