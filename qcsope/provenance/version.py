"""套件版本（不經頂層套件匯入，避免層級循環）/ package version without importing the top-level package."""

from __future__ import annotations

from functools import cache
from importlib.metadata import PackageNotFoundError, version

__all__ = ["qcsope_version"]


@cache
def qcsope_version() -> str:
    """已安裝的 qcsope 版本 / installed qcsope version."""
    try:
        return version("qcsope")
    except PackageNotFoundError:  # pragma: no cover - 未安裝 / not installed
        return "0.0.0+unknown"
