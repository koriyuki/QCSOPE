"""spec §23.6 PR-7：QHDL 欄位 ``s_parameters``——讀檔、埠對應、include、preset、雜湊與診斷。

spec §23.6 PR-7: the QHDL field ``s_parameters``: reading, port assignment, includes, presets, hashes and
diagnostics.
"""

from __future__ import annotations

import copy
import datetime as dt
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml
from s_parameter_helpers import document, load, part, sweep, um, write_snp

from qcsope.hardware import Device, QHDLValidationError, device_from_mapping, load_device, validate_qhdl
from qcsope.hardware.overlays import Overlay
from qcsope.hardware.registry import get_spec
from qcsope.hardware.s_parameters import LOSS_SCALE, S_PARAMETERS, SParameterTable

pytest.importorskip("skrf", reason="需要 qcsope[photonics] / needs qcsope[photonics]")
NOW = dt.datetime(2026, 11, 28, 12, 0, tzinfo=dt.UTC)
C, S = np.cos(0.7), 1j * np.sin(0.7)
#: 分光比 cos²0.7 的無反射耦合器，埠序 in0、in1、out0、out1 / a reflection-free coupler, ports in0, in1, out0, out1
COUPLER = np.block(
    [[np.zeros((2, 2)), np.array([[C, S], [S, C]])], [np.array([[C, S], [S, C]]), np.zeros((2, 2))]]
)
PORTS = ["in0", "in1", "out0", "out1"]


def _file(folder: Path, name: str = "dc.s4p", matrix: Any = COUPLER) -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    return write_snp(path, *sweep(matrix))


def _block(name: str = "dc.s4p", **extra: Any) -> dict[str, Any]:
    return {"file": name, "ports": list(PORTS), "time_convention": "exp(-iwt)", **extra}


def _coupler(block: Any, **more: Any) -> dict[str, Any]:
    return document({**part("directional_coupler", s_parameters=block), **more})


def _table(dev: Device, cid: str = "x") -> SParameterTable:
    table = dev.components[cid].layer("design")[S_PARAMETERS].table
    assert table is not None
    return table


def _error(doc: dict[str, Any], folder: Path, code: str) -> str:
    """載入應失敗而且只有這一種錯誤；回傳英文訊息 / loading must fail with this error alone; returns the message."""
    with pytest.raises(QHDLValidationError) as exc:
        load(doc, folder)
    found = [d for d in exc.value.diagnostics if d.severity == "error"]
    assert {d.code for d in found} == {code}, [str(d) for d in found]
    assert all(d.hint_zh and d.hint_en for d in found)
    return found[0].message_en


def _warnings(dev: Device) -> list[str]:
    return [d.message_en for d in dev.diagnostics if d.code == "QHDL-W004"]


# ------------------------------------------------------------------------------ reading and keeping the numbers
def test_spec_23_6_numbers_live_in_the_document(tmp_path: Path) -> None:
    """載入後數值在文件內：刪除檔案後仍能由同一份文件重建，內容與雜湊都相同 / the numbers are kept in the document: it
    builds the same device, with the same hash, after the file is gone."""
    path = _file(tmp_path)
    dev = load(_coupler(_block()), tmp_path)
    np.testing.assert_allclose(_table(dev).s[2], COUPLER, atol=1e-15)
    path.unlink()
    again = load(dict(dev.raw), tmp_path)
    assert _table(again) == _table(dev)
    assert hash(_table(again)) == hash(_table(dev))
    assert (again.hash(), again.design_hash()) == (dev.hash(), dev.design_hash())
    with pytest.raises(ValueError, match="read-only"):
        _table(dev).s[0, 0, 0] = 1.0


def test_spec_23_6_the_hash_covers_the_content(tmp_path: Path) -> None:
    """同名但內容不同的檔案，裝置雜湊不同 / two files of the same name with different content give different hashes."""
    hashes = set()
    for k, matrix in enumerate((COUPLER, 0.99 * COUPLER)):
        _file(tmp_path / str(k), matrix=matrix)
        dev = load(_coupler(_block()), tmp_path / str(k))
        hashes.add((dev.hash(), dev.design_hash()))
    assert len({h for h, _ in hashes}) == len({d for _, d in hashes}) == 2


def test_spec_23_6_changed_settings_read_the_file_again(tmp_path: Path) -> None:
    """改了檔名、埠或時間慣例就重新讀檔，只改別的就不讀 / another file, other ports or another time convention read the
    file again, and nothing else does."""
    _file(tmp_path)
    _file(tmp_path, "other.s4p", 0.5 * COUPLER)
    raw = dict(load(_coupler(_block()), tmp_path).raw)
    swapped = load(raw, tmp_path)
    path = "x.design.s_parameters"
    flipped = device_from_mapping(
        raw, overrides={f"{path}.ports": ["in1", "in0", "out0", "out1"]}, base_dir=tmp_path
    )
    assert _table(flipped).ports == ("in1", "in0", "out0", "out1")
    other = device_from_mapping(raw, overrides={f"{path}.file": "other.s4p"}, base_dir=tmp_path)
    np.testing.assert_allclose(_table(other).s, 0.5 * _table(swapped).s, atol=1e-15)
    conj = device_from_mapping(raw, overrides={f"{path}.time_convention": "exp(+jwt)"}, base_dir=tmp_path)
    np.testing.assert_allclose(_table(conj).s, np.conj(_table(swapped).s), atol=1e-15)
    (tmp_path / "dc.s4p").unlink()
    kept = device_from_mapping(raw, overrides={"x.design.length": um(20)}, base_dir=tmp_path)
    assert _table(kept) == _table(swapped)
    assert "cannot read" in _error(
        {**raw, "templates": {}, **_coupler(_block("gone.s4p"))}, tmp_path, "QHDL-E011"
    )


def test_spec_23_6_paths_start_at_the_file_that_names_them(tmp_path: Path) -> None:
    """include 的檔案、它的 template 與 preset 都以自己的資料夾為準 / an included file, its templates and its presets
    use their own folder."""
    _file(tmp_path / "sub", "sp/a.s4p")
    _file(tmp_path / "sub", "sp/b.s4p", 0.9 * COUPLER)
    _file(tmp_path, "top.s4p", 0.8 * COUPLER)
    inner = document(part("directional_coupler", s_parameters=_block("sp/a.s4p")))
    inner["templates"]["measured"] = {**inner["templates"]["dc"], "s_parameters": _block("sp/b.s4p")}
    inner["presets"] = {
        "other": {"x.design.s_parameters": _block("sp/b.s4p")},
        "name": {"x.design.s_parameters.file": "sp/b.s4p"},
    }
    (tmp_path / "sub" / "inner.yaml").write_text(
        yaml.safe_dump({k: inner[k] for k in ("templates", "components", "presets")}), encoding="utf-8"
    )
    main = {k: inner[k] for k in ("qhdl_version", "device")}
    main["include"] = ["sub/inner.yaml"]
    main["components"] = [
        part("directional_coupler", cid="y", s_parameters=_block("top.s4p")),
        part("mzi", cid="m", coupler_a={"ref": "measured"}),
    ]
    path = tmp_path / "main.qhdl.yaml"
    path.write_text(yaml.safe_dump(main), encoding="utf-8")
    dev = load_device(path, now=NOW)
    size = {c: np.linalg.norm(_table(dev, c).s[0]) / np.linalg.norm(COUPLER) for c in ("x", "y")}
    assert size == pytest.approx({"x": 1.0, "y": 0.8})
    fv = dev.templates["measured"].values[S_PARAMETERS]
    assert fv.table is not None
    assert np.linalg.norm(fv.table.s[0]) == pytest.approx(0.9 * np.linalg.norm(COUPLER))
    for preset in ("other", "name"):
        changed = load_device(path, preset=preset, now=NOW)
        assert np.linalg.norm(_table(changed).s[0]) == pytest.approx(0.9 * np.linalg.norm(COUPLER))
    assert [d for d in validate_qhdl(path, now=NOW) if d.severity == "error"] == []


def test_spec_23_6_absolute_paths_work(tmp_path: Path) -> None:
    path = _file(tmp_path / "elsewhere")
    assert _table(load(_coupler(_block(str(path))), tmp_path)).file == str(path)


# ------------------------------------------------------------------------------ ports
def test_spec_23_6_ports_are_assigned_as_listed(tmp_path: Path) -> None:
    """``ports`` 依檔案的埠順序，null 為沒有使用的檔案埠 / ``ports`` follows the order of the file, null marks a file
    port that is not used."""
    big = np.zeros((5, 5), dtype=complex)
    order = [3, 0, 4, 1]  # in0 在檔案的第 4 埠… / in0 is the fourth port of the file …
    big[np.ix_(order, order)] = COUPLER
    _file(tmp_path, "five.s5p", big)
    names = ["in1", "out1", None, "in0", "out0"]
    table = _table(load(_coupler(_block("five.s5p", ports=names)), tmp_path))
    assert table.ports == ("in1", "out1", "", "in0", "out0")


@pytest.mark.parametrize(
    ("ports", "wrong"),
    [
        (["in0", "in0", "out0", "out1"], "in0, in1"),
        (["in0", "in1", "out0", None], "out1"),
        (["in0", "in1", "out0", "west"], "out1, west"),
        (["in0", "in1", "out0", "heater"], "heater, out1"),
    ],
)
def test_spec_23_6_ports_that_do_not_fit(tmp_path: Path, ports: list[Any], wrong: str) -> None:
    _file(tmp_path)
    assert f"({wrong})" in _error(_coupler(_block(ports=ports)), tmp_path, "QHDL-E004")


def test_spec_23_6_subcircuit_ports_come_from_the_qhdl(tmp_path: Path) -> None:
    _file(tmp_path)
    sub = {
        "id": "x",
        "type": "photonic_subcircuit",
        "fidelity": "L1",
        "design": {"s_parameters": _block(ports=["a", "b", "c", "d"])},
        "ports": {"a": {"kind": "optical_in"}, "b": {"kind": "optical_in"}},
    }
    assert "(c, d)" in _error(document(sub), tmp_path, "QHDL-E004")
    sub["ports"] |= {"c": {"kind": "optical_out"}, "d": {"kind": "optical_out"}}
    assert _table(load(document(sub), tmp_path)).ports == ("a", "b", "c", "d")
    sub["design"] = {}
    assert "'s_parameters'" in _error(document(sub), tmp_path, "QHDL-E011")


# ------------------------------------------------------------------------------ refusals
def test_spec_23_6_non_passive_files(tmp_path: Path) -> None:
    """整個頻帶都放大光的檔案載入時就拒絕；只有一部分時警告 / a file that amplifies over the whole band is refused when
    it is loaded, one that does so in part gets a warning."""
    rng = np.random.default_rng(7)
    for k in range(100):
        a = rng.normal(size=(4, 4)) + 1j * rng.normal(size=(4, 4))
        top = 1.0 + 1.001e-6 * 10.0 ** rng.uniform(0.0, 6.0)
        _file(tmp_path, matrix=a / np.linalg.norm(a, 2) * top)
        assert "is not passive" in _error(_coupler(_block()), tmp_path, "QHDL-E006"), k
    f, s = sweep(COUPLER)
    s[0] *= 1.0 + 0.9e-6
    write_snp(tmp_path / "dc.s4p", f, s)
    assert _warnings(load(_coupler(_block()), tmp_path)) == []
    s[0] *= 1.1
    write_snp(tmp_path / "dc.s4p", f, s)
    found = _warnings(load(_coupler(_block()), tmp_path))
    assert len(found) == 1
    assert "not passive at 1 frequencies" in found[0]


@pytest.mark.parametrize(
    ("block", "code", "text"),
    [
        ("dc.s4p", "QHDL-E011", "must be {file, ports, time_convention}"),
        ({"ports": PORTS}, "QHDL-E011", "must be {file, ports, time_convention}"),
        ({"file": ""}, "QHDL-E011", "must be {file, ports, time_convention}"),
        (_block(ports="in0"), "QHDL-E011", "ports must be a list"),
        (_block(ports=[1, 2, 3, 4]), "QHDL-E011", "ports must be a list"),
        (_block(time_convention="exp(iwt)"), "QHDL-E006", "time_convention 'exp(iwt)' is not one of"),
        (_block(port_order=PORTS), "QHDL-E013", "has unknown keys ['port_order']"),
    ],
)
def test_spec_23_6_malformed_blocks(tmp_path: Path, block: Any, code: str, text: str) -> None:
    _file(tmp_path)
    assert text in _error(_coupler(block), tmp_path, code)


def test_spec_23_6_damaged_numbers_are_refused(tmp_path: Path) -> None:
    """``data`` 損壞或不完整：不使用，也不當機 / a damaged or incomplete ``data`` block is neither used nor a crash."""
    _file(tmp_path)
    raw = dict(load(_coupler(_block()), tmp_path).raw)
    good = raw["components"][0]["design"]["s_parameters"]["data"]
    for change in (
        {"s": good["s"][:-8]},
        {"s": "!" * 64},
        {"s": good["frequency"]},
        {"frequency": None},
        {"ports": "in0"},
        {"ports": ["in0", "in1"]},
        {"sha256": None, "s": ""},
    ):
        doc = copy.deepcopy(raw)
        doc["components"][0]["design"]["s_parameters"]["data"] |= change
        with pytest.raises(QHDLValidationError) as exc:
            load(doc, tmp_path)
        codes = {d.code for d in exc.value.diagnostics if d.severity == "error"}
        assert codes <= {"QHDL-E011", "QHDL-E006"}, change
    doc = copy.deepcopy(raw)
    del doc["components"][0]["design"]["s_parameters"]["data"]["s"]
    assert "incomplete or damaged" in _error(doc, tmp_path, "QHDL-E011")
    del doc["components"][0]["design"]["s_parameters"][
        "data"
    ]  # 照提示：重新讀檔 / as the hint says: read again
    assert _table(load(doc, tmp_path)) == _table(load(raw, tmp_path))


def test_spec_23_6_only_a_coupler_template_may_have_a_file(tmp_path: Path) -> None:
    _file(tmp_path)
    write_snp(tmp_path / "wg.s2p", *sweep([[0, 0.9], [0.9, 0]]))
    doc = document(part("waveguide"))
    doc["templates"]["wg"]["s_parameters"] = {"file": "wg.s2p", "time_convention": "exp(-iwt)"}
    assert "a waveguide template cannot have" in _error(doc, tmp_path, "QHDL-E013")


def test_spec_23_6_loss_scale_needs_a_file(tmp_path: Path) -> None:
    doc = document(part("waveguide", s_parameter_loss_scale=0.5))
    assert "has no effect without ['s_parameters']" in _error(doc, tmp_path, "QHDL-E011")
    _file(tmp_path)
    block = _block()
    assert _warnings(load(_coupler(block), tmp_path)) == []
    bad = document(part("directional_coupler", s_parameters=block, s_parameter_loss_scale=-1))
    _error(bad, tmp_path, "QHDL-E006")


# ------------------------------------------------------------------------------ values a file replaces
def test_spec_23_6_replaced_values_are_reported(tmp_path: Path) -> None:
    """檔案描述做出來的元件：製程變異與實體幾何不再作用，載入時提醒；沒有檔案時不提醒 / the file is the part as made:
    fabrication spread and measured geometry no longer act, and loading says so (only when there is a file)."""
    _file(tmp_path)
    spread = {"gap_deviation": {"distribution": "normal", "sigma": 5, "unit": "nm"}}
    fine = _coupler(_block())
    assert _warnings(load(fine, tmp_path)) == []
    for more, name in (
        ({"fabrication": spread}, "fabrication.gap_deviation"),
        ({"instance": {"measured_gap": {"value": 305, "unit": "nm"}}}, "instance.measured_gap"),
    ):
        found = _warnings(load(_coupler(_block(), **more), tmp_path))
        assert len(found) == 1
        assert f"so {name} have no effect" in found[0]
        assert _warnings(load(document({**part("directional_coupler"), **more}), tmp_path)) == []
    # 耦合器有檔案的 MZI：兩個都有時耦合間距變異才沒有作用 / an MZI whose couplers have files: the spread of the gap
    # only loses its effect when both have one
    spread = {
        "coupler_gap_deviation": {"distribution": "normal", "sigma": 5, "unit": "nm"},
        "arm_length_mismatch": {"distribution": "normal", "sigma": 50, "unit": "nm"},
    }
    for which, lost in (
        (("coupler_a",), ""),
        (("coupler_a", "coupler_b"), "fabrication.coupler_gap_deviation"),
    ):
        doc = document({**part("mzi", **{c: {"ref": "measured"} for c in which}), "fabrication": spread})
        doc["templates"]["measured"] = {**doc["templates"]["dc"], "s_parameters": _block()}
        found = _warnings(load(doc, tmp_path))
        assert len(found) == bool(lost)
        assert all(f"so {lost} have no effect" in m for m in found)
    doc = document({**part("mzi", s_parameters=_block()), "fabrication": spread})
    (text,) = _warnings(load(doc, tmp_path))
    assert "fabrication.coupler_gap_deviation, fabrication.arm_length_mismatch" in text


def test_spec_23_6_instance_overlay_values_are_reported(tmp_path: Path) -> None:
    """量測到的晶片幾何（instance overlay）同樣被檔案取代 / measured chip geometry (an instance overlay) is replaced
    too."""
    _file(tmp_path)
    dev = load(_coupler(_block()), tmp_path)
    overlay = Overlay(
        layer="instance",
        instance_id="chip_1",
        entries={"x.measured_gap": {"value": 310, "unit": "nm"}},
        source="<chip_1>",
    )
    rd = dev.realize(0, instance=overlay)
    found = [d for d in rd.diagnostics if d.code == "QHDL-W004"]
    assert len(found) == 1
    assert "instance.measured_gap have no effect" in found[0].message_en


# ------------------------------------------------------------------------------ registry
def test_spec_23_6_registry_entries() -> None:
    for name in ("waveguide", "directional_coupler", "mzi", "photonic_subcircuit"):
        spec = get_spec(name)
        assert spec is not None
        assert spec.design_fields[S_PARAMETERS].kind == "s_parameters"
        assert spec.design_fields[S_PARAMETERS].required == (name == "photonic_subcircuit")
        assert spec.design_fields[LOSS_SCALE].needs == (S_PARAMETERS,)
        assert spec.fidelity_levels == ("L0", "L1", "L2", "L3")
    sub = get_spec("photonic_subcircuit")
    assert sub is not None
    assert set(sub.extra_port_kinds) == {"optical_in", "optical_out"}
