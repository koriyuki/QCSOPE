"""spec §23.6 PR-7：由 S 參數檔描述的元件，在每個使用元件的模組中都和解析模型一樣能用。

spec §23.6 PR-7: parts described by S-parameter files work like analytic ones in every module that uses parts.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml
from pack_helpers import SNSPD_SPECS, part_doc, use_packs, write_pack
from s_parameter_helpers import act, document, load, p1_from_files, part, sweep, write_snp

from qcsope.analysis.noise_budget import noise_budget, probability_metric, sensitivity_parameters
from qcsope.analysis.what_if import bundle_knobs, bundle_what_if, load_bundle_run
from qcsope.backends import ExecutionSettings, VirtualBackend
from qcsope.backends.mocklab import MockLab, reveal
from qcsope.calibration import run_calibration
from qcsope.experiment import ExperimentError
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import Device, QHDLValidationError, load_device
from qcsope.integration import fabrication_overlay
from qcsope.integration.assembly import assemble
from qcsope.integration.pdk import CORNER_STATISTICAL, demo_pdk, pdk_fields

pytest.importorskip("skrf", reason="需要 qcsope[photonics] / needs qcsope[photonics]")
BIND = {"bindings": {"type:snspd": {"part": "TestVendor:DET-1@A"}}}


def _circuit() -> QuantumCircuit:
    qc = QuantumCircuit(1)
    qc.h(0)
    qc.t(0)
    qc.h(0)
    qc.measure_all()
    return qc


@pytest.fixture(scope="module")
def devices(tmp_path_factory: pytest.TempPathFactory) -> tuple[Device, Device]:
    """（解析模型, 由檔案描述）；檔案隨後刪除，證明載入後不再需要它們 / (analytic, described by files); the files are
    deleted afterwards, which shows that nothing needs them once the device is loaded."""
    folder = tmp_path_factory.mktemp("files")
    pair = p1_from_files(folder)
    shutil.rmtree(folder)
    return pair


@pytest.fixture(scope="module")
def backends(devices: tuple[Device, Device]) -> tuple[VirtualBackend, VirtualBackend]:
    a, b = (VirtualBackend(d, seed=0) for d in devices)
    return a, b


def _close(a: dict[str, float], b: dict[str, float], tol: float) -> None:
    assert a.keys() == b.keys()
    assert max(abs(a[k] - b[k]) for k in a) < tol


# ------------------------------------------------------------------------------ simulation
def test_spec_23_6_circuits_give_the_same_results(backends: tuple[VirtualBackend, VirtualBackend]) -> None:
    """編譯（加熱器功率）與結果機率都與解析模型相同 / the compiled heater powers and the outcome probabilities equal
    those of the analytic device."""
    analytic, filed = backends
    for angle in (None, 0.4, 2.2):
        qc = _circuit()
        if angle is not None:
            qc = QuantumCircuit(1)
            qc.rx(angle, 0)
            qc.rz(0.3, 0)
            qc.measure_all()
        _close(analytic.exact(analytic.compile(qc)), filed.exact(filed.compile(qc)), 1e-9)


def test_spec_23_6_worker_processes(devices: tuple[Device, Device]) -> None:
    """子行程取得相同的數值（檔案已經不存在）/ worker processes get the same numbers (the files no longer exist)."""
    runs = [
        VirtualBackend(devices[1], seed=3, env_batches=4, workers=w).run(_circuit(), 2000).result()
        for w in (1, 2)
    ]
    assert runs[0].counts == runs[1].counts
    assert sum(runs[0].counts.values()) > 0


def test_spec_23_6_bundles_hold_the_numbers(
    backends: tuple[VirtualBackend, VirtualBackend], tmp_path: Path
) -> None:
    """run bundle 不需要原檔：重新載入後雜湊相同，what-if 能用，``waveguide_loss`` 顯示檔案的總衰減 / a run bundle does
    not need the files: reloading gives the same hash, what-if works, and ``waveguide_loss`` shows the total
    attenuation of the files."""
    _, filed = backends
    result = filed.run(_circuit(), shots=400, seed=1).result()
    bundle = tmp_path / "bundle"
    result.save(bundle)
    run = load_bundle_run(bundle)
    assert run.backend.realized.device.hash() == filed.realized.device.hash()
    knobs = {k["key"]: k for k in bundle_knobs(bundle)["knobs"]}
    assert knobs["waveguide_loss"]["targets"] == ["rail0.loss"]
    assert knobs["waveguide_loss"]["value"] == pytest.approx(0.5 * 100 * np.log(10) / 10, rel=1e-6)
    better = bundle_what_if(bundle, {"waveguide_loss": 0.0})
    assert json.dumps(better)


# ------------------------------------------------------------------------------ analysis
def test_spec_23_6_noise_budget(backends: tuple[VirtualBackend, VirtualBackend]) -> None:
    """損耗的貢獻與解析模型相同；檔案裡分不出來的誤差說明為什麼不在內 / the contribution of the loss equals that of the
    analytic device; errors that cannot be told apart in a file are left out with the reason."""
    metric = probability_metric(lambda p: p.get("0", 0.0) + p.get("1", 0.0))
    analytic, filed = (noise_budget(b, b.compile(_circuit()), metric, shots=None) for b in backends)
    assert filed.total.value == pytest.approx(analytic.total.value, abs=1e-9)
    assert filed.ideal.value == pytest.approx(analytic.ideal.value, abs=1e-9)
    assert filed.contributions.keys() == analytic.contributions.keys()
    for group, value in analytic.contributions.items():
        assert filed.contributions[group].value == pytest.approx(value.value, abs=1e-9), group
    assert filed.contributions["waveguide_loss"].value > 0.01
    assert filed.excluded.keys() == analytic.excluded.keys()
    names = sensitivity_parameters(backends[1].realized)
    assert {"waveguide.s_parameter_loss_scale", "mzi.s_parameter_loss_scale"} <= set(names)
    assert "photonic_subcircuit.s_parameter_loss_scale" in names
    assert not {"waveguide.loss", "mzi.waveguide.loss"} & set(names)


def test_spec_23_6_overrides_without_effect_are_reported(
    backends: tuple[VirtualBackend, VirtualBackend],
) -> None:
    """覆寫檔案取代的參數會提醒；覆寫損耗倍率有作用，不提醒 / overriding a parameter that the file replaces is reported;
    the scale of the loss acts and is not."""
    _, filed = backends
    prog = filed.compile(_circuit())

    def warnings(**given: float) -> list[str]:
        settings = ExecutionSettings(overrides={"rail0": given})
        found = filed.run(prog, 200, settings=settings).result().manifest["warnings"]
        return [w for w in found if "[override]" in w]

    (text,) = warnings(length=4e-3, s_parameter_loss_scale=0.0)
    assert text.startswith("[override] waveguide.length")
    assert "S-parameter file" in text
    assert warnings(loss=1.0) == []


def test_spec_23_6_injections(backends: tuple[VirtualBackend, VirtualBackend]) -> None:
    """``waveguide_loss`` 增加總衰減；檔案取代的參數為 EXP-E004，不會靜默無效 / ``waveguide_loss`` adds to the total
    attenuation; a parameter that the file replaces is EXP-E004, never silently without effect."""
    _, filed = backends
    lossy = filed.experiment().inject("rail0", "waveguide_loss", 50.0)
    after, before = (abs(act(rd, "rail0").matrix[0, 0]) ** 2 for rd in (lossy.realized(), filed.realized))
    assert after / before == pytest.approx(np.exp(-50.0 * 5e-3), rel=1e-9)
    for cid, effect, x in (
        ("rail0", "absorption", 1.0),
        ("rail0", "timing_offset", 1e-12),
        ("mzi_q0", "waveguide_loss", 50.0),
        ("mzi_q0", "coupler_split_error", 10e-9),
    ):
        with pytest.raises(ExperimentError, match="EXP-E004") as exc:
            filed.experiment().inject(cid, effect, x)
        assert "described by an S-parameter file" in exc.value.message_en


def test_spec_23_6_phase_drift_acts_on_a_measured_interferometer(tmp_path: Path) -> None:
    """L2：加熱器的相位隨溫度漂移，和解析模型相同；檔案本身不隨溫度改變，所以少了耦合比的微小變化（< 1e-5）/ L2: the
    phase of the heaters drifts with temperature as in the analytic model; the file itself does not change, which
    leaves out a tiny change of the splitting ratio (< 1e-5)."""
    both = [VirtualBackend(d, seed=0) for d in p1_from_files(tmp_path, "L2")]
    programs = [b.compile(_circuit()) for b in both]
    rest = [b.exact(p) for b, p in zip(both, programs, strict=True)]
    _close(rest[0], rest[1], 1e-9)
    drifted = [
        b.experiment().inject("mzi_q0", "phase_drift", 0.2).backend_for().exact(p)
        for b, p in zip(both, programs, strict=True)
    ]
    _close(drifted[0], drifted[1], 1e-5)
    assert abs(drifted[1]["0"] - rest[1]["0"]) > 1e-3


# ------------------------------------------------------------------------------ calibration
def test_spec_23_6_calibrating_a_measured_interferometer(devices: tuple[Device, Device]) -> None:
    """在模擬實驗室校正由檔案描述的 MZI：相位偏移在誤差內等於隱藏的真值 / calibrating the file-based MZI in the mock lab
    finds the hidden phase offset within its uncertainty."""
    lab = MockLab(devices[1], seed=3)
    model = devices[1].realize(0).known()
    report = run_calibration(lab.drivers, model, ["mzi_fringe"])
    (fit,) = report.results
    assert fit.chi2_red < 2.0
    calibrated = model.with_calibration(report.to_overlay(model), model.device.reference_time)
    truth = reveal(lab).realized
    for power in (0.0, 10e-3, 25e-3):
        want, got, before = (
            abs(act(rd, "mzi_q0", internal_phase__power=power).matrix[0, 0]) ** 2
            for rd in (truth, calibrated, model)
        )
        assert abs(got - want) < 0.02
        assert abs(got - want) <= abs(before - want) + 0.005


# ------------------------------------------------------------------------------ layout and machine
def test_spec_23_6_layout_and_assembly(devices: tuple[Device, Device], tmp_path: Path) -> None:
    """版圖：子電路是標明的黑盒子，匯出再匯入後 LVS 與 DRC 沒有差異；缺少時會發現。整機組裝也有它 / layout: the
    subcircuit is a marked black box, LVS and DRC find nothing after a round trip, and its absence is found. It is
    part of the assembled machine too."""
    gdstk = pytest.importorskip("gdstk")
    from qcsope.integration import pdk as pdk_module
    from qcsope.integration.layout_io import LayoutIO, check_design_rules, check_layout_vs_qhdl

    source = Path(pdk_module.__file__).parent / "datapacks" / "standin" / "pdk" / "demo_sin.pdk.yaml"
    pdk = pdk_module.load_pdk(source)
    io, gds = LayoutIO(), tmp_path / "chip.gds"
    io.export_gds(devices[1], pdk, gds)
    got = io.import_gds(gds, pdk)
    assert sorted(got.components["rail1"].ports) == ["in", "out"]
    assert check_layout_vs_qhdl(got, devices[1]) == []
    assert check_design_rules(got, pdk) == []
    lib = gdstk.read_gds(gds)
    (top,) = lib.top_level()
    assert any("BLACK BOX rail1" in label.text for label in top.labels)
    for ref in [r for r in top.references if "rail1" in r.cell.name]:
        top.remove(ref)
    lib.write_gds(tmp_path / "without.gds")
    found = check_layout_vs_qhdl(io.import_gds(tmp_path / "without.gds", pdk), devices[1])
    assert any("rail1" in d.message_en for d in found)
    machine = assemble(devices[1])
    assert machine.valid
    assert any("rail1" in body.components for body in machine.bodies)


# ------------------------------------------------------------------------------ process kits and data packs
def _mixed(folder: Path) -> dict[str, Any]:
    """由檔案與由參數描述的同型元件，以及耦合器有檔案的 MZI / parts of the same type described by files and by
    parameters, and MZIs whose couplers have files."""
    write_snp(folder / "w.s2p", *sweep([[0, 0.99], [0.99, 0]]))
    c, s = np.cos(0.8), 1j * np.sin(0.8)
    zero = np.zeros((2, 2))
    block = np.block([[zero, np.array([[c, s], [s, c]])], [np.array([[c, s], [s, c]]), zero]])
    write_snp(folder / "c.s4p", *sweep(block))
    ports = ["in0", "in1", "out0", "out1"]
    wave = {"file": "w.s2p", "time_convention": "exp(-iwt)"}
    coupler = {"file": "c.s4p", "ports": ports, "time_convention": "exp(-iwt)"}
    doc = document(
        part("waveguide", s_parameters=wave),
        part("waveguide", cid="y"),
        part("mzi", cid="one", coupler_a={"ref": "measured"}),
        part("mzi", cid="both", coupler_a={"ref": "measured"}, coupler_b={"ref": "measured"}),
    )
    doc["templates"]["measured"] = {**doc["templates"]["dc"], "s_parameters": coupler}
    return doc


def test_spec_23_6_process_kit_adds_no_spread_to_measured_parts(tmp_path: Path) -> None:
    """製程變異只給由參數描述的元件，所以檔案描述的元件不會有「沒有作用」的警告 / fabrication spread goes to parts described
    by parameters only, so a part described by a file gets no warning about values without effect."""
    doc, pdk = _mixed(tmp_path), demo_pdk()
    want = {"y.loss", "one.coupler_gap_deviation"}
    fields = {
        f"{f['target']}.{f['field']}"
        for f in pdk_fields(pdk, CORNER_STATISTICAL, doc)
        if f["layer"] == "fabrication"
    }
    overlay = set(fabrication_overlay(pdk, load(doc, tmp_path)).entries)
    for found in (fields, overlay):
        assert want <= found
        assert not any(name.startswith("x.") for name in found)
        assert "both.coupler_gap_deviation" not in found


def test_spec_23_6_strict_packs_accept_a_file_as_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """strict 模式拒絕沒有真實資料的元件；自己帶 S 參數檔的元件有資料 / strict mode refuses components without real data;
    one that brings its own S-parameter file has data."""
    write_pack(tmp_path, "lab", {"det": part_doc("snspd", "DET-1", SNSPD_SPECS)}, entry=BIND)
    use_packs(tmp_path, monkeypatch)
    monkeypatch.setenv("QCSOPE_DATAPACK", "lab")
    path = tmp_path / "d.qhdl.yaml"
    path.write_text(yaml.safe_dump(_mixed(tmp_path)), encoding="utf-8")
    monkeypatch.setenv("QCSOPE_DATAPACK_STRICT", "1")
    with pytest.raises(QHDLValidationError, match="HW-E010") as exc:
        load_device(path)
    assert "3 components have no real data: y, one, both" in str(exc.value)
