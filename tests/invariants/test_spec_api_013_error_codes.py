"""SPEC-API-013：程式碼用到的每個錯誤碼都登記在 spec §27.B（或其所指的定義章節）。

SPEC-API-013: every error code used in the code is registered in spec §27.B, either as its own row or
under a range row (``PIR-E001..E005``) or a prefix row whose defining section lists it (``QHDL-E/W`` →
§6.6, ``COMP-E`` → §10.9).
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CODE = re.compile(r"\b([A-Z]+)-([EWI])(\d{3})\b")


def _section(text: str, start: str, end: str) -> str:
    i = text.index(start)
    return text[i : text.index(end, i)]


def _spec() -> tuple[str, str, dict[str, str]]:
    text = (ROOT / "spec.md").read_text(encoding="utf-8")
    index = _section(text, "### B. 錯誤碼總表", "### C. ")
    sections = {
        "QHDL": _section(text, "### 6.6 ", "\n## 7."),
        "COMP": _section(text, "### 10.9 ", "\n## 11."),
    }
    return text, index, sections


def _registered(code: str, index: str, sections: dict[str, str]) -> bool:
    m = CODE.fullmatch(code)
    assert m is not None
    prefix, kind, num = m.group(1), m.group(2), int(m.group(3))
    if re.search(rf"^\| {re.escape(code)} \|", index, re.M):
        return True
    for lo, hi in re.findall(rf"{prefix}-{kind}(\d{{3}})\.\.{kind}(\d{{3}})", index):
        if int(lo) <= num <= int(hi):
            return True
    prefix_row = re.search(rf"^\| {prefix}-(?:{kind}|E/W) \|", index, re.M)
    return bool(prefix_row) and prefix in sections and code in sections[prefix]


def _codes_in_code() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for root in ("qcsope", "plugins"):
        for path in (ROOT / root).rglob("*.py"):
            for m in CODE.finditer(path.read_text(encoding="utf-8")):
                found.setdefault(m.group(0), set()).add(str(path.relative_to(ROOT)))
    return found


def test_spec_api_013_every_code_is_registered() -> None:
    _, index, sections = _spec()
    codes = _codes_in_code()
    assert codes  # 掃描確實找到碼 / the scan does find codes
    missing = {c: sorted(p) for c, p in codes.items() if not _registered(c, index, sections)}
    assert not missing, missing


def test_spec_api_013_rows_are_unique() -> None:
    _, index, _ = _spec()
    rows = re.findall(r"^\| ([A-Z]+-[EW]\d{3}) \|", index, re.M)
    assert len(rows) == len(set(rows))


def test_spec_api_013_detects_unregistered_codes() -> None:
    _, index, sections = _spec()
    assert not _registered("BACK-E999", index, sections)
    assert not _registered("COMP-E999", index, sections)
    assert _registered("PIR-E003", index, sections)
