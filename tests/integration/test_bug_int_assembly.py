"""組裝檔寫的就是用的，用不到的一定說明（bug.md INT-11、14、23、24、25）。

What the assembly file says is what is built, and what cannot be used is reported (bug.md INT-11, 14, 23,
24, 25).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from pack_helpers import use_packs, write_pack

from qcsope.cli import main
from qcsope.errors import HardwareError
from qcsope.experiment.presets import device_path
from qcsope.hardware import load_device
from qcsope.integration import Assembly, assemble, open_pack
from qcsope.integration.assembly import CONTACT_M, _overlap
from qcsope.integration.readiness import check_pack

BENCH = device_path("p1_lab_bench")


def mm(*v: float) -> dict[str, Any]:
    return {"value": list(v), "unit": "mm"}


def build(root: Path, settings: dict[str, Any], device: str = "p1_lab_bench") -> Assembly:
    """用這份組裝檔組裝；檔案先通過 ``data check`` / assemble with these settings, checked first."""
    d = write_pack(root, "lab", assembly="a.yaml")
    (d / "a.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    check_pack(d)
    return assemble(load_device(device_path(device)), open_pack(str(d)))


def refused(root: Path, settings: dict[str, Any]) -> str:
    with pytest.raises(HardwareError) as ei:
        build(root, settings)
    return str(ei.value)


def messages(asm: Assembly) -> list[str]:
    return [c.message_en for c in asm.conflicts]


def misplaced(asm: Assembly) -> list[str]:
    """擺放造成的衝突；移遠之後光纖太短是真實的，另外回報 / conflicts of the placement itself; a fibre that is
    now too short is a real finding and is reported on its own."""
    return [c.message_en for c in asm.conflicts if c.kind != "fiber_short"]


# ------------------------------------------------------------------------- INT-11: only what changes
def test_bug_int_11_a_block_needs_only_the_keys_that_change(tmp_path: Path) -> None:
    base = build(tmp_path, {})
    asm = build(tmp_path, {"rack": {"units": 24}})
    assert asm.valid, messages(asm)
    assert len([b for b in asm.bodies if b.kind == "rack"]) > len(
        [b for b in base.bodies if b.kind == "rack"]
    )
    assert asm.body("rack:1").size == base.body("rack:1").size
    assert asm.body("rack:1").shape_origin == "stand_in"  # 尺寸仍是替代值 / its size is still a stand-in

    asm = build(tmp_path, {"chip_package": {"size": mm(440, 500, 133)}})
    assert asm.body("chip_drawer").size == pytest.approx((0.44, 0.5, 0.133))
    assert asm.body("chip_drawer").shape_origin == "real"
    cavity, before = asm.body("chip_drawer").cavity, base.body("chip_drawer").cavity
    assert cavity == before


@pytest.mark.parametrize(
    ("settings", "text"),
    [
        ({"rack": {"unit": 24}}, "unit"),
        ({"rack": {"units": 0}}, "rack.units"),
        ({"rack": {"units": 24.5}}, "rack.units"),
        ({"rack": "tall"}, "rack"),
        ({"rack": {"usable": mm(9000, 900, 1900)}}, "rack.usable"),
        ({"chip_package": {"size": mm(440, -500, 133)}}, "chip_package.size"),
        ({"gap": {"value": 5, "unit": "ns"}}, "gap"),
        ({"gap": {"value": -5, "unit": "mm"}}, "gap"),
        ({"support": {"id": "x"}}, "support"),
        ({"fixed": ["cryo0"]}, "fixed"),
    ],
)
def test_bug_int_11_the_merged_settings_are_checked(
    settings: dict[str, Any], text: str, tmp_path: Path
) -> None:
    msg = refused(tmp_path, settings)
    assert "HW-E00" in msg
    assert "a.yaml" in msg
    assert text in msg


# ------------------------------------------------------------------- INT-14: places the user has fixed
@pytest.mark.parametrize(
    ("bid", "place", "hint"),
    [
        ("chip_drawer", {"position": mm(3000, 0, 500)}, "rack and u"),
        ("det_a0", {"position": mm(0, 0, 9000)}, "inside cryo0"),
        ("cryo0", {"rack": 1, "u": 3}, "give a position"),
        ("system:1", {"rack": 1, "u": 3}, "give a position"),
    ],
)
def test_bug_int_14_a_place_that_cannot_be_used_is_reported(
    bid: str, place: dict[str, Any], hint: str, tmp_path: Path
) -> None:
    asm = build(tmp_path, {"fixed": {bid: place}})
    assert not asm.valid
    assert [c.bodies for c in asm.conflicts] == [(bid,)]
    assert hint in messages(asm)[0]
    assert not asm.body(bid).fixed


@pytest.mark.platform_b1
def test_bug_int_14_optics_keep_the_angle_the_user_gave(tmp_path: Path) -> None:
    auto = build(tmp_path, {}, "b1_polarization").body("pbs0")
    table = build(tmp_path, {}, "b1_polarization").body("table")
    local = [(p - q) * 1e3 for p, q in zip(auto.position, table.position, strict=True)]
    place = {"position": mm(local[0], local[1], 0), "yaw": 45}
    asm = build(tmp_path, {"fixed": {"pbs0": place}}, "b1_polarization")
    assert asm.body("pbs0").yaw_deg == pytest.approx(45.0)
    assert asm.body("pbs0").position == pytest.approx(auto.position)
    assert asm.body("pbs0").fixed


@pytest.mark.parametrize(
    "place",
    [
        {"rack": 0, "u": 3},
        {"rack": 1, "u": 0},
        {"rack": 1.5, "u": 1},
        {"rack": 1},
        {"rack": 1, "u": 3, "position": mm(0, 0, 0)},
        {"position": mm(0, 0, 0), "yaw": "left"},
    ],
)
def test_bug_int_14_a_malformed_place_is_refused(place: dict[str, Any], tmp_path: Path) -> None:
    msg = refused(tmp_path, {"fixed": {"chip_drawer": place}})
    assert "HW-E007" in msg
    assert "fixed.chip_drawer" in msg


def test_bug_int_14_a_unit_can_be_fixed_in_any_rack(tmp_path: Path) -> None:
    asm = build(tmp_path, {"fixed": {"chip_drawer": {"rack": 2, "u": 5}}})
    assert not misplaced(asm)
    b = asm.body("chip_drawer")
    assert (b.parent, b.fixed) == ("rack:2", True)


# --------------------------------------------------------------------------- INT-24: support equipment
def _support(**kw: Any) -> dict[str, Any]:
    return {"id": "x", "mount": "rack", "size": mm(440, 400, 88), **kw}


def test_bug_int_24_two_items_per_rack_stand_on_each_other(tmp_path: Path) -> None:
    support = [
        _support(id="ups", size=mm(440, 650, 133), per="rack"),
        _support(id="pdu", size=mm(440, 300, 44), per="rack"),
    ]
    asm = build(tmp_path, {"support": support, "rack": {"units": 12}})
    assert not misplaced(asm)
    racks = [b.id for b in asm.bodies if b.kind == "rack"]
    assert len(racks) > 1
    for i, rack in enumerate(racks, 1):
        assert {asm.body(f"support:{s}:{i}").parent for s in ("ups", "pdu")} == {rack}

    fixed = {"support:pdu:1": {"rack": 1, "u": 1}}
    asm = build(tmp_path, {"support": support, "fixed": fixed})
    assert not misplaced(asm)
    assert asm.body("support:pdu:1").fixed
    assert asm.body("support:ups:1").position[2] > asm.body("support:pdu:1").position[2]


@pytest.mark.parametrize(
    ("per", "every", "count"),
    [(["mzi"], 1, 2), (["mzi"], 2, 1), (["mzi", "snspd"], 1, None), ("chip", 1, 1), ("cryostat", 1, 1)],
)
def test_bug_int_24_floor_items_follow_per_and_every(
    per: Any, every: int, count: int | None, tmp_path: Path
) -> None:
    support = [_support(id="chiller", mount="floor", size=mm(400, 400, 600), per=per, every=every)]
    asm = build(tmp_path, {"support": support})
    assert not misplaced(asm)
    if count is None:
        count = sum(c.type in per for c in load_device(BENCH).components.values())
    assert sum(b.id.startswith("support:chiller:") for b in asm.bodies) == count


@pytest.mark.parametrize(
    ("change", "text"),
    [
        ({"every": 0}, "every"),
        ({"every": 1.5}, "every"),
        ({"per": ["no_such_type"]}, "per"),
        ({"per": "room"}, "per"),
        ({"mount": "wall"}, "mount"),
        ({"colour": "red"}, "colour"),
    ],
)
def test_bug_int_24_a_malformed_support_entry_is_refused(
    change: dict[str, Any], text: str, tmp_path: Path
) -> None:
    msg = refused(tmp_path, {"support": [_support(**{"per": ["mzi"], **change})]})
    assert "HW-E007" in msg
    assert "support[x]" in msg
    assert text in msg


# ------------------------------------------------------------------ INT-25: automatic around fixed bodies
@pytest.mark.parametrize(
    ("bid", "on"),
    [
        ("support:compressor:1", "cryo0"),
        ("support:compressor:1", "system:1"),
        ("support:compressor:1", "rack:1"),
        ("system:1", "cryo0"),
        ("system:1", "rack:1"),
        ("cryo0", "system:1"),
        ("cryo0", "rack:1"),
    ],
)
def test_bug_int_25_automatic_bodies_move_around_the_fixed_one(bid: str, on: str, tmp_path: Path) -> None:
    """使用者把設備固定在自動擺放會用到的位置 / the user fixes a body where an automatic one would stand."""
    base = build(tmp_path, {})
    x, y, _ = base.body(on).position
    asm = build(tmp_path, {"fixed": {bid: {"position": mm(x * 1e3, y * 1e3, 0)}}})
    assert not misplaced(asm)
    assert asm.body(bid).fixed
    assert asm.body(bid).position == pytest.approx((x, y, 0.0))
    roots = [b for b in asm.bodies if b.parent is None]
    assert all(_overlap(a, b) <= CONTACT_M for i, a in enumerate(roots) for b in roots[:i])


def test_bug_int_25_two_fixed_bodies_in_one_place_stay_a_conflict(tmp_path: Path) -> None:
    """固定的兩件互撞是真實衝突，照樣回報 / two fixed bodies in one place are a real conflict."""
    place = {"position": mm(3000, 0, 0)}
    asm = build(tmp_path, {"fixed": {"cryo0": place, "system:1": place}})
    assert not asm.valid
    assert any({"cryo0", "system:1"} <= set(c.bodies) for c in asm.conflicts)


# ------------------------------------------------------------------------- INT-23: output folders
def test_bug_int_23_assemble_makes_the_output_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    use_packs(tmp_path, monkeypatch)
    out = tmp_path / "new" / "deep" / "x.json"
    assert main(["assemble", "--device", str(BENCH), "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["bodies"]
    (tmp_path / "file").write_text("", encoding="utf-8")
    capsys.readouterr()
    assert main(["assemble", "--device", str(BENCH), "--out", str(tmp_path / "file/x.json")]) == 1
    assert "file" in capsys.readouterr().err
