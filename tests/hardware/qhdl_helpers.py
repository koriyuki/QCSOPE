"""CP1 QHDL 測試的共用工具（以 ``import qhdl_helpers`` 使用）/ shared helpers for the CP1 QHDL tests."""

from __future__ import annotations

import copy
import datetime as dt
from pathlib import Path
from typing import Any

import yaml

# 固定的「現在」，使校正過期判斷可重現 / fixed "now" so staleness checks are reproducible
NOW = dt.datetime(2027, 3, 1, 12, 0, tzinfo=dt.UTC)

_MINIMAL: dict[str, Any] = {
    "qhdl_version": "0.2",
    "device": {"id": "mini", "architecture": "photonic"},
    "components": [
        {
            "id": "wg0",
            "type": "waveguide",
            "fidelity": "L1",
            "design": {"length": {"nominal": 10, "unit": "mm"}, "loss": {"value": 0.5, "unit": "dB/cm"}},
            "ports": {"in": {"kind": "optical_in"}, "out": {"kind": "optical_out"}},
        },
        {
            "id": "det0",
            "type": "snspd",
            "fidelity": "L1",
            "design": {"system_efficiency": 0.9},
            "ports": {"in": {"kind": "optical_in"}, "out": {"kind": "electrical_out"}},
        },
    ],
    "connections": [{"from": "wg0.out", "to": "det0.in"}],
}


def minimal_doc() -> dict[str, Any]:
    """沒有任何診斷的最小 QHDL 文件（深複本）/ minimal diagnostic-free QHDL document (deep copy)."""
    return copy.deepcopy(_MINIMAL)


def component(doc: dict[str, Any], cid: str) -> dict[str, Any]:
    """依 id 取得元件區塊 / component block by id."""
    for c in doc["components"]:
        if c["id"] == cid:
            return c  # type: ignore[no-any-return]
    raise KeyError(cid)


def write_yaml(path: Path, doc: Any) -> Path:
    """寫出 YAML（UTF-8）/ write YAML (UTF-8)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return path
