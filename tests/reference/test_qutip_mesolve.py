"""參考交叉驗證：自寫的 Lindblad 解算器對 QuTiP（spec §8.2、§23.2；選配，缺套件時 skip）。

Reference cross-check: the in-house Lindblad solver against QuTiP (spec §8.2, §23.2; optional,
skipped when the package is absent).
"""

from __future__ import annotations

import numpy as np
import pytest

from qcsope.engines.lindblad import mesolve

qutip = pytest.importorskip("qutip")


def _driven_damped_qubit() -> tuple[np.ndarray, np.ndarray, list[np.ndarray]]:
    omega, delta, gamma, gamma_phi = 2.0 * np.pi * 1.3, 0.7, 0.9, 0.25
    sx = np.array([[0, 1], [1, 0]], dtype=complex)
    sz = np.array([[1, 0], [0, -1]], dtype=complex)
    sm = np.array([[0, 1], [0, 0]], dtype=complex)  # |0⟩⟨1|：|1⟩ 衰減到 |0⟩ / decay |1⟩ → |0⟩
    h = 0.5 * omega * sx + 0.5 * delta * sz
    rho0 = np.array([[1, 0], [0, 0]], dtype=complex)
    return h, rho0, [np.sqrt(gamma) * sm, np.sqrt(gamma_phi / 2) * sz]


@pytest.mark.parametrize("method", ["rk45", "expm_piecewise"])
def test_reference_mesolve_matches_qutip(method: str) -> None:
    h, rho0, cops = _driven_damped_qubit()
    t = np.linspace(0.0, 4.0, 41)
    ours = mesolve(h, rho0, cops, t, method=method)  # type: ignore[arg-type]
    res = qutip.mesolve(
        qutip.Qobj(h),
        qutip.Qobj(rho0),
        t,
        [qutip.Qobj(c) for c in cops],
        options={"atol": 1e-12, "rtol": 1e-10},
    )
    ref = np.array([s.full() for s in res.states])
    assert np.max(np.abs(ours - ref)) < 1e-6
