"""AC-02.1：Sellmeier 數值與群折射率（spec §7.1）/ Sellmeier values and group index."""

from __future__ import annotations

import math

import pytest

from qcsope.errors import PhysicsError
from qcsope.physics.materials import air_index, get_material, group_index, material_names, refractive_index


def test_ac_02_1_sio2_at_1550() -> None:
    """Malitson 1965：n(1550 nm) = 1.4440 ± 0.0002."""
    assert refractive_index("SiO2", 1550e-9) == pytest.approx(1.4440, abs=2e-4)


def test_ac_02_1_sio2_group_index_exceeds_phase_index() -> None:
    n = refractive_index("SiO2", 1550e-9)
    ng = group_index("SiO2", 1550e-9)
    assert ng > n
    assert ng == pytest.approx(1.4626, abs=5e-4)  # 文獻值 / literature value


@pytest.mark.parametrize(
    ("name", "axis", "lam", "expected", "tol"),
    [
        ("SiO2", None, 633e-9, 1.4570, 2e-4),  # Malitson
        ("alpha_quartz", "o", 633e-9, 1.5426, 3e-4),  # Ghosh 1999
        ("alpha_quartz", "e", 633e-9, 1.5517, 3e-4),
        ("calcite", "o", 633e-9, 1.6557, 5e-4),
        ("calcite", "e", 633e-9, 1.4852, 5e-4),
        ("Si3N4", None, 1550e-9, 1.9963, 5e-4),  # Luke 2015
    ],
)
def test_ac_02_1_reference_values(
    name: str, axis: str | None, lam: float, expected: float, tol: float
) -> None:
    assert get_material(name).n(lam, None, axis) == pytest.approx(expected, abs=tol)


@pytest.mark.parametrize("name", material_names())
def test_ac_02_1_normal_dispersion_and_ng(name: str) -> None:
    """透明區內 dn/dλ < 0 且 n_g > n / normal dispersion in the transparent window."""
    mat = get_material(name)
    for ax_name in mat.axes:
        axis = mat.axes[ax_name]
        lo, hi = axis.range_m
        lam = math.sqrt(max(lo, 500e-9) * min(hi, 1600e-9))
        assert mat.dn_dlambda(lam, ax_name) < 0
        assert mat.group_index(lam, None, ax_name) > mat.n(lam, None, ax_name)


def test_ac_02_1_thermo_optic_and_range() -> None:
    sio2 = get_material("SiO2")
    t0 = 293.15
    dn = sio2.n(1550e-9, t0 + 10.0) - sio2.n(1550e-9, t0)
    assert dn == pytest.approx(10.0 * sio2.dn_dT(), rel=1e-9)
    assert sio2.in_range(1550e-9)
    assert not sio2.in_range(10e-6)


def test_ac_02_1_birefringence_signs() -> None:
    """石英為正單軸、方解石為負單軸 / quartz positive, calcite negative uniaxial."""
    q, c = get_material("alpha_quartz"), get_material("calcite")
    assert q.n(810e-9, None, "e") > q.n(810e-9, None, "o")
    assert c.n(810e-9, None, "e") < c.n(810e-9, None, "o")


def test_ac_02_1_air_index_ciddor() -> None:
    """Ciddor 1996 標準乾空氣 / standard dry air."""
    assert air_index(633e-9) == pytest.approx(1.0002765, abs=2e-7)
    # 壓力上升 → 折射率上升 / higher pressure → higher index
    assert air_index(633e-9, pressure_pa=110_000.0) > air_index(633e-9)


def test_ac_02_1_unknown_material() -> None:
    with pytest.raises(PhysicsError) as exc:
        get_material("unobtainium")
    assert exc.value.code == "PHYS-E002"


def test_ac_02_1_missing_axis() -> None:
    with pytest.raises(PhysicsError):
        get_material("alpha_quartz").n(810e-9, None, None)
