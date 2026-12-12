"""SPEC-ENV-010（spec §5.2、§27.E/F、§0 ``[verify]``）：``literature_2026`` 預設表、``p2_fbqc_small`` 對齊、
未查證常數寫入 run manifest。

SPEC-ENV-010 (spec §5.2, §27.E/F, §0 ``[verify]``): the ``literature_2026`` preset table, alignment of
``p2_fbqc_small`` with it, and unverified constants reported in the run manifest.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from qcsope.backends import VirtualBackend
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device
from qcsope.hardware.registry import BIBLIOGRAPHY
from qcsope.hardware.registry.photonic import PHOTONIC_SPECS
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.literature import (
    known_deviations,
    literature_manifest_fields,
    preset_table,
    unverified_constants,
)
from qcsope.physics.models import build_component, component_params

ROOT = Path(__file__).resolve().parents[2]
P2 = ROOT / "devices" / "photonic" / "p2_fbqc_small.qhdl.yaml"
P1 = ROOT / "devices" / "photonic" / "p1_single_qubit.qhdl.yaml"
TABLE = preset_table("literature_2026")


def test_spec_env_010_table_is_well_formed() -> None:
    """每列的型別、參數、單位、文獻 key 都存在；已核對的列只引用已核對的文獻。
    Every row names a real type, parameter, unit and bibliography key; verified rows cite only
    verified references."""
    assert (ROOT / "devices" / "photonic" / "presets" / "literature_2026.yaml").is_file()
    assert len(TABLE.entries) >= 30
    for e in TABLE.entries:
        spec = PHOTONIC_SPECS[e.type]
        assert e.param in spec.design_fields, (e.type, e.param)
        assert e.value_si > 0
        assert e.bound in (None, "min", "max")
        for ref in e.refs:
            assert ref in BIBLIOGRAPHY, ref
            if e.verified:
                assert not BIBLIOGRAPHY[ref].needs_verify, (e.type, e.param, ref)
    for d in TABLE.derived:
        assert d.type in PHOTONIC_SPECS
        for ref in d.refs:
            assert ref in BIBLIOGRAPHY
            assert not (d.verified and BIBLIOGRAPHY[ref].needs_verify)


def test_spec_env_010_p2_matches_the_table() -> None:
    """``p2_fbqc_small`` 的每個元件／template 參數都等於 §5.2 預設值（上下限列只檢查方向）。
    Every p2 component / template parameter equals the §5.2 default (bound rows check the direction)."""
    dev = load_device(P2, preset="literature_2026")
    blocks = [(c.type, c.values.get("design", {})) for c in dev.components.values()]
    blocks += [(t.type, t.values) for t in dev.templates.values()]
    checked: set[tuple[str, str]] = set()
    for e in TABLE.entries:
        for ctype, values in blocks:
            fv = values.get(e.param) if ctype == e.type else None
            if fv is None or fv.value_si is None:
                continue
            assert e.matches(float(fv.value_si)), (e.type, e.param, fv.value_si, e.value_si)
            checked.add((e.type, e.param))
    # p2 用到的 §5.2 元件都至少檢查過一個參數 / every §5.2 type p2 uses was checked
    used = {t for t, _ in blocks}
    table_types = {e.type for e in TABLE.entries}
    assert used & table_types <= {t for t, _ in checked}
    assert ("qd_single_photon_source", "phonon.alpha") in checked
    assert ("eo_switch", "extinction_ratio") in checked
    assert ("fiber_delay_line", "loss") in checked
    assert ("waveguide", "loss") in checked
    eps = dev.raw["environment"]["cryostat"]["epsilon"]
    cryo = next(e for e in TABLE.entries if e.type == "cryostat_stage")
    assert (eps["value"], eps["unit"]) == (cryo.value, cryo.unit)


def test_spec_env_010_p2_source_reproduces_the_measured_figures() -> None:
    """QD 模型在標稱 ε 下重現 §5.2 的光纖端效率、g2、M（Tomm 2021 C1–C3）。
    The QD model reproduces the §5.2 fiber-coupled efficiency, g2 and M at the nominal ε."""
    rd = load_device(P2, preset="literature_2026").realize(seed=0)
    qd = build_component(rd, "qd_gen")
    p = component_params(rd, "qd_gen")
    env = EnvironmentModel.from_device(rd).nominal()
    got = {
        "efficiency": qd.efficiency(p, env),
        "g2": qd.g2(p, env),
        "indistinguishability": qd.indistinguishability(p, env),
    }
    print({k: round(v, 5) for k, v in got.items()})
    assert {d.quantity for d in TABLE.derived} == set(got)
    for d in TABLE.derived:
        assert abs(got[d.quantity] - d.value) <= d.tolerance, (d.quantity, got[d.quantity])


def test_spec_env_010_generator_reproduces_p2() -> None:
    """p2 YAML 由 tools/gen_p2_fbqc.py 產生；兩者必須一致 / the YAML is the generator's output."""
    out = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "gen_p2_fbqc.py")],
        capture_output=True,
        check=True,
        cwd=ROOT,
    ).stdout.decode("utf-8")
    assert out.replace("\r\n", "\n") == P2.read_text(encoding="utf-8").replace("\r\n", "\n")


def test_spec_env_010_unverified_constants_of_p2() -> None:
    """未查證的材料、預設值與文獻都列出；已核對者不列出。
    Unverified materials, defaults and references are listed; verified ones are not."""
    items = unverified_constants(load_device(P2, preset="literature_2026"))
    by = {(i["kind"], i["name"]): i for i in items}
    assert by[("material", "Si3N4")]["detail"] == "dispersion+dn_dT"
    assert by[("material", "SiO2")]["detail"] == "dn_dT"  # 係數已核對（Malitson）/ coefficients verified
    assert ("parameter", "waveguide.loss") in by
    assert ("parameter", "qd_single_photon_source.phonon.alpha") in by
    assert ("reference", "Luke2015") in by
    for kind, name in by:
        if kind == "reference":
            assert BIBLIOGRAPHY[name].needs_verify
    # 已核對的文獻（Tomm 2021）與不在預設表中的參數（β）不列出 / verified items are not listed
    assert ("reference", "Tomm2021") not in by
    assert not any(n.endswith("beta_factor") for _, n in by)
    assert items == sorted(items, key=lambda i: (i["kind"], i["name"]))


def test_spec_env_010_run_manifest_carries_verify_warnings() -> None:
    """VirtualBackend 的 manifest 帶 ``unverified_constants`` 與每項一行 ``[verify]`` 警告。
    The VirtualBackend manifest carries ``unverified_constants`` and one ``[verify]`` warning per item."""
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.measure(0, 0)
    res = VirtualBackend(str(P1), seed=1).run(qc, 50).result()
    man = res.manifest
    expected = literature_manifest_fields(load_device(P1, preset="literature_2026"))
    assert man["unverified_constants"] == expected["unverified_constants"]
    assert man["unverified_constants"], "p1 用到 Si3N4（未核對）/ p1 uses unverified Si3N4"
    verify = [w for w in man["warnings"] if w.startswith("[verify] ")]
    assert len(verify) == len(man["unverified_constants"])
    print(len(verify), verify[:3])


@pytest.mark.parametrize("prefix", [("w0",), ("a", "b")])
def test_spec_env_010_manifest_fields_keep_existing_warnings(prefix: tuple[str, ...]) -> None:
    f = literature_manifest_fields(load_device(P2, preset="literature_2026"), list(prefix))
    assert f["warnings"][: len(prefix)] == list(prefix)
    assert len(f["warnings"]) == len(prefix) + len(f["unverified_constants"]) + len(
        f["calibration_deviations"]
    )


def test_spec_env_010_known_deviations_follow_the_model_levels() -> None:
    """§22 已知偏差只在裝置用到該模型層級時出現：GHZ-3 heralded 原語 → C12。QD L2 已有論文的激發
    方案（C2、C4 重現，見 AC-04.3），不再有已知偏差。
    Known §22 deviations appear only when the device uses the affected model level; the QD L2 model now
    has the papers' excitation schemes (C2 and C4 reproduced, see AC-04.3), so it has none."""
    p1 = ROOT / "devices" / "photonic" / "p1_small.qhdl.yaml"
    assert known_deviations(load_device(p1, preset="literature_2026")) == []
    l2 = known_deviations(load_device(p1, preset="literature_2026", overrides={"qd0.fidelity": "L2"}))
    assert l2 == []
    p2 = known_deviations(load_device(P2, preset="literature_2026"))
    assert [d["key"] for d in p2] == ["C12"]
    f = literature_manifest_fields(load_device(P2, preset="literature_2026"))
    assert f["calibration_deviations"] == p2
    assert sum(w.startswith("[calibration] C12 ") for w in f["warnings"]) == 1
