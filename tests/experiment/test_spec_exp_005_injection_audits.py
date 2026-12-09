"""SPEC-EXP-005 與 SPEC-QHDL-005 條件 4（spec §18）：靜態稽核。

* ``qcsope.experiment`` 的 AST 稽核掃描整個套件（含 ``experiment/core/`` 子套件）。
* 除 ``tests/experiment/``、``tests/dashboard/`` 與 ``qcsope/experiment/`` 本身外，任何程式碼都不得
  呼叫 ``with_injections()``。

The AST audit of ``qcsope.experiment`` covers sub-packages; nothing outside ``tests/experiment/``,
``tests/dashboard/`` and ``qcsope/experiment/`` calls ``with_injections()``.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALLOWED = ("qcsope/experiment/", "tests/experiment/", "tests/dashboard/")
SCANNED = ("qcsope", "tests", "examples", "tools", "plugins")


def _calls(path: Path) -> list[int]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        n.lineno
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and (
            (isinstance(n.func, ast.Attribute) and n.func.attr == "with_injections")
            or (isinstance(n.func, ast.Name) and n.func.id == "with_injections")
        )
    ]


def test_spec_qhdl_005_with_injections_only_in_experiment_code() -> None:
    bad: list[str] = []
    for top in SCANNED:
        for path in (ROOT / top).rglob("*.py"):
            rel = path.relative_to(ROOT).as_posix()
            if rel.startswith(ALLOWED) or "/build/" in rel:
                continue
            bad += [f"{rel}:{ln}" for ln in _calls(path)]
    assert not bad, bad


def test_spec_exp_005_audit_reaches_the_core_subpackage() -> None:
    from test_ac_13_1_injection import ROOT as AUDIT_ROOT

    files = {
        p.relative_to(AUDIT_ROOT).as_posix() for p in (AUDIT_ROOT / "qcsope" / "experiment").rglob("*.py")
    }
    assert "qcsope/experiment/core/experiment.py" in files
    assert "qcsope/experiment/core/effects.py" in files
    src = (Path(__file__).parent / "test_ac_13_1_injection.py").read_text(encoding="utf-8")
    assert '"experiment").rglob("*.py")' in src
    assert '"experiment").glob("*.py")' not in src
