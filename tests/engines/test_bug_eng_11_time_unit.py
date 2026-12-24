"""ENG-11：主方程式與時間單位無關 / the master equation does not depend on the time unit (bug.md)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from qcsope.engines.lindblad import mesolve

SX = np.array([[0, 1], [1, 0]], dtype=np.complex128)
RHO0 = np.diag([1.0, 0.0]).astype(np.complex128)


@pytest.mark.parametrize("method", ["rk45", "expm_piecewise"])
@pytest.mark.parametrize("unit", [1e-15, 1e-14, 1e-13, 1e-12, 1.0, 1e6])
def test_bug_eng_11_pi_pulse_in_any_unit(method: str, unit: float) -> None:
    ham = 2 * math.pi / unit * SX / 2
    for h in (ham, lambda t: ham):
        rho = mesolve(h, RHO0, [], np.array([0.0, 0.5 * unit]), method=method)  # type: ignore[arg-type]
        assert np.real(rho[-1, 1, 1]) == pytest.approx(1.0, abs=1e-6)


def test_bug_eng_11_uneven_picosecond_grids() -> None:
    rng = np.random.default_rng(3)
    ham = 2 * math.pi / 1e-12 * SX / 2
    for _ in range(40):
        t = np.concatenate([[0.0], np.sort(rng.random(6)) * 3e-12])
        states = mesolve(lambda _t: ham, RHO0, [], t, method="rk45")
        assert np.real(states[:, 1, 1]) == pytest.approx(np.sin(math.pi * t / 1e-12) ** 2, abs=1e-5)
