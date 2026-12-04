"""EDR-2026-001 DEF-SPEC-001 / DEF-ENG-012：受控詞彙必須與 spec §27.H 一致，且不得靜默過濾。

DEF-SPEC-001 / DEF-ENG-012: the controlled vocabulary must match spec §27.H and undefined terms are
never silently dropped.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from qcsope.provenance.trace import ApproximationStep
from qcsope.provenance.vocabulary import (
    DISCARDED_INFORMATION,
    check_discarded,
    check_effects,
)

ROOT = Path(__file__).resolve().parents[2]
REMOVED = (
    "failure_basis_choice",
    "inter_edge_correlations",
    "resource_state_assembly_detail",
    "boundary_conditions",
)


def _spec_row(label: str) -> set[str]:
    text = (ROOT / "spec.md").read_text(encoding="utf-8")
    sec = text[text.index("### H. Provenance") :]
    row = next(line for line in sec.splitlines() if line.startswith(f"| {label}"))
    return set(re.findall(r"`([a-z_]+)`", row))


def test_edr_discarded_vocabulary_has_no_unapproved_terms() -> None:
    """程式的丟棄資訊詞彙不含 PR #13 私增的 4 個詞 / the 4 terms added in PR #13 are gone."""
    for t in REMOVED:
        assert t not in DISCARDED_INFORMATION
        with pytest.raises(ValueError, match=r"27\.H"):
            check_discarded((t,))
        with pytest.raises(ValueError, match=r"27\.H"):
            ApproximationStep("T2", "T2", "x", (t,))


def test_edr_discarded_vocabulary_subset_of_spec() -> None:
    """程式詞彙 ⊆ spec §27.H 表格 / code vocabulary is a subset of the spec table."""
    assert set(DISCARDED_INFORMATION) <= _spec_row("丟棄的資訊")


def test_edr_effects_vocabulary_rejects_unknown() -> None:
    with pytest.raises(ValueError, match=r"27\.H"):
        check_effects(("photon_loss",))


def test_edr_no_removed_terms_in_source() -> None:
    """套件與 plugin 原始碼不再使用這 4 個詞 / no source file still uses the 4 terms."""
    hits = []
    for base in (ROOT / "qcsope", ROOT / "plugins"):
        for p in base.rglob("*.py"):
            src = p.read_text(encoding="utf-8")
            hits.extend(f"{p.relative_to(ROOT)}:{t}" for t in REMOVED if f'"{t}"' in src)
    assert not hits, hits


def test_edr_no_silent_vocabulary_filtering() -> None:
    """不得以 ``if e in PHYSICAL_EFFECTS`` 之類的推導式靜默丟棄詞彙（DEF-ENG-012）/ no comprehension
    silently filters terms by membership in the vocabulary."""
    bad = []
    for p in (ROOT / "qcsope").rglob("*.py"):
        if p.name == "vocabulary.py":
            continue
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.comprehension):
                for cond in node.ifs:
                    names = {n.id for n in ast.walk(cond) if isinstance(n, ast.Name)}
                    if names & {"PHYSICAL_EFFECTS", "DISCARDED_INFORMATION"}:
                        bad.append(f"{p.relative_to(ROOT)}:{cond.lineno}")
    assert not bad, bad
