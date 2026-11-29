"""文獻校準資料（spec §22，``data/literature/``）/ literature calibration data.

每筆數據 / each datum: ``{key, doi, quantity, value, uncertainty, conditions, verified, verified_by,
verified_on}``。只有 ``verified`` 的數據可作為 CI 閘門 / only verified data may gate CI.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from qcsope.hardware.yamlio import safe_load

__all__ = ["DEFAULT_LITERATURE_DIR", "LiteratureDatum", "LiteraturePaper", "load_literature"]

DEFAULT_LITERATURE_DIR = Path(__file__).resolve().parents[2] / "data" / "literature"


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
    conditions: Mapping[str, Any]
    source: str
    verified: bool
    verified_by: str | None
    verified_on: str | None

    def bound(self, sim_std: float = 0.0) -> float:
        """允許的偏差：2σ(文獻 ⊕ 模擬)，或註明的容差（取較大者）/ allowed deviation."""
        sigma = ((self.uncertainty or 0.0) ** 2 + sim_std**2) ** 0.5
        tol = self.tolerance if isinstance(self.tolerance, int | float) else 0.0
        return float(max(2.0 * sigma, float(tol)))


@dataclass(frozen=True, slots=True)
class LiteraturePaper:
    """一篇論文：數據與重現條件 / one paper: data and model conditions."""

    name: str
    doi: str
    data: Mapping[str, LiteratureDatum]
    from_paper: Mapping[str, Any] = field(default_factory=dict)
    fitted: Mapping[str, Any] = field(default_factory=dict)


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
            )
        model = doc.get("model") or {}
        out[name] = LiteraturePaper(
            name, doi, data, dict(model.get("from_paper") or {}), dict(model.get("fitted") or {})
        )
    return out
