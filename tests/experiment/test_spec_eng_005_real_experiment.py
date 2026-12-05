"""SPEC-ENG-005（spec §12.1、§18）：``RealBackend.experiment()`` 在數位分身上注入故障。

SPEC-ENG-005 (spec §12.1, §18): ``RealBackend.experiment()`` injects faults into the digital twin —
lab hardware cannot be faulted from software, so the lab is never touched and the results are
labelled as virtual.
"""

from __future__ import annotations

import math

from qcsope.backends import MockLab, RealBackend, VirtualBackend
from qcsope.experiment import Experiment
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device

P1 = "devices/photonic/p1_single_qubit.qhdl.yaml"


def _ry(theta: float) -> QuantumCircuit:
    qc = QuantumCircuit(1, 1)
    qc.ry(theta, 0)
    qc.measure(0, 0)
    return qc


def test_spec_eng_005_real_backend_experiment_runs_on_the_twin() -> None:
    device = load_device(P1, preset="literature_2026")
    lab = MockLab(device, seed=0)
    rb = RealBackend(device, lab.drivers, seed=0)
    rb.calibrate(["mzi_fringe"])
    exp = rb.experiment()
    assert isinstance(exp, Experiment)
    assert isinstance(exp.backend, VirtualBackend)
    # 分身模擬的是控制系統的模型（已知部分 + 校正），不是實驗室的隱藏真值
    # the twin simulates the control model (known parts + calibration), not the lab's hidden truth
    assert exp.backend.realized.hash() == rb.model.hash()
    qc = _ry(math.pi / 2)
    base = exp.run(qc, 4000, seed=1)
    faulty = rb.experiment().inject("det_r1", "detector_efficiency", 0.2, mode="scale").run(qc, 4000, seed=1)
    assert base.manifest["tier"] != "lab"
    assert faulty.manifest["tier"] != "lab"
    assert faulty.manifest["experiment"]["injections"][0]["effect"] == "detector_efficiency"
    # 效率降為 1/5：|1⟩ 軌的點擊比例下降 / a 5x lower efficiency on the |1⟩ rail lowers its share
    p1 = base.probabilities().get("1", 0.0)
    q1 = faulty.probabilities().get("1", 0.0)
    assert q1 < p1 - 0.1
    # 實驗室沒有被觸碰：沒有載入任何 PIR / the lab was never touched: no PIR was loaded
    assert rb._last_pir is None
