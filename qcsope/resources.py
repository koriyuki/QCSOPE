"""隨套件附上的資料檔：``devices/``（裝置與 preset）與 ``data/``（文獻數據）。

Data files shipped with the package: ``devices/`` (devices and presets) and ``data/`` (literature data).

**[中]** 原始碼在 repo 根目錄（spec §23.1）；wheel 把它們放在 ``qcsope/_data/``（pyproject.toml 的
``force-include``）。程式一律經由 :func:`data_dir` 尋找，不自行推算 repo 根目錄。
**[EN]** The sources live in the repository root (spec §23.1); a wheel carries them as ``qcsope/_data/``
(``force-include`` in pyproject.toml). Code finds them through :func:`data_dir` and never works out the
repository root by itself.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

__all__ = ["data_dir"]

_PACKAGE = Path(__file__).resolve().parent


def data_dir(name: Literal["devices", "data"]) -> Path:
    """``devices/`` 或 ``data/`` 的位置：wheel 用套件內的，否則用 repo 的。
    The location of ``devices/`` or ``data/``: inside the package for a wheel, else in the repository."""
    packaged = _PACKAGE / "_data" / name
    return packaged if packaged.is_dir() else _PACKAGE.parent / name
