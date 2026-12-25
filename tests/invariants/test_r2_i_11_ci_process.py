"""R2-I-11：CI 的覆蓋率下限、必須有瀏覽器的旗標、checkpoint 標籤（spec §24.4、§24.5、§25.1）。

R2-I-11: the coverage floor of the CI, the flag that requires a browser, and the checkpoint tags
(spec §24.4, §24.5, §25.1).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml
from dashboard_helpers import unavailable

ROOT = Path(__file__).resolve().parents[2]


def _steps(job: str) -> list[dict[str, Any]]:
    wf = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    return list(wf["jobs"][job]["steps"])


def _check(report: Path, floor: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "tools/check_coverage.py"), str(report), "--floor", str(floor)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        check=False,
    )


def test_r2_i_11_the_test_job_has_a_line_coverage_floor() -> None:
    steps = _steps("test")
    runs = [str(s.get("run", "")) for s in steps]
    measured = next(i for i, r in enumerate(runs) if "--cov-report=xml" in r)
    checked = next(i for i, r in enumerate(runs) if "tools/check_coverage.py coverage.xml --floor" in r)
    assert checked > measured
    assert "if" not in steps[checked]
    assert not steps[checked].get("continue-on-error")
    floor = float(runs[checked].split("--floor")[1])
    assert 93.9 <= floor < 100.0  # 只能調高 / may only be raised


def test_r2_i_11_coverage_below_the_floor_fails(tmp_path: Path) -> None:
    report = tmp_path / "coverage.xml"
    # 行 90 %，行＋分支合併為 80 %：比較的是行覆蓋率 / lines 90 %, lines and branches combined 80 %: the line
    # coverage is compared
    report.write_text(
        '<coverage lines-valid="1000" lines-covered="900" line-rate="0.9" branches-valid="1000" '
        'branches-covered="700" branch-rate="0.7"/>',
        encoding="utf-8",
    )
    ok, low = _check(report, 90.0), _check(report, 90.1)
    assert ok.returncode == 0, ok.stderr
    assert low.returncode == 1
    assert "90.00" in low.stdout
    report.write_text("<coverage/>", encoding="utf-8")
    empty = _check(report, 1.0)
    assert empty.returncode != 0
    assert "no executable lines" in empty.stderr


def test_r2_i_11_the_browser_job_requires_chromium(monkeypatch: pytest.MonkeyPatch) -> None:
    browser = [s for s in _steps("e2e") if "pytest tests/dashboard" in str(s.get("run", ""))]
    assert browser
    assert all(s["env"]["QCSOPE_REQUIRE_CHROMIUM"] == "1" for s in browser)
    monkeypatch.setenv("QCSOPE_REQUIRE_CHROMIUM", "1")
    with pytest.raises(pytest.fail.Exception, match="no browser"):
        unavailable("no browser")
    monkeypatch.delenv("QCSOPE_REQUIRE_CHROMIUM")
    with pytest.raises(pytest.skip.Exception, match="no browser"):
        unavailable("no browser")


def test_r2_i_11_browser_tests_only_skip_through_the_helper() -> None:
    """自行略過的瀏覽器測試會繞過旗標 / a browser test that skips on its own bypasses the flag."""
    files = sorted((ROOT / "tests/dashboard").glob("test_playwright_*.py"))
    assert len(files) >= 3
    for f in files:
        text = f.read_text(encoding="utf-8")
        assert "need_browser_packages()" in text, f.name
        assert "chromium()" in text, f.name
        assert ".chromium.launch" not in text, f.name
        assert not re.search(r"importorskip\(.(fastapi|uvicorn|playwright)", text), f.name


def test_r2_i_11_every_checkpoint_of_the_spec_has_a_tag_line() -> None:
    checkpoints = set(re.findall(r"^\| CP(\d+) \|", (ROOT / "spec.md").read_text(encoding="utf-8"), re.M))
    tags = re.findall(
        r"^git tag -f cp(\d{2}) ([0-9a-f]{40}) ",
        (ROOT / "tools/tag_checkpoints.sh").read_text(encoding="utf-8"),
        re.M,
    )
    assert sorted(int(n) for n, _ in tags) == sorted(int(n) for n in checkpoints)
    assert len({sha for _, sha in tags}) == len(tags)
