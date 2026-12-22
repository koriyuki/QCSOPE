"""AC-03.4（測試 A 全表，端到端）：改變波片角度 20°/25°、厚度、折射率、加熱功率，結果依模型改變。

AC-03.4 (full Test A table, end to end): wave-plate angle 20°/25°, thickness, index and heater
power change the run result exactly as the physics model predicts. Every value goes through the
compiler's PIR, the network assembly, the Fock engine and the detector model.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from cp3_helpers import accepted_p1, backend, h_circuit

from qcsope.backends import ExecutionSettings, VirtualBackend
from qcsope.backends.executor import pir_runtime
from qcsope.compiler import CompiledProgram
from qcsope.hardware import ResolvedParam
from qcsope.physics import ModeTransfer, build_component, component_params
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.materials import get_material

QUARTZ = get_material("alpha_quartz")
LAM_B = 810e-9


# ------------------------------------------------------------------------------ B1 wave plates
def _jones(theta: float, gamma: float) -> np.ndarray:
    """獨立寫出的延遲片 Jones 矩陣 / independently written retarder Jones matrix."""
    c, s = math.cos(gamma / 2), math.sin(gamma / 2)
    return np.array(
        [
            [c - 1j * s * math.cos(2 * theta), -1j * s * math.sin(2 * theta)],
            [-1j * s * math.sin(2 * theta), c + 1j * s * math.cos(2 * theta)],
        ]
    )


def _gamma(d: float, dn: float | None = None) -> float:
    dn = dn if dn is not None else QUARTZ.n(LAM_B, None, "e") - QUARTZ.n(LAM_B, None, "o")
    return 2 * math.pi * abs(dn) * d / LAM_B


def _b1() -> tuple[VirtualBackend, CompiledProgram]:
    """理想 B1，只有波片用 L1 物理（其他元件 L0，使解析式可直接比較）。
    Ideal B1 with only the plates at L1 physics, so the analytic Jones result applies directly."""
    b = backend("b1", "ideal", seed=2, overrides={"hwp0.fidelity": "L1", "qwp0.fidelity": "L1"})
    return b, b.compile(h_circuit())


def _analytic_p1(
    b: VirtualBackend, hwp_deg: float, qwp_deg: float, d_h: float | None = None, dn: float | None = None
) -> float:
    d_hwp = d_h if d_h is not None else b.realized.resolve("hwp0.thickness").value_si
    d_qwp = b.realized.resolve("qwp0.thickness").value_si
    j = _jones(math.radians(qwp_deg), _gamma(d_qwp)) @ _jones(math.radians(hwp_deg), _gamma(d_hwp, dn))
    out = j @ np.array([1.0, 0.0])
    return float(abs(out[1]) ** 2)


@pytest.mark.platform_b1
@pytest.mark.parametrize("hwp_deg", [0.0, 10.0, 20.0, 22.5, 25.0, 45.0])
def test_ac_03_4_hwp_angle_end_to_end(hwp_deg: float) -> None:
    """HWP 角度經 PIR 設定，結果與解析 Jones 一致（< 1e-12）/ HWP angle via the PIR matches Jones."""
    b, prog = _b1()
    p = prog.with_setting("hwp0", "fast_axis_angle", math.radians(hwp_deg)).with_setting(
        "qwp0", "fast_axis_angle", 0.0
    )
    # 解析 Jones 是中心波長的單色計算，所以比對單色光路（spectral_bins=0）/ the analytic Jones result is
    # monochromatic at the centre wavelength, so compare the monochromatic network
    got = accepted_p1(b.exact(p, settings=ExecutionSettings(spectral_bins=0)))
    assert got == pytest.approx(_analytic_p1(b, hwp_deg, 0.0), abs=1e-12)
    # 預設（自動光譜）另含波片延遲在光源頻寬內的色散，只差極小量 / the default (automatic spectral
    # mode) adds the retardance dispersion across the source band, a tiny correction
    assert accepted_p1(b.exact(p)) == pytest.approx(got, abs=1e-6)


@pytest.mark.platform_b1
def test_ac_03_4_hwp_22_5_is_near_plus_and_20_25_deviate() -> None:
    b, prog = _b1()

    def p1(deg: float) -> float:
        q = prog.with_setting("hwp0", "fast_axis_angle", math.radians(deg)).with_setting(
            "qwp0", "fast_axis_angle", 0.0
        )
        return accepted_p1(b.exact(q))

    assert p1(22.5) == pytest.approx(0.5, abs=5e-3)
    assert p1(20.0) < p1(22.5) - 0.02
    assert p1(25.0) > p1(22.5) + 0.02


@pytest.mark.platform_b1
def test_ac_03_4_thickness_and_index_change_result() -> None:
    """厚度與雙折射（折射率差）的改變依模型改變結果 / thickness and index changes per the model."""
    b, prog = _b1()
    p = prog.with_setting("hwp0", "fast_axis_angle", math.radians(22.5)).with_setting(
        "qwp0", "fast_axis_angle", 0.0
    )
    ref = accepted_p1(b.exact(p))
    d = b.realized.resolve("hwp0.thickness").value_si
    thick = accepted_p1(b.exact(p, ExecutionSettings(overrides={"hwp0": {"thickness": 1.05 * d}})))
    dn_alt = 0.0095
    index = accepted_p1(b.exact(p, ExecutionSettings(overrides={"hwp0": {"birefringence": dn_alt}})))
    assert abs(thick - ref) > 1e-4
    assert abs(index - ref) > 1e-4
    assert thick == pytest.approx(_analytic_p1(b, 22.5, 0.0, d_h=1.05 * d), abs=1e-12)
    assert index == pytest.approx(_analytic_p1(b, 22.5, 0.0, dn=dn_alt), abs=1e-12)


@pytest.mark.platform_b1
def test_ac_03_4_literature_angle_changes_result() -> None:
    """完整 L2 裝置：20° 與 25° 的結果明顯不同 / full L2 device: 20° and 25° clearly differ."""
    b = backend("b1", seed=2)
    prog = b.compile(h_circuit())
    res = {}
    for deg in (20.0, 25.0):
        q = prog.with_setting("hwp0", "fast_axis_angle", math.radians(deg)).with_setting(
            "qwp0", "fast_axis_angle", 0.0
        )
        res[deg] = accepted_p1(b.exact(q))
    assert res[25.0] - res[20.0] > 0.1


# ------------------------------------------------------------------------------ P1 heater power
def _p1_backend() -> tuple[VirtualBackend, CompiledProgram]:
    """理想 P1，只有 MZI 用 L1 物理 / ideal P1 with only the MZI at L1 physics."""
    b = backend("p1", "ideal", seed=2, overrides={"mzi_q0.fidelity": "L1"})
    return b, b.compile(h_circuit())


def _model_p1(b: VirtualBackend, prog: CompiledProgram, overrides: dict[str, float] | None = None) -> float:
    """直接由 MZI 元件模型算出 |S10|²/(|S00|² + |S10|²) / straight from the MZI component model."""
    rd = b.realized
    rt = pir_runtime(rd, prog.physical_ir)
    p = dict(component_params(rd, "mzi_q0", rt))
    for k, v in (overrides or {}).items():
        p[k] = ResolvedParam(f"mzi_q0.{k}", v, None, "runtime", "test")
    env = EnvironmentModel.from_device(rd).nominal()
    act = build_component(rd, "mzi_q0").derive_dynamics(
        p, env, float(prog.physical_ir.metadata["wavelength_m"])
    )
    assert isinstance(act, ModeTransfer)
    s00, s10 = abs(act.matrix[0, 0]) ** 2, abs(act.matrix[1, 0]) ** 2
    return float(s10 / (s00 + s10))


@pytest.mark.platform_p1
def test_ac_03_4_heater_power_sweep_end_to_end() -> None:
    """加熱功率掃描經 PIR → 條紋，與元件模型一致（< 1e-12）且涵蓋接近 0 與 1。
    A heater sweep through the PIR gives fringes matching the component model."""
    b, prog = _p1_backend()
    values = []
    for power in np.linspace(0.0, 0.06, 13):
        q = prog.with_setting("mzi_q0", "internal_phase.power", float(power))
        got = accepted_p1(b.exact(q))
        assert got == pytest.approx(_model_p1(b, q), abs=1e-12)
        values.append(got)
    assert max(values) > 0.95
    assert min(values) < 0.05


@pytest.mark.platform_p1
def test_ac_03_4_dn_dt_and_resistance_change_result() -> None:
    """改變 dn/dT 或熱阻使結果依模型改變 / dn/dT or thermal resistance changes the result per the model."""
    b, prog = _p1_backend()
    ref = accepted_p1(b.exact(prog))
    for key, value in (
        ("control.internal_phase.dn_dT", 2.0e-5),
        ("control.internal_phase.thermal_resistance", 1.5e4),
    ):
        got = accepted_p1(b.exact(prog, ExecutionSettings(overrides={"mzi_q0": {key: value}})))
        assert abs(got - ref) > 1e-3, key
        assert got == pytest.approx(_model_p1(b, prog, {key: value}), abs=1e-12)
