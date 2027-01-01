"""§9.3 MUST：instrument 的 CP-TNI / TP、Born 機率 = T0 偵測機率、erasure = 1 − η、快取位元相同。

§9.3 MUST tests: CP-TNI per outcome and TP overall, Born probabilities equal T0's detection
probabilities, erasure = 1 − η, and bit-identical cache hits.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from cp3_helpers import backend, h_circuit

from qcsope.backends.executor import operating_wavelength, pir_runtime
from qcsope.compiler import compile_measurement
from qcsope.engines.t0.detection import click_pattern_distribution, detector_occupations
from qcsope.engines.t0.fock import FockEngine, MixedInput
from qcsope.engines.t0.network import NetworkBuilder, PortMode
from qcsope.physics.base import DetectorPOVM
from qcsope.physics.env_model import EnvironmentModel
from qcsope.results.decode import SHOT_CLASSES, classify_clicks

PLATFORMS = [
    pytest.param("p1", marks=pytest.mark.platform_p1),
    pytest.param("b1", marks=pytest.mark.platform_b1),
]


def _program(platform: str, b: object) -> object:
    if platform == "p1":
        return b.compile(h_circuit())  # type: ignore[attr-defined]
    return compile_measurement(b.realized, 1.1, 0.6)  # type: ignore[attr-defined]


@pytest.mark.parametrize("platform", PLATFORMS)
def test_instrument_is_cp_tni_and_tp(platform: str) -> None:
    b = backend(platform, seed=5)
    instr = b.extract_measurement(_program(platform, b))  # type: ignore[arg-type]
    for m in instr.outcomes:
        assert instr.max_effect_eigenvalue(m) <= 1.0 + 1e-9, m
        assert float(np.min(np.linalg.eigvalsh(instr.effect(m)))) >= -1e-12, m
    assert instr.tp_error() < 1e-9
    assert instr.erasure_outcomes == frozenset({"erased"})
    assert instr.provenance.device_hash == b.realized.hash()


def _direct_probabilities(b: object, prog: object, psi: np.ndarray) -> dict[str, float]:
    """T0 直接計算：光子以 ψ 進入量測模組 → 點擊樣式 → 解碼 / direct T0 computation."""
    rd = b.realized  # type: ignore[attr-defined]
    pir = prog.physical_ir  # type: ignore[attr-defined]
    layout = prog.layout  # type: ignore[attr-defined]
    env = EnvironmentModel.from_device(rd).nominal()
    nb = NetworkBuilder(rd, pir_runtime(rd, pir), env, operating_wavelength(rd, pir))
    net = nb.network([PortMode(p, pol) for p, pol in layout.rail_ports])
    occ = detector_occupations(
        net, [MixedInput(1.0, (psi.astype(np.complex128),))], FockEngine(2), layout.detectors
    )
    resp = [nb.action(d) for d in occ.detectors]
    assert all(isinstance(r, DetectorPOVM) for r in resp)
    windows = pir.windows()
    eff = np.array([r.efficiency for r in resp])  # type: ignore[union-attr]
    pd = np.array([r.dark_probability(windows[d][1]) for r, d in zip(resp, occ.detectors, strict=True)])  # type: ignore[union-attr]
    pats, pp = click_pattern_distribution(occ.occupations, occ.probabilities, eff, pd)
    dec = classify_clicks(pats, occ.detectors, [(0, layout.detectors)], (), 1)
    out = dict.fromkeys(("0", "1", "erased", "invalid"), 0.0)
    for i in range(len(pats)):
        c = int(dec.shot_class[i])
        out[str(int(dec.bits[i, 0])) if c == 0 else SHOT_CLASSES[c]] += float(pp[i])
    return out


@pytest.mark.parametrize("platform", PLATFORMS)
def test_instrument_born_probabilities_match_t0(platform: str) -> None:
    """隨機輸入態（不在萃取用的四個態中）的 Born 機率與 T0 直接計算相差 < 1e-9（含 erasure）。"""
    b = backend(platform, seed=5)
    prog = _program(platform, b)
    instr = b.extract_measurement(prog)  # type: ignore[arg-type]
    rng = np.random.default_rng(1)
    for _ in range(6):
        v = rng.normal(size=2) + 1j * rng.normal(size=2)
        psi = v / np.linalg.norm(v)
        rho = np.outer(psi, psi.conj())
        direct = _direct_probabilities(b, prog, psi)
        for m in instr.outcomes:
            assert instr.probability(m, rho) == pytest.approx(direct[m], abs=1e-9), m


@pytest.mark.platform_p1
@pytest.mark.parametrize("eta", [1.0, 0.8, 0.35])
def test_instrument_erasure_equals_one_minus_eta(eta: float) -> None:
    """與模式無關的損耗 η（探測器效率）：E_erased = (1 − η) I / mode-independent loss gives (1 − η) I."""
    ov = {
        "det_r0.fidelity": "L1",
        "det_r1.fidelity": "L1",
        "det_r0.design.system_efficiency": eta,
        "det_r1.design.system_efficiency": eta,
        "det_r0.design.dark_count_rate": {"value": 0, "unit": "Hz"},
        "det_r1.design.dark_count_rate": {"value": 0, "unit": "Hz"},
    }
    b = backend("p1", "ideal", overrides=ov)
    instr = b.extract_measurement(compile_measurement(b.realized, 0.9, 0.0))
    assert float(np.max(np.abs(instr.effect("erased") - (1.0 - eta) * np.eye(2)))) < 1e-12
    for psi in (np.array([1, 0]), np.array([1, 1j]) / math.sqrt(2)):
        rho = np.outer(psi, psi.conj())
        assert instr.probability("erased", rho) == pytest.approx(1.0 - eta, abs=1e-12)


@pytest.mark.platform_p1
def test_instrument_cache_hit_is_bit_identical(tmp_path: Path) -> None:
    b = backend("p1", seed=5)
    prog = b.compile(h_circuit())
    first = b.extract_measurement(prog, cache_dir=tmp_path)
    files = list(tmp_path.glob("*.npz"))
    assert len(files) == 1
    second = b.extract_measurement(prog, cache_dir=tmp_path)
    for m in first.outcomes:
        assert np.array_equal(first.effect(m), second.effect(m))
        for k1, k2 in zip(first.outcomes[m], second.outcomes[m], strict=True):
            assert np.array_equal(k1, k2)
    assert second.provenance == first.provenance
    # 不同控制 → 不同鍵 / different controls → different key
    b.extract_measurement(prog.with_setting("mzi_q0", "internal_phase.power", 0.02), cache_dir=tmp_path)
    assert len(list(tmp_path.glob("*.npz"))) == 2
