"""AC-02.5：熱串擾遵循 R_th 矩陣（spec §7.4）/ thermal crosstalk follows the R_th matrix."""

from __future__ import annotations

import math

import numpy as np
import pytest
from phys_helpers import LAM, MZI_SETTINGS, params

from qcsope.errors import PhysicsError
from qcsope.physics import EnvironmentSample
from qcsope.physics.components.mzi import MZI
from qcsope.physics.components.phase_shifter import (
    HeaterModel,
    ThermalNetwork,
    ThermoOpticPhaseShifter,
    first_order_response,
)

IDS = ("ps0", "ps1", "ps2")
R_SELF, PITCH, DECAY = 1.0e4, 127e-6, 60e-6
HEATER = {"length": 200e-6, "thermal_resistance": R_SELF, "dn_dT": 2.45e-5}


def _phase(fid: str, cid: str, power: float, env: EnvironmentSample) -> float:
    return ThermoOpticPhaseShifter(cid, fid).phase(params(**(HEATER | {"power": power})), env, LAM)


def test_ac_02_5_single_heater_moves_neighbours_per_rth() -> None:
    """只加熱 ps0：鄰居的相位變化 = (2π/λ)(dn/dT) L · R_th[i,0] · P。
    Driving ps0 alone shifts neighbour i by (2π/λ)(dn/dT) L · R_th[i,0] · P."""
    net = ThermalNetwork.from_pitch(IDS, R_SELF, PITCH, DECAY)
    power = 10e-3
    env = EnvironmentSample.of(net.crosstalk_environment({"ps0": power}))
    k = HeaterModel(200e-6, R_SELF, 2.45e-5).phase_per_kelvin(LAM)
    for i, cid in enumerate(IDS):
        drive = power if cid == "ps0" else 0.0
        shift = _phase("L2", cid, drive, env) - _phase("L2", cid, drive, EnvironmentSample())
        expected = 0.0 if i == 0 else k * net.r_th[i, 0] * power
        assert shift == pytest.approx(expected, rel=1e-12, abs=1e-15)
    # 越遠影響越小 / falls off with distance
    assert net.r_th[1, 0] > net.r_th[2, 0] > 0.0
    assert net.r_th[1, 0] / R_SELF == pytest.approx(math.exp(-PITCH / DECAY), rel=1e-12)


def test_ac_02_5_delta_t_is_linear_superposition() -> None:
    net = ThermalNetwork(IDS, np.array([[1e4, 2e3, 5e2], [2e3, 1e4, 2e3], [5e2, 2e3, 1e4]]))
    p = {"ps0": 1e-3, "ps1": 2e-3, "ps2": 4e-3}
    dt = net.delta_t(p)
    np.testing.assert_allclose([dt[i] for i in IDS], net.r_th @ np.array([p[i] for i in IDS]), rtol=1e-14)
    xt = net.crosstalk_environment(p)
    for i in IDS:
        own = net.r_th[IDS.index(i), IDS.index(i)] * p[i]
        assert xt[f"{i}.crosstalk_delta_T"] == pytest.approx(dt[i] - own, rel=1e-12)


def test_ac_02_5_l1_neglects_crosstalk() -> None:
    """L1 的 ValidityDomain 將串擾列為忽略的效應，也確實不受影響。
    L1 lists crosstalk as neglected and is indeed unaffected."""
    env = EnvironmentSample.of({"ps1.crosstalk_delta_T": 3.0})
    assert _phase("L1", "ps1", 0.0, env) == _phase("L1", "ps1", 0.0, EnvironmentSample())
    assert "thermal_crosstalk" in ThermoOpticPhaseShifter("ps1", "L1").validity().neglected_effects


def test_ac_02_5_mzi_internal_shifter_sees_crosstalk() -> None:
    vals = {
        "coupler_a.gap": 300e-9,
        "coupler_a.length": 27.78e-6,
        "coupler_b.gap": 300e-9,
        "coupler_b.length": 27.78e-6,
        "waveguide.width": 700e-9,
        "waveguide.height": 300e-9,
        "arm_length": 500e-6,
        "control.internal_phase.length": 200e-6,
        "control.internal_phase.thermal_resistance": 1e4,
        "control.internal_phase.dn_dT": 2.45e-5,
        "control.external_phase.length": 200e-6,
        "control.external_phase.thermal_resistance": 1e4,
        "internal_phase.power": 1e-3,
    }
    mzi = MZI("m0", "L2", MZI_SETTINGS)
    base = mzi.phases(params(**vals), EnvironmentSample(), LAM)[0]
    hot = mzi.phases(params(**vals), EnvironmentSample.of({"m0.internal_phase.crosstalk_delta_T": 0.5}), LAM)[
        0
    ]
    assert hot - base == pytest.approx(
        HeaterModel(200e-6, 1e4, 2.45e-5).phase_per_kelvin(LAM) * 0.5, rel=1e-12
    )


def test_ac_02_5_chip_temperature_is_common_mode() -> None:
    env = EnvironmentSample.of({"chip_temperature": 293.15 + 0.1})
    shift = _phase("L2", "ps0", 0.0, env) - _phase("L2", "ps0", 0.0, EnvironmentSample())
    assert shift == pytest.approx(HeaterModel(200e-6, R_SELF, 2.45e-5).phase_per_kelvin(LAM) * 0.1, rel=1e-9)


def test_ac_02_5_power_per_pi_and_first_order_response() -> None:
    h = HeaterModel(200e-6, R_SELF, 2.45e-5, time_constant_s=10e-6)
    assert h.phase(h.power_per_pi(LAM), LAM) == pytest.approx(math.pi, rel=1e-12)
    assert first_order_response(-1e-6, 10e-6) == 0.0
    assert first_order_response(10e-6, 10e-6) == pytest.approx(1 - math.exp(-1), rel=1e-12)
    arr = first_order_response(np.array([0.0, 1e-3]), 10e-6)
    assert isinstance(arr, np.ndarray)
    assert arr[1] == pytest.approx(1.0)


def test_ac_02_5_invalid_network() -> None:
    with pytest.raises(PhysicsError):
        ThermalNetwork(IDS, np.eye(2))
    with pytest.raises(PhysicsError):
        ThermalNetwork(IDS[:2], np.array([[1.0, -1.0], [0.0, 1.0]]))
    with pytest.raises(PhysicsError):
        HeaterModel(0.0, 1e4, 2e-5).power_per_pi(LAM)
