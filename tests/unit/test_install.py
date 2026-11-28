"""AC-00.1：安裝與匯入 / install and import (spec §25.2 CP0)."""

from __future__ import annotations

import importlib
import subprocess
import sys

import pytest

import qcsope

SUBPACKAGES = [
    "qcsope.units",
    "qcsope.rng",
    "qcsope.errors",
    "qcsope.kernels",
    "qcsope.kernels.registry",
    "qcsope.hardware",
    "qcsope.physics",
    "qcsope.engines",
    "qcsope.engines.t0",
    "qcsope.engines.t1",
    "qcsope.engines.t2",
    "qcsope.engines.t3",
    "qcsope.channels",
    "qcsope.channels.extraction",
    "qcsope.compiler",
    "qcsope.backends",
    "qcsope.results",
    "qcsope.qec",
    "qcsope.logical",
    "qcsope.algorithms",
    "qcsope.analysis",
    "qcsope.experiment",
    "qcsope.calibration",
    "qcsope.validation",
    "qcsope.gatedefs",
    "qcsope.integration",
    "qcsope.dashboard",
    "qcsope.frontend",
    "qcsope.provenance",
    "qcsope.cli",
]


def test_ac_00_1_import_qcsope() -> None:
    assert qcsope.__version__
    assert not qcsope.__version__.endswith("+unknown"), "package must be installed (pip install -e .)"
    for name in qcsope.__all__:
        assert hasattr(qcsope, name)


@pytest.mark.parametrize("module", SUBPACKAGES)
def test_ac_00_1_subpackage_importable(module: str) -> None:
    mod = importlib.import_module(module)
    doc = mod.__doc__ or ""
    # 雙語 docstring：至少含一個 CJK 字元與一個 ASCII 字母 / bilingual: CJK + Latin text
    assert any("一" <= ch <= "鿿" for ch in doc), f"{module} docstring lacks Chinese"
    assert any(ch.isascii() and ch.isalpha() for ch in doc), f"{module} docstring lacks English"


def test_ac_00_1_supported_python() -> None:
    assert sys.version_info >= (3, 11)


def test_ac_00_1_cli_version() -> None:
    out = subprocess.run(
        [sys.executable, "-m", "qcsope.cli", "--version"], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == f"qcsope {qcsope.__version__}"


def test_cli_main_help(capsys: pytest.CaptureFixture[str]) -> None:
    from qcsope.cli import main

    assert main([]) == 0
    assert "qcsope" in capsys.readouterr().out


def test_py_typed_marker_present() -> None:
    from importlib.resources import files

    assert files("qcsope").joinpath("py.typed").is_file()
