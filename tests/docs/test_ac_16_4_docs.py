"""AC-16.4：README、範例 01–12 與雙語 API 文件完整（spec §24 CP16）。

AC-16.4: the README, examples 01–12 and the bilingual API docs are complete. Running the examples is
the e2e job's ``tools/run_examples.py`` (slow here).
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples"
CJK = re.compile(r"[一-鿿]")


def _examples() -> list[Path]:
    return sorted(EXAMPLES.glob("[0-9][0-9]_*.py"))


def test_ac_16_4_twelve_numbered_examples() -> None:
    nums = [p.name[:2] for p in _examples()]
    assert nums == [f"{k:02d}" for k in range(1, 13)]


@pytest.mark.parametrize("path", _examples(), ids=lambda p: p.name)
def test_ac_16_4_example_has_bilingual_docstring_and_smoke_mode(path: Path) -> None:
    src = path.read_text(encoding="utf-8")
    doc = ast.get_docstring(ast.parse(src)) or ""
    assert CJK.search(doc), f"{path.name}: docstring lacks zh-TW text"
    assert re.search(r"[A-Za-z]{4,} [A-Za-z]{3,}", doc), f"{path.name}: docstring lacks English text"
    assert "[中]" in doc
    assert "[EN]" in doc
    # 共用設定（裝置路徑、smoke 模式的 shot 數）/ shared settings (device paths, smoke-mode shot counts)
    assert "from _common import" in src, f"{path.name}: does not use examples/_common.py"


def test_ac_16_4_api_docs_cover_public_packages() -> None:
    api = (ROOT / "docs" / "api.md").read_text(encoding="utf-8")
    for pkg in (
        "qcsope.frontend",
        "qcsope.backends",
        "qcsope.compiler",
        "qcsope.hardware",
        "qcsope.physics",
        "qcsope.engines",
        "qcsope.kernels",
        "qcsope.calibration",
        "qcsope.experiment",
        "qcsope.analysis",
        "qcsope.qec",
        "qcsope.logical",
        "qcsope.algorithms",
        "qcsope.results",
        "qcsope.bench",
    ):
        assert f"`{pkg}`" in api, f"docs/api.md does not document {pkg}"
    assert CJK.search(api)


def test_ac_16_4_readme_mentions_cp16_tools() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for needle in ("qcsope bench", "tools/mojo_audit.py", "cpp/", "tools/run_examples.py", "docs/api.md"):
        assert needle in readme, needle


@pytest.mark.slow
def test_ac_16_4_examples_run_in_smoke_mode() -> None:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "run_examples.py")],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
