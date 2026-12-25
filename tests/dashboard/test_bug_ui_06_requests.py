"""儀表板只接受本機頁面的請求（bug.md UI-06），頁面只執行自己的腳本（UI-07 的第二道防線）。

The dashboard answers to its own local page only (bug.md UI-06), and the page runs only its own scripts (the
second line of defence of UI-07).
"""

from __future__ import annotations

import base64
import hashlib
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from qcsope.dashboard import create_app
from qcsope.dashboard.guard import content_security_policy
from qcsope.integration.datapack import active_name

HERE = "http://127.0.0.1:8765"
JSON = {"content-type": "application/json"}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    monkeypatch.setenv("QCSOPE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("QCSOPE_DATAPACK", "standin")
    with TestClient(create_app(tmp_path / "runs", None), base_url=HERE) as c:
        yield c


@pytest.mark.parametrize(
    "host", ["127.0.0.1:8765", "localhost:8765", "LOCALHOST:9000", "[::1]:8765", "localhost"]
)
def test_bug_ui_06_local_names_are_accepted(client: Any, host: str) -> None:
    assert client.get("/api/runs", headers={"host": host}).status_code == 200
    ok = client.post("/api/datapacks", content='{"use": "standin"}', headers={"host": host, **JSON})
    assert ok.status_code == 200


@pytest.mark.parametrize(
    "host", ["evil.example:8765", "127.0.0.1.evil.example", "localhost.evil.example", "", "["]
)
def test_bug_ui_06_other_names_are_refused(client: Any, host: str) -> None:
    """DNS rebinding：別的網域名稱指向 127.0.0.1 / a foreign name that resolves to 127.0.0.1."""
    for path in ("/", "/api/runs", "/api/datapacks", "/static/app.js", "/docs"):
        r = client.get(path, headers={"host": host})
        assert r.status_code == 403, path
        assert "local names" in r.json()["detail"]


@pytest.mark.parametrize(
    "origin", ["http://localhost:8999", "https://evil.example", "http://127.0.0.1:1", "null", "http://["]
)
@pytest.mark.parametrize("path", ["/api/datapacks", "/api/experiments"])
def test_bug_ui_06_other_origins_cannot_change_anything(client: Any, origin: str, path: str) -> None:
    r = client.post(path, content='{"use": "public"}', headers={"origin": origin, **JSON})
    assert r.status_code == 403
    assert active_name()[0] == "standin"


def test_bug_ui_06_a_change_needs_a_json_body(client: Any) -> None:
    """瀏覽器不經詢問就能跨站送出的內容類型都不接受 / content types that a browser sends across sites unasked."""
    body = '{"use": "public"}'
    for ctype in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x", ""):
        r = client.post("/api/datapacks", content=body, headers={"content-type": ctype})
        assert r.status_code == 415, ctype
    assert active_name()[0] == "standin"


def test_bug_ui_06_the_page_and_local_programs_can_switch(client: Any) -> None:
    body = '{"use": "public"}'
    page = {"origin": HERE, "content-type": "application/json; charset=utf-8"}
    assert client.post("/api/datapacks", content=body, headers=page).json()["active"] == "public"
    # curl、requests 等不送 Origin / programs such as curl send no Origin
    assert client.post("/api/datapacks", json={"use": "standin"}).json()["active"] == "standin"


def test_bug_ui_07_the_page_allows_only_its_own_scripts(client: Any) -> None:
    r = client.get("/")
    policy = dict(d.strip().split(" ", 1) for d in r.headers["content-security-policy"].split(";"))
    assert policy["default-src"] == "'none'"
    assert "unsafe" not in policy["script-src"]
    inline = re.findall(r"<script type=\"importmap\">(.*?)</script>", r.text, re.DOTALL)
    assert len(inline) == 1
    digest = base64.b64encode(hashlib.sha256(inline[0].encode()).digest()).decode()
    assert policy["script-src"].split() == ["'self'", f"'sha256-{digest}'"]
    # Windows 上檔案可能是 CRLF；瀏覽器以 LF 計算 / files may have CRLF on Windows; browsers hash with LF
    assert content_security_policy(r.text.replace("\n", "\r\n")) == content_security_policy(r.text)
