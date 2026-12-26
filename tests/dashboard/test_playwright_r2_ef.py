"""R2 E-15、H-07、I-07：點擊成因、run 的警告與元件模型性質的標示，在瀏覽器中檢查。

R2 E-15, H-07, I-07: the cause of clicks, the warnings of a run and the label of component-model properties, checked in
a browser.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("uvicorn")
pytest.importorskip("playwright.sync_api")

from dashboard_helpers import READY, chromium, open_page, serving, show_page

from qcsope.backends import MockLab, RealBackend
from qcsope.experiment.presets import device_path
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device

WARNINGS = [
    "QEC-W001: above the threshold",
    "[verify] a constant",
    "[override] a value",
    "[CRITICAL] a limit",
]


@pytest.fixture(scope="module")
def server(runs_v2: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    root = tmp_path_factory.mktemp("runs_r2_ef")
    for name in ("h-p1", "qec-p2", "experiments-fast"):
        shutil.copytree(runs_v2 / name, root / name)
    for name in ("h-p1", "qec-p2"):
        f = shutil.copytree(root / name, root / f"{name}-warned") / "manifest.json"
        man = json.loads(f.read_text(encoding="utf-8"))
        f.write_text(json.dumps({**man, "warnings": WARNINGS}), encoding="utf-8")
        f = root / name / "manifest.json"
        f.write_text(json.dumps({**man, "warnings": ["[verify] a constant"]}), encoding="utf-8")
    dev = load_device(device_path("p1_lab_bench"), preset="literature_2026")
    h = QuantumCircuit(1, 1, name="h").h(0).measure(0, 0)
    RealBackend(dev, MockLab(dev)).run(h, 500).result().save(root / "lab")
    with serving(root) as url:
        yield url


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with chromium() as b:
        yield b


def _names(page: Any, chart: str) -> list[str]:
    return page.evaluate(f"() => document.querySelector('#{chart}').data.map((t) => t.name)")  # type: ignore[no-any-return]


def _choose(page: Any, run: str, page_name: str) -> None:
    page.evaluate("() => { delete document.body.dataset.ready; }")
    page.select_option("#run-select", run)
    page.wait_for_selector(f"body[data-ready='{page_name}']", timeout=READY)


def test_r2_e_15_the_cause_of_a_lab_click_is_unknown(server: str, browser: Any) -> None:
    page, errors = open_page(browser, f"{server}/?run=lab#run", "run")
    assert _names(page, "chart-events") == ["未知（實驗室量測）unknown (lab data)"]
    _choose(page, "h-p1", "run")
    assert "光子 photon" in _names(page, "chart-events")
    assert not any("unknown" in n for n in _names(page, "chart-events"))
    assert errors == []
    page.close()


@pytest.mark.parametrize(("page_name", "run"), [("results", "h-p1"), ("qec", "qec-p2")])
def test_r2_h_07_the_page_lists_the_warnings_of_the_run(
    server: str, browser: Any, page_name: str, run: str
) -> None:
    page, errors = open_page(browser, f"{server}/?run={run}-warned#{page_name}", page_name)
    box = page.locator(f"#{page_name}-warnings")
    # 逐項記錄只在 manifest；[CRITICAL] 在橫幅 / per-item records stay in the manifest, [CRITICAL] is in the banner
    assert box.inner_text().strip() == "⚠ QEC-W001: above the threshold"
    assert "a limit" in page.locator("#critical-warnings").inner_text()
    _choose(page, run, page_name)
    assert not box.is_visible()
    assert not page.locator("#critical-warnings").is_visible()
    assert errors == []
    page.close()


def test_r2_i_07_a_property_of_the_component_model_is_labelled(server: str, browser: Any) -> None:
    page, errors = open_page(browser, f"{server}/?run=experiments-fast#experiments", "experiments")
    e7 = page.eval_on_selector_all(
        "#preset-select option", "els => els.find((e) => e.textContent.includes('E7')).value"
    )
    page.select_option("#preset-select", e7)
    names = _names(page, "chart-preset")
    assert "indistinguishability_M (元件模型 model)" in names
    assert "hom_visibility" in names
    assert "indistinguishability_M (元件模型 model):" in page.locator("#preset-trend").inner_text()
    show_page(page, "run")
    assert errors == []
    page.close()
