"""AC-01.1（範例裝置全部通過驗證）、AC-01.9（manifest 記錄 twin_level）與 ``qcsope validate``。

AC-01.1 (all example devices validate), AC-01.9 (manifest records twin_level) and ``qcsope validate``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from qhdl_helpers import NOW, minimal_doc

from qcsope.cli import main
from qcsope.hardware import device_from_mapping, load_device, load_overlay, validate_qhdl

REPO = Path(__file__).resolve().parents[2]
EXAMPLES = sorted((REPO / "devices" / "photonic").glob("*.qhdl.yaml"))
# presets/ 放的是 §27.E 文獻預設表，不是 overlay / presets/ holds the §27.E literature tables, not overlays
OVERLAYS = sorted(p for p in (REPO / "devices" / "photonic").glob("*/*.yaml") if p.parent.name != "presets")


@pytest.mark.platform_b1  # 使用 B1 驗證平台（spec §5.3.1）/ uses the B1 bench
@pytest.mark.platform_p1  # 同時涵蓋 P1 範例 / also covers the P1 examples
def test_ac_01_1_examples_exist() -> None:
    names = {p.name for p in EXAMPLES}
    assert {"b1_polarization.qhdl.yaml", "p1_single_qubit.qhdl.yaml", "p1_small.qhdl.yaml"} <= names


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.name)
def test_ac_01_1_example_validates(path: Path) -> None:
    diags = validate_qhdl(path, now=NOW)
    assert [d.render() for d in diags if d.severity == "error"] == []
    dev = load_device(path, now=NOW)
    assert dev.components
    assert dev.hash().startswith("sha256:")
    assert len(dev.hash()) == 71


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.name)
def test_ac_01_1_example_presets_validate(path: Path) -> None:
    dev = load_device(path, now=NOW)
    for name in dev.raw.get("presets", {}) or {}:
        load_device(path, preset=name, now=NOW)


@pytest.mark.parametrize("path", OVERLAYS, ids=lambda p: p.name)
def test_ac_01_1_example_overlays_match_design_hash(path: Path) -> None:
    ov = load_overlay(path)
    dev = load_device(REPO / "devices" / "photonic" / "p1_small.qhdl.yaml", now=NOW)
    assert ov.design_hash == dev.design_hash(), "更新 overlay 的 design_hash / update the overlay design_hash"


def test_ac_01_9_design_only_is_v1() -> None:
    dev = device_from_mapping(minimal_doc(), now=NOW)
    m = dev.realize(0).manifest_fields()
    assert m["twin_level"] == "V1"
    assert m["design_hash"] == dev.design_hash()
    assert m["device_hash"] == dev.hash()
    assert m["realize_seed"] == 0


@pytest.mark.parametrize(
    ("name", "level"),
    [
        pytest.param("b1_polarization.qhdl.yaml", "V1", marks=pytest.mark.platform_b1),
        pytest.param("p1_single_qubit.qhdl.yaml", "V1", marks=pytest.mark.platform_p1),
        pytest.param("p1_small.qhdl.yaml", "V2", marks=pytest.mark.platform_p1),
    ],
)
def test_ac_01_9_example_twin_levels(name: str, level: str) -> None:
    rd = load_device(REPO / "devices" / "photonic" / name, now=NOW).realize(1)
    assert rd.manifest_fields()["twin_level"] == level


def test_ac_01_9_mock_and_fabrication_levels(tmp_path: Path) -> None:
    dev = device_from_mapping(minimal_doc(), now=NOW)
    assert dev.realize(0).as_mock().manifest_fields()["twin_level"] == "V3-mock"
    doc = minimal_doc()
    doc["overlays"] = {"fabrication": ["lot.fab.yaml"]}
    (tmp_path / "lot.fab.yaml").write_text(
        "layer: fabrication\nlot: L1\nentries:\n"
        "  wg0.length_deviation: {distribution: normal, sigma: 5, unit: um}\n",
        encoding="utf-8",
    )
    dev2 = device_from_mapping(doc, now=NOW, base_dir=tmp_path)
    assert dev2.realize(0).twin_level == "V2"
    assert dev2.design_hash() == dev.design_hash()  # fab overlay 不改 design / does not change design
    assert dev2.hash() != dev.hash()  # 但改變 device hash / but changes the device hash


@pytest.mark.platform_b1  # 使用 B1 驗證平台（spec §5.3.1）/ uses the B1 bench
def test_cli_validate_ok(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate", str(REPO / "devices" / "photonic" / "b1_polarization.qhdl.yaml")]) == 0
    out = capsys.readouterr().out
    assert "design_hash: sha256:" in out
    assert "twin_level:  V1" in out


def test_cli_validate_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "bad.qhdl.yaml"
    bad.write_text(
        "qhdl_version: '0.2'\ndevice: {id: x, architecture: photonic}\n"
        "components: [{id: a, type: warp_drive}]\n",
        encoding="utf-8",
    )
    assert main(["validate", str(bad)]) == 1
    assert "QHDL-E001" in capsys.readouterr().out


def test_cli_no_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "validate" in capsys.readouterr().out
