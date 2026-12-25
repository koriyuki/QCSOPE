"""以瀏覽器測試儀表板的共用工具 / shared helpers to test the dashboard in a browser."""

from __future__ import annotations

import importlib
import os
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, NoReturn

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


def unavailable(reason: str) -> NoReturn:
    """略過瀏覽器測試；``QCSOPE_REQUIRE_CHROMIUM=1`` 時改為失敗，CI 才不會在沒有瀏覽器時仍然通過。

    Skip a browser test; with ``QCSOPE_REQUIRE_CHROMIUM=1`` it fails, so that a CI job without a browser is
    not green."""
    if os.environ.get("QCSOPE_REQUIRE_CHROMIUM") == "1":
        pytest.fail(f"QCSOPE_REQUIRE_CHROMIUM=1：{reason}", pytrace=False)
    pytest.skip(reason, allow_module_level=True)


def need_browser_packages() -> None:
    """在模組開頭呼叫：缺少儀表板或 playwright 套件時略過整個模組 / call at the top of a module: the whole
    module is skipped when the dashboard packages or playwright are missing."""
    for name in ("fastapi", "uvicorn", "playwright.sync_api"):
        try:
            importlib.import_module(name)
        except ImportError as e:
            unavailable(f"無法匯入 / cannot import {name}: {e}")


@contextmanager
def chromium() -> Iterator[Any]:
    """headless Chromium；無法啟動時見 `unavailable` / headless Chromium; see `unavailable` when it cannot start."""
    from playwright import sync_api

    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(
                args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
            )
        except Exception as e:  # pragma: no cover - 依環境而定 / environment dependent
            unavailable(f"chromium 無法啟動 / cannot launch chromium: {e}")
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
