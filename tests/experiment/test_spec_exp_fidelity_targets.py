"""SPEC-EXP-002 / SPEC-EXP-003 / EDR-2026-001 §010.7：§18 注入依元件的精度層級作用在該模型真正使用的參數。

SPEC-EXP-002 / SPEC-EXP-003 / EDR-2026-001 §010.7: §18 injections reach the parameter the component's
fidelity-level model really uses; a level whose model lacks the effect raises EXP-E001 instead of
silently doing nothing.
"""

from __future__ import annotations

import math
from functools import cache

import pytest

from qcsope.backends import VirtualBackend
from qcsope.experiment import Experiment, ExperimentError
from qcsope.experiment.core.effects import (
    EFFECTS,
    PULSE_FWHM_RANGE_S,
    REFERENCE_LAYER,
    _decoder_model,
    _group_delay,
    _wavelength,
)
from qcsope.experiment.presets import device_path
from qcsope.hardware import RealizedDevice, load_device
from qcsope.physics.base import ModeTransfer
from qcsope.physics.electronics import device_feedforward
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.models import build_component, component_params
from qcsope.physics.sources.qd import DEFAULT_PULSE_FWHM_S, QuantumDotSource


@cache
def _backend(name: str, **levels: str) -> VirtualBackend:
    ov = {f"{cid}.fidelity": lv for cid, lv in levels.items()}
    return VirtualBackend(load_device(device_path(name), preset="literature_2026", overrides=ov), seed=0)


def _env(rd: RealizedDevice):  # type: ignore[no-untyped-def]
    return EnvironmentModel.from_device(rd).nominal()


def _qd_g2(rd: RealizedDevice, cid: str) -> float:
    model = build_component(rd, cid)
    assert isinstance(model, QuantumDotSource)
    return model.intrinsic_g2(component_params(rd, cid), _env(rd))


def _paths(exp: Experiment) -> set[str]:
    return {c.path for c in exp.changes()}


# -- source_g2 (SPEC-EXP-002) ---------------------------------------------------------------------------
def test_spec_exp_002_source_g2_l2_sets_pulse_width() -> None:
    """L2 量子點：g2 經脈寬注入，主方程式的 g2 等於要求值 / L2 QD: g2 is reached through the pulse width."""
    b = _backend("p1_single_qubit", qd0="L2")
    g0 = _qd_g2(b.realized, "qd0")
    exp = Experiment(b).inject("qd0", "source_g2", 2.0 * g0, mode="set")
    rd = exp.realized()
    assert _paths(exp) == {"qd0.excitation.pulse_fwhm"}
    assert _qd_g2(rd, "qd0") == pytest.approx(2.0 * g0, rel=1e-6)
    # 較大的 g2 需要較長的脈衝 / a larger g2 needs a longer pulse
    (ch,) = exp.changes()
    before = DEFAULT_PULSE_FWHM_S if ch.before is None else ch.before  # QHDL 未給 = 預設 / default
    assert ch.after > before
    # 實際光子性質（含雷射洩漏）也隨之改變 / the photon properties used by the engines change too
    m0, m1 = build_component(b.realized, "qd0"), build_component(rd, "qd0")
    assert isinstance(m0, QuantumDotSource)
    assert isinstance(m1, QuantumDotSource)
    p0 = m0.properties(component_params(b.realized, "qd0"), _env(b.realized)).g2
    p1 = m1.properties(component_params(rd, "qd0"), _env(rd)).g2
    assert p1 - p0 == pytest.approx(g0, rel=1e-6)


def test_spec_exp_002_source_g2_l2_add_and_scale_act_on_g2() -> None:
    b = _backend("p1_single_qubit", qd0="L2")
    g0 = _qd_g2(b.realized, "qd0")
    rd = Experiment(b).inject("qd0", "source_g2", 1.5, mode="scale").realized()
    assert _qd_g2(rd, "qd0") == pytest.approx(1.5 * g0, rel=1e-6)
    rd = Experiment(b).inject("qd0", "source_g2", 0.01, mode="add").realized()
    assert _qd_g2(rd, "qd0") == pytest.approx(g0 + 0.01, rel=1e-6)


def test_spec_exp_002_source_g2_l2_out_of_range_errors() -> None:
    """超出 L2 適用脈寬範圍能達到的 g2 時拋出 EXP-E003 / unreachable g2 → EXP-E003."""
    b = _backend("p1_single_qubit", qd0="L2")
    with pytest.raises(ExperimentError) as e:
        Experiment(b).inject("qd0", "source_g2", 0.9, mode="set").realized()
    assert e.value.code == "EXP-E003"
    assert f"{PULSE_FWHM_RANGE_S[1] * 1e12:g} ps" in str(e.value)


def test_spec_exp_002_source_g2_l1_sets_reexcitation() -> None:
    b = _backend("p1_single_qubit", qd0="L1")
    exp = Experiment(b).inject("qd0", "source_g2", 0.05, mode="set")
    assert _paths(exp) == {"qd0.reexcitation_coefficient"}
    assert _qd_g2(exp.realized(), "qd0") == pytest.approx(0.05, rel=1e-12)


def test_spec_exp_002_source_g2_l0_is_not_silent() -> None:
    """L0 完美單光子沒有 g2：注入拋出 EXP-E001 而非靜默無效 / L0 has no g2: EXP-E001."""
    b = _backend("p1_single_qubit", qd0="L0")
    with pytest.raises(ExperimentError) as e:
        Experiment(b).inject("qd0", "source_g2", 0.05, mode="set")
    assert e.value.code == "EXP-E001"
    assert "L0" in str(e.value)


# -- phase_drift ---------------------------------------------------------------------------------------
def test_edr_phase_drift_is_a_phase_reaching_the_mzi() -> None:
    """Δφ 以等效 ΔT 注入，L2 MZI 的內部相位確實改變 Δφ / Δφ via ΔT shifts the L2 MZI internal phase."""
    assert EFFECTS["phase_drift"].dimension == "angle"
    b = _backend("p1_small")
    exp = Experiment(b).inject("mzi_q0", "phase_drift", 0.1, "rad")
    rd = exp.realized()
    assert _paths(exp) == {"mzi_q0.temperature"}
    lam = _wavelength(b.realized)
    phases = []
    for r in (b.realized, rd):
        m = build_component(r, "mzi_q0")
        phases.append(m.phases(component_params(r, "mzi_q0"), _env(r), lam))  # type: ignore[attr-defined]
    assert phases[1][0] - phases[0][0] == pytest.approx(0.1, rel=1e-9)
    # 共模：外部相移器的溫升相同 / common mode: the external shifter sees the same rise
    assert phases[1][1] != pytest.approx(phases[0][1])


def test_edr_phase_drift_l1_is_not_silent() -> None:
    """L1 MZI 忽略 temperature_drift：注入拋出 EXP-E001 / L1 neglects temperature drift: EXP-E001."""
    b = _backend("p1_small", mzi_q0="L1")
    with pytest.raises(ExperimentError) as e:
        Experiment(b).inject("mzi_q0", "phase_drift", 0.1, "rad")
    assert e.value.code == "EXP-E001"
    assert "L2" in str(e.value)


# -- absorption ----------------------------------------------------------------------------------------
def _transmission(rd: RealizedDevice, cid: str) -> float:
    act = build_component(rd, cid).derive_dynamics(component_params(rd, cid), _env(rd), _wavelength(rd))
    assert isinstance(act, ModeTransfer)
    return float(abs(act.matrix[0, 0]) ** 2)


def test_edr_absorption_is_its_own_parameter() -> None:
    """吸收是獨立參數 ``absorption``，與 waveguide_loss 分開且相加 / absorption is separate from loss."""
    b = _backend("p1_single_qubit")
    exp = Experiment(b).inject("rail0", "absorption", 1.0, "dB/cm")
    rd = exp.realized()
    assert _paths(exp) == {"rail0.absorption"}
    alpha = rd.resolve("rail0.absorption").value_si
    length = rd.resolve("rail0.length").value_si
    ratio = _transmission(rd, "rail0") / _transmission(b.realized, "rail0")
    assert ratio == pytest.approx(math.exp(-alpha * length), rel=1e-12)
    # waveguide_loss 與 absorption 疊加 / the two add up
    both = (
        Experiment(b)
        .inject("rail0", "absorption", 1.0, "dB/cm")
        .inject("rail0", "waveguide_loss", 1.0, "dB/cm")
    )
    assert _transmission(both.realized(), "rail0") < _transmission(rd, "rail0")


# -- timing_offset (integrated chips) ------------------------------------------------------------------
def test_edr_timing_offset_on_a_chip_waveguide() -> None:
    b = _backend("p1_single_qubit")
    exp = Experiment(b).inject("rail0", "timing_offset", 2.0, "ps", mode="set")
    rd = exp.realized()
    assert _paths(exp) == {"rail0.length"}
    assert _group_delay(rd, "rail0") - _group_delay(b.realized, "rail0") == pytest.approx(2e-12, rel=1e-9)


# -- decoder_latency (SPEC-EXP-003) --------------------------------------------------------------------
def test_spec_exp_003_decoder_latency_sets_the_decoder_clock() -> None:
    b = _backend("p2_fbqc_small")
    m0 = _decoder_model(b.realized, "dec0")
    exp = Experiment(b).inject("dec0", "decoder_latency", 100.0, "ns")
    rd = exp.realized()
    assert _paths(exp) == {"dec0.clock_frequency"}
    m1 = _decoder_model(rd, "dec0")
    assert m1.t_fixed_s == m0.t_fixed_s
    assert m1.t_decode(*REFERENCE_LAYER) - m0.t_decode(*REFERENCE_LAYER) == pytest.approx(100e-9, rel=1e-9)
    assert m1.f_clk_hz < m0.f_clk_hz
    # 主機路線的 feed-forward 讀到新的時脈 / the host route reads the new clock
    assert device_feedforward(rd, "host").decoder_clock_hz == pytest.approx(m1.f_clk_hz)


def test_spec_exp_003_decoder_latency_below_fixed_errors() -> None:
    b = _backend("p2_fbqc_small")
    with pytest.raises(ExperimentError) as e:
        Experiment(b).inject("dec0", "decoder_latency", 0.5, "us", mode="set").realized()
    assert e.value.code == "EXP-E003"


def test_spec_exp_003_ideal_decoder_is_not_silent() -> None:
    """L0 解碼器瞬時：注入拋出 EXP-E001；``*`` 也不會靜默略過 / an L0 decoder raises, even under ``*``."""
    b = _backend("p2_fbqc_small", dec0="L0")
    for comp in ("dec0", "*"):
        with pytest.raises(ExperimentError) as e:
            Experiment(b).inject(comp, "decoder_latency", 100.0, "ns")
        assert e.value.code == "EXP-E001"
