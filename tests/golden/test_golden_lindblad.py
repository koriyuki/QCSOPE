"""QuTiP 配接層對替換前的自寫主方程式積分器（spec §8.2、§23.6 規則 3）。
The QuTiP adapter against the in-house master-equation integrator it replaced (§8.2, §23.6 rule 3).

``lindblad_be0f5ff.npz`` 由 main@be0f5ff 的程式產生：九個隨機系統（d = 2–14）的輸入與各積分路徑的 ρ，以及四個量子點
L2 主方程式的 (N, g2, M)。d > 12 的 ``evolve_density`` 不在內：舊版在那裡用固定步長的 RK4，本身的誤差約 1e-6，
所以新版改與矩陣指數比對（tests/engines/test_spec_23_6_qutip.py）。
The file was made by the code of main@be0f5ff: the inputs of nine random systems (d = 2–14) with ρ from every
integration path, and (N, g2, M) of the four quantum-dot L2 master equations. ``evolve_density`` for d > 12 is
left out: the old code used fixed-step RK4 there, with an error of its own of about 1e-6, so the new code is
compared with the matrix exponential instead (tests/engines/test_spec_23_6_qutip.py).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from qcsope.engines import lindblad
from qcsope.physics.sources import qd_master

OLD = np.load(Path(__file__).parent / "lindblad_be0f5ff.npz", allow_pickle=False)
#: spec §8.2：‖Δρ‖_F / the limit on ‖Δρ‖_F
LIMIT = 1e-7


def _distance(a: np.ndarray, b: np.ndarray) -> float:
    """每個時間點的 Frobenius 距離取最大 / the largest Frobenius distance over the output times."""
    return float(np.max(np.linalg.norm(a - b, axis=(-2, -1))))


@pytest.mark.parametrize("case", range(9))
def test_spec_8_2_states_equal_the_old_integrator(case: int) -> None:
    def old(name: str) -> np.ndarray:
        return np.asarray(OLD[f"c{case}_{name}"])

    h, g, rho, t, cs = old("h"), old("g"), old("rho"), old("t"), list(old("cs"))

    def driven(x: float) -> np.ndarray:
        return np.asarray(h + g * np.sin(2.0 * x))

    got = {
        "rk45": lindblad.mesolve(h, rho, cs, t),
        "driven": lindblad.mesolve(driven, rho, cs, t),
    }
    if f"c{case}_steps" in OLD:
        got["expm"] = lindblad.mesolve(h, rho, cs, t, method="expm_piecewise")
        got["steps"] = lindblad.evolve_density(rho, [(h, 0.4), (h + g, 0.7), (g, 0.1)], cs)
        got["segment"] = lindblad.segment_propagator(h, cs, 0.3)
    assert {k: d for k, v in got.items() if (d := _distance(v, old(k))) >= LIMIT} == {}
    corr = lindblad.correlation_2op(driven, rho, cs, g, h, t, 0.5)
    assert np.max(np.abs(corr - old("corr"))) < LIMIT


def _summary(r: qd_master.QDMasterResult) -> list[float]:
    return [r.emission_probability, r.g2, r.indistinguishability]


def test_spec_23_6_quantum_dot_l2_equals_the_old_integrator() -> None:
    """規格的門檻是 1e-5；同一個離散化下差異只有捨入 / the spec allows 1e-5; with the same discretization only
    rounding differs."""
    unit = 2.0 * np.pi * 1e9
    got = {
        "qd_two_level": [
            _summary(qd_master.solve_pulsed_two_level(1e-9, rate, area, width))
            for area, rate, width in ((np.pi, 1e7, 5e-12), (0.0, 0.0, 5e-12), (2.2, 0.0, 40e-12))
        ],
        "qd_cross_polarized": _summary(
            qd_master.solve_cross_polarized_v(
                drive_lifetime_s=1.5e-10,
                detect_lifetime_s=1.6e-10,
                fine_structure_splitting=2e10,
                dipole_angle=0.7,
                pulse_area=3.1,
                pulse_fwhm_s=1.5e-11,
            )
        ),
        "qd_biexciton": _summary(
            qd_master.solve_two_photon_biexciton(
                exciton_lifetime_s=2e-10,
                biexciton_lifetime_s=1e-10,
                binding_energy=3e12,
                pulse_area=20.0,
                pulse_fwhm_s=5e-12,
                pure_dephasing_rate=1e8,
            )
        ),
        "qd_cavity": _summary(
            qd_master.solve_cavity_filtered_pulse(
                coupling_g=4.3 * unit,
                cavity_kappa=28 * unit,
                nonresonant_gamma=0.3 * unit,
                laser_detuning=50 * unit,
                filter_detuning=50 * unit,
                filter_kappa=28 * unit,
                pulse_area=3.0,
                pulse_fwhm_s=5e-12,
                eid_coefficient_s_per_k=11e-15,
                temperature_k=4.2,
            )
        ),
    }
    for name, values in got.items():
        np.testing.assert_allclose(values, OLD[name], rtol=1e-9, atol=1e-12, err_msg=name)
