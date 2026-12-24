"""以瀏覽器測試儀表板的共用工具 / shared helpers to test the dashboard in a browser."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

READY = 60_000


@contextmanager
def serving(runs: Path, devices: Path | None = None) -> Iterator[str]:
    """在背景執行緒啟動儀表板，回傳網址 / the dashboard in a background thread; yields its URL."""
    import uvicorn

    from qcsope.dashboard import HOST, create_app

    with socket.socket() as s:
        s.bind((HOST, 0))
        port = int(s.getsockname()[1])
    app = create_app(runs) if devices is None else create_app(runs, devices)
    srv = uvicorn.Server(uvicorn.Config(app, host=HOST, port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(200):
        if srv.started:
            break
        time.sleep(0.05)
    assert srv.started
    try:
        yield f"http://{HOST}:{port}"
    finally:
        srv.should_exit = True
        th.join(timeout=10)


@contextmanager
def chromium() -> Iterator[Any]:
    """headless Chromium；無法啟動時略過測試 / headless Chromium; the test is skipped when it cannot start."""
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(
                args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
            )
        except Exception as e:  # pragma: no cover - 依環境而定 / environment dependent
            pytest.skip(f"chromium 無法啟動 / cannot launch chromium: {e}")
        yield b
        b.close()


def open_page(browser: Any, url: str, page_name: str) -> tuple[Any, list[str]]:
    """開啟一頁並等它畫完；回傳 (頁面, 主控台錯誤) / open a page, wait until it is drawn; (page, console errors)."""
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    errors: list[str] = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url)
    page.wait_for_selector(f"body[data-ready='{page_name}']", timeout=READY)
    return page, errors


def show_page(page: Any, page_name: str) -> None:
    """切換到另一頁並等它畫完 / go to another page and wait until it is drawn."""
    page.evaluate("() => { delete document.body.dataset.ready; }")
    page.click(f"nav a[data-page='{page_name}']")
    page.wait_for_selector(f"body[data-ready='{page_name}']", timeout=READY)
