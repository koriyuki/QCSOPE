"""SPEC-API-013：動態防線（``FORBIDDEN_CALLERS``）與 import-linter 的靜態合約涵蓋相同的物理層模組（spec §24.3）。

SPEC-API-013: the dynamic guard (``FORBIDDEN_CALLERS``) covers the same physical-tier modules as the
static import-linter contract (spec §24.3).
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from qcsope.gatedefs import FORBIDDEN_CALLERS

ROOT = Path(__file__).resolve().parents[2]


def test_spec_api_013_forbidden_callers_match_static_contract() -> None:
    doc = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    contracts = doc["tool"]["importlinter"]["contracts"]
    ideal = [c for c in contracts if "qcsope.gatedefs" in c.get("forbidden_modules", ())]
    assert len(ideal) == 1
    assert set(FORBIDDEN_CALLERS) == set(ideal[0]["source_modules"])


def test_spec_api_013_ci_runs_every_test_with_forbid_ideal() -> None:
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert 'QCSOPE_FORBID_IDEAL: "1"' in ci
