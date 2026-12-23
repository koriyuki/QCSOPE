"""CP17 驗收：PDK 與晶片版圖（AC-17.5、17.6）/ CP17 acceptance: PDK and chip layout (AC-17.5, 17.6)."""

from __future__ import annotations

from importlib.metadata import entry_points
from pathlib import Path

import pytest

from qcsope.cli import main
from qcsope.errors import HardwareError
from qcsope.experiment.presets import device_path
from qcsope.hardware import Device, load_device
from qcsope.integration import (
    LayoutIO,
    PDKAdapter,
    check_design_rules,
    check_layout_vs_qhdl,
    fabrication_overlay,
    load_pdk,
)
from qcsope.integration.layout_io import ON_CHIP_TYPES

DEVICES = ("p1_lab_bench", "p1_small", "p2_fbqc_small", "p1_postselected_cz")


@pytest.fixture(scope="module")
def pdk() -> PDKAdapter:
    return load_pdk("qcsope-demo-sin")


def _device(name: str) -> Device:
    return load_device(device_path(name), preset=None)


# ------------------------------------------------------------------------------------------- AC-17.5
def test_ac_17_5_example_plugin_maps_layers_and_corners(pdk: PDKAdapter) -> None:
    assert "qcsope-demo-sin" in {e.name for e in entry_points(group="qcsope.pdks")}
    assert pdk.origin == "stand_in"
    mats = pdk.layer_stack().materials()
    assert 1.9 < mats["core"].n(925e-9) < 2.1  # Si3N4
    assert 1.4 < mats["cladding"].n(925e-9) < 1.5  # SiO2
    dev = _device("p1_lab_bench")
    wide = fabrication_overlay(pdk, dev, "wide")
    narrow = fabrication_overlay(pdk, dev, "narrow")
    mzis = [c for c, d in dev.components.items() if d.type == "mzi"]
    assert mzis
    for c in mzis:
        key = f"{c}.coupler_gap_deviation"
        assert wide.entries[key]["mean"] == -narrow.entries[key]["mean"] != 0
        assert wide.entries[key]["sigma"] == 0  # 固定的製程角 / a fixed corner
    assert fabrication_overlay(pdk, dev, "typical").entries == {}
    stat = fabrication_overlay(pdk, dev)
    assert stat.entries[f"{mzis[0]}.coupler_gap_deviation"]["distribution"] == "normal"
    with pytest.raises(HardwareError) as ei:
        fabrication_overlay(pdk, dev, "no_such_corner")
    assert ei.value.code == "HW-E007"


# ------------------------------------------------------------------------------------------- AC-17.6
@pytest.mark.parametrize("name", DEVICES)
def test_ac_17_6_gds_round_trip_keeps_the_topology(tmp_path: Path, pdk: PDKAdapter, name: str) -> None:
    pytest.importorskip("gdstk")
    dev = _device(name)
    f = tmp_path / "chip.gds"
    LayoutIO().export_gds(dev, pdk, f)
    g = LayoutIO().import_gds(f, pdk)
    on_chip = {c for c, d in dev.components.items() if d.type in ON_CHIP_TYPES}
    assert set(g.components) == on_chip
    want = {
        (min(c.src, c.dst), max(c.src, c.dst))
        for c in dev.connections
        if c.src.partition(".")[0] in on_chip and c.dst.partition(".")[0] in on_chip
    }
    assert g.edges == want
    assert check_layout_vs_qhdl(g, dev) == []
    assert check_design_rules(g, pdk) == []
    again = tmp_path / "again.gds"
    LayoutIO().export_gds(dev, pdk, again)
    assert again.read_bytes() == f.read_bytes()


def test_ac_17_6_broken_connection_and_wrong_size_are_caught(tmp_path: Path, pdk: PDKAdapter) -> None:
    gdstk = pytest.importorskip("gdstk")
    dev = _device("p2_fbqc_small")
    f = tmp_path / "chip.gds"
    LayoutIO().export_gds(dev, pdk, f)
    good = LayoutIO().import_gds(f, pdk)
    lib = gdstk.read_gds(f, unit=1e-6)
    top = next(c for c in lib.cells if c.name.startswith("top$"))
    ends = {p: q for pq in good.edges for p, q in (pq, pq[::-1])}
    where = {f"{c.id}.{n}": xy for c in good.components.values() for n, xy in c.ports.items()}
    # 刪掉一條兩端都接到元件埠的波導 / delete one waveguide whose both ends sit on component ports
    cut = None
    for p in list(top.paths):
        a, b = p.spine()[0], p.spine()[-1]
        hit = [n for n, xy in where.items() if min(abs(a - xy).max(), abs(b - xy).max()) < 1e-3]
        if len(hit) == 2 and ends.get(hit[0]) == hit[1]:
            top.remove(p)
            cut = hit
            break
    assert cut is not None
    broken = tmp_path / "broken.gds"
    lib.write_gds(broken)
    diags = check_layout_vs_qhdl(LayoutIO().import_gds(broken, pdk), dev)
    assert [d.code for d in diags] == ["HW-E007"]
    assert all(port in diags[0].message_en for port in cut)
    # QHDL 改了尺寸但版圖沒改 / the QHDL changed a dimension, the layout did not
    cid, geo = next((c.id, c.geometry) for c in good.components.values() if c.type == "directional_coupler")
    longer = load_device(
        device_path("p2_fbqc_small"),
        preset=None,
        overrides={f"{cid}.length": {"value": geo["length"] * 1.1e6, "unit": "um"}},
    )
    diags = check_layout_vs_qhdl(good, longer)
    assert any(f"{cid}.length" in d.message_en for d in diags)
    # 採用版圖尺寸後兩者一致 / adopting the drawn dimensions reconciles them
    adopted = load_device(device_path("p2_fbqc_small"), preset=None, overrides=good.design_overrides())
    assert check_layout_vs_qhdl(good, adopted) == []


def test_ac_17_6_cli_and_errors(tmp_path: Path, pdk: PDKAdapter, capsys: pytest.CaptureFixture[str]) -> None:
    pytest.importorskip("gdstk")
    f = tmp_path / "bench.gds"
    dev = str(device_path("p1_lab_bench"))
    assert main(["layout", "export", "--device", dev, "--gds", str(f)]) == 0
    assert "✓" in capsys.readouterr().out
    other = str(device_path("p1_small"))
    assert main(["layout", "check", "--device", other, "--gds", str(f)]) == 1
    (tmp_path / "junk.gds").write_bytes(b"not a gds file")
    for bad in ("missing.gds", "junk.gds"):
        with pytest.raises(HardwareError) as ei:
            LayoutIO().import_gds(tmp_path / bad, pdk)
        assert ei.value.code == "HW-E007"
