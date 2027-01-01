"""AC-18.6：連接真實儀器的測試；CI 一律跳過 / tests on real instruments; always skipped in CI.

執行 / run::

    qcsope data use <你的資料包 / your pack>
    QCSOPE_HARDWARE=1 QCSOPE_HARDWARE_PACK=<pack> QCSOPE_HARDWARE_DEVICE=<file.qhdl.yaml> \\
        pytest -m hardware -s

先列出會動到的控制量並在終端機詢問（所以需要 ``-s``）。每個致動器只在安全範圍內移動範圍的 1 %，再回到原值。
It first lists the controls it will move and asks at the terminal (hence ``-s``). Every actuator moves by 1 % of its
safe range, inside that range, and returns to where it was.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import numpy as np
import pytest

from qcsope.backends.drivers import apply_control
from qcsope.hardware import load_device
from qcsope.integration import activate
from qcsope.integration.drivers import LabConnection, open_lab

pytestmark = pytest.mark.hardware


@pytest.fixture(scope="module")
def lab() -> Iterator[LabConnection]:
    activate(os.environ["QCSOPE_HARDWARE_PACK"], persist=False)
    device = load_device(os.environ["QCSOPE_HARDWARE_DEVICE"])
    with open_lab(device) as conn:
        conn.approve()
        yield conn


def _reader(lab: LabConnection, path: str) -> float | None:
    d = lab.drivers
    cid, _, fld = path.partition(".")
    if fld == "power" or fld.endswith("_phase.power"):
        return d.heater.get_power(path.removesuffix(".power")) if d.heater else None
    if fld == "voltage":
        return d.eo.get_voltage(cid) if d.eo else None
    if fld == "stark_voltage":
        return d.tuning.get_voltage(cid) if d.tuning else None
    if fld == "delay_stage":
        return d.delay.get_position(cid) if d.delay else None
    if fld == "fast_axis_angle":
        return d.waveplates[cid].get_angle() if cid in d.waveplates else None
    return None  # 雷射功率不在此變動 / the laser power is not touched here


def test_ac_18_6_every_instrument_is_real(lab: LabConnection) -> None:
    assert lab.source == "hardware", [i.address for i in lab.instruments if i.simulated]
    assert not lab.missing


def test_ac_18_6_actuators_move_and_read_back(lab: LabConnection) -> None:
    wired = {c for i in lab.instruments for c in i.channels}
    for path, lim in lab.guard.limits.limits.items():
        channel = path.removesuffix(".power") if path.endswith("_phase.power") else path.split(".")[0]
        start = _reader(lab, path) if channel in wired else None
        if start is None:
            continue
        step = 0.01 * (lim.hi - lim.lo)
        target = start + step if start + step <= lim.hi else start - step
        try:
            apply_control(lab.drivers, path, target)
            assert _reader(lab, path) == pytest.approx(target, abs=0.2 * step), path
        finally:
            apply_control(lab.drivers, path, start)


def test_ac_18_6_dark_counts(lab: LabConnection) -> None:
    d = lab.drivers
    d.detectors.start()
    d.timing.wait(1.0)
    d.detectors.stop()
    counts = d.detectors.get_counts()
    assert counts
    assert all(0 <= n < 1e6 for n in counts.values()), counts
    assert np.isfinite(list(counts.values())).all()
