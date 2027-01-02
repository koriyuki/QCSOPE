"""AC-02.3 與 §7.9：無損么正、有損收縮、Sz.-Nagy 擴張、存活機率。
Lossless unitarity, lossy contraction, Sz.-Nagy dilation and single-photon survival."""

from __future__ import annotations

import numpy as np
import pytest
from phys_helpers import LAM, catalogue, params

from qcsope.errors import PhysicsError
from qcsope.hardware.registry import get_spec
from qcsope.hardware.s_parameters import OpticalPorts, SParameterTable
from qcsope.physics import (
    MODEL_REGISTRY,
    NOMINAL_ENVIRONMENT,
    ModeTransfer,
    dilate,
    max_singular_value,
    survival_probabilities,
    unitarity_error,
)
from qcsope.physics.base import C_LIGHT
from qcsope.physics.components.file_parts import PartFiles, PhotonicSubcircuit

CASES = catalogue()
NON_LINEAR_OPTICAL = {"qd_single_photon_source", "spdc_source", "pulsed_laser", "snspd", "spad"}
IDS = [f"{t}-{f}" for t, f, *_ in CASES]


def _lossy_file() -> SParameterTable:
    """有損但被動的四埠檔案，與波長無關 / a lossy but passive four-port file, independent of the wavelength."""
    forward = np.array([[0.68, 0.66j], [0.64j, 0.7]]) @ np.diag([0.98, 0.9 * np.exp(0.3j)])
    s = np.zeros((3, 4, 4), dtype=complex)
    s[:, 2:, :2], s[:, :2, 2:] = forward, forward.T
    f = C_LIGHT / LAM + np.array([-1e12, 0.0, 1e12])
    return SParameterTable.build("t.s4p", "", "exp(-iwt)", ("in0", "in1", "out0", "out1"), f, s)


def _action(
    type_name: str, fidelity: str, settings: dict[str, str], values: dict[str, float]
) -> ModeTransfer:
    comp = MODEL_REGISTRY[type_name]("c0", fidelity, settings)
    if isinstance(comp, PhotonicSubcircuit):
        comp.files = PartFiles("c0", {"": _lossy_file()}, OpticalPorts(("in0", "in1"), ("out0", "out1")))
    act = comp.derive_dynamics(params(**values), NOMINAL_ENVIRONMENT, LAM)
    assert isinstance(act, ModeTransfer)
    return act


def test_ac_02_3_catalogue_covers_every_model_and_level() -> None:
    covered = {(t, f) for t, f, *_ in CASES}
    for name, cls in MODEL_REGISTRY.items():
        if name in NON_LINEAR_OPTICAL:
            continue  # 光源、雷射時脈與探測器不是 ModeTransfer / sources, the laser clock and detectors are not ModeTransfers
        spec = get_spec(name)
        if spec is not None and spec.architecture != "photonic":
            continue  # CP15 plugin 的物質系統模型回傳 Hamiltonian / plug-in matter models return Hamiltonians
        for f in cls.fidelity_levels:
            assert (name, f) in covered, f"{name} {f} 未測 / not covered"


@pytest.mark.parametrize(("type_name", "fidelity", "settings", "lossless", "lossy"), CASES, ids=IDS)
def test_ac_02_3_lossless_is_unitary(
    type_name: str,
    fidelity: str,
    settings: dict[str, str],
    lossless: dict[str, float],
    lossy: dict[str, float],
) -> None:
    """無損 S（或偏振 PBS 的等距映射）滿足 ‖S†S − I‖ < 1e-12 / lossless S is unitary (isometric)."""
    s = _action(type_name, fidelity, settings, lossless).matrix
    assert unitarity_error(s) < 1e-12


@pytest.mark.parametrize(("type_name", "fidelity", "settings", "lossless", "lossy"), CASES, ids=IDS)
def test_ac_02_3_lossy_is_contraction_and_dilates(
    type_name: str,
    fidelity: str,
    settings: dict[str, str],
    lossless: dict[str, float],
    lossy: dict[str, float],
) -> None:
    """σ_max ≤ 1，擴張 U 么正 < 1e-12，存活機率 = ‖S e_i‖² ≤ 1。
    σ_max ≤ 1, the dilation is unitary to 1e-12, survival = ‖S e_i‖² ≤ 1."""
    s = _action(type_name, fidelity, settings, lossy).matrix
    assert max_singular_value(s) <= 1.0 + 1e-12
    u = dilate(s)
    assert unitarity_error(u) < 1e-12
    m_out, m_in = s.shape
    np.testing.assert_allclose(u[:m_out, :m_in], s, atol=1e-15)
    surv = survival_probabilities(s)
    for i in range(m_in):
        assert surv[i] == pytest.approx(float(np.linalg.norm(s[:, i]) ** 2), abs=1e-15)
        assert surv[i] <= 1.0 + 1e-12


def test_ac_02_3_loss_values_are_physical() -> None:
    """波導 α = 23 /m（≈1 dB/cm）× 1 mm → η = e^{−0.023}；耦合器 0.2 dB → 10^{−0.02}。"""
    wg = next(c for c in CASES if c[0] == "waveguide" and c[1] == "L2")
    s = _action(wg[0], wg[1], wg[2], wg[4]).matrix
    assert survival_probabilities(s)[0] == pytest.approx(np.exp(-0.023), rel=1e-12)
    dc = next(c for c in CASES if c[0] == "directional_coupler" and c[1] == "L1")
    s = _action(dc[0], dc[1], dc[2], dc[4]).matrix
    np.testing.assert_allclose(survival_probabilities(s), 10 ** (-0.02), rtol=1e-12)


def test_ac_02_3_dilation_structure_and_trace_out() -> None:
    """U 的環境區塊符合 Sz.-Nagy 形式；單光子在系統＋環境的總機率為 1。
    The environment blocks match the Sz.-Nagy form; total single-photon probability is 1."""
    rng = np.random.default_rng(7)
    a = rng.normal(size=(3, 3)) + 1j * rng.normal(size=(3, 3))
    s = 0.9 * a / np.linalg.norm(a, 2)
    u = dilate(s)
    assert unitarity_error(u) < 1e-12
    np.testing.assert_allclose(u[3:, 3:], -s.conj().T, atol=1e-15)
    for i in range(3):
        col = u[:, i]
        assert float(np.sum(np.abs(col) ** 2)) == pytest.approx(1.0, abs=1e-12)
        assert float(np.sum(np.abs(col[:3]) ** 2)) == pytest.approx(survival_probabilities(s)[i], abs=1e-12)


def test_ac_02_3_dilation_of_non_square_and_boundary() -> None:
    s = np.array([[0.6], [0.0], [0.8j]])  # 1 → 3 等距映射 / isometry
    u = dilate(s)
    assert u.shape == (6, 6)
    assert unitarity_error(u) < 1e-12
    assert unitarity_error(dilate(np.eye(2))) < 1e-12  # σ_max = 1 邊界 / boundary


def test_ac_02_3_non_contraction_rejected() -> None:
    with pytest.raises(PhysicsError) as exc:
        dilate(np.array([[1.01]]))
    assert exc.value.code == "PHYS-E004"


def test_ac_02_3_mode_transfer_shape_checked() -> None:
    with pytest.raises(PhysicsError):
        ModeTransfer(np.eye(2, dtype=complex), ("a",), ("b", "c"), LAM, (0.0,), "x", "L1", ())
