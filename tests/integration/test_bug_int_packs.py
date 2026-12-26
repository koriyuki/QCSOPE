"""資料包檔案的錯誤必須在檢查時指出檔案與欄位，且正確的檔案照字面生效（bug.md INT-08…INT-37）。

Mistakes in data-pack files are reported with file and field, and valid files mean what they say
(bug.md INT-08 to INT-37).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml
from pack_helpers import SNSPD_SPECS, part_doc, use_packs, write_pack

from qcsope.cli import main
from qcsope.cli_hardware import parse_where
from qcsope.errors import HardwareError, QCSOPEError
from qcsope.experiment.presets import device_path
from qcsope.hardware import load_device
from qcsope.hardware.binding import bound_parts
from qcsope.integration import PartCatalog, open_pack
from qcsope.integration.dataset import _metrology
from qcsope.integration.readiness import check_pack, init_pack, readiness

BENCH = device_path("p1_lab_bench")
DET = "TestVendor:DET-1@A"
BIND: dict[str, Any] = {"type:snspd": {"part": DET}}


def specs(**changes: Any) -> dict[str, Any]:
    return {**SNSPD_SPECS, **changes}


def det(number: str = "DET-1", changes: Mapping[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    return part_doc("snspd", number, specs(**(changes or {})), **extra)


def lab(root: Path, part: dict[str, Any] | None = None, files: Mapping[str, Any] | None = None,
        entry: Mapping[str, Any] | None = None, **top: Any) -> Path:  # fmt: skip
    d = write_pack(root, "lab", {"det": part or det()}, entry=entry or {"bindings": BIND}, **top)
    for name, body in (files or {}).items():
        f = d / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(body if isinstance(body, bytes) else str(body).encode("utf-8"))
    return d


def refused(root: Path) -> str:
    """``data check`` 拒絕並附上說明 / the message with which the pack is refused."""
    with pytest.raises(QCSOPEError) as ei:
        check_pack(root)
    return str(ei.value)


# ---------------------------------------------------------------- INT-08, 09: numbers in part files
@pytest.mark.parametrize(
    ("spec", "value"),
    [
        ("system_efficiency", {"typ": "0.92", "min": 0.5}),
        ("system_efficiency", {"typ": "0,92", "min": 0.88}),
        ("dark_count_rate", {"typ": "<100", "max": 300, "unit": "Hz"}),
        ("system_efficiency", {"min": "about 0.8", "typ": 0.9}),
        ("system_efficiency", {"typ": 92}),
        ("dark_count_rate", {"typ": -5, "unit": "Hz"}),
        ("reset_time", {"typ": -25, "unit": "ns"}),
        ("reset_time", {"typ": float("inf"), "unit": "ns"}),
        ("pnr_levels", 15.7),
    ],
)
def test_bug_int_08_09_a_spec_that_is_no_possible_number_is_refused(
    spec: str, value: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    changes = {spec: value, **({"pnr": True} if spec == "pnr_levels" else {})}
    root = lab(tmp_path, det(changes=changes))
    msg = refused(root)
    assert "HW-E00" in msg
    assert spec in msg
    assert "det.part.yaml" in msg
    use_packs(tmp_path, monkeypatch, "lab")
    with pytest.raises(QCSOPEError):  # 與 data check 一致 / the same verdict as data check
        load_device(BENCH)


def test_bug_int_08_a_missing_typ_still_uses_the_pessimistic_end(tmp_path: Path) -> None:
    root = lab(tmp_path, det(changes={"system_efficiency": {"min": 0.5}}))
    _, warnings = check_pack(root)
    assert any("system_efficiency" in w for w in warnings)


@pytest.mark.parametrize(
    ("binding", "text"),
    [
        ({"part": DET, "spec_point": "typical"}, "typical"),
        ({"part": DET, "operating_point": "nope"}, "nope"),
        (DET, "type:snspd"),
    ],
)
def test_bug_int_09_bindings_are_checked_as_when_a_device_loads(
    binding: Any, text: str, tmp_path: Path
) -> None:
    msg = refused(lab(tmp_path, entry={"bindings": {"type:snspd": binding}}))
    assert "HW-E0" in msg
    assert text in msg


def _pdk() -> dict[str, Any]:
    f = Path(open_pack("standin").root) / "pdk/demo_sin.pdk.yaml"
    doc = yaml.safe_load(f.read_text(encoding="utf-8"))
    return {**doc, "origin": "real"}


@pytest.mark.parametrize(
    ("path", "value", "text"),
    [
        (("cells", "waveguide", "params", "loss"), {"value": 0.5, "unit": "nm"}, "loss"),
        (("cells", "waveguide", "params", "loss"), {"value": -0.5, "unit": "dB/cm"}, "loss"),
        (
            ("process_variation", "statistical", "waveguide.width_deviation"),
            {"mean": 0, "sigma": 5, "unit": "dB"},
            "width_deviation",
        ),
        (
            ("process_variation", "corners", "wide", "waveguide.width_deviation"),
            {"mean": 1, "unit": "nm"},
            "width_deviation",
        ),
        (("process_variation", "corners", "wide", "waveguide.width_deviation"), "15 nm", "width_deviation"),
        (("layer_stack", 2, "thickness"), {"value": -300, "unit": "nm"}, "thickness"),
        (("layer_stack", 2, "name"), None, "name"),
        (("design_rules", "min_gap"), {"value": -1, "unit": "nm"}, "min_gap"),
        (("design_rules",), ["a"], "design_rules"),
    ],
)
def test_bug_int_09_10_pdk_values_are_checked(
    path: tuple[Any, ...], value: Any, text: str, tmp_path: Path
) -> None:
    doc = _pdk()
    at: Any = doc
    for key in path[:-1]:
        at = at[key]
    if value is None:
        del at[path[-1]]
    else:
        at[path[-1]] = value
    entry = {"bindings": BIND, "pdk": {"file": "pdk/f.pdk.yaml", "corner": "statistical"}}
    msg = refused(lab(tmp_path, files={"pdk/f.pdk.yaml": yaml.safe_dump(doc)}, entry=entry))
    assert "HW-E007" in msg
    assert text in msg


def test_bug_int_09_the_unchanged_pdk_passes(tmp_path: Path) -> None:
    entry = {"bindings": BIND, "pdk": {"file": "pdk/f.pdk.yaml", "corner": "wide"}}
    root = lab(tmp_path, files={"pdk/f.pdk.yaml": yaml.safe_dump(_pdk())}, entry=entry)
    pack, _ = check_pack(root)
    assert pack.name == "lab"


# ------------------------------------------------------------- INT-10: ordinary mistakes in the files
BAD_PACKS: list[tuple[str, dict[str, Any], tuple[str, ...]]] = [
    ("devices_list", {"doc": {"devices": ["a"]}}, ("HW-E010", "datapack.yaml", "devices")),
    ("shapes_list", {"doc": {"shapes": ["a"]}}, ("HW-E010", "datapack.yaml", "shapes")),
    ("reference_list", {"doc": {"reference": ["a"]}}, ("HW-E010", "datapack.yaml", "reference")),
    ("pdk_text", {"entry": {"pdk": "file.yaml"}}, ("HW-E010", "datapack.yaml", "pdk")),
    ("alias_list", {"part": {"alias": ["a"]}}, ("HW-E006", "det.part.yaml", "alias")),
    ("points_list", {"part": {"operating_points": ["a"]}}, ("HW-E006", "det.part.yaml", "operating_points")),
    ("interfaces_text", {"part": {"interfaces": "sma"}}, ("HW-E006", "det.part.yaml", "interfaces")),
    ("mechanical_text", {"part": {"mechanical": "rack"}}, ("HW-E006", "det.part.yaml", "mechanical")),
    (
        "cavity_no_unit",
        {
            "part": {
                "mechanical": {
                    "mount": "rack",
                    "size": {"value": [440, 400, 88], "unit": "mm"},
                    "cavity": {"value": [1, 1, 1]},
                }
            }
        },
        ("HW-E006", "det.part.yaml", "cavity"),
    ),
    (
        "safety_cp950",
        {"doc": {"safety": "safety.yaml"}, "files": {"safety.yaml": "# 安全限制\nlimits: {}\n".encode("cp950")}},
        ("HW-E010", "safety.yaml"),
    ),
    (
        "lab_cp950",
        {"doc": {"drivers": "lab.yaml"}, "files": {"lab.yaml": "# 儀器\ndevices: {}\n".encode("cp950")}},
        ("HW-E010", "lab.yaml"),
    ),
    (
        "assembly_syntax",
        {"doc": {"assembly": "a.yaml"}, "files": {"a.yaml": "rack: {units: [\n"}},
        ("HW-E007", "a.yaml"),
    ),
]  # fmt: skip


@pytest.mark.parametrize(("case", "want"), [(c, w) for _, c, w in BAD_PACKS], ids=[n for n, *_ in BAD_PACKS])
def test_bug_int_10_ordinary_mistakes_name_the_file_and_field(
    case: dict[str, Any],
    want: tuple[str, ...],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    lab(tmp_path, det(**case.get("part", {})), case.get("files"), case.get("entry"), **case.get("doc", {}))
    use_packs(tmp_path, monkeypatch)
    assert main(["data", "check", "lab"]) == 1
    err = capsys.readouterr().err
    for text in want:
        assert text in err


def test_bug_int_10_programming_errors_are_not_hidden(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """檔案錯誤變成訊息，但程式本身的錯誤仍要看得到 / file errors become messages; a bug still shows."""
    lab(tmp_path)
    use_packs(tmp_path, monkeypatch)

    def broken(*_a: Any) -> None:
        raise KeyError("bug")

    monkeypatch.setattr("qcsope.integration.readiness.check_pack", broken)
    with pytest.raises(KeyError):
        main(["data", "check", "lab"])


# ------------------------------------------------------------ INT-12, 13, 20, 21, 22: choosing the data
def _efficiency(cid: str = "det_a0") -> float:
    return load_device(BENCH).realize(0).known().resolve(f"{cid}.system_efficiency").value_si


@pytest.mark.parametrize("key", ["qcsope_p1_lab_bench", "qcsope_p1_*"])
def test_bug_int_12_a_binding_for_a_specific_device_wins(
    key: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = lab(tmp_path)
    second = det("DET-2", {"system_efficiency": {"typ": 0.5}})
    (root / "parts/det2.part.yaml").write_text(yaml.safe_dump(second), encoding="utf-8")
    doc = yaml.safe_load((root / "datapack.yaml").read_text(encoding="utf-8"))
    doc["devices"] = {
        "*": {"bindings": {"det_*": {"part": DET}}},
        key: {"bindings": {"det_a*": {"part": "TestVendor:DET-2@A"}}},
    }
    (root / "datapack.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    use_packs(tmp_path, monkeypatch, "lab")
    assert _efficiency("det_a0") == pytest.approx(0.5)
    others = [c for c, d in load_device(BENCH).components.items() if d.type == "snspd" and c[4] != "a"]
    assert others
    assert _efficiency(others[0]) == pytest.approx(0.85)


@pytest.mark.parametrize("name", ["lab", "./datapacks/lab"])
def test_bug_int_13_the_choice_holds_in_every_folder(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lab(tmp_path / "a" / "datapacks")
    (tmp_path / "b").mkdir()
    monkeypatch.setenv("QCSOPE_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("QCSOPE_DATAPACK", raising=False)
    monkeypatch.delenv("QCSOPE_DATAPACKS", raising=False)
    monkeypatch.chdir(tmp_path / "a")
    assert main(["data", "use", name]) == 0
    monkeypatch.delenv("QCSOPE_DATAPACK")  # 新的行程沒有這個變數 / a new process does not have it
    monkeypatch.chdir(tmp_path / "b")
    assert _efficiency() == pytest.approx(0.85)
    capsys.readouterr()
    assert main(["data", "status"]) == 0
    assert "lab" in capsys.readouterr().out.splitlines()[0]
    assert main(["data", "list"]) == 0
    assert any(ln.startswith("* lab") for ln in capsys.readouterr().out.splitlines())
    # 內建資料包以名稱記住 / built-in packs are remembered by name
    assert main(["data", "use", "standin"]) == 0
    assert (tmp_path / "home/active_datapack").read_text(encoding="utf-8") == "standin\n"


def test_bug_int_20_data_use_says_when_the_environment_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    use_packs(tmp_path, monkeypatch, "public")
    assert main(["data", "use", "standin"]) == 0
    assert "QCSOPE_DATAPACK=public" in capsys.readouterr().err
    monkeypatch.setenv("QCSOPE_DATAPACK", "public")
    assert main(["data", "use", "public"]) == 0
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("name", ["standin", "public"])
def test_bug_int_21_built_in_names_are_reserved(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    use_packs(tmp_path / "datapacks", monkeypatch)
    monkeypatch.chdir(tmp_path)
    assert main(["data", "init", name]) == 1
    assert "HW-E010" in capsys.readouterr().err
    assert not list(tmp_path.rglob("datapack.yaml"))
    # 之前建立的同名資料夾也不會遮蔽內建資料包 / a folder made earlier does not shadow it either
    write_pack(tmp_path / "datapacks", name)
    assert "integration" in open_pack(name).root.parts


def test_bug_int_22_a_broken_pack_does_not_hide_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lab(tmp_path)
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken/datapack.yaml").write_text("x: [", encoding="utf-8")
    use_packs(tmp_path, monkeypatch)
    assert main(["data", "list"]) == 0
    out = capsys.readouterr().out
    assert "✗" in next(ln for ln in out.splitlines() if ln[2:].startswith("broken"))
    assert "✗" not in next(ln for ln in out.splitlines() if ln[2:].startswith("lab"))


# ------------------------------------------------------------------ INT-17: searching the catalog
def _found(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    rc = main(["parts", "snspd", *(x for a in args for x in ("--where", a))])
    got = capsys.readouterr()
    return rc, got.out + got.err


@pytest.mark.parametrize(
    "where",
    [
        ["manufacturer=TestVendor"],
        ["manufacturer=Test*"],
        ["part_number=DET-1"],
        ["part_number=DET-1", "system_efficiency>=0.8"],
        ["reset_time>=30ns", "reset_time<=32 ns"],
        ["timing_jitter_fwhm=45ps"],
        ["timing_jitter_fwhm<=4.5e1ps"],
    ],
)
def test_bug_int_17_text_values_are_taken_whole(
    where: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lab(tmp_path)
    use_packs(tmp_path, monkeypatch, "lab")
    rc, out = _found(where, capsys)
    assert rc == 0
    assert DET in out


@pytest.mark.parametrize(
    ("where", "text"),
    [
        (["nosuchspec>=1"], "nosuchspec"),
        (["reset_time<=30 Hz"], "reset_time"),
        (["manufacturer>=3"], "manufacturer"),
        (["pnr>=1"], "pnr"),
        (["reset_time<=fast"], "reset_time"),
        (["reset_time<=30ns", "reset_time<=20ns"], "reset_time"),
        (["reset_time<=30ns", "reset_time>=1us"], "reset_time"),
    ],
)
def test_bug_int_17_a_condition_that_cannot_be_checked_is_an_error(
    where: list[str], text: str, capsys: pytest.CaptureFixture[str]
) -> None:
    rc, out = _found(where, capsys)
    assert rc == 1
    assert text in out


def test_bug_int_17_parse_where() -> None:
    assert parse_where(["manufacturer=QCSOPE-StandIn", "pnr=true", "reset_time<=3.5e1 ns"]) == {
        "manufacturer": "QCSOPE-StandIn",
        "pnr": True,
        "reset_time": {"max": 35.0, "unit": "ns"},
    }


# ------------------------------------------------------------ INT-18, 26, 27: CSV and JSON part files
HEAD = "manufacturer,part_number,revision,date,profile,lifecycle,spec,min,typ,max,unit\n"
ROWS = (
    "Acme,X-1,C,2027-01-15,snspd/1.0,active,system_efficiency,0.88,0.92,,\n"
    "Acme,X-1,C,2027-01-15,snspd/1.0,active,dark_count_rate,,10,100,Hz\n"
    "Acme,X-1,C,2027-01-15,snspd/1.0,active,reset_time,,25,,ns\n"
    "Acme,X-1,C,2027-01-15,snspd/1.0,active,timing_jitter_fwhm,,20,,ps\n"
)


def _import(tmp_path: Path, name: str, body: bytes) -> PartCatalog:
    f = tmp_path / name
    f.write_bytes(body)
    cat = PartCatalog()
    cat.load(f)
    return cat


def test_bug_int_18_json_with_a_byte_order_mark(tmp_path: Path) -> None:
    cat = _import(tmp_path, "b.json", json.dumps(det()).encode("utf-8-sig"))
    assert list(cat.parts) == [DET]


@pytest.mark.parametrize("body", [json.dumps(det()).encode()[:-5], b"", b"5"], ids=["cut", "empty", "number"])
def test_bug_int_18_bad_json_is_a_part_file_error(body: bytes, tmp_path: Path) -> None:
    with pytest.raises(HardwareError) as ei:
        _import(tmp_path, "c.json", body)
    assert ei.value.code == "HW-E006"
    assert "c.json" in str(ei.value)


def test_bug_int_26_empty_rows_are_skipped(tmp_path: Path) -> None:
    empty = "," * 10 + "\n"
    first, rest = ROWS.split("\n", 1)
    cat = _import(tmp_path, "d.csv", (HEAD + first + "\n" + empty + rest + empty).encode("utf-8-sig"))
    assert cat.get("Acme:X-1").value_si("reset_time") == pytest.approx(25e-9)
    with pytest.raises(HardwareError, match="row 3"):  # 行號仍指向檔案中的那一列 / the row of the file
        _import(tmp_path, "e.csv", (HEAD + empty + ROWS.replace("Acme", "", 1)).encode())


def test_bug_int_26_a_spec_given_twice_is_refused(tmp_path: Path) -> None:
    again = "Acme,X-1,C,2027-01-15,snspd/1.0,active,system_efficiency,,0.2,,\n"
    with pytest.raises(HardwareError, match="system_efficiency") as ei:
        _import(tmp_path, "g.csv", (HEAD + ROWS + again).encode())
    assert ei.value.code == "HW-E006"
    assert "row 6" in str(ei.value)


def _csv(*lines: tuple[str, str, str]) -> bytes:
    """每列的 profile、date、lifecycle / the profile, date and lifecycle of each row."""
    rows = [row.split(",") for row in ROWS.splitlines()]
    for row, (profile, date, lifecycle) in zip(rows, lines, strict=True):
        row[3:6] = [date, profile, lifecycle]
    return (HEAD + "".join(",".join(row) + "\n" for row in rows)).encode()


@pytest.mark.parametrize(
    ("third", "column"),
    [
        (("mzi/1.0", "", ""), "profile"),
        (("snspd/1.0", "2027-02-01", ""), "date"),
        (("snspd/1.0", "", "active"), "lifecycle"),
    ],
)
def test_r2_g_08_rows_that_contradict_each_other_about_the_part_are_refused(
    third: tuple[str, str, str], column: str, tmp_path: Path
) -> None:
    said, blank = ("snspd/1.0", "2027-01-15", "obsolete"), ("snspd/1.0", "", "")
    with pytest.raises(HardwareError, match=f"row 4: {column} of Acme:X-1@C") as ei:
        _import(tmp_path, "h.csv", _csv(said, blank, third, blank))
    assert ei.value.code == "HW-E006"


def test_r2_g_08_a_column_about_the_part_may_be_given_in_any_row(tmp_path: Path) -> None:
    blank = ("snspd/1.0", "", "")
    cat = _import(tmp_path, "i.csv", _csv(blank, ("snspd/1.0", "2027-01-15", "obsolete"), blank, blank))
    part = cat.get("Acme:X-1")
    assert (part.lifecycle, part.provenance.date) == ("obsolete", "2027-01-15")
    assert _import(tmp_path, "j.csv", _csv(blank, blank, blank, blank)).get("Acme:X-1").lifecycle == "active"


def test_r2_g_09_an_unknown_part_type_is_an_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["parts", "nosuch"]) == 1
    out = capsys.readouterr()
    assert "HW-E005" in out.err
    assert "snspd, spad" in out.err  # 列出可用的型別 / the known types are listed
    assert main(["parts", "spad"]) == 0


def test_r2_g_10_an_unedited_safety_template_is_not_real_data(tmp_path: Path) -> None:
    root = init_pack("tpl", tmp_path)
    template = (root / "templates" / "safety.yaml.txt").read_text(encoding="utf-8")
    config = (root / "datapack.yaml").read_text(encoding="utf-8")
    (root / "datapack.yaml").write_text(config + "\nsafety: safety.yaml\n", encoding="utf-8")

    def status(text: str) -> str:
        (root / "safety.yaml").write_text(text, encoding="utf-8")
        return {i.key: i.status for i in readiness(check_pack(root)[0])}["safety"]

    cleared = template.replace("origin: stand_in\n", "")
    edited = cleared.replace("max: 100, unit: mW", "max: 60, unit: mW")
    assert cleared != template
    assert edited != cleared
    assert status(template) == "stand_in"
    assert status(cleared) == "stand_in"  # 舊版範本的複本 / a copy of the older template
    assert status(template.replace("max: 100, unit: mW", "max: 60, unit: mW")) == "stand_in"
    assert status(edited) == "real"


def test_bug_int_26_metrology_rows() -> None:
    head = "parameter,value,uncertainty,unit\n"
    row = "dc_e1.measured_gap,300,2,nm\n"
    assert len(_metrology((head + ",,,\n" + row + ",,,\n").encode())) == 1
    with pytest.raises(HardwareError, match="twice") as ei:
        _metrology((head + row + ",,,\n" + row).encode())
    assert "4" in str(ei.value)


def test_bug_int_27_csv_and_json_parts_of_a_pack_are_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {
        "parts/more.csv": HEAD + ROWS,
        "parts/sub/one.json": json.dumps(det("DET-3")),
        "parts/notes.txt": "not a part",
    }
    entry = {"bindings": {"type:snspd": {"part": "Acme:X-1@C"}}}
    root = lab(tmp_path, files=files, entry=entry)
    pack, _ = check_pack(root)
    assert {"Acme:X-1@C", "TestVendor:DET-3@A", DET} <= set(pack.catalog.parts)
    use_packs(tmp_path, monkeypatch, "lab")
    assert _efficiency() == pytest.approx(0.92)
    # 同一個零件寫在兩個檔案時不默默選一個 / the same part in two files is not decided silently
    (root / "parts/copy.json").write_text(json.dumps(det()), encoding="utf-8")
    msg = refused(root)
    assert "HW-E006" in msg
    assert "copy.json" in msg
    assert "det.part.yaml" in msg


# --------------------------------------------------------------------- INT-30: the generated README
def test_bug_int_30_the_readme_puts_the_twin_into_the_pack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_packs(tmp_path, monkeypatch)
    monkeypatch.delenv("QCSOPE_DATAPACKS")
    monkeypatch.chdir(tmp_path)
    assert main(["data", "init", "my_lab"]) == 0
    text = (tmp_path / "datapacks/my_lab/README.md").read_text(encoding="utf-8")
    outs = [ln.split("--out ")[1].split("`")[0] for ln in text.splitlines() if "--out " in ln]
    assert outs == ["datapacks/my_lab/twins/chip_0001"] * 2
    assert text.count("`twin: twins/chip_0001`") == 2


# --------------------------------------------------------------- INT-35, 36: found while fixing
def test_bug_int_35_the_operating_point_is_part_of_the_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同一零件在不同偏壓下數值不同，紀錄要分得出來 / the values depend on the operating point, so the
    provenance has to name it."""
    part = det(operating_points={"high_bias": {"system_efficiency": {"typ": 0.7}}})
    lab(tmp_path, part, entry={"bindings": {"type:snspd": {"part": DET, "operating_point": "high_bias"}}})
    use_packs(tmp_path, monkeypatch, "lab")
    assert _efficiency() == pytest.approx(0.7)
    record = bound_parts(load_device(BENCH).raw)["det_a0"]
    assert (record["part"], record["operating_point"]) == (DET, "high_bias")
    lab(tmp_path, part)
    assert "operating_point" not in bound_parts(load_device(BENCH).raw)["det_a0"]


@pytest.mark.parametrize(
    ("where", "hit"),
    [
        ("timing_jitter_fwhm=45000fs", True),
        ("timing_jitter_fwhm>=45000fs", True),
        ("timing_jitter_fwhm=45.2ps", False),
        ("reset_time=1100ps", True),
        ("reset_time=1.1001ns", False),
        ("reset_time<=1.0999ns", False),
    ],
)
def test_bug_int_36_a_limit_in_another_unit_matches_the_same_value(
    where: str, hit: bool, tmp_path: Path
) -> None:
    root = lab(tmp_path, det(changes={"reset_time": {"typ": 1.1, "unit": "ns"}}))
    found = open_pack(str(root)).catalog.find("snspd", parse_where([where]))
    assert (DET in [p.ref for p in found]) is hit
