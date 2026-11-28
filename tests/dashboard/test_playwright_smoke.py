"""儀表板 v1 的 Playwright 煙霧測試（AC-09.4）：每頁載入無 console error、圖表數量正確。

Playwright smoke test of dashboard v1 (AC-09.4): every page loads without console errors and shows the
expected number of charts.
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("uvicorn")
sync_api = pytest.importorskip("playwright.sync_api")

PAGES = {"results": 2, "noise": 2, "failures": 2}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def server(runs_dir: Path) -> Iterator[str]:
    import uvicorn

    from qcsope.dashboard import HOST, create_app

    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(create_app(runs_dir), host=HOST, port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(200):
        if srv.started:
            break
        time.sleep(0.05)
    assert srv.started
    yield f"http://{HOST}:{port}"
    srv.should_exit = True
    th.join(timeout=10)


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # pragma: no cover - 依環境而定 / environment dependent
            pytest.skip(f"chromium 無法啟動 / cannot launch chromium: {e}")
        yield b
        b.close()


def _open(browser: Any, url: str) -> tuple[Any, list[str]]:
    page = browser.new_page()
    errors: list[str] = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url)
    return page, errors


@pytest.mark.parametrize(("name", "n_charts"), sorted(PAGES.items()))
def test_ac_09_4_page_loads_with_charts(server: str, browser: Any, name: str, n_charts: int) -> None:
    page, errors = _open(browser, f"{server}/?run=bell-full#{name}")
    page.wait_for_selector(f"body[data-ready='{name}']", timeout=20000)
    section = page.locator(f"section[data-page='{name}']")
    assert section.is_visible()
    assert section.locator(".js-plotly-plot").count() == n_charts
    assert errors == []
    assert "effective model" in page.content()
    if name == "noise":
        assert "Shapley" in page.locator("#noise-note").inner_text()
    if name == "results":
        text = page.locator("#results-summary").inner_text()
        assert "model band" in text
        assert "statistical" in text
    page.close()


def test_ac_09_4_navigation_and_missing_documents(server: str, browser: Any) -> None:
    page, errors = _open(browser, f"{server}/?run=bell-bare#results")
    page.wait_for_selector("body[data-ready='results']", timeout=20000)
    page.click("nav a[data-page='noise']")
    page.wait_for_selector("body[data-ready='noise']", timeout=20000)
    assert "no noise budget" in page.locator("#noise-note").inner_text()
    page.click("nav a[data-page='failures']")
    page.wait_for_selector("body[data-ready='failures']", timeout=20000)
    assert page.locator("section[data-page='failures'] .empty").count() >= 1
    assert errors == []
    page.close()


def test_ac_10_4_known_answer_warning(server: str, browser: Any) -> None:
    """compiled_with_known_answer 的結果顯示警示；一般結果不顯示 / the warning shows only for
    known-answer runs."""
    page, errors = _open(browser, f"{server}/?run=shor-compiled#results")
    page.wait_for_selector("body[data-ready='results']", timeout=20000)
    warn = page.locator("#known-answer")
    assert warn.is_visible()
    assert "compiled_with_known_answer" in warn.inner_text()
    page.goto(f"{server}/?run=bell-full#results")
    page.wait_for_selector("body[data-ready='results']", timeout=20000)
    assert not page.locator("#known-answer").is_visible()
    assert errors == []
    page.close()
