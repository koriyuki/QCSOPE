"""HW-03、04、06…10、12、13、18…22：QHDL 檔案讀取、include、診斷與製程抽樣。
Regressions for reading, merging, validating and sampling QHDL files."""

from __future__ import annotations

import copy
import datetime as dt
import math
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml

from qcsope.errors import QHDLUnitError
from qcsope.hardware import load_device, validate_qhdl
from qcsope.hardware.canonical import sha256_of
from qcsope.hardware.device import _sample
from qcsope.hardware.diagnostics import DiagnosticList
from qcsope.hardware.model import Distribution
from qcsope.hardware.overlays import load_overlay
from qcsope.hardware.qhdl_parser import load_document
from qcsope.hardware.yamlio import safe_load
from qcsope.units import parse_quantity

DEV = Path(__file__).resolve().parents[2] / "devices" / "photonic"
Doc = dict[str, Any]


@pytest.fixture
def doc() -> Doc:
    d: Doc = safe_load((DEV / "p1_single_qubit.qhdl.yaml").read_text(encoding="utf-8"))
    d["presets"] = {}
    d.pop("overlays", None)
    return d


@pytest.fixture
def write(tmp_path: Path) -> Callable[[str, Any], Path]:
    def _write(name: str, content: Any) -> Path:
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        text = (
            content
            if isinstance(content, str)
            else yaml.safe_dump(content, sort_keys=False, allow_unicode=True)
        )
        p.write_text(text, encoding="utf-8")
        return p

    return _write


Write = Callable[[str, Any], Path]


def _comp(d: Doc, cid: str) -> Doc:
    return next(c for c in d["components"] if c["id"] == cid)


def _errors(p: Path) -> list[tuple[str, str]]:
    return [(x.code, x.message_en + " @ " + x.location) for x in validate_qhdl(p) if x.severity == "error"]


def _codes(p: Path) -> set[str]:
    return {c for c, _ in _errors(p)}


# ------------------------------------------------------------------------------------ HW-03, HW-04
def test_bug_hw_03_optical_output_feeds_one_input(doc: Doc, write: Write) -> None:
    assert _errors(write("ok.qhdl.yaml", doc)) == []
    doc["connections"] = [c for c in doc["connections"] if c["to"] != "mzi_q0.in1"]
    doc["connections"].append({"from": "rail0.out", "to": "mzi_q0.in1"})
    ((code, text),) = _errors(write("b.qhdl.yaml", doc))
    assert code == "QHDL-E005"
    assert "rail0.out" in text


def test_bug_hw_03_a_laser_beam_may_be_shared() -> None:
    path = DEV.parent / "trapped_ion" / "ion_minimal.qhdl.yaml"
    beams = [
        c["to"] for c in load_document(path, DiagnosticList())["connections"] if c["from"] == "laser.out"
    ]
    assert len(beams) == 2
    load_device(path)


def test_bug_hw_04_samples_stay_physical(doc: Doc, write: Write) -> None:
    eff = {"distribution": "normal", "mean": 0.95, "sigma": 0.03}
    for cid in ("det_r0", "det_r1"):
        _comp(doc, cid)["fabrication"] = {"system_efficiency": dict(eff)}
    _comp(doc, "rail0")["fabrication"] = {
        "loss": {"distribution": "normal", "mean": 0.5, "sigma": 0.5, "unit": "dB/cm"}
    }
    dev = load_device(write("d.qhdl.yaml", doc))
    etas, losses, moved = [], [], 0
    for seed in range(200):
        rd = dev.realize(seed)
        etas += [rd.resolve(f"{c}.system_efficiency").value_si for c in ("det_r0", "det_r1")]
        losses.append(rd.resolve("rail0.loss").value_si)
    assert max(etas) <= 1.0
    assert min(losses) >= 0.0
    assert max(etas) > 0.99  # 重抽而不是堆在邊界 / redrawn, not piled up at the bound
    assert sum(e == 1.0 for e in etas) == 0
    # 範圍內的樣本與以前相同 / samples inside the range are unchanged
    from qcsope.hardware.device import _stable_key
    from qcsope.rng import make_generator

    for seed in range(40):
        z = make_generator(seed, (_stable_key("fab", "det_r0", "system_efficiency"),)).standard_normal()
        raw = 0.95 + 0.03 * float(z)
        if raw <= 1.0:
            assert dev.realize(seed).resolve("det_r0.system_efficiency").value_si == raw
        else:
            moved += 1
    assert moved > 0


@pytest.mark.parametrize(
    "bad",
    [
        {"distribution": "normal", "mean": 1.2, "sigma": 0.01},
        {"distribution": "normal", "mean": 0.9, "sigma": math.inf},
        {"distribution": "uniform", "min": 0.9, "max": 1.1},
        {"distribution": "table", "values": [0.9, 1.3], "probs": [0.5, 0.5]},
    ],
)
def test_bug_hw_04_unphysical_distribution_refused(doc: Doc, write: Write, bad: Doc) -> None:
    _comp(doc, "det_r0")["fabrication"] = {"system_efficiency": bad}
    assert _codes(write("d.qhdl.yaml", doc)) == {"QHDL-E006"}


def test_bug_hw_18_truncated_normal_far_tail() -> None:
    u = np.linspace(-6, 6, 101)
    up = [
        _sample(Distribution("truncated_normal", "absolute", mean=0, sigma=1, low=10, high=12), 0, z)
        for z in u
    ]
    down = [
        _sample(Distribution("truncated_normal", "absolute", mean=0, sigma=1, low=-12, high=-10), 0, z)
        for z in u
    ]
    assert all(10 <= x <= 12 for x in up)
    assert np.allclose(sorted(up), sorted(-np.array(down)), atol=1e-9)  # 鏡像 / mirror images
    # 中位數的獨立計算：Q(x) = (Q(10) + Q(12))/2 / the median from the survival function
    from scipy.stats import norm

    assert up[50] == pytest.approx(norm.isf((norm.sf(10) + norm.sf(12)) / 2), abs=1e-9)
    far = _sample(Distribution("truncated_normal", "absolute", mean=0, sigma=1, low=50, high=51), 0, 0.3)
    assert 50 <= far <= 51


# ------------------------------------------------------------------------------------------ HW-06
_LINK = {"heater": "mzi_q0.internal_phase", "target": "mzi_q0.external_phase"}


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"heater": "nope.internal_phase"}, "QHDL-E012"),
        ({"target": "mzi_q0.extrnal"}, "QHDL-E012"),
        ({"target": "rail0"}, "QHDL-E012"),
        ({"r_th": {"value": 400, "unit": "K"}}, "QHDL-E010"),
        ({"r_th": {"value": -400, "unit": "K/W"}}, "QHDL-E006"),
    ],
)
def test_bug_hw_06_design_crosstalk_checked_at_load(doc: Doc, write: Write, change: Doc, code: str) -> None:
    doc["thermal"] = {"crosstalk": [{**_LINK, "r_th": {"nominal": 400, "unit": "K/W"}}]}
    good = write("g.qhdl.yaml", doc)
    assert _errors(good) == []
    assert load_device(good).realize(0).crosstalk_links()[0].r_th == 400.0
    doc["thermal"]["crosstalk"][0].update(change)
    ((got, text),) = _errors(write("b.qhdl.yaml", doc))
    assert got == code
    assert "thermal.crosstalk" in text


@pytest.mark.parametrize(
    ("r_th", "code"),
    [
        ({"value": 400}, "QHDL-E010"),
        (400, "QHDL-E011"),
        ({"value": -400, "unit": "K/W", "uncertainty": 5}, "QHDL-E006"),
        ({"value": -4, "unit": "K/W", "uncertainty": 5}, None),
        ({"value": 400, "unit": "K/W", "uncertainty": 5}, None),
    ],
)
def test_bug_hw_06_calibrated_crosstalk(doc: Doc, write: Write, r_th: Any, code: str | None) -> None:
    write("x.cal.yaml", {"layer": "calibration", "thermal": {"crosstalk": [{**_LINK, "r_th": r_th}]}})
    doc["overlays"] = {"calibration": ["x.cal.yaml"]}
    assert _codes(write("d.qhdl.yaml", doc)) == ({code} if code else set())


# ------------------------------------------------------------------------------------ HW-07, HW-08
@pytest.mark.parametrize("encoding", ["cp950", "utf-16"])
def test_bug_hw_07_other_encodings_are_named(doc: Doc, tmp_path: Path, encoding: str) -> None:
    p = tmp_path / "d.qhdl.yaml"
    p.write_bytes(("# 單一量子位元\n" + yaml.safe_dump(doc)).encode(encoding))
    ((code, text),) = _errors(p)
    assert code == "QHDL-E011"
    assert "UTF-8" in text
    assert "d.qhdl.yaml" in text
    q = tmp_path / "o.cal.yaml"
    q.write_bytes("# 校正\nlayer: calibration\n".encode(encoding))
    with pytest.raises(Exception, match="UTF-8") as exc:
        load_overlay(q)
    assert getattr(exc.value, "code", "") == "QHDL-E011"


@pytest.mark.parametrize(
    "text", ["a: 2027-13-45", "a: " + "[" * 5000, "a: 1\nb: [", "? [1, 2]\n: 3\n? {a: 1}\n: 2"]
)
def test_bug_hw_07_malformed_yaml_never_escapes(write: Write, text: str) -> None:
    assert _codes(write("d.qhdl.yaml", text)) == {"QHDL-E011"}


@pytest.mark.parametrize("bad", [{"components": 5}, {"templates": [1]}, {"presets": "x"}, {"environment": 3}])
def test_bug_hw_07_included_sections_are_type_checked(doc: Doc, write: Write, bad: Doc) -> None:
    write("inc.yaml", bad)
    doc["include"] = ["inc.yaml"]
    ((code, text),) = _errors(write("d.qhdl.yaml", doc))
    assert code == "QHDL-E011"
    assert "inc.yaml" in text


@pytest.mark.parametrize(
    "q",
    [{"value": 10**400, "unit": "nm"}, {"value": 1, "unit": "nm^-9999"}, {"value": 1, "unit": "m^2/nm^9999"}],
)
def test_bug_hw_07_overflowing_quantities(q: Doc) -> None:
    with pytest.raises(QHDLUnitError):
        parse_quantity(q, "length")


def test_bug_hw_08_duplicate_keys_refused(doc: Doc, write: Write) -> None:
    with pytest.raises(yaml.YAMLError, match="duplicate key 'a'"):
        safe_load("a: 1\nb: 2\na: 2")
    with pytest.raises(yaml.YAMLError, match="duplicate"):
        safe_load("x: {system_efficiency: 0.95, system_efficiency: 0.5}")
    merged = safe_load("base: &b {a: 1, c: 3}\nx:\n  <<: *b\n  a: 2\ny:\n  <<: *b\n")
    assert merged["x"] == {"a": 2, "c": 3}
    assert merged["y"] == {"a": 1, "c": 3}
    text = yaml.safe_dump(doc) + "environment: {}\n"
    assert _codes(write("d.qhdl.yaml", text)) == {"QHDL-E011"}


# ------------------------------------------------------------------------------------ HW-09, HW-10
def test_bug_hw_09_includes_fill_gaps_key_by_key(doc: Doc, write: Write) -> None:
    templates = doc.pop("templates")
    write("tmpl.yaml", {"templates": templates})
    write(
        "env1.yaml",
        {
            "environment": {
                "room_temperature": {"value": 290, "unit": "K"},
                "cryostat": {"epsilon": {"value": 2, "unit": "K"}},
            }
        },
    )
    write("env2.yaml", {"environment": {"chip_temperature": {"value": 310, "unit": "K"}}})
    doc["include"] = ["tmpl.yaml", "env1.yaml", "env2.yaml"]
    doc["environment"] = {"chip_temperature": {"value": 305, "unit": "K"}}
    p = write("d.qhdl.yaml", doc)
    assert _errors(p) == []
    env = load_device(p).raw["environment"]
    assert env["chip_temperature"]["value"] == 305  # 主檔優先 / the main file wins
    assert env["room_temperature"]["value"] == 290
    assert env["cryostat"]["epsilon"]["value"] == 2


def test_bug_hw_09_conflicting_includes_are_errors(doc: Doc, write: Write) -> None:
    templates = doc.pop("templates")
    other = copy.deepcopy(templates)
    other["wg_sin_925"]["loss"] = {"value": 5, "unit": "dB/cm"}
    write("a.yaml", {"templates": templates, "presets": {"k": {"rail0.fidelity": "L0"}}})
    write("same.yaml", {"templates": templates, "presets": {"k": {"rail1.fidelity": "L0"}}})
    write("b.yaml", {"templates": other})
    doc["include"] = ["a.yaml", "same.yaml"]
    p = write("ok.qhdl.yaml", doc)
    assert _errors(p) == []
    assert load_device(p).raw["presets"]["k"] == {"rail1.fidelity": "L0"}  # presets：後者 / the later wins
    doc["include"] = ["a.yaml", "b.yaml"]
    ((code, text),) = _errors(write("bad.qhdl.yaml", doc))
    assert code == "QHDL-E002"
    assert "templates.wg_sin_925" in text
    doc["templates"] = {"wg_sin_925": templates["wg_sin_925"]}  # 主檔裁決 / the main file settles it
    assert _errors(write("settled.qhdl.yaml", doc)) == []


def test_bug_hw_10_overlay_paths_follow_the_including_file(doc: Doc, write: Write) -> None:
    write("sub/s.cal.yaml", {"layer": "calibration", "entries": {}})
    write("sub/part.yaml", {"overlays": {"calibration": ["s.cal.yaml"]}})
    write("own.cal.yaml", {"layer": "calibration", "entries": {}})
    doc["include"] = ["sub/part.yaml"]
    doc["overlays"] = {"calibration": ["own.cal.yaml"]}
    p = write("d.qhdl.yaml", doc)
    assert _errors(p) == []
    dev = load_device(p)
    assert [Path(o.source).name for o in dev.calibration_overlays] == ["s.cal.yaml", "own.cal.yaml"]
    assert dev.raw["overlays"]["calibration"] == ["sub/s.cal.yaml", "own.cal.yaml"]


# ------------------------------------------------------------------------- HW-12, 13, 19, 20, 21, 22
def test_bug_hw_12_range_inherits_the_unit_in_the_hash() -> None:
    def h(value: float, unit: str, rng: Doc) -> str:
        return sha256_of({"x": {"value": value, "unit": unit, "range": rng}})

    a = h(1, "GHz/V", {"min": 0, "max": 30})
    assert a != h(1000, "MHz/V", {"min": 0, "max": 30})
    assert a == h(1000, "MHz/V", {"min": 0, "max": 30000})
    assert a == h(1000, "MHz/V", {"min": 0, "max": 30, "unit": "GHz/V"})


def test_bug_hw_13_validate_checks_every_preset(doc: Doc, write: Write) -> None:
    doc["presets"] = {
        "fine": {"rail0.fidelity": "L0"},
        "mine": {"rail9.loss": {"value": 1, "unit": "dB/cm"}},
    }
    ((code, text),) = _errors(write("d.qhdl.yaml", doc))
    assert code == "QHDL-E009"
    assert "@ presets[mine] " in text


@pytest.mark.parametrize("path", sorted(DEV.glob("*.qhdl.yaml")), ids=lambda p: p.name.split(".")[0])
def test_bug_hw_13_shipped_devices_and_presets_validate(path: Path) -> None:
    assert _errors(path) == []


def test_bug_hw_19_spaces_in_attenuation_units() -> None:
    want = parse_quantity({"value": 1, "unit": "dB/cm"}, "attenuation")
    assert parse_quantity({"value": 1, "unit": " dB / cm "}, "attenuation") == want


def test_bug_hw_20_yaml_12_numbers() -> None:
    got = safe_load("[010, 12:30, 0o17, 0x1F, -7, +3, 1_000, 1:30.5, 1.2e4, -.5, 1., 08, 0, .inf, 1.5]")
    want = [10, "12:30", 15, 31, -7, 3, 1000, "1:30.5", 1.2e4, -0.5, 1.0, 8, 0, math.inf, 1.5]
    assert got == want
    assert [type(x) for x in got] == [type(x) for x in want]


def test_bug_hw_21_naive_times_are_utc() -> None:
    code = (
        "import datetime as d; from qcsope.hardware.canonical import sha256_of; "
        "print(sha256_of({'calibrated_at': d.datetime(2027, 3, 1, 12)}))"
    )
    hashes = {
        subprocess.run(
            [sys.executable, "-c", code],
            env={**os.environ, "TZ": tz},
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        for tz in ("UTC", "Asia/Taipei")
    }
    aware = sha256_of({"calibrated_at": dt.datetime(2027, 3, 1, 12, tzinfo=dt.UTC)})
    assert hashes == {aware + "\n"}
    dev = load_device(DEV / "p1_small.qhdl.yaml", now=dt.datetime(2027, 3, 5))
    same = load_device(DEV / "p1_small.qhdl.yaml", now=dt.datetime(2027, 3, 5, tzinfo=dt.UTC))
    assert [d.code for d in dev.realize(0).diagnostics] == [d.code for d in same.realize(0).diagnostics]


def test_bug_hw_22_empty_overlay_is_an_error(doc: Doc, write: Write) -> None:
    write("empty.cal.yaml", "")
    doc["overlays"] = {"calibration": ["empty.cal.yaml"]}
    ((code, text),) = _errors(write("d.qhdl.yaml", doc))
    assert code == "QHDL-E011"
    assert "empty.cal.yaml" in text
