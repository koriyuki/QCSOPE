"""R2 E-02：模型不確定度的實體抽到的校正「真值」不得進入控制模型（spec §7.17 規則 3）。

R2 E-02: the calibration errors drawn for a model-uncertainty instance must not reach the control model,
whose inversion would cancel them (spec §7.17 rule 3).
"""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fbqc_helpers import P2, _doc, ry_wires

from qcsope.backends import VirtualBackend
from qcsope.backends.longrun import resume, run_resumable
from qcsope.compiler import CompileOptions, QECOptions
from qcsope.hardware import Device, device_from_mapping
from qcsope.hardware.overlays import Overlay
from qcsope.logical.model import _injection_error

SIGMA = 0.4
MZIS = ("mxt0_mzi", "mxt1_mzi", "mxe0_mzi", "mxe1_mzi")


def _device() -> Device:
    return device_from_mapping(copy.deepcopy(_doc()), preset="literature_2026", base_dir=P2.parent)


def _backend(**kwargs: Any) -> VirtualBackend:
    """內部相位校正為 0 ± 0.4 rad 的裝置 / the device with internal phases calibrated to 0 ± 0.4 rad."""
    dev = _device()
    entry = {
        "value": 0.0,
        "unit": "rad",
        "uncertainty": SIGMA,
        "calibrated_at": "2026-12-01T00:00:00Z",
        "routine": "test",
    }
    cal = Overlay(
        layer="calibration",
        entries={f"{m}.internal_phase.offset": entry for m in MZIS},
        design_hash=dev.design_hash(),
        applies_to_instance=None,
        source="<test>",
        extra={},
    )
    return VirtualBackend(dev, seed=1, fabrication="known", calibration=cal, **kwargs)


def _axis(instrument: Any) -> np.ndarray:
    """「點擊 0」effect 的 Bloch 方向 / the Bloch direction of the "click 0" effect."""
    label = sorted(k for k in instrument.outcomes if instrument.outcomes[k])[0]
    e = sum(k.conj().T @ k for k in instrument.outcomes[label])
    v = np.array([2 * e[0, 1].real, 2 * e[1, 0].imag, (e[0, 0] - e[1, 1]).real])
    return np.asarray(v / np.linalg.norm(v))


def test_r2_e_02_offset_error_rotates_the_measurement_axis() -> None:
    """MZI 內部相位偏差 δ 使量測軸轉 δ；名目控制值不得把它抵消 / an internal-phase error δ rotates the
    measurement axis by δ, and the nominal control settings must not cancel it."""
    b = _backend(tier="T1")
    nominal = _axis(b.module_instruments().measurement("mx_static", 0.0))
    seen = []
    for k in (5, 6):
        inst = b._instance(k)
        assert inst.model.hash() == b.model.hash()
        delta = inst.realized.resolve("mxt0_mzi.internal_phase.offset").value_si
        axis = _axis(inst.module_instruments().measurement("mx_static", 0.0))
        angle = math.acos(float(np.clip(nominal @ axis, -1.0, 1.0)))
        # 耦合器不是正好 50:50 等小效應 / small effects such as couplers that are not exactly 50:50
        assert angle == pytest.approx(abs(delta), rel=0.05)
        seen.append(delta)
    assert abs(seen[0] - seen[1]) > 0.01
    # 沒有抽樣時不變 / unchanged without sampling
    assert b.model.resolve("mxt0_mzi.internal_phase.offset").value_si == 0.0


def test_r2_e_02_logical_model_uses_the_same_control_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """T3：magic state 注入的旋轉也受 δ 影響 / at T3 the magic-state rotation feels δ as well."""
    got: list[Any] = []

    def capture(rd: Any, *args: Any, mods: Any = None, **kwargs: Any) -> Any:
        got.append(mods)
        return object()

    monkeypatch.setattr("qcsope.backends.t3.build_logical_error_model", capture)
    b = _backend(tier="T3", qec=QECOptions(d=3, shots=10))
    inst = b._instance(6)
    for x in (b, inst):
        x.logical_error_model()
        x.logical_error_model()  # 快取 / cached
    assert len(got) == 2
    assert got[1].known.hash() == b.model.hash()
    delta = inst.realized.resolve("mxe0_mzi.internal_phase.offset").value_si  # 注入用 EO 模組 / EO module
    p = [_injection_error(m, (0.0, 0.0, 0.0))[0] for m in got]
    # 旋轉角偏差 δ 對 |T⟩ 的錯誤率 sin²(δ/2)，加在名目錯誤上 / an angle error δ costs sin²(δ/2)
    assert p[1] - p[0] == pytest.approx(math.sin(delta / 2) ** 2, rel=0.05)


def test_r2_e_02_resume_keeps_the_control_model(tmp_path: Path) -> None:
    """續跑這樣的實體時，控制模型也要還原 / resuming such an instance restores its control model."""
    inst = _backend(tier="T1", sampling="fusions")._instance(6)
    kw: dict[str, Any] = {"seed": 3, "options": CompileOptions(multiplexing=64), "chunk_shots": 24}
    full = run_resumable(inst, ry_wires(1, 0.0), 48, tmp_path / "full", **kw)
    assert run_resumable(inst, ry_wires(1, 0.0), 48, tmp_path / "cut", stop_after_chunks=1, **kw) is None
    job = json.loads((tmp_path / "cut" / "job.json").read_text("utf-8"))
    assert job["control"]["realized_hash"] == inst.model.hash()
    res = resume(tmp_path / "cut")
    assert full is not None
    assert res is not None
    assert res.counts == full.counts
    assert res.counts.get("1", 0) > 0
