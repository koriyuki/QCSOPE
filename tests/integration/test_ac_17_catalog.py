"""CP17 驗收：零件目錄、綁定、provenance、BOM、替換建議（AC-17.1～17.4、17.7）。

CP17 acceptance: part catalog, binding, provenance, BOM and part suggestions (AC-17.1 to 17.4, 17.7).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import Counter
from pathlib import Path

import pytest
import yaml
from pack_helpers import SNSPD_SPECS, part_doc, use_packs, write_pack

from qcsope import QuantumCircuit
from qcsope.backends import VirtualBackend
from qcsope.cli import main
from qcsope.errors import HardwareError
from qcsope.experiment.presets import device_path
from qcsope.hardware import load_device
from qcsope.hardware.registry.photonic import PHOTONIC_SPECS
from qcsope.integration import (
    PartBinding,
    PartCatalog,
    active_pack,
    bom_lines,
    export_bom,
    register_migration,
    suggest_parts,
)
from qcsope.integration import profiles as profiles_mod
from qcsope.integration.profiles import ProfileRegistry, builtin_profiles, parse_profile

BENCH = device_path("p1_lab_bench")
DET = "TestVendor:DET-1@A"


def _h_circuit() -> QuantumCircuit:
    qc = QuantumCircuit(1, 1, name="h")
    qc.h(0)
    qc.measure(0, 0)
    return qc


def _sha(path: Path) -> str:
    """零件雜湊不受換行字元影響（Windows 的 write_text 寫出 CRLF）/ the part hash ignores line endings
    (write_text writes CRLF on Windows)."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


# ------------------------------------------------------------------------------------------- AC-17.1
def test_ac_17_1_every_photonic_type_has_a_profile() -> None:
    reg = builtin_profiles()
    assert len(PHOTONIC_SPECS) == 23
    assert set(PHOTONIC_SPECS) <= set(reg.types())
    for t in reg.types():
        p = reg.latest(t)
        assert any(f.required for f in p.fields.values()), t


def test_ac_17_1_major_bump_migrates_old_parts(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """profile 2.0 把 ``reset_time`` 改名：以 1.0 寫成的零件經遷移函式仍可用 / profile 2.0 renames
    ``reset_time``; a part written for 1.0 still works through the migration."""
    monkeypatch.setattr(profiles_mod, "_MIGRATIONS", {})
    src = Path(profiles_mod.__file__).parent / "profiles/snspd-1.0.yaml"
    v2 = yaml.safe_load(src.read_text(encoding="utf-8"))
    v2["profile"] = "snspd/2.0"
    v2["required"]["recovery_time"] = v2["required"].pop("reset_time")
    v2["maps_to"]["recovery_time"] = v2["maps_to"].pop("reset_time")
    reg: ProfileRegistry = builtin_profiles()
    reg.add(parse_profile(v2, "snspd-2.0.yaml"))
    f = tmp_path / "det.part.yaml"
    f.write_text(yaml.safe_dump(part_doc("snspd", "DET-1", SNSPD_SPECS)), encoding="utf-8")
    with pytest.raises(HardwareError) as ei:  # 沒有遷移函式 → 明確錯誤 / no migration → a clear error
        PartCatalog(reg).load(f)
    assert ei.value.code == "HW-E005"

    def rename(specs):  # type: ignore[no-untyped-def]
        out = dict(specs)
        out["recovery_time"] = out.pop("reset_time")
        return out

    register_migration("snspd", 1, 2, rename)
    cat = PartCatalog(reg)
    cat.load(f)
    part = cat.get(DET)
    assert part.profile.name == "snspd/2.0"
    assert part.value_si("recovery_time") == pytest.approx(31e-9)
    assert cat.resolve_binding(PartBinding(DET))["reset_time"].value_si == pytest.approx(31e-9)


# ------------------------------------------------------------------------------------- AC-17.2 / 17.7
@pytest.fixture
def lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """只多了一個零件檔的真實資料包 / a real pack that adds exactly one part file."""
    pack = write_pack(
        tmp_path,
        "my_lab",
        {"det": part_doc("snspd", "DET-1", SNSPD_SPECS)},
        entry={"bindings": {"type:snspd": {"part": DET}}},
    )
    use_packs(tmp_path, monkeypatch, "my_lab")
    return pack


def test_ac_17_2_one_part_file_binds_simulates_and_reaches_the_bom(lab: Path) -> None:
    dev = load_device(BENCH, preset=None)
    res = VirtualBackend(dev, seed=3).run(_h_circuit(), 200, seed=1).result()
    assert res.manifest["shots"] == 200
    assert 0 < sum(res.counts.values()) <= 200  # 其餘因損耗被拒絕 / the rest were rejected for loss
    dets = [c for c, d in dev.components.items() if d.type == "snspd"]
    p = dev.realize(0).resolve(f"{dets[0]}.system_efficiency")
    assert p.source_layer == "design"
    line = next(ln for ln in bom_lines(dev, active_pack().catalog) if ln.part_number == "DET-1")
    assert line.quantity == len(dets)


def test_ac_17_7_manifest_says_v2_and_records_the_part(lab: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    res = VirtualBackend(BENCH, preset=None, seed=3).run(_h_circuit(), 50, seed=1).result()
    assert res.manifest["twin_level"] == "V2"
    pack = res.manifest["data_pack"]
    assert pack["name"] == "my_lab"
    sha = _sha(lab / "parts/det.part.yaml")
    assert pack["parts"][DET]["sha256"] == sha
    # 替代資料永遠不會變成 V2 / stand-in data never becomes V2
    monkeypatch.setenv("QCSOPE_DATAPACK", "standin")
    res = VirtualBackend(BENCH, preset=None, seed=3).run(_h_circuit(), 50, seed=1).result()
    assert res.manifest["twin_level"] == "V1"
    assert res.manifest["data_pack"]["origin"] == "stand_in"


# ------------------------------------------------------------------------------------------- AC-17.3
@pytest.mark.parametrize(("point", "eta"), [("typ", 0.85), ("min", 0.80), ("max", 0.90)])
def test_ac_17_3_spec_points_and_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, point: str, eta: float
) -> None:
    pack = write_pack(
        tmp_path,
        "my_lab",
        {"det": part_doc("snspd", "DET-1", SNSPD_SPECS)},
        entry={"bindings": {"type:snspd": {"part": DET, "spec_point": point}}},
    )
    use_packs(tmp_path, monkeypatch, "my_lab")
    rd = load_device(BENCH, preset=None).realize(0).known()
    p = rd.resolve("det_a0.system_efficiency")
    assert p.value_si == pytest.approx(eta)
    assert p.source_layer == "design"
    assert DET in str(p.source_ref)
    sha = _sha(pack / "parts/det.part.yaml")
    assert sha[:12] in str(p.source_ref)
    # 只給 typ 的規格在 min/max 時退回 typ / a spec with only typ falls back to it
    assert rd.resolve("det_a0.reset_time").value_si == pytest.approx(31e-9)


def test_ac_17_3_distribution_goes_to_the_fabrication_layer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_pack(
        tmp_path,
        "my_lab",
        {"det": part_doc("snspd", "DET-1", SNSPD_SPECS)},
        entry={"bindings": {"type:snspd": {"part": DET, "spec_point": "distribution"}}},
    )
    use_packs(tmp_path, monkeypatch, "my_lab")
    dev = load_device(BENCH, preset=None)
    vals = [dev.realize(s).resolve("det_a0.system_efficiency") for s in range(12)]
    assert len({v.value_si for v in vals}) > 6
    assert all(0.75 < v.value_si <= 1.0 for v in vals)
    assert {v.source_layer for v in vals} == {"fabrication_sampled"}
    # 控制系統只知道資料表的標稱值 / the control system only knows the datasheet's nominal value
    assert dev.realize(1).known().resolve("det_a0.system_efficiency").value_si == pytest.approx(0.85)


# ------------------------------------------------------------------------------------------- AC-17.4
def test_ac_17_4_bom_matches_the_qhdl_and_flags_obsolete_parts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_pack(
        tmp_path,
        "my_lab",
        {"det": part_doc("snspd", "DET-1", SNSPD_SPECS, lifecycle="obsolete")},
        entry={"bindings": {"type:snspd": {"part": DET}}},
    )
    use_packs(tmp_path, monkeypatch, "my_lab")
    dev = load_device(BENCH, preset=None)
    want = Counter(c.type for c in dev.components.values())
    rows = list(csv.DictReader(io.StringIO(export_bom(dev, active_pack().catalog, "csv").lstrip("\ufeff"))))
    got: Counter[str] = Counter()
    for r in rows:
        got[r["component_type"]] += int(r["quantity"])
    assert got == want
    out = tmp_path / "bom.json"
    assert main(["bom", "--device", str(BENCH), "--format", "json", "--out", str(out)]) == 0
    err = capsys.readouterr().err
    assert "DET-1" in err
    assert "obsolete" in err
    doc = json.loads(out.read_text(encoding="utf-8"))
    lines = doc["lines"] if isinstance(doc, dict) else doc
    assert sum(int(ln["quantity"]) for ln in lines) == len(dev.components)


# ------------------------------------------------------------------------------------------- AC-17.7
def test_ac_17_7_suggest_parts_uses_the_sensitivities(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    better = {**SNSPD_SPECS, "system_efficiency": {"typ": 0.96}}
    worse = {**SNSPD_SPECS, "system_efficiency": {"typ": 0.40}}
    write_pack(
        tmp_path,
        "my_lab",
        {
            "a": part_doc("snspd", "DET-1", SNSPD_SPECS),
            "b": part_doc("snspd", "DET-2", better),
            "c": part_doc("snspd", "DET-3", worse),
            "d": part_doc("snspd", "DET-4", better, lifecycle="obsolete"),
        },
        entry={"bindings": {"type:snspd": {"part": DET}}},
    )
    use_packs(tmp_path, monkeypatch, "my_lab")
    dev = load_device(BENCH, preset=None)
    subs = suggest_parts(dev, active_pack().catalog, "success_probability")
    mine = [s for s in subs if s.component_type == "snspd" and s.candidate.startswith("TestVendor")]
    assert [s.candidate for s in mine] == ["TestVendor:DET-2@A"]
    assert mine[0].current == DET
    assert mine[0].contributions["system_efficiency"] > 0
    # 預測方向與實際換零件後的模擬一致 / the prediction agrees with a simulation of the swap
    qc = _h_circuit()
    before = VirtualBackend(dev, seed=0).run(qc, 10, seed=1).result().accepted_fraction
    write_pack(
        tmp_path,
        "swapped",
        {"b": part_doc("snspd", "DET-2", better)},
        entry={"bindings": {"type:snspd": {"part": "TestVendor:DET-2@A"}}},
    )
    monkeypatch.setenv("QCSOPE_DATAPACK", "swapped")
    swapped = VirtualBackend(load_device(BENCH, preset=None), seed=0)
    assert swapped.run(qc, 10, seed=1).result().accepted_fraction > before
    with pytest.raises(ValueError, match="objective"):
        suggest_parts(dev, active_pack().catalog, "cheapest")


# --------------------------------------------------------------------------------- 錯誤檔案 / bad files
@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"datasheet": {}}, "HW-E006"),
        ({"colour": "red"}, "HW-E006"),
        ({"profile": "snspd/9.0"}, "HW-E005"),
        ({"specs": {"system_efficiency": 0.9}}, "HW-E005"),
        ({"specs": {**SNSPD_SPECS, "reset_time": {"typ": 31, "unit": "Hz"}}}, "HW-E005"),
        ({"specs": {**SNSPD_SPECS, "system_efficiency": {"min": 0.9, "typ": 0.8}}}, "HW-E005"),
    ],
)
def test_bad_part_files_are_refused(tmp_path: Path, change: dict[str, object], code: str) -> None:
    f = tmp_path / "x.part.yaml"
    f.write_text(yaml.safe_dump({**part_doc("snspd", "X", SNSPD_SPECS), **change}), encoding="utf-8")
    with pytest.raises(HardwareError) as ei:
        PartCatalog().load(f)
    assert ei.value.code == code


def test_binding_errors_name_the_part(tmp_path: Path) -> None:
    f = tmp_path / "x.part.yaml"
    f.write_text(yaml.safe_dump(part_doc("snspd", "DET-1", SNSPD_SPECS)), encoding="utf-8")
    cat = PartCatalog()
    cat.load(f)
    with pytest.raises(HardwareError) as ei:
        cat.get("TestVendor:NOPE@A")
    assert ei.value.code == "HW-E004"
    with pytest.raises(HardwareError) as ei:
        cat.values(PartBinding(DET), "mzi")
    assert ei.value.code == "HW-E005"
