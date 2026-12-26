"""整機 3D 組裝：真實設計衝突一律回報，不強行組裝也不默默修正（spec §12.6）。

The 3D assembly of the whole machine: real design conflicts are always reported, never forced or silently
fixed (spec §12.6).
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import pytest
import yaml
from pack_helpers import SNSPD_SPECS, part_doc, use_packs, write_pack

from qcsope.cli import main
from qcsope.errors import HardwareError
from qcsope.experiment.presets import device_path
from qcsope.hardware import load_device
from qcsope.integration import Assembly, assemble
from qcsope.integration.assembly import CONTACT_M, _excess, _overlap
from qcsope.integration.readiness import check_pack

PHOTONIC = sorted(Path(device_path("p1_small")).parent.glob("*.qhdl.yaml"))
BENCH = device_path("p1_lab_bench")
DET = "TestVendor:DET-1@A"


def mm(*v: float) -> dict[str, Any]:
    return {"value": list(v), "unit": "mm"}


def stl_box(w: float, d: float, h: float) -> bytes:
    """底面在 z = 0 的方塊 / a box standing on z = 0 (binary STL)."""
    c = [(x, y, z) for x in (-w / 2, w / 2) for y in (-d / 2, d / 2) for z in (0.0, h)]
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    tris = [t for a, b, e, f in quads for t in ((a, b, e), (a, e, f))]
    body = b"".join(struct.pack("<12fH", 0, 0, 0, *c[i], *c[j], *c[k], 0) for i, j, k in tris)
    return b"\0" * 80 + struct.pack("<I", len(tris)) + body


def real_pack(
    root: Path, monkeypatch: pytest.MonkeyPatch, assembly: dict[str, Any] | None = None, **mech: Any
) -> Path:
    part = part_doc("snspd", "DET-1", SNSPD_SPECS, **({"mechanical": mech} if mech else {}))
    entry: dict[str, Any] = {"bindings": {"type:snspd": {"part": DET}}}
    if assembly is not None:
        entry["assembly"] = "machine.yaml"
    d = write_pack(root, "lab", {"det": part}, entry=entry)
    if assembly is not None:
        (d / "machine.yaml").write_text(yaml.safe_dump(assembly), encoding="utf-8")
    use_packs(root, monkeypatch, "lab")
    return d


def bench() -> Assembly:
    return assemble(load_device(BENCH))


@pytest.mark.parametrize("path", PHOTONIC, ids=lambda p: p.name.split(".")[0])
def test_ac_17_9_every_photonic_device_becomes_a_machine(path: Path) -> None:
    dev = load_device(path)
    asm = assemble(dev)
    assert asm.valid, [c.message_en for c in asm.conflicts]
    # 每個元件都有位置，且彼此不重疊、都在容器內 / every component has a place; nothing overlaps or sticks out
    placed = {c for b in asm.bodies for c in b.components}
    paths = {c for c, k in dev.components.items() if k.type == "free_space_path"}
    assert placed | paths >= set(dev.components)
    by_id = {b.id: b for b in asm.bodies}
    assert len(by_id) == len(asm.bodies)
    roots = [b for b in asm.bodies if b.parent is None]
    assert all(_overlap(a, b) <= CONTACT_M for i, a in enumerate(roots) for b in roots[:i])
    assert all(_excess(b, by_id[b.parent]) <= CONTACT_M for b in asm.bodies if b.parent)
    assert all(ln.allowed_m is None or ln.length_m <= ln.allowed_m for ln in asm.links)
    json.dumps(asm.to_json())
    assert asm.to_json() == assemble(dev).to_json()


def test_ac_17_9_the_lab_bench_has_the_expected_equipment() -> None:
    asm = bench()
    kinds = {b.kind for b in asm.bodies}
    assert {"rack", "unit", "system", "cryostat", "chip", "element", "support"} <= kinds
    cold = [b for b in asm.bodies if b.parent == "cryo0"]
    assert len(cold) == 8
    assert asm.chip is not None
    assert asm.chip.size_um[0] > 1000
    # 替代外型一律標明 / stand-in shapes are always marked
    assert asm.to_json()["stand_in"] is True
    assert {b.shape_origin for b in asm.bodies} == {"stand_in"}


def test_ac_17_9_overlapping_fixed_positions_are_reported_not_fixed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 冷凍機（560 mm 寬）固定在機架右側，重疊 50 mm / the cryostat is pinned 50 mm into the rack
    at = [300 + 280 - 50, 0, 0]
    real_pack(
        tmp_path,
        monkeypatch,
        {"fixed": {"cryo0": {"position": mm(*at)}, "rack:1": {"position": mm(0, 0, 0)}}},
    )
    asm = bench()
    (c,) = [c for c in asm.conflicts if c.kind == "overlap"]
    assert set(c.bodies) == {"cryo0", "rack:1"}
    assert c.amount_mm == pytest.approx(50.0, abs=1e-6)
    assert asm.body("cryo0").position == pytest.approx((0.53, 0.0, 0.0))  # 位置沒有被改 / not moved
    with pytest.raises(HardwareError, match=r"HW-E007.*50\.0 mm"):
        asm.raise_if_invalid()


def test_ac_17_9_mated_faces_are_not_a_collision(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fixed = {"cryo0": {"position": mm(580 - 0.09, 0, 0)}, "rack:1": {"position": mm(0, 0, 0)}}
    real_pack(tmp_path, monkeypatch, {"fixed": fixed})
    assert bench().valid


def test_ac_17_9_a_part_must_fit_its_container(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_pack(tmp_path, monkeypatch, mount="cold", size=mm(40, 40, 400))
    (c,) = bench().conflicts
    assert c.kind == "no_space"
    assert c.bodies[0] == "cryo0"
    assert "400" in c.message_en


def test_ac_17_9_short_fibres_are_reported_with_the_shortage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 光源固定在 4 m 外，QHDL 的光纖只有 1 m / the source is pinned 4 m away but the fibres are 1 m long
    real_pack(tmp_path, monkeypatch, {"fixed": {"system:1": {"position": mm(-4000, 0, 0)}}})
    short = [c for c in bench().conflicts if c.kind == "fiber_short"]
    assert short
    assert all(c.amount_mm > 2000 for c in short)
    assert "QHDL" in short[0].hint_zh


def test_ac_17_9_rack_slots_can_be_fixed_and_collide(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_pack(tmp_path, monkeypatch, {"fixed": {"chip_drawer": {"rack": 1, "u": 30}}})
    asm = bench()
    z = asm.body("chip_drawer").position[2]
    assert z == pytest.approx((2.0 - 1.867) / 2 + 29 * 0.04445)
    both = {"chip_drawer": {"rack": 1, "u": 30}, "support:tec:1": {"rack": 1, "u": 31}}
    real_pack(tmp_path, monkeypatch, {"fixed": both})
    kinds = {(c.kind, frozenset(c.bodies)) for c in bench().conflicts}
    assert ("overlap", frozenset({"chip_drawer", "support:tec:1"})) in kinds


def test_ac_17_9_unknown_fixed_bodies_and_keys_are_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_pack(tmp_path, monkeypatch, {"fixed": {"no_such": {"position": mm(0, 0, 0)}}})
    assert any("no_such" in c.message_en for c in bench().conflicts)
    real_pack(tmp_path, monkeypatch, {"racks": 3})
    with pytest.raises(HardwareError, match="HW-E007"):
        bench()


def test_ac_17_9_real_cad_replaces_the_stand_in_shape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mech = {"mount": "cold", "size": mm(20, 18, 30), "model": "det.stl", "model_unit": "mm", "model_up": "z"}
    d = real_pack(tmp_path, monkeypatch, **mech)
    (d / "det.stl").write_bytes(stl_box(20, 18, 30))
    asm = bench()
    det = [b for b in asm.bodies if b.data_origin == "real"]
    assert len(det) == 8
    assert all(b.shape_origin == "real" and b.model in asm.models for b in det)
    assert det[0].size == pytest.approx((0.020, 0.018, 0.030))
    assert next(iter(asm.models.values())).glb[:4] == b"glTF"
    check_pack(d)


def test_ac_17_9_cad_in_the_wrong_unit_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mech = {"mount": "cold", "size": mm(20, 18, 30), "model": "det.stl", "model_unit": "m", "model_up": "z"}
    d = real_pack(tmp_path, monkeypatch, **mech)
    (d / "det.stl").write_bytes(stl_box(20, 18, 30))
    (c,) = bench().conflicts
    assert c.kind == "cad"
    assert "1e+03" in c.message_en
    with pytest.raises(HardwareError, match="HW-E007"):
        check_pack(d)


def test_ac_17_9_step_files_are_converted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("cascadio")
    mech = {"mount": "cold", "size": mm(20, 18, 30), "model": "det.step"}
    d = real_pack(tmp_path, monkeypatch, **mech)
    (d / "det.step").write_bytes((Path(__file__).parent / "data" / "box_20x18x30.step").read_bytes())
    asm = bench()
    assert asm.valid, [c.message_en for c in asm.conflicts]
    assert next(iter(asm.models.values())).size == pytest.approx((0.020, 0.018, 0.030), abs=1e-6)


def test_ac_17_9_cli_reports_conflicts_with_exit_code_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "machine.json"
    assert main(["assemble", "--device", str(BENCH), "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["valid"] is True
    real_pack(tmp_path, monkeypatch, {"fixed": {"system:1": {"position": mm(-4000, 0, 0)}}})
    capsys.readouterr()
    assert main(["assemble", "--device", str(BENCH)]) == 1
    assert "HW-E007" in capsys.readouterr().out
