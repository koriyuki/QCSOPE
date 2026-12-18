"""SPEC-ENV-011（DEF-PHYS-010）：光纖連線有損耗，且群延遲在每個精度層級都存在（spec §6.1、§7）。

SPEC-ENV-011 (DEF-PHYS-010, spec §6.1, §7): fiber connections are lossy (intrinsic Rayleigh
scattering of fused silica, α = A/λ⁴) and carry the group delay n_g L / c at every fidelity level.
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from qcsope.engines.t0.network import NetworkBuilder
from qcsope.hardware import load_device
from qcsope.physics.base import C_LIGHT
from qcsope.physics.materials import get_material

pytestmark = pytest.mark.platform_p1

DEVICE = Path(__file__).resolve().parents[2] / "devices/photonic/p1_single_qubit.qhdl.yaml"
LAM = 925e-9


def test_spec_env_011_silica_rayleigh_loss_scales_as_lambda_minus_4() -> None:
    silica = get_material("SiO2")
    a1, a2 = silica.rayleigh_attenuation(925e-9), silica.rayleigh_attenuation(1550e-9)
    assert math.isclose(a1 / a2, (1550 / 925) ** 4, rel_tol=1e-12)
    # 1550 nm 約 0.14 dB/km（A = 0.8 dB/km·µm⁴）/ about 0.14 dB/km at 1550 nm
    assert math.isclose(a2 * 1e3 * 10 / math.log(10), 0.8 / 1.55**4, rel_tol=1e-12)


@pytest.mark.parametrize("preset", ["ideal", "literature_2026"])
def test_spec_env_011_fiber_connection_loss_and_delay(preset: str) -> None:
    rd = load_device(DEVICE, preset=preset).realize(0)
    nb = NetworkBuilder(rd, wavelength_m=LAM)
    length = 2000.0
    amp, delay = nb._medium_factor("qd0", length, "fiber")
    ng = get_material("SiO2").group_index(LAM)
    assert math.isclose(delay, ng * length / C_LIGHT, rel_tol=1e-12)
    if rd.device.components["qd0"].fidelity == "L0":
        assert amp == 1.0
    else:
        eta = math.exp(-get_material("SiO2").rayleigh_attenuation(LAM) * length)
        assert math.isclose(abs(amp) ** 2, eta, rel_tol=1e-12)
        assert eta < 0.999
