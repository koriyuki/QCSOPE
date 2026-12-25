"""SPEC-ENV-010（spec §5.2、§27.E/F、§0 ``[verify]``）：``literature_2026`` 預設表、``p2_fbqc_small`` 對齊、
未查證常數寫入 run manifest。

SPEC-ENV-010 (spec §5.2, §27.E/F, §0 ``[verify]``): the ``literature_2026`` preset table, alignment of
``p2_fbqc_small`` with it, and unverified constants reported in the run manifest.
"""

from __future__ import annotations

import math
import subprocess
import sys
from pathlib import Path

import pytest

from qcsope.backends import VirtualBackend
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import device_from_mapping, load_device
from qcsope.hardware.registry import BIBLIOGRAPHY
from qcsope.hardware.registry.photonic import PHOTONIC_SPECS
from qcsope.hardware.yamlio import safe_load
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
        assert e.param in getattr(spec, f"{e.layer}_fields"), (e.type, e.layer, e.param)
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
    table_types = {e.type for e in TABLE.entries if e.layer == "design"}
    assert used & table_types <= {t for t, _ in checked}
    assert ("qd_single_photon_source", "phonon.alpha") in checked
    assert ("eo_switch", "extinction_ratio") in checked
    assert ("fiber_delay_line", "loss") in checked
    assert ("waveguide", "loss") in checked
    eps = dev.raw["environment"]["cryostat"]["epsilon"]
    cryo = next(e for e in TABLE.entries if e.type == "cryostat_stage")
    assert (eps["value"], eps["unit"]) == (cryo.value, cryo.unit)


#: §5.2、§5.3 與 §5.4 表中每個有對應 QHDL 欄位的預設值（逐列抄自 spec）/ every default of the §5.2, §5.3 and §5.4
#: tables that has a QHDL field, copied row by row from the spec
SPEC_DEFAULTS = {
    ("pulsed_laser", "wavelength"): 920e-9,
    ("pulsed_laser", "repetition_rate"): 80e6,
    ("pulsed_laser", "pulse_fwhm"): 5e-12,
    ("pulsed_laser", "power_rms_fraction"): 0.005,
    ("qd_single_photon_source", "wavelength"): 925e-9,
    ("qd_single_photon_source", "radiative_lifetime"): 0.15e-9,
    ("active_demux", "stage_loss"): 0.2,
    ("active_demux", "switching_time"): 5e-9,
    ("waveguide", "loss"): 0.5 * math.log(10.0) / 10.0 * 100.0,
    ("directional_coupler", "gap"): 300e-9,
    ("directional_coupler", "gap_deviation"): 5e-9,
    ("thermo_optic_phase_shifter", "dn_dT"): 2.45e-5,
    ("thermo_optic_phase_shifter", "power_per_pi"): 30e-3,
    ("thermo_optic_phase_shifter", "time_constant"): 10e-6,
    ("eo_phase_modulator", "v_pi"): 2.0,
    ("eo_phase_modulator", "bandwidth"): 10e9,
    ("eo_phase_modulator", "insertion_loss"): 0.5,
    ("eo_switch", "extinction_ratio"): 25.0,
    ("eo_switch", "insertion_loss"): 0.3,
    ("eo_switch", "switching_time"): 1e-9,
    ("fiber_delay_line", "loss"): 2.0 * math.log(10.0) / 10.0 / 1000.0,
    ("fiber_delay_line", "group_index"): 1.47,
    ("polarizing_beam_splitter", "extinction_ratio_t"): 30.0,
    ("snspd", "system_efficiency"): 0.95,
    ("snspd", "dark_count_rate"): 1.0,
    ("snspd", "reset_time"): 20e-9,
    ("snspd", "timing_jitter_fwhm"): 15e-12,
    ("spad", "system_efficiency"): 0.65,
    ("spad", "dark_count_rate"): 100.0,
    ("spad", "dead_time"): 22e-9,
    ("spad", "afterpulse_probability"): 0.005,
    ("time_tagger", "resolution"): 1e-12,
    ("time_tagger", "jitter_rms"): 5e-12,
    ("time_tagger", "latency"): 10e-9,
    ("fpga_controller", "clock_frequency"): 250e6,
    ("fpga_controller", "io_latency"): 8e-9,
    ("cryostat_stage", "epsilon"): 1.5,
    ("rotation_stage", "resolution"): math.radians(0.01),
    ("rotation_stage", "repeatability_sigma"): math.radians(0.02),
    ("rotation_stage", "speed"): math.radians(20.0),
}


def test_r2_a_11_table_has_every_spec_default() -> None:
    """R2 A-11：§27.E 稱本表為完整清單 / §27.E calls this table the full list."""
    have = {(e.type, e.param): e.value_si for e in TABLE.entries}
    for key, value in SPEC_DEFAULTS.items():
        assert have.get(key) == pytest.approx(value, rel=1e-9), key


@pytest.mark.parametrize("path", sorted(P2.parent.glob("*.qhdl.yaml")), ids=lambda p: p.name.split(".")[0])
def test_r2_a_11_every_shipped_device_matches_the_table(path: Path) -> None:
    """R2 A-11：每個隨附光子裝置（不含 overlay 的批次資料）都沿用預設表；原本只檢查 p2。
    Every shipped photonic device (without the lot data of its overlays) uses the table; only p2 was checked."""
    doc = safe_load(path.read_text(encoding="utf-8"))
    if doc.pop("overlays", None):
        dev = device_from_mapping(doc, preset="literature_2026", base_dir=path.parent)
    else:
        dev = load_device(path, preset="literature_2026")
    blocks = [(c.id, c.type, c.values) for c in dev.components.values()]
    blocks += [(t.id, t.type, {"design": t.values}) for t in dev.templates.values()]
    checked = 0
    for name, ctype, layers in blocks:
        for e in TABLE.entries:
            used = e.device_value(layers) if e.type == ctype and e.layer != "calibration" else None
            if used is not None:
                assert e.matches(used), (name, e.param, used, e.value_si)
                checked += 1
    assert checked > 5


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
