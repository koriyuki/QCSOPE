"""SPEC-ENV-007（spec v0.2.3 §6.5 規則 3）與 SPEC-QHDL-005 條件 1（spec §6.3、§18）。

* 旋轉台自 L1 起輸出 ``<plate>.angle_error``：L1 波片也必須讀取。
* ``experiment`` 層（實驗注入）與 ``calibration``／``runtime`` 一樣優先於物理模型：耦合器的
  ``coupling_angle`` 與波片的 ``retardance`` 都必須採用。

The rotation-stage error reaches L1 plates; the ``experiment`` layer overrides the physics model like
``calibration`` and ``runtime`` for the coupler angle and the plate retardance.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from phys_helpers import LAM, merge, params

from qcsope.physics import NOMINAL_ENVIRONMENT, EnvironmentSample
from qcsope.physics.base import MEASURED_LAYERS, overrides_model
from qcsope.physics.components.waveplate import HalfWavePlate
from qcsope.physics.em.coupler import DirectionalCoupler, coupler_matrix

LAM_B = 810e-9
D_HWP = 45.57e-6
L_C = 27.78e-6


def test_spec_env_007_l1_plate_reads_the_stage_angle_error() -> None:
    plate = HalfWavePlate("hwp", "L1", {"material": "alpha_quartz"})
    vals = params(thickness=D_HWP, fast_axis_angle=math.radians(22.5))
    j0 = plate.derive_dynamics(vals, NOMINAL_ENVIRONMENT, LAM_B).matrix
    j1 = plate.derive_dynamics(
        vals, EnvironmentSample.of({"hwp.angle_error": math.radians(1.0)}), LAM_B
    ).matrix
    assert float(np.max(np.abs(j1 - j0))) > 1e-3
    shifted = params(thickness=D_HWP, fast_axis_angle=math.radians(23.5))
    j2 = plate.derive_dynamics(shifted, NOMINAL_ENVIRONMENT, LAM_B).matrix
    np.testing.assert_allclose(j1, j2, atol=1e-12)
    # L0 仍是理想元件 / L0 stays ideal
    l0 = HalfWavePlate("hwp", "L0", {"material": "alpha_quartz"})
    a = l0.derive_dynamics(vals, NOMINAL_ENVIRONMENT, LAM_B).matrix
    b = l0.derive_dynamics(vals, EnvironmentSample.of({"hwp.angle_error": 0.1}), LAM_B).matrix
    np.testing.assert_allclose(a, b, atol=0)


def test_spec_qhdl_005_layer_precedence_set() -> None:
    assert {"calibration", "experiment", "runtime"} == MEASURED_LAYERS
    for layer in ("design", "fabrication_sampled", "instance_measured"):
        assert not overrides_model(params(layer, x=1.0)["x"])


@pytest.mark.parametrize("layer", ["calibration", "experiment", "runtime"])
def test_spec_qhdl_005_coupler_uses_experiment_layer(layer: str) -> None:
    vals = merge(params(gap=300e-9, length=L_C, excess_loss=0.1), params(layer, coupling_angle=0.7))
    s = DirectionalCoupler("dc", "L1").derive_dynamics(vals, NOMINAL_ENVIRONMENT, LAM).matrix
    np.testing.assert_allclose(s, coupler_matrix(0.7, 10 ** (-0.1 / 20)), atol=1e-15)


@pytest.mark.parametrize("layer", ["calibration", "experiment", "runtime"])
def test_spec_qhdl_005_waveplate_uses_experiment_layer(layer: str) -> None:
    plate = HalfWavePlate("hwp", "L1", {"material": "alpha_quartz"})
    vals = merge(
        params(thickness=D_HWP, fast_axis_angle=0.0, design_wavelength=LAM_B),
        params(layer, retardance=3.0),
    )
    assert plate.retardance(vals, NOMINAL_ENVIRONMENT, LAM_B) == pytest.approx(3.0, abs=1e-12)
