"""ENG-05：量子點 Lorentzian 譜線的自動頻率格點收斂 / the automatic frequency grid converges for a QD's
Lorentzian line (bug.md)."""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest

from qcsope.backends import ExecutionSettings, VirtualBackend
from qcsope.backends import executor as ex
from qcsope.frontend import QuantumCircuit
from qcsope.physics.base import C_LIGHT, SourceEmission

DEV = "devices/photonic/p1_single_qubit.qhdl.yaml"


def _backend() -> VirtualBackend:
    return VirtualBackend(DEV, preset="literature_2026", seed=1)


@pytest.mark.parametrize("length_m", [1e-3, 5e-3, 2e-2, 5e-2])
def test_bug_eng_05_default_matches_a_dense_grid(length_m: float, monkeypatch: pytest.MonkeyPatch) -> None:
    v = _backend()
    prog = v.compile(QuantumCircuit(1).ry(1.5708, 0).measure(0))
    mzi = next(c for c, comp in v.device.components.items() if comp.type == "mzi")

    def p0() -> float:
        e = v.exact(prog, ExecutionSettings(overrides={mzi: {"arm_length_mismatch": length_m}}))
        return e["0"] / (e["0"] + e["1"])

    auto = p0()
    monkeypatch.setattr(ex, "_SPECTRAL_CONVERGED", 0.0)
    monkeypatch.setattr(ex, "_LORENTZ_REACH", 4000.0)
    assert auto == pytest.approx(p0(), abs=5e-3)


@pytest.mark.parametrize("a", [0.05, 0.5, 1.5])
def test_bug_eng_05_grid_reproduces_the_exponential_coherence(a: float) -> None:
    """∫|f|² e^{iντ} dν = e^{−γτ}（解析）；兩條相差一個 FWHM 的譜線重疊 |⟨f|g⟩|² = ½ / the analytic
    coherence of a Lorentzian line, and the overlap ½ of two lines one FWHM apart."""
    v = _backend()
    nb = ex.NetworkBuilder(v.realized, v.realized.device.runtime_state(), wavelength_m=925e-9)
    src = next(c for c, comp in v.device.components.items() if comp.type == "qd_single_photon_source")
    em = nb.action(src)
    assert isinstance(em, SourceEmission)
    width = float(em.internal["linewidth_hz"])  # type: ignore[arg-type]
    nu0 = C_LIGHT / 925e-9
    line = replace(em, internal={**em.internal, "center_frequency_hz": nu0, "frequency_offset_hz": 0.0})
    other = replace(em, internal={**line.internal, "center_frequency_hz": nu0 + width})
    starts = [ex.PortMode(f"{src}.{m}", em.polarization.get(m, "")) for m in em.modes_out]
    _net, nu, w = ex._adaptive_network(nb, starts, [line], 925e-9, True)
    f = ex._source_spectrum(line, nu, w)
    tau = a / (math.pi * width)
    got = abs(np.sum(np.abs(f) ** 2 * np.exp(2j * math.pi * (nu - nu0) * tau)))
    assert got == pytest.approx(math.exp(-a), abs=2e-2)
    _net, nu, w = ex._adaptive_network(nb, starts * 2, [line, other], 925e-9, True)
    f, g = ex._source_spectrum(line, nu, w), ex._source_spectrum(other, nu, w)
    assert abs(np.vdot(f, g)) ** 2 == pytest.approx(0.5, abs=5e-3)
