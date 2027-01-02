"""AC-07.1、07.2、07.4、07.5：RealBackend(MockLab) 與數位分身（spec §12）。

AC-07.1: the same PIR runs bit-identically on VirtualBackend and RealBackend(MockLab).
AC-07.2: Test C — TVD between the lab and the twin's prediction is > 0.05 before calibration and
< 0.01 after (10 benchmark circuits, 1e5 shots).
AC-07.4: RealBackend cannot reach the hidden parameters (API-level).
AC-07.5: the MockLab manifest reports ``twin_level = "V3-mock"``.
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from qcsope.backends import MockLab, RealBackend, VirtualBackend
from qcsope.backends import real as real_module
from qcsope.backends.drivers import DriverSet
from qcsope.backends.mocklab import reveal
from qcsope.errors import QCSOPEError
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device

P1 = "devices/photonic/p1_single_qubit.qhdl.yaml"
THETAS = np.linspace(0.1, math.pi - 0.1, 10)


def _ry(theta: float) -> QuantumCircuit:
    qc = QuantumCircuit(1, 1, name=f"ry_{theta:.3f}")
    qc.ry(float(theta), 0)
    qc.measure(0, 0)
    return qc


def _calibrated(rd: Any, path: str) -> bool:
    try:
        return bool(rd.resolve(path).source_layer == "calibration")
    except QCSOPEError:
        return False


def _tvd(a: dict[str, float], b: dict[str, float]) -> float:
    return 0.5 * sum(abs(a.get(k, 0.0) - b.get(k, 0.0)) for k in set(a) | set(b))


@pytest.fixture(scope="module")
def device() -> Any:
    return load_device(P1, preset="literature_2026")


# ---------------------------------------------------------------------------------- AC-07.1
def test_ac_07_1_same_pir_on_both_backends(device: Any) -> None:
    lab = MockLab(device, seed=5)
    rb = RealBackend(device, lab.drivers)
    vb = VirtualBackend(device, fabrication="known")
    pir = rb.compile(_ry(1.0)).physical_ir
    text = pir.dumps()
    assert vb.compile(_ry(1.0)).physical_ir.dumps() == text  # 同一個模型 → 同一個 PIR / same model, same PIR
    r_real = rb.run(pir, 20_000).result()
    r_virt = vb.run(pir, 20_000).result()
    assert pir.dumps() == text  # 執行不改變 PIR / running does not alter the PIR
    assert r_real.manifest["pir_sha256"] == r_virt.manifest["pir_sha256"]
    for r in (r_real, r_virt):
        p = r.probabilities()
        assert set(p) <= {"0", "1"}
        assert sum(r.counts.values()) > 5_000


# ---------------------------------------------------------------------------------- AC-07.2
@pytest.mark.parametrize("seed", [3, 4])
def test_ac_07_2_test_c_tvd_before_and_after_calibration(device: Any, seed: int) -> None:
    lab = MockLab(device, seed=seed)
    rb = RealBackend(device, lab.drivers)

    def tvds() -> list[float]:
        twin = rb.twin()
        out = []
        for t in THETAS:
            prog = rb.compile(_ry(float(t)))
            meas = rb.run(prog, 100_000).result().probabilities(include_rejected=True)
            out.append(_tvd(meas, twin.exact(prog)))
        return out

    before = tvds()
    cal = rb.calibrate("all")
    assert [r.routine for r in cal.results] == ["mzi_fringe"]
    after = tvds()
    assert float(np.mean(before)) > 0.05, before
    assert max(after) < 0.01, after


# ---------------------------------------------------------------------------------- AC-07.4
def test_ac_07_4_real_backend_cannot_reach_hidden_truth(device: Any) -> None:
    lab = MockLab(device, seed=6)
    rb = RealBackend(device, lab.drivers)
    # 建構子只接受設計、驅動與 overlay / the constructor takes the design, drivers and overlays only
    params = set(inspect.signature(RealBackend.__init__).parameters) - {"self"}
    assert params == {"device", "drivers", "preset", "calibration", "seed"}
    assert isinstance(rb.drivers, DriverSet)
    # 模型 = 設計的已知部分（校正前），與隱藏真值不同 / model = the design's known part, not the truth
    assert rb.model.hash() == device.realize(0).known().hash()
    truth = reveal(lab).realized
    assert rb.model.hash() != truth.hash()
    assert not _calibrated(rb.model, "mzi_q0.internal_phase.offset")
    # 公開 API 中沒有任何物件帶有隱藏真值 / nothing on the public API carries the truth
    for name in dir(rb):
        if name.startswith("_") or name in ("twin",):
            continue
        val = getattr(rb, name)
        assert val is not truth
        assert not isinstance(val, MockLab)
    # 模組層級：real.py 不匯入 mocklab（另由 import-linter 合約 real-backend-isolation 檢查）
    # module level: real.py does not import mocklab (also enforced by import-linter)
    tree = ast.parse(Path(inspect.getfile(real_module)).read_text(encoding="utf-8"))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not any("mocklab" in n for n in names)
    # 驅動集合的公開屬性只有驅動 / the driver set exposes drivers only
    public = {f.name for f in dataclasses.fields(lab.drivers) if not f.name.startswith("_")}
    assert public <= {"timing", "detectors", "heater", "switch", "eo", "tuning", "delay", "waveplates",
                      "laser", "monitors"}  # fmt: skip
    # 虛擬實驗室沒有唯讀儀器，真值也不會從那裡漏出 / the virtual lab has no read-only instruments, so nothing
    # can leak the truth there either
    assert not lab.drivers.monitors
    assert lab.drivers.readings() == {}


def test_ac_07_4_calibrated_model_is_measured_not_revealed(device: Any) -> None:
    """校正值帶有 >0 的不確定度與校正流程名稱，而隱藏真值的 routine 從不出現 / calibration entries
    carry σ > 0 and a routine name; the hidden-truth routine never appears."""
    lab = MockLab(device, seed=6)
    rb = RealBackend(device, lab.drivers)
    rb.calibrate(["mzi_fringe"])
    entries = rb.calibration[-1].entries
    assert entries
    for path, e in entries.items():
        assert e["uncertainty"] > 0.0, path
        assert e["routine"] == "mzi_fringe"
    assert all(e["routine"] != "mocklab_hidden_truth" for e in entries.values())


# ---------------------------------------------------------------------------------- AC-07.5
def test_ac_07_5_manifest_twin_level(device: Any) -> None:
    lab = MockLab(device, seed=7)
    rb = RealBackend(device, lab.drivers)
    res = rb.run(_ry(0.5), 1_000).result()
    assert res.manifest["twin_level"] == "V3-mock"
    assert res.manifest["lab"]["lab"] == "MockLab"
    assert res.manifest["tier"] == "lab"
    assert res.manifest["source"] == "mocklab"  # SPEC-ENG-018
    assert rb.capabilities.tiers == ("V3-mock",)
    assert res.events is not None
    assert len(res.events.shot) > 0


def test_twin_uses_calibration_and_low_level_flow(device: Any, tmp_path: Path) -> None:
    lab = MockLab(device, seed=8)
    rb = RealBackend(device, lab.drivers)
    cal = rb.calibrate()
    out = cal.to_yaml(rb.model, tmp_path / "p1.cal.yaml")
    assert out.read_text(encoding="utf-8").startswith("# ")
    twin = rb.twin()
    assert twin.model.resolve("mzi_q0.internal_phase.offset").source_layer == "calibration"
    # 低階流程 load → start → trigger → stop → get_timestamps → decode / the low-level flow
    # （θ = 2.6：量得的耦合器使 ry(π) 只能以殘差 > 0.1 達成，COMP-E050）/ (θ = 2.6: with the measured
    # couplers ry(π) is reachable only with residual > 0.1, COMP-E050)
    pir = rb.compile(_ry(2.6)).physical_ir
    rb.load(pir)
    rb.start()
    rb.trigger(5_000)
    rb.stop()
    shots = rb.decode(rb.get_timestamps())
    counts = shots.counts()
    expect = math.sin(1.3) ** 2
    assert abs(counts.get("1", 0) / sum(counts.values()) - expect) < 0.03


def test_virtual_backend_calibrate_updates_only_the_model(device: Any) -> None:
    vb = VirtualBackend(device, seed=2)
    truth_hash = vb.realized.hash()
    assert not _calibrated(vb.model, "mzi_q0.internal_phase.offset")
    cal = vb.calibrate()
    assert vb.model.resolve("mzi_q0.internal_phase.offset").source_layer == "calibration"
    assert vb.realized.hash() == truth_hash  # 模擬的物理不變 / the simulated physics is untouched
    assert cal.shots > 0
    res = vb.run(_ry(2.6), 20_000).result()
    assert abs(res.probabilities().get("1", 0.0) - math.sin(1.3) ** 2) < 0.03
