"""範例與工具的輸出在 Windows 的系統編碼下不會當掉（bug.md UI-21）。

Examples and tools do not crash when their output uses a Windows system encoding (bug.md UI-21).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _run(args: list[str], cwd: Path, encoding: str) -> str:
    path = os.pathsep.join([str(ROOT), os.environ.get("PYTHONPATH", "")])
    env = {**os.environ, "PYTHONIOENCODING": encoding, "PYTHONPATH": path, "QCSOPE_SMOKE": "1"}
    p = subprocess.run([sys.executable, *args], cwd=cwd, env=env, capture_output=True, check=False)
    assert p.returncode == 0, p.stderr.decode(encoding, "replace")
    return p.stdout.decode(encoding)


@pytest.mark.parametrize("encoding", ["cp950", "cp1252"])
def test_bug_ui_21_examples_print_in_any_encoding(encoding: str) -> None:
    code = "import _common; print('sin²(0.5) → 頻率 Δ')"  # 每個範例都匯入 _common / every example imports it
    out = _run(["-c", code], ROOT / "examples", encoding)
    assert "?" in out
    assert "sin" in out


def test_bug_ui_21_example_runs_in_cp950() -> None:
    assert "encoding = polarization" in _run(["02_polarization_qubit.py"], ROOT / "examples", "cp950")


def test_bug_ui_21_every_example_uses_the_shared_settings() -> None:
    for f in sorted((ROOT / "examples").glob("[0-9][0-9]_*.py")):
        assert "from _common import" in f.read_text(encoding="utf-8"), f.name


def test_bug_ui_21_tool_prints_in_any_encoding() -> None:
    assert "AC-15.4" in _run(["tools/lint_shared_interfaces.py"], ROOT, "cp1252")
