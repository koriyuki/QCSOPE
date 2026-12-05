"""SPEC-ENG-005（spec §12.1、§12.3）：``RealBackend`` 是 ``QuantumBackend``，實作 ``configure()``。

SPEC-ENG-005 (spec §12.1, §12.3): ``RealBackend`` is a ``QuantumBackend`` and implements
``configure()``; ``experiment()`` is tested in ``tests/experiment/test_spec_eng_005_real_experiment.py``.
"""

from __future__ import annotations

import inspect

import pytest

from qcsope.backends import MockLab, RealBackend
from qcsope.backends.base import QuantumBackend
from qcsope.errors import BackendError
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device

P1 = "devices/photonic/p1_single_qubit.qhdl.yaml"
P1_SMALL = "devices/photonic/p1_small.qhdl.yaml"


def test_spec_eng_005_real_backend_is_a_quantum_backend() -> None:
    assert issubclass(RealBackend, QuantumBackend)
    assert not inspect.isabstract(RealBackend)
    for name in ("configure", "calibrate", "compile", "run", "get_results", "experiment", "capabilities"):
        assert name in vars(RealBackend), name


def test_spec_eng_005_configure_replaces_the_device_and_drops_old_calibration() -> None:
    device = load_device(P1, preset="literature_2026")
    lab = MockLab(device, seed=3)
    rb = RealBackend(device, lab.drivers, seed=3)
    rb.calibrate(["mzi_fringe"])
    assert len(rb.calibration) == 1
    qc = QuantumCircuit(1, 1)
    qc.ry(0.4, 0)
    qc.measure(0, 0)
    rb.run(qc, 200)
    rb.configure(P1_SMALL, preset="literature_2026")
    assert rb.device.hash() == load_device(P1_SMALL, preset="literature_2026").hash()
    assert rb.calibration == ()  # 舊裝置的 overlay 不再適用 / old-device overlays no longer apply
    assert rb.model.device.hash() == rb.device.hash()
    # 已載入的 PIR 屬於舊裝置：decode() 需要重新 load / the loaded PIR belonged to the old device
    with pytest.raises(BackendError) as e:
        rb.decode(rb.get_timestamps())
    assert e.value.code == "BACK-E003"
