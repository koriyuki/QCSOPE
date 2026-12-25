"""儀表板測試的 run bundle 夾具 / run-bundle fixtures for the dashboard tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from fbqc_helpers import bell, p2_backend

from qcsope.analysis import NoiseBudget
from qcsope.analysis.fbqc import fbqc_failure_rates
from qcsope.compiler.compile import CompileOptions
from qcsope.results import Estimate, ModelUncertainty
from qcsope.validation.ideal import ideal_distribution


def _est(v: float, se: float) -> Estimate:
    return Estimate(v, v - 2 * se, v + 2 * se, se, 1000, "weighted")


@pytest.fixture(scope="session")
def runs_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from qcsope.dashboard import write_run_bundle

    root = tmp_path_factory.mktemp("runs")
    vb = p2_backend("ideal")
    prog = vb.compile(bell(), CompileOptions(multiplexing=64))
    res = vb.run(prog, 300, 1).result()
    nb = NoiseBudget(
        "P(00|11 | accepted)",
        _est(0.86, 0.01),
        _est(1.0, 0.0),
        {
            "distinguishability": _est(0.07, 0.01),
            "phase_error": _est(0.06, 0.01),
            "dark_counts": _est(-0.001, 0.01),
        },
        "ablation",
        accepted={"full": 1e-21, "ideal": 4e-5, "distinguishability": 2e-21},
    )
    mu = ModelUncertainty("P(00)", 0.5, (0.49, 0.51), (0.49, 0.51), 0.01, 0.02, 2)
    write_run_bundle(
        root,
        res,
        run_id="bell-full",
        ideal=ideal_distribution(bell().to_ir()),
        success_keys=("00", "11"),
        noise_budget=nb,
        failure_rates=fbqc_failure_rates(prog, vb.realized),
        model_uncertainty=mu,
        program=prog,
    )
    write_run_bundle(root, res, run_id="bell-bare")
    # AC-10.4：用已知答案編譯的 Shor / Shor compiled with the known answer
    from qcsope.algorithms import shor_circuit, shor_success_keys

    qc = shor_circuit(15, 7, "compiled")
    shor = vb.run(vb.compile(qc, CompileOptions(multiplexing=64)), 8, 2).result()
    write_run_bundle(
        root,
        shor,
        run_id="shor-compiled",
        ideal=ideal_distribution(qc.to_ir()),
        success_keys=shor_success_keys(),
    )
    return root


# ------------------------------------------------------------------------------ dashboard v2 (CP13)
def _p2_below() -> object:
    import copy

    from fbqc_helpers import P2, _doc

    from qcsope.hardware import device_from_mapping

    ov = {"bf_d*.fidelity": "L1", "bf_d*.system_efficiency": 0.995}
    return device_from_mapping(copy.deepcopy(_doc()), preset="ideal", overrides=ov, base_dir=P2.parent)


@pytest.fixture(scope="session")
def runs_v2(runs_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """QEC（T2）、T3、校正與實驗的 bundle / QEC (T2), T3, calibration and experiment bundles."""
    from qcsope.algorithms import grover_circuit
    from qcsope.backends import VirtualBackend
    from qcsope.backends.mocklab import MockLab, reveal
    from qcsope.calibration import run_calibration
    from qcsope.compiler import QECOptions
    from qcsope.dashboard import (
        calibration_report,
        experiments_doc,
        qec_doc,
        write_document_bundle,
        write_run_bundle,
    )
    from qcsope.experiment import Experiment
    from qcsope.experiment.presets import device_path, run_preset
    from qcsope.hardware import load_device

    root = runs_dir
    dev = _p2_below()
    rd = dev.realize(1)  # type: ignore[attr-defined]
    worse = Experiment(VirtualBackend(dev, seed=1))
    for (
        cid
    ) in rd.device.components:  # 其餘 SNSPD 是 L0，沒有效率可注入 / the other SNSPDs are L0: no efficiency
        if cid.startswith("bf_d"):
            worse.inject(cid, "detector_efficiency", 0.995, mode="scale")
    q = qec_doc(
        rd, 3, 3, 200, curve_devices=[("η 0.995", rd), ("η × 0.995", worse.realized())], curve_shots=150
    )
    write_document_bundle(
        root,
        "qec-p2",
        "qec",
        {**rd.manifest_fields(), "tier": "T2", "abstraction_level": "syndrome"},
        {"qec": q},
        name="qec memory d=3",
    )
    qec_dir = tmp_path_factory.mktemp("qec-model")
    t3 = VirtualBackend(dev, tier="T3", seed=1, qec=QECOptions(d=3, shots=600, run_dir=str(qec_dir)))
    res = t3.run(grover_circuit(2, 3), 200).result()
    write_run_bundle(root, res, run_id="t3-grover2")
    b1 = load_device(device_path("b1_polarization"), preset="literature_2026")
    lab = MockLab(b1, seed=3)
    model = b1.realize(0).known()
    cal = run_calibration(lab.drivers, model, ["waveplate_offset", "detector_efficiency"])
    write_document_bundle(
        root,
        "cal-b1",
        "calibration",
        {**model.as_mock().manifest_fields(), "tier": "T0"},
        {"calibration": calibration_report(cal, model, reveal(lab).realized)},
        name="MockLab calibration b1",
    )
    presets = [run_preset("E3"), run_preset("E5"), run_preset("E7", grover_shots=0)]
    write_document_bundle(
        root, "experiments-fast", "experiment", {"tier": "T0"}, {"experiments": experiments_doc(presets)}
    )
    # devices/ 目錄中的裝置（Device / Twin 頁可解析）/ a device from the devices directory
    p2 = load_device(device_path("p2_fbqc_small"), preset="ideal").realize(0)
    write_document_bundle(root, "device-p2", "device", {**p2.manifest_fields(), "tier": "T0"}, {})
    # T0 單光子 H 閘：Run 頁（事件、PIR）與 what-if 滑桿 / T0 H gate for the Run page and what-if
    from qcsope.frontend import QuantumCircuit

    h = QuantumCircuit(1, 1, name="h")
    h.h(0).measure(0, 0)
    vb1 = VirtualBackend(device_path("p1_single_qubit"), preset="literature_2026", seed=3)
    write_run_bundle(root, vb1.run(h, 600, seed=1).result(), run_id="h-p1")
    # SPEC-ENV-012：B1 驗證平台的 run 在儀表板上帶標籤 / a B1 run is labelled on the dashboard
    vb_b1 = VirtualBackend(device_path("b1_polarization"), preset="literature_2026", seed=3)
    write_run_bundle(root, vb_b1.run(h, 300, seed=1).result(), run_id="h-b1")
    # SPEC-API-008：Result.save() 直接寫出的 bundle，以及沒有 estimates 的舊 bundle / a bundle written
    # by Result.save() and a legacy bundle without estimates
    import json

    vb1.run(h, 300, seed=2).result().save(root / "h-saved")
    legacy = vb1.run(h, 300, seed=3).result().save(root / "h-legacy")
    doc = json.loads((legacy / "results.json").read_text(encoding="utf-8"))
    for k in ("estimates", "probabilities"):
        doc.pop(k, None)
    (legacy / "results.json").write_text(json.dumps(doc), encoding="utf-8")
    return root
