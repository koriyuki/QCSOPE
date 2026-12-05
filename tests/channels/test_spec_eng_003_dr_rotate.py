"""SPEC-ENG-003（spec §9.3、§9.4）：``dr_rotate(θ, φ)`` 靜態 MZI 旋轉的 Instrument(1→1)。

SPEC-ENG-003 (spec §9.3, §9.4): the Instrument(1→1) of the static-MZI rotation ``dr_rotate(θ, φ)``.
MUST tests: L0 matches the ideal reference < 1e-10; CP-TNI per outcome and TP sum; Born
probabilities match T0; erasure = 1 − η; cache hits are bit-identical.
"""

from __future__ import annotations

import math
from functools import cache
from pathlib import Path

import numpy as np
import pytest

from qcsope.channels import ROTATION_OUTCOMES, extract_rotation
from qcsope.engines.t0.network import NetworkBuilder, PortMode
from qcsope.experiment.presets import device_path
from qcsope.hardware import RealizedDevice, RuntimeState, load_device
from qcsope.physics.environment import NOMINAL_ENVIRONMENT
from qcsope.physics.models import build_component
from qcsope.validation.ideal import ideal_mzi_unitary

RAILS = (("mzi_q0.in0", ""), ("mzi_q0.in1", ""))
OUTS = ("mzi_q0.out0", "mzi_q0.out1")


@cache
def _rd(preset: str) -> RealizedDevice:
    return load_device(device_path("p1_single_qubit"), preset=preset).realize(seed=1)


def _runtime(rd: RealizedDevice, phi_int: float, phi_ext: float) -> RuntimeState:
    rt = rd.device.runtime_state()
    rt.set("mzi_q0.internal_phase.target", phi_int, 0.0)
    rt.set("mzi_q0.external_phase.target", phi_ext, 0.0)
    return rt


def _global_phase_distance(a: np.ndarray, b: np.ndarray) -> float:
    """min_α ‖a − e^{iα} b‖_max / distance up to a global phase."""
    inner = np.vdot(b, a)
    phase = inner / abs(inner) if abs(inner) > 0 else 1.0
    return float(np.max(np.abs(a - phase * b)))


@pytest.mark.parametrize(
    ("phi_int", "phi_ext"), [(0.0, 0.0), (0.7, 0.3), (math.pi / 2, -1.1), (math.pi, 2.0)]
)
def test_spec_eng_003_l0_matches_ideal_mzi(phi_int: float, phi_ext: float) -> None:
    rd = _rd("ideal")
    instr = extract_rotation(rd, RAILS, OUTS, _runtime(rd, phi_int, phi_ext))
    assert instr.name == "dr_rotate"
    assert (instr.n_qubits_in, instr.n_qubits_out) == (1, 1)
    assert tuple(instr.outcomes) == ROTATION_OUTCOMES
    (k_ok,) = instr.outcomes["ok"]
    assert _global_phase_distance(k_ok, ideal_mzi_unitary(phi_int, phi_ext)) < 1e-10
    assert instr.outcomes["erased"] == ()
    assert instr.erasure_outcomes == frozenset({"erased"})


def test_spec_eng_003_cp_tni_tp_and_born_probabilities() -> None:
    rd = _rd("literature_2026")
    rt = _runtime(rd, 0.7, 0.3)
    instr = extract_rotation(rd, RAILS, OUTS, rt)
    assert instr.tp_error() < 1e-9
    assert all(instr.max_effect_eigenvalue(m) <= 1 + 1e-9 for m in instr.outcomes)
    # T0 直接計算：留在輸出軌的機率 / T0 directly: probability of staying in the output rails
    net = NetworkBuilder(rd, rt).network([PortMode(p, pol) for p, pol in RAILS], None, open_outputs=OUTS)
    rows = [i for i, lab in enumerate(net.modes_out) if lab.split(":", 1)[0] in OUTS]
    for name, psi in (
        ("0", np.array([1, 0])),
        ("1", np.array([0, 1])),
        ("+", np.array([1, 1]) / math.sqrt(2)),
        ("+i", np.array([1, 1j]) / math.sqrt(2)),
    ):
        amp = net.S @ psi.astype(np.complex128)
        p_ok = float(np.sum(np.abs(amp[rows]) ** 2))
        rho = np.outer(psi, psi.conj()).astype(np.complex128)
        assert instr.probability("ok", rho) == pytest.approx(p_ok, abs=1e-9)
        assert instr.probability("erased", rho) == pytest.approx(1 - p_ok, abs=1e-9)
        assert instr.probabilities_by_input[name]["ok"] == pytest.approx(p_ok, abs=1e-12)
    # 實際裝置有損耗 → erasure > 0 / the realistic device is lossy
    assert instr.probabilities_by_input["0"]["erased"] > 1e-4
    assert "erased" in instr.erasure_outcomes


def test_spec_eng_003_erasure_is_one_minus_eta() -> None:
    """輸入從波導軌開始：|k⟩ 的 erasure = 1 − η_rail_k · η_MZI，η 由各元件自己的轉移矩陣得到
    （MZI 的兩個奇異值相同，損耗平衡）。
    Starting at the rail waveguides: erasure of |k⟩ = 1 − η_rail_k · η_MZI, each η from the
    component's own transfer (the MZI's singular values are equal: balanced loss)."""
    rd = _rd("literature_2026")
    instr = extract_rotation(rd, (("rail0.in", ""), ("rail1.in", "")), OUTS, rd.device.runtime_state())
    eta = {}
    for cid in ("rail0", "rail1", "mzi_q0"):
        m = build_component(rd, cid)
        sv = np.linalg.svd(m.derive_dynamics(m.parameters(), NOMINAL_ENVIRONMENT, 925e-9).matrix)[1] ** 2
        assert np.ptp(sv) < 1e-12
        eta[cid] = float(sv[0])
    assert eta["rail0"] < 0.99
    for k in (0, 1):
        expected = 1 - eta[f"rail{k}"] * eta["mzi_q0"]
        assert instr.probabilities_by_input[str(k)]["erased"] == pytest.approx(expected, abs=1e-12)


def test_spec_eng_003_cache_hit_is_bit_identical(tmp_path: Path) -> None:
    rd = _rd("literature_2026")
    rt = _runtime(rd, 1.2, 0.5)
    first = extract_rotation(rd, RAILS, OUTS, rt, cache_dir=tmp_path)
    hit = extract_rotation(rd, RAILS, OUTS, rt, cache_dir=tmp_path)
    assert hit.instrument_hash() == first.instrument_hash()
    assert len(list(tmp_path.iterdir())) == 1
    other = extract_rotation(rd, RAILS, OUTS, _runtime(rd, 1.3, 0.5), cache_dir=tmp_path)
    assert other.instrument_hash() != first.instrument_hash()
    assert hit.params == first.params
    assert hit.approximations == first.approximations
