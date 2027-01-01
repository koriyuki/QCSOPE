"""spec §8.2、§23.6（PR-4）：以 QuTiP 積分的主方程式，對獨立寫出的 Liouvillian 與 SciPy 比對，並檢查延遲載入。

spec §8.2, §23.6 (PR-4): master equations integrated by QuTiP, against an independently written Liouvillian and
SciPy, and the lazy import.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from scipy.integrate import solve_ivp
from scipy.linalg import expm

from qcsope.engines import lindblad
from qcsope.engines.lindblad import correlation_2op, evolve_density, liouvillian, mesolve, segment_propagator
from qcsope.errors import SimulationError


def _random(d: int, n_jumps: int, seed: int) -> tuple[np.ndarray, list[np.ndarray], np.ndarray]:
    """H（‖H‖ = 3）、跳躍算符與純態 ρ / H with ‖H‖ = 3, jump operators and a pure ρ."""
    rng = np.random.default_rng(seed)
    a = rng.normal(size=(n_jumps + 1, d, d)) + 1j * rng.normal(size=(n_jumps + 1, d, d))
    h = a[0] + a[0].conj().T
    psi = rng.normal(size=d) + 1j * rng.normal(size=d)
    rho = np.outer(psi, psi.conj()) / np.vdot(psi, psi).real
    return 3.0 * h / np.linalg.norm(h, 2), [0.2 * c / np.sqrt(d) for c in a[1:]], rho


def _rhs(rho: np.ndarray, h: np.ndarray, cs: list[np.ndarray]) -> np.ndarray:
    """主方程式的右端，直接照定義寫 / the right-hand side, written straight from the definition."""
    out = -1j * (h @ rho - rho @ h)
    for c in cs:
        n = c.conj().T @ c
        out = out + c @ rho @ c.conj().T - 0.5 * (n @ rho + rho @ n)
    return out


def _superoperator(h: np.ndarray, cs: list[np.ndarray]) -> np.ndarray:
    """作用在列優先 vec(ρ) 的矩陣，逐個基底算出 / the matrix on the row-major vec(ρ), basis by basis."""
    d = h.shape[0]
    basis = np.eye(d * d, dtype=np.complex128).reshape(-1, d, d)
    return np.array([_rhs(e, h, cs).ravel() for e in basis]).T


@pytest.mark.parametrize("d", [1, 2, 3, 5])
def test_liouvillian_in_both_orders(d: int) -> None:
    h, cs, _ = _random(d, 2, d)
    want = _superoperator(h, cs)
    np.testing.assert_allclose(liouvillian(h, cs, "C"), want, atol=1e-13)
    swap = np.arange(d * d).reshape(d, d).T.ravel()  # 列優先 ↔ 列堆疊 / row-major ↔ column-stacked
    np.testing.assert_allclose(liouvillian(h, cs), want[np.ix_(swap, swap)], atol=1e-13)
    np.testing.assert_allclose(segment_propagator(h, cs, 0.7), expm(0.7 * want), atol=1e-12)
    np.testing.assert_allclose(liouvillian(h, [], "C"), _superoperator(h, []), atol=1e-13)


@pytest.mark.parametrize(("d", "n_jumps"), [(1, 1), (2, 1), (4, 3), (12, 2), (13, 1), (16, 3)])
def test_every_path_equals_the_matrix_exponential(d: int, n_jumps: int) -> None:
    """包含 d > ``SUPEROP_MAX_DIM`` 的自適應路徑 / including the adaptive path for large d."""
    h, cs, rho = _random(d, n_jumps, 10 + d)
    steps = [(h, 0.5), (-0.4 * h, 0.9), (h, 0.0), (0.0 * h, 0.3)]
    vec = rho.ravel()
    for hj, dt in steps:
        vec = expm(dt * _superoperator(hj, cs)) @ vec
    got = evolve_density(rho, steps, cs)
    assert np.linalg.norm(got - vec.reshape(d, d)) < 1e-9
    assert np.linalg.norm(evolve_density(rho, steps, cs, max_substep=0.1) - got) < 1e-9
    want = (expm(0.5 * _superoperator(h, cs)) @ rho.ravel()).reshape(d, d)
    for method in ("rk45", "expm_piecewise"):
        out = mesolve(h, rho, cs, np.array([2.0, 2.2, 2.2, 2.5]), method=method)  # type: ignore[arg-type]
        assert np.linalg.norm(out[-1] - want) < 1e-8, method
        assert np.array_equal(out[1], out[2])


@pytest.mark.parametrize("unit", [1e-12, 1.0])
def test_driven_system_equals_scipy(unit: float) -> None:
    h, cs, rho = _random(3, 2, 5)
    g = _random(3, 0, 6)[0]
    cs = [c / np.sqrt(unit) for c in cs]

    def ham(t: float) -> np.ndarray:
        # 一個很短的脈衝，寬度只有整段的 1/200 / a pulse 1/200 of the interval wide
        x = t / unit
        return np.asarray((h + 40.0 * np.exp(-0.5 * ((x - 1.3) / 0.02) ** 2) * g) / unit)

    times = np.array([0.0, 1.0, 1.31, 4.0])
    ref = solve_ivp(
        lambda x, y: (unit * _rhs(y.reshape(3, 3), ham(x * unit), cs)).ravel(),
        (0.0, 4.0),
        rho.ravel().astype(np.complex128),
        method="DOP853",
        t_eval=times,
        rtol=1e-12,
        atol=1e-13,
        max_step=0.01,
    ).y.T.reshape(-1, 3, 3)
    for method in ("rk45", "expm_piecewise"):
        got = mesolve(ham, rho, cs, times * unit, method=method)  # type: ignore[arg-type]
        assert np.max(np.linalg.norm(got - ref, axis=(1, 2))) < 1e-8, method


def test_very_small_rates_are_kept() -> None:
    """QuTiP 預設會刪去稀疏矩陣中 < 1e-14 的元素 / by default QuTiP drops sparse elements below 1e-14."""
    for d in (2, 14):
        sm = np.zeros((d, d), dtype=np.complex128)
        sm[0, 1] = np.sqrt(3e-15)
        rho = np.zeros((d, d), dtype=np.complex128)
        rho[1, 1] = 1.0
        zero = np.zeros((d, d), dtype=np.complex128)
        assert evolve_density(rho, [(zero, 1.0)], [sm])[0, 0].real == pytest.approx(3e-15, rel=1e-6)
        assert mesolve(zero, rho, [sm], np.array([0.0, 1.0]))[-1, 0, 0].real == pytest.approx(3e-15, rel=1e-6)


def test_correlation_of_operators_that_are_not_states() -> None:
    h, cs, rho = _random(3, 2, 8)
    a, b = _random(3, 1, 9)[1][0], _random(3, 1, 10)[1][0]  # 非 Hermitian / not Hermitian
    sup = _superoperator(h, cs)
    rho0 = (expm(0.4 * sup) @ rho.ravel()).reshape(3, 3)
    taus = np.array([0.0, 0.3, 1.1])
    want = [np.trace(a @ (expm(x * sup) @ (b @ rho0).ravel()).reshape(3, 3)) for x in taus]
    np.testing.assert_allclose(correlation_2op(h, rho, cs, a, b, taus, 0.4), want, atol=1e-9)


def test_failures_raise_sim_e002(monkeypatch: pytest.MonkeyPatch) -> None:
    h, cs, rho = _random(2, 1, 3)
    bad = h + np.array([[0.0, 1.0], [0.0, 0.0]])
    t = np.array([0.0, 1.0])
    for args, kwargs, text in (
        ((bad, rho, cs, t), {}, "Hermitian"),
        ((lambda _t: bad, rho, cs, t), {"method": "expm_piecewise"}, "Hermitian"),
        ((np.full((2, 2), np.inf), rho, cs, t), {}, "finite"),
        ((np.full((2, 2), 1e308), rho, cs, 1e10 * t), {}, "SIM-E002"),
        ((np.full((2, 2), 1e50), rho, cs, t), {}, "the result is not finite"),
        ((np.full((2, 2), 1e50), rho, cs, t), {"method": "expm_piecewise"}, "the result is not finite"),
    ):
        with pytest.raises(SimulationError, match=text) as err:
            mesolve(*args, **kwargs)  # type: ignore[arg-type]
        assert err.value.code == "SIM-E002"
    with pytest.raises(SimulationError, match="the result is not finite"):
        evolve_density(rho, [(np.full((2, 2), 1e50), 1.0)], cs)
    # H(t) 自己的錯誤照原樣拋出 / an error of H(t) itself is passed on as it is
    with pytest.raises(TypeError, match="complex"):
        mesolve(lambda _t: complex([]), rho, cs, t)  # type: ignore[arg-type, return-value]
    monkeypatch.setattr(lindblad, "MAX_STEPS", 5)
    with pytest.raises(SimulationError, match="QuTiP") as err:
        mesolve(h, rho, cs, 1000.0 * t)
    assert err.value.code == "SIM-E002"


_LAZY = """
import sys
from pathlib import Path
import qcsope
from qcsope.backends import VirtualBackend
from qcsope.cli import main
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device

device = Path(sys.argv[1])
assert main(["validate", str(device)]) == 0
dev = load_device(device, preset="literature_2026")  # 精度層級 L1 / fidelity level L1
qc = QuantumCircuit(1, 1).h(0).measure(0, 0)
VirtualBackend(dev, seed=0).run(qc, 50, 1).result()
assert "qutip" not in sys.modules
from qcsope.physics.sources.qd_master import solve_pulsed_two_level
solve_pulsed_two_level(1e-9, 0.0, 3.0, 5e-12, n_fine=4, n_coarse=4)
assert "qutip" in sys.modules
"""


def test_qutip_is_loaded_only_to_solve_a_master_equation() -> None:
    """spec §8.2：驗證裝置與 L1 執行都不載入 QuTiP / validating a device and an L1 run never load QuTiP."""
    device = Path(__file__).resolve().parents[2] / "devices/photonic/p1_single_qubit.qhdl.yaml"
    done = subprocess.run(
        [sys.executable, "-c", _LAZY, str(device)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",  # Windows 的預設編碼可能不是 UTF-8 / Windows may use another encoding
        timeout=300,
    )
    assert done.returncode == 0, done.stderr
