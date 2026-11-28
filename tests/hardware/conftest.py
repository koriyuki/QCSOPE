"""CP1 QHDL 測試的 fixtures / fixtures for the CP1 QHDL tests."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from qhdl_helpers import NOW, write_yaml

from qcsope.hardware import Diagnostic, validate_qhdl


@pytest.fixture
def write_device(tmp_path: Path) -> Callable[..., Path]:
    """寫出裝置檔與（可選）overlay 檔 / write a device file and optional overlay files."""

    def _write(doc: dict[str, Any], name: str = "dev.qhdl.yaml", files: dict[str, Any] | None = None) -> Path:
        for rel, content in (files or {}).items():
            write_yaml(tmp_path / rel, content)
        return write_yaml(tmp_path / name, doc)

    return _write


@pytest.fixture
def codes_of(write_device: Callable[..., Path]) -> Callable[..., list[str]]:
    """回傳文件經 validate_qhdl 的診斷碼 / diagnostic codes of a document via validate_qhdl."""

    def _codes(doc: dict[str, Any], files: dict[str, Any] | None = None) -> list[str]:
        diags: list[Diagnostic] = validate_qhdl(write_device(doc, files=files), now=NOW)
        return [d.code for d in diags]

    return _codes
