"""一鍵切換資料包：替代 → 真實，不改程式與 QHDL（spec §12.6）。

The one-step data-pack switch: stand-in → real without touching code or QHDL files (spec §12.6).
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
import yaml
from pack_helpers import SNSPD_SPECS, part_doc, use_packs, write_pack

from qcsope import QuantumCircuit
from qcsope.analysis.what_if import load_bundle_run
from qcsope.backends import VirtualBackend
from qcsope.cli import main
from qcsope.errors import HardwareError
from qcsope.experiment.presets import device_path
from qcsope.hardware import QHDLValidationError, load_device
from qcsope.integration import activate, active_pack, discover
from qcsope.integration.readiness import check_pack, readiness

BENCH = device_path("p1_lab_bench")
SMALL = device_path("p1_small")
ANCHORED = device_path("p1_calibration_bench")
DET = "TestVendor:DET-1@A"
BIND = {"bindings": {"type:snspd": {"part": DET}}}


@pytest.fixture
def packs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    write_pack(tmp_path, "my_lab", {"det": part_doc("snspd", "DET-1", SNSPD_SPECS)}, entry=BIND)
    use_packs(tmp_path, monkeypatch)
    return tmp_path


def _eta(path: Path = BENCH, **kw: object) -> float:
    dev = load_device(path, **{"preset": None, **kw})  # type: ignore[arg-type]
    cid = next(c for c, d in dev.components.items() if d.type == "snspd")
    return dev.realize(0).known().resolve(f"{cid}.system_efficiency").value_si


def test_one_command_switches_every_device(packs: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = {p: load_device(p, preset=None).hash() for p in (BENCH, SMALL)}
    assert main(["data", "use", "my_lab"]) == 0
    assert active_pack().name == "my_lab"
    assert _eta() == pytest.approx(0.85)
    # 沒有綁定的一般裝置也一起換 / ordinary devices without bindings switch too
    dev = load_device(SMALL, preset=None)
    dets = [c for c, d in dev.components.items() if d.type == "snspd"]
    assert {dev.realize(0).known().resolve(f"{c}.system_efficiency").value_si for c in dets} == {0.85}
    # 記住選擇：新行程（沒有環境變數）仍使用它 / remembered: a new process without the variable uses it
    monkeypatch.delenv("QCSOPE_DATAPACK")
    assert active_pack().name == "my_lab"
    assert main(["data", "use", "standin"]) == 0
    assert {p: load_device(p, preset=None).hash() for p in (BENCH, SMALL)} == before


def test_real_data_is_not_hidden_by_example_overlays(packs: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """p1_small 隨附的示意量測值不可蓋過真實資料表；圖紙雜湊不因換資料表而變 / the illustrative
    "measurements" shipped with p1_small must not hide real datasheets; the drawing's hash stays the same."""
    now = dt.datetime(2027, 3, 1, 12, tzinfo=dt.UTC)
    before = load_device(SMALL, now=now)
    assert before.realize(0).resolve("det_q0_r0.system_efficiency").source_layer == "calibration"
    monkeypatch.setenv("QCSOPE_DATAPACK", "my_lab")
    after = load_device(SMALL, now=now)
    assert after.realize(0).known().resolve("det_q0_r0.system_efficiency").value_si == pytest.approx(0.85)
    assert after.design_hash() == before.design_hash()
    assert after.hash() != before.hash()
    assert any("chip_0042" in w for w in after.raw["data_pack"]["warnings"])


def test_a_broken_pack_never_becomes_active(packs: Path) -> None:
    write_pack(packs, "broken", entry={"bindings": {"type:snspd": {"part": DET}}}, colour="red")
    assert "broken" in discover()
    with pytest.raises(HardwareError) as ei:
        activate("broken")
    assert ei.value.code == "HW-E010"
    with pytest.raises(HardwareError):
        activate("no_such_pack")
    assert active_pack().name == "standin"


def test_datasheet_values_beat_presets_and_overrides_beat_datasheets(
    packs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QCSOPE_DATAPACK", "my_lab")
    assert _eta(preset="literature_2026") == pytest.approx(0.85)
    dev = load_device(BENCH, preset=None)
    cid = next(c for c, d in dev.components.items() if d.type == "snspd")
    assert _eta(overrides={f"{cid}.system_efficiency": 0.5}) == pytest.approx(0.5)


def test_strict_mode_lists_what_is_still_missing(packs: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QCSOPE_DATAPACK", "my_lab")
    monkeypatch.setenv("QCSOPE_DATAPACK_STRICT", "1")
    with pytest.raises(QHDLValidationError, match="HW-E010") as ei:
        load_device(BENCH, preset=None)
    assert "mzi_a" in str(ei.value)
    assert "det_a0" not in str(ei.value)


def test_paths_may_not_leave_the_pack(packs: Path) -> None:
    write_pack(packs, "leaky", entry={"pdk": {"file": "../my_lab/datapack.yaml"}})
    with pytest.raises(HardwareError) as ei:
        activate("leaky")
    assert ei.value.code == "HW-E010"


def test_saved_runs_keep_their_own_data(packs: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """用替代資料跑的結果，在切換後重跑仍使用當時的數值 / a run made with stand-in data re-runs with the
    values it was made with, even after a switch."""
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.measure(0, 0)
    vb = VirtualBackend(BENCH, preset=None, seed=2)
    path = vb.run(qc, 50, seed=1).result().save(tmp_path / "run")
    monkeypatch.setenv("QCSOPE_DATAPACK", "my_lab")
    run = load_bundle_run(path)
    assert run.backend.device.hash() == vb.device.hash()
    assert run.backend.device.data_pack()["name"] == "standin"


def test_init_template_is_fillable_and_readiness_is_honest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_packs(tmp_path, monkeypatch)
    assert main(["data", "init", "fresh", "--dir", str(tmp_path)]) == 0
    pack, _ = check_pack(tmp_path / "fresh")
    items = {i.key: i.status for i in readiness(pack)}
    assert "real" not in items.values()  # 空範本不算真實資料 / an empty template is not real data
    assert items["chen2024_chip_unitary"] == "missing"
    assert items["cz_chip_dataset"] == "missing"
    write_pack(tmp_path, "my_lab", {"det": part_doc("snspd", "DET-1", SNSPD_SPECS)}, entry=BIND)
    pack, _ = check_pack(tmp_path / "my_lab")
    assert {i.key for i in readiness(pack) if i.status == "real"} == {"part:snspd"}


def test_yaml_anchors_do_not_tie_components_together(tmp_path: Path) -> None:
    """共用 YAML anchor 的元件各自獨立：改一個不影響其他（曾是錯誤）/ components sharing a YAML anchor are
    independent: overriding one leaves the others alone (it used to change them all)."""
    dev = load_device(ANCHORED, preset=None)
    dets = sorted(c for c, d in dev.components.items() if d.type == "snspd")
    raw = yaml.safe_load(ANCHORED.read_text(encoding="utf-8"))
    shared = {id(c.get("design")) for c in raw["components"] if c["id"] in dets}
    assert len(shared) < len(dets)  # 檔案確實共用 anchor / the file does share an anchor
    rd = (
        load_device(ANCHORED, preset=None, overrides={f"{dets[0]}.system_efficiency": 0.5}).realize(0).known()
    )
    assert rd.resolve(f"{dets[0]}.system_efficiency").value_si == 0.5
    for d in dets[1:]:
        assert (
            rd.resolve(f"{d}.system_efficiency").value_si
            == dev.realize(0).known().resolve(f"{d}.system_efficiency").value_si
        )
