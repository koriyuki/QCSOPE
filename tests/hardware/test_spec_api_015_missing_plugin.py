"""SPEC-API-015：``qcsope validate`` 對未安裝 plugin 的裝置給出安裝提示（spec §5.5、§19.3）。

SPEC-API-015: ``qcsope validate`` tells the user which plug-in to install (spec §5.5, §19.3).
"""

from __future__ import annotations

from pathlib import Path

import pytest

import qcsope.hardware.qhdl_parser as parser
from qcsope.cli import main

ROOT = Path(__file__).resolve().parents[2]
SC = ROOT / "devices/superconducting/sc_minimal.qhdl.yaml"


def _hide_architecture(monkeypatch: pytest.MonkeyPatch, arch: str) -> None:
    kept = {k: v for k, v in parser.REGISTRY.items() if v.architecture != arch}
    monkeypatch.setattr(parser, "REGISTRY", kept)
    monkeypatch.setattr(parser, "get_spec", kept.get)


def test_spec_api_015_validate_names_the_missing_plugin(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _hide_architecture(monkeypatch, "superconducting")
    assert main(["validate", str(SC)]) == 1
    out = capsys.readouterr().out
    assert "[QHDL-E001]" in out
    assert "pip install qcsope-superconducting" in out


def test_spec_api_015_photonic_unknown_type_keeps_generic_hint() -> None:
    _zh, en = parser._unknown_type_hint("photonic")
    assert "REGISTRY" in en
    assert parser.get_spec("__unknown__") is None  # 先載入 plugin / loads the plug-ins
    _zh, en = parser._unknown_type_hint("trapped_ion")  # plugin 已安裝 / plug-in installed
    assert "REGISTRY" in en


def test_spec_api_015_installed_plugin_validates() -> None:
    assert main(["validate", str(SC)]) == 0
