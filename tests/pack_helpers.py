"""測試用的「真實」資料包（廠商與數值皆虛構）/ 'real' data packs for tests (fictional vendor and values)."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml

SNSPD_SPECS: dict[str, Any] = {
    "system_efficiency": {"min": 0.80, "typ": 0.85, "max": 0.90},
    "dark_count_rate": {"typ": 90, "max": 200, "unit": "Hz"},
    "reset_time": {"typ": 31, "unit": "ns"},
    "timing_jitter_fwhm": {"typ": 45, "unit": "ps"},
}


def part_doc(ctype: str, number: str, specs: Mapping[str, Any], **extra: Any) -> dict[str, Any]:
    """一個零件檔的內容 / the contents of one part file."""
    return {
        "part_schema": "1.0",
        "manufacturer": "TestVendor",
        "part_number": number,
        "datasheet": {"revision": "A", "date": "2026-01-01"},
        "lifecycle": "active",
        "profile": f"{ctype}/1.0",
        "specs": copy.deepcopy(dict(specs)),
        **extra,
    }


def write_pack(
    root: Path,
    name: str,
    parts: Mapping[str, Mapping[str, Any]] | None = None,
    device: str = "*",
    entry: Mapping[str, Any] | None = None,
    **top: Any,
) -> Path:
    """寫出 ``root/name`` 資料包 / write the pack ``root/name``.

    Args:
        parts: 檔名 → 零件檔內容 / file stem → part file contents.
        entry: ``devices[device]`` 的內容 / contents of ``devices[device]``.
    """
    d = root / name
    (d / "parts").mkdir(parents=True, exist_ok=True)
    for stem, doc in (parts or {}).items():
        (d / f"parts/{stem}.part.yaml").write_text(yaml.safe_dump(dict(doc)), encoding="utf-8")
    doc = {
        "datapack_schema": "1.0",
        "name": name,
        "origin": "real",
        "devices": {device: dict(entry or {})},
        **top,
    }
    (d / "datapack.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    return d


def use_packs(root: Path, monkeypatch: pytest.MonkeyPatch, active: str = "standin") -> None:
    """讓 ``root`` 內的資料包可被找到並選用 / make the packs under ``root`` discoverable and select one."""
    monkeypatch.setenv("QCSOPE_DATAPACKS", str(root))
    monkeypatch.setenv("QCSOPE_HOME", str(root / "_home"))
    monkeypatch.setenv("QCSOPE_DATAPACK", active)
    # 同一個行程中先前的測試切換過的資料包，不算在這個測試裡 / forget the packs that earlier tests of this process
    # switched to
    monkeypatch.setattr("qcsope.integration.datapack._SET_HERE", [])
