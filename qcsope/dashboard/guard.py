"""只讓本機的儀表板頁面使用 API（spec §20.2：儀表板只供本機使用）。

Keeps the API to the local dashboard page (spec §20.2: the dashboard is local).

只綁定 127.0.0.1 不夠：使用者瀏覽的任何網頁都能請瀏覽器把請求送到本機。
Binding to 127.0.0.1 is not enough, since any page the user visits can make the browser send requests there:

* DNS rebinding（別的網域名稱指向 127.0.0.1）：``Host`` 必須是本機名稱 / a foreign name that resolves to
  127.0.0.1: ``Host`` must name this machine;
* 跨站請求（CSRF）：會改變狀態的請求，``Origin`` 必須是儀表板自己，且內容必須宣告為 JSON（瀏覽器不會不經
  詢問就跨站送出這種內容）/ cross-site requests: a request that changes state must come from the dashboard's
  own origin and declare a JSON body, which browsers never send across sites without asking first.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any
from urllib.parse import SplitResult, urlsplit

__all__ = ["LOCAL_HOSTS", "LocalOnly", "content_security_policy"]

#: 可以用來開啟儀表板的主機名稱（連接埠不限）/ host names the dashboard answers to, on any port
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_INLINE_SCRIPT = re.compile(r"<script(?![^>]*\ssrc=)[^>]*>(.*?)</script>", re.DOTALL)

_Scope = MutableMapping[str, Any]
_Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
_Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]


def _split(url: str) -> SplitResult:
    try:
        return urlsplit(url)
    except ValueError:
        return SplitResult("", "", "", "", "")


def _refusal(method: str, headers: dict[str, str]) -> tuple[int, str] | None:
    """不接受時的 (狀態碼, 說明) / (status, reason) when a request is refused."""
    host = headers.get("host", "")
    if _split(f"//{host}").hostname not in LOCAL_HOSTS:
        return (
            403,
            f"儀表板只接受本機名稱，不是 '{host}' / the dashboard answers to local names only, not '{host}'",
        )
    if method in _SAFE_METHODS:
        return None
    origin = headers.get("origin")
    if origin is not None and _split(origin).netloc.lower() != host.lower():
        return 403, f"不接受來自其他網站的請求 / requests from another site are refused: {origin}"
    if headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        return 415, "內容必須是 application/json / the body must be application/json"
    return None


class LocalOnly:
    """ASGI middleware：拒絕不是由本機儀表板頁面送出的請求 / refuses requests that do not come from the local
    dashboard page (or a local program)."""

    def __init__(self, app: Callable[[_Scope, _Receive, _Send], Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: _Scope, receive: _Receive, send: _Send) -> None:
        if scope["type"] == "http":
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
            refused = _refusal(scope["method"], headers)
            if refused is not None:
                body = json.dumps({"detail": refused[1]}, ensure_ascii=False).encode("utf-8")
                head = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
                await send({"type": "http.response.start", "status": refused[0], "headers": head})
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


def content_security_policy(html: str) -> str:
    """頁面的 Content-Security-Policy：只執行套件附的腳本，加上頁面裡的 importmap（以雜湊允許）。

    The page's Content-Security-Policy: only the scripts that come with the package run, plus the page's own
    import map, allowed by its hash. Plotly 會設定行內樣式 / Plotly sets inline styles.
    """
    # 瀏覽器先把換行轉成 LF 再計算雜湊 / browsers normalise line endings to LF before hashing
    inline = (s.replace("\r\n", "\n").encode("utf-8") for s in _INLINE_SCRIPT.findall(html))
    hashes = [f"'sha256-{base64.b64encode(hashlib.sha256(s).digest()).decode()}'" for s in inline]
    return "; ".join(
        (
            "default-src 'none'",
            " ".join(["script-src 'self'", *hashes]),
            "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data: blob:",
            "connect-src 'self' data: blob:",
            "base-uri 'none'",
            "form-action 'none'",
            "frame-ancestors 'self' http://127.0.0.1:* http://localhost:*",
        )
    )
