"""示範 run bundle：讓儀表板每一頁開箱就有內容（``qcsope dashboard --demo``）。

Demo run bundles so every dashboard page has content out of the box (``qcsope dashboard --demo``).

**[中]** 全部由物理引擎實際計算（少量 shot，約 1–2 分鐘）：P1 單光子 H 閘 + noise budget、P2 FBQC
Bell（T1）+ fusion 失敗率、d = 3 表面碼記憶（T2）、B1 在 MockLab 上的校正、預設實驗 E3／E5／E7、
P2 裝置。
**[EN]** Everything is computed by the physics engines (few shots, about 1–2 minutes): a P1 single-photon
H gate with a noise budget, a P2 FBQC Bell state (T1) with fusion failure rates, a d = 3 surface-code
memory (T2), a B1 calibration on MockLab, preset experiments E3/E5/E7 and the P2 device.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

__all__ = ["DEMO_RUNS", "write_demo_runs"]

#: 示範 run 的 id / ids of the demo runs
DEMO_RUNS = ("h-p1", "bell-p2", "qec-p2", "cal-b1", "experiments", "device-p2")

_BELOW = {"bf_d*.fidelity": "L1", "bf_d*.system_efficiency": 0.995}
#: p_L 對 p 曲線的探測器效率，跨過閾值 / detector efficiencies of the p_L against p curve, across the threshold
_CURVE = (0.96, 0.97, 0.975, 0.98, 0.985, 0.99, 0.995)


#: 示範 run 的 id / the ids of the demo runs
_RUN_IDS = ("h-p1", "bell-p2", "qec-p2", "cal-b1", "experiments", "device-p2")


def write_demo_runs(root: str | Path, progress: Callable[[str], None] | None = None) -> Path:
    """在 ``root`` 寫入示範 bundle / write the demo bundles under ``root``.

    Returns:
        ``root``（已建立）/ ``root`` (created).
    Raises:
        BackendError: BACK-E003，``root`` 中同名的 run 不能取代；在開始計算之前 / a run of the same name in
            ``root`` may not be replaced; raised before anything is computed.
    """
    from qcsope.analysis import noise_budget
    from qcsope.analysis.fbqc import fbqc_failure_rates
    from qcsope.backends import VirtualBackend
    from qcsope.backends.mocklab import MockLab, reveal
    from qcsope.calibration import run_calibration
    from qcsope.compiler.compile import CompileOptions
    from qcsope.dashboard.bundle import write_document_bundle, write_run_bundle
    from qcsope.dashboard.reports import calibration_report, experiments_doc, qec_doc
    from qcsope.experiment.presets import device_path, run_preset
    from qcsope.frontend import QuantumCircuit
    from qcsope.hardware import load_device
    from qcsope.physics.literature import literature_manifest_fields
    from qcsope.results.bundle import check_target
    from qcsope.validation.ideal import ideal_distribution

    say = progress or (lambda _m: None)
    out = Path(root)
    for run_id in _RUN_IDS:
        check_target(out / run_id)
    out.mkdir(parents=True, exist_ok=True)

    say("h-p1: 單光子 H 閘 + noise budget / single-photon H gate + noise budget")
    h = QuantumCircuit(1, 1, name="h")
    h.h(0)
    h.measure(0, 0)
    vb1 = VirtualBackend(device_path("p1_single_qubit"), preset="literature_2026", seed=3)
    res1 = vb1.run(h, 2000, seed=1).result()  # 電路直接執行：bundle 含 circuit.json，可 what-if

    def accepted(r: Any) -> float:
        return float(r.accepted_fraction)

    nb = noise_budget(vb1, h, accepted, shots=None, metric_name="accepted fraction")
    write_run_bundle(out, res1, run_id="h-p1", ideal=ideal_distribution(h.to_ir()), noise_budget=nb)

    say("bell-p2: FBQC Bell（T1）/ FBQC Bell (T1)")
    bell = QuantumCircuit(2, 2, name="bell")
    bell.h(0)
    bell.cx(0, 1)
    bell.measure(0, 0)
    bell.measure(1, 1)
    vb2 = VirtualBackend(load_device(device_path("p2_fbqc_small"), preset="ideal"), tier="T1", seed=3)
    prog = vb2.compile(bell, CompileOptions(multiplexing=64))
    res2 = vb2.run(prog, 300, 1).result()
    write_run_bundle(
        out,
        res2,
        run_id="bell-p2",
        ideal=ideal_distribution(bell.to_ir()),
        success_keys=("00", "11"),
        failure_rates=fbqc_failure_rates(prog, vb2.realized),
        program=prog,
    )

    say("qec-p2: d = 3 表面碼記憶（T2）/ d = 3 surface-code memory (T2)")
    p2_path = device_path("p2_fbqc_small")
    dev = load_device(p2_path, preset="ideal", overrides=_BELOW)
    rd = dev.realize(1)
    curve = []
    for eta in _CURVE:
        ov = {**_BELOW, "bf_d*.system_efficiency": eta}
        curve.append((f"η {eta:g}", load_device(p2_path, preset="ideal", overrides=ov).realize(1)))
    q = qec_doc(rd, 3, 3, 200, curve_devices=curve, curve_shots=150)
    write_document_bundle(
        out,
        "qec-p2",
        "qec",
        {
            **rd.manifest_fields(),
            **literature_manifest_fields(rd.device, q["result"]["warnings"]),
            "tier": "T2",
            "abstraction_level": "syndrome",
        },
        {"qec": q},
        name="qec memory d=3",
    )

    say("cal-b1: MockLab 校正 / MockLab calibration")
    b1 = load_device(device_path("b1_polarization"), preset="literature_2026")
    lab = MockLab(b1, seed=3)
    model = b1.realize(0).known()
    cal = run_calibration(lab.drivers, model, ["waveplate_offset", "detector_efficiency"])
    write_document_bundle(
        out,
        "cal-b1",
        "calibration",
        {**model.as_mock().manifest_fields(), "tier": "T0", "seed": 0, "lab_seed": 3},
        {"calibration": calibration_report(cal, model, reveal(lab).realized)},
        name="MockLab calibration b1",
    )

    say("experiments: 預設實驗 E3、E5、E7 / preset experiments")
    presets = [run_preset("E3"), run_preset("E5"), run_preset("E7")]
    write_document_bundle(
        out, "experiments", "experiment", {"tier": "T0"}, {"experiments": experiments_doc(presets)}
    )

    say("device-p2: P2 裝置 / the P2 device")
    p2 = load_device(device_path("p2_fbqc_small"), preset="ideal").realize(0)
    write_document_bundle(out, "device-p2", "device", {**p2.manifest_fields(), "tier": "T0"}, {})
    return out
