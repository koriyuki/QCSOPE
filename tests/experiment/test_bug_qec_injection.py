"""QEC-12：注入的（合併後）值必須在物理範圍內，否則 EXP-E003。

QEC-12: the injected (combined) value must be physical, EXP-E003 otherwise.
"""

from __future__ import annotations

import math
from functools import cache
from pathlib import Path

import pytest

from qcsope.backends import VirtualBackend
from qcsope.experiment import Experiment, ExperimentError
from qcsope.hardware import load_device

PHOTONIC = Path(__file__).resolve().parents[2] / "devices/photonic"
P1 = PHOTONIC / "p1_single_qubit.qhdl.yaml"


@cache
def _backend(effect: str = "") -> VirtualBackend:
    """模型含 ``effect`` 的裝置 / a device whose models contain ``effect``.

    E-01：L1 探測器沒有 dead time，P1 晶片沒有受振動影響的光路；在那裡注入已是 EXP-E001 / an L1 detector
    has no dead time and the P1 chip no path that feels vibration; injecting there is EXP-E001 now.
    """
    if effect == "dead_time":
        l2 = {"det_r0.fidelity": "L2", "det_r1.fidelity": "L2"}
        return VirtualBackend(load_device(P1, preset="literature_2026", overrides=l2), seed=0)
    path = PHOTONIC / "b1_polarization.qhdl.yaml" if effect == "vibration_amplitude" else P1
    return VirtualBackend(path, preset="literature_2026", seed=0)


@pytest.mark.parametrize(
    ("component", "effect", "value", "unit", "mode"),
    [
        ("*", "detector_efficiency", 0.5, None, "add"),  # η > 1
        ("*", "detector_efficiency", -1.0, None, "set"),
        ("*", "detector_efficiency", math.nan, None, "set"),
        ("*", "dark_count", -1e6, "Hz", "set"),
        ("*", "dark_count", math.inf, "Hz", "set"),
        ("*", "dark_count", -1.0, None, "scale"),
        ("*", "jitter", -1e-9, "s", "set"),
        ("*", "dead_time", -1e-9, "s", "set"),
        ("*", "source_g2", 5.0, None, "set"),
        ("*", "source_g2", -0.1, None, "set"),
        ("*", "source_efficiency", 3.0, None, "set"),
        ("*", "source_dephasing", -1e9, "Hz", "set"),
        ("waveguide", "waveguide_loss", -5.0, "dB/cm", "set"),
        ("waveguide", "absorption", -5.0, "dB/cm", "set"),
        ("environment", "vibration_amplitude", -1e-6, "m", "set"),
    ],
)
def test_bug_qec_12_unphysical_injections_are_refused(
    component: str, effect: str, value: float, unit: str | None, mode: str
) -> None:
    exp = Experiment(_backend(effect)).inject(component, effect, value, unit, mode)  # type: ignore[arg-type]
    with pytest.raises(ExperimentError) as err:
        exp.backend_for()
    assert err.value.code == "EXP-E003"
    assert effect in str(err.value)


def test_bug_qec_12_the_combined_value_is_checked() -> None:
    """兩次各自合理的注入，合併後效率 > 1 / two injections, each fine, that add up to an efficiency > 1."""
    exp = Experiment(_backend()).inject("*", "detector_efficiency", 0.6, mode="set")
    exp.inject("*", "detector_efficiency", 0.3)
    assert exp.realized().resolve("det_r0.system_efficiency").value_si == pytest.approx(0.9)
    exp.inject("*", "detector_efficiency", 0.3)
    with pytest.raises(ExperimentError, match="EXP-E003"):
        exp.realized()


@pytest.mark.parametrize("kelvin", [-1.0, math.nan, math.inf])
def test_bug_qec_12_temperatures_must_be_finite(kelvin: float) -> None:
    with pytest.raises(ExperimentError, match="EXP-E003"):
        Experiment(_backend()).set_temperature(kelvin, "chip")


def test_bug_qec_12_limits_are_inclusive() -> None:
    exp = Experiment(_backend()).inject("*", "detector_efficiency", 1.0, mode="set")
    exp.inject("*", "dark_count", 0.0, "Hz", "set").inject("*", "source_g2", 1.0, mode="set")
    assert exp.realized().resolve("det_r0.dark_count_rate").value_si == 0.0
