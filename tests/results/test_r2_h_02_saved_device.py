"""bug-2.md H-02：存下的 run bundle 不受之後選用的資料包影響（spec §12.6.7 規則 5）。
bug-2.md H-02: a saved run bundle does not change with the data pack selected later (spec §12.6.7 rule 5).
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from qcsope.analysis.what_if import bundle_knobs, load_bundle_run
from qcsope.backends import VirtualBackend
from qcsope.experiment.presets import device_path
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device


@pytest.fixture
def saved(tmp_path: Path) -> tuple[Path, str]:
    """替代資料包下的一次執行；這個裝置沒有綁定任何零件 / a run under the stand-in pack, which binds nothing to this
    device."""
    dev = load_device(device_path("p1_single_qubit"), preset="literature_2026")
    assert dev.data_pack() is None
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.measure(0, 0)
    res = VirtualBackend(dev, seed=1).run(qc, 50, seed=1).result()
    res.save(tmp_path / "run")
    return tmp_path / "run", dev.hash()


def test_r2_h_02_the_saved_device_stays_the_same_under_another_pack(
    saved: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    run, device_hash = saved
    drawing = load_device(device_path("p1_single_qubit"), preset="literature_2026")
    monkeypatch.setenv("QCSOPE_DATAPACK", "public")
    # 前提：這個資料包會改變圖紙的值 / the premise: this pack does change the drawing's values
    assert load_device(device_path("p1_single_qubit"), preset="literature_2026").hash() != drawing.hash()
    again = load_device(run / "device.qhdl.yaml")
    assert again.hash() == device_hash
    assert again.data_pack() is None  # 沒有資料包的值，也就不標示 / no values of a pack, so none is named
    assert load_bundle_run(run).backend.device.hash() == device_hash
    assert bundle_knobs(run)["knobs"]


def test_r2_h_02_bundles_written_before_the_block_existed_reload_too(
    saved: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    run, device_hash = saved
    f = run / "device.qhdl.yaml"
    doc = yaml.safe_load(f.read_text(encoding="utf-8"))
    del doc["data_pack"]
    f.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    monkeypatch.setenv("QCSOPE_DATAPACK", "public")
    assert load_bundle_run(run).backend.device.hash() == device_hash


def test_r2_h_02_a_pack_that_did_bind_values_is_still_recorded(tmp_path: Path) -> None:
    dev = load_device(device_path("p1_lab_bench"), preset="literature_2026")
    summary = dev.data_pack()
    assert summary is not None
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.measure(0, 0)
    VirtualBackend(dev, seed=1).run(qc, 20, seed=1).result().save(tmp_path / "run")
    assert load_device(tmp_path / "run" / "device.qhdl.yaml").data_pack() == summary
