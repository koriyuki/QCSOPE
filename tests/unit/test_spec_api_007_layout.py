"""SPEC-API-007（spec §23.1、§24.4）：目錄結構與 workflow。

SPEC-API-007 (spec §23.1, §24.4): repository layout and workflows.
"""

from __future__ import annotations

from pathlib import Path

from qcsope.dashboard import static_dir

ROOT = Path(__file__).resolve().parents[2]


def test_spec_api_007_web_frontend_is_served() -> None:
    assert (ROOT / "web" / "index.html").is_file()
    assert not (ROOT / "qcsope" / "dashboard" / "static").exists()
    assert (static_dir() / "index.html").is_file()


def test_spec_api_007_workflows() -> None:
    wf = ROOT / ".github" / "workflows"
    assert {p.name for p in wf.glob("*.yml")} >= {"ci.yml", "nightly.yml", "bench.yml"}
    nightly = (wf / "nightly.yml").read_text(encoding="utf-8")
    # nightly 與 ci 一樣安裝 plug-in / nightly installs the plug-ins like ci
    assert "pip install -e plugins/qcsope-superconducting -e plugins/qcsope-trapped-ion" in nightly
