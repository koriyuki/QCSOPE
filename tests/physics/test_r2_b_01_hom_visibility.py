"""B-01：M 在每個層級都是單光子重疊，再激發光子與所有光子可區分（spec §7.10）。

B-01: M is the single-photon overlap at every level and the re-excitation photon is distinguishable
from every photon (spec §7.10).

參考值是主方程式本身：兩個獨立光源在 50:50 分束器上的可見度為 V = M_tot − g2，
M_tot = 2∬|G1|²/N²、g2 = 2∬G2/N²（Fischer et al., New J. Phys. 18, 113053 (2016)），不經過 M 的換算或 T0。
The reference is the master equation itself: two independent sources on a 50:50 beam splitter give
V = M_tot − g2 with M_tot = 2∬|G1|²/N² and g2 = 2∬G2/N², without the conversion to M and without T0.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from phys_helpers import params

from qcsope.backends.executor import _distinguishable, _private_slots, _spectral_input, _with_private_copies
from qcsope.engines.t0.detection import detector_occupations
from qcsope.engines.t0.fock import FockEngine, LinearOpticalNetwork, MixedInput
from qcsope.errors import SimulationError
from qcsope.hardware import ResolvedParam
from qcsope.physics.base import SourceEmission
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.sources.qd import QuantumDotSource
from qcsope.physics.sources.qd_master import solve_pulsed_two_level

TAU = 100e-12
_S = math.sqrt(0.5)
_BS = np.array([[_S, 1j * _S], [1j * _S, _S]], dtype=np.complex128)


def _dots(
    level: str, *, t_p: float, g_star: float = 0.0, **extra: float
) -> tuple[list[QuantumDotSource], dict[str, ResolvedParam]]:
    dots = [QuantumDotSource(n, level, {"phonon.model": "none"}) for n in ("a", "b")]
    p = params(radiative_lifetime=TAU, pure_dephasing_rate_0K=g_star, excitation__pulse_fwhm=t_p, **extra)
    return dots, p


def _visibility(emissions: list[SourceEmission], *, spectral: bool = False) -> float:
    """T0 的 V = 1 − 2⟨n_c n_d⟩/(⟨n_a⟩⟨n_b⟩)，與損耗無關 / loss-independent HOM visibility from T0."""
    net = LinearOpticalNetwork(_BS, ("a", "b"), ("c", "d"))
    nu = np.zeros(1)
    if spectral:
        # 譜線中心附近的等距格點；兩個光源相同，所以解析度不影響重疊 / identical lines: any grid will do
        c = float(emissions[0].internal["center_frequency_hz"])
        nu = c + np.linspace(-20.0, 20.0, 5) * float(emissions[0].internal["linewidth_hz"])
        net = LinearOpticalNetwork(_BS, ("a", "b"), ("c", "d"), internal_phase=np.ones((2, 5), dtype=complex))
        net = _with_private_copies(net, _private_slots(emissions))
    eye = np.eye(2, dtype=np.complex128)
    pairs = 0.0
    for (na,), wa in emissions[0].distribution.items():
        for (nb,), wb in emissions[1].distribution.items():
            if na + nb < 2 or wa * wb == 0.0:
                continue
            origin = [0] * na + [1] * nb
            inp = MixedInput(1.0, tuple(eye[o] for o in origin))
            configs = (
                _spectral_input(inp, origin, emissions, nu)
                if spectral
                else _distinguishable(inp, origin, emissions)
            )
            dist, _ = FockEngine().mixed_output_distribution(net, configs)
            pairs += wa * wb * sum(k[0] * k[1] * v for k, v in dist.items())
    n_a, n_b = (e.mean_photon_number() for e in emissions)
    return 1.0 - 2.0 * pairs / (n_a * n_b)


@pytest.mark.parametrize("level", ["L1", "L2"])
@pytest.mark.parametrize("g_star", [0.0, 1e9])
@pytest.mark.parametrize("t_p", [5e-12, 10e-12])
def test_r2_b_01_hom_visibility_matches_the_master_equation(level: str, g_star: float, t_p: float) -> None:
    """5–10 ps 脈衝（預設 5 ps）的 HOM：T0 與 ``hom_visibility`` 都等於 M_tot − g2 / HOM at real pulses.

    容差 0.2 g2：L1 的係數 c_re = 0.42 使 g2 偏差至多 7 %（10 ps），V 含 (1 + M) g2，另有 O(g2²) 項。
    修正前 L1 的 T0 高了 g2，L2 的 ``hom_visibility`` 低了 g2（容差的 5 倍）。
    Tolerance 0.2 g2: with c_re = 0.42 the g2 of L1 is off by up to 7 % (10 ps) and enters V as (1 + M) g2,
    plus terms O(g2²). Before the fix T0 at L1 was high by g2 and ``hom_visibility`` at L2 was low by g2,
    five times the tolerance.
    """
    ref = solve_pulsed_two_level(TAU, g_star, math.pi, t_p)
    expected = ref.indistinguishability - ref.g2
    dots, p = _dots(level, t_p=t_p, g_star=g_star)
    ems = [d.derive_dynamics(p, EnvironmentSample(), 925e-9) for d in dots]
    assert _visibility(ems) == pytest.approx(expected, abs=0.2 * ref.g2)
    assert dots[0].hom_visibility(p) == pytest.approx(expected, abs=0.2 * ref.g2)


@pytest.mark.parametrize("t_p", [5e-12, 10e-12])
@pytest.mark.parametrize("g_star", [0.0, 1e8, 1e9])
def test_r2_b_01_levels_agree_on_m(t_p: float, g_star: float) -> None:
    """MUST (1)、(3)：γ* = 0 時 M = 1，L2 = L1 在 1 % 內，在真實脈寬也成立 / also at real pulse widths."""
    m = {}
    for level in ("L1", "L2"):
        dots, p = _dots(level, t_p=t_p, g_star=g_star)
        m[level] = dots[0].indistinguishability(p)
    gamma = 1.0 / TAU
    assert m["L1"] == pytest.approx(gamma / (gamma + 2.0 * g_star), rel=1e-12)
    assert m["L2"] == pytest.approx(m["L1"], rel=0.01)


@pytest.mark.parametrize("eta", [0.6, 0.1])
def test_r2_b_01_visibility_does_not_depend_on_loss(eta: float) -> None:
    """V 與光源的收集效率無關：一般光子損失後，留下的可能是再激發光子 / V is loss-independent.

    With the regular photon lost, the photon left over may be the re-excitation photon.
    """
    full, p1 = _dots("L1", t_p=10e-12)
    lossy, p2 = _dots("L1", t_p=10e-12, fiber_coupling_efficiency=eta)
    v = [
        _visibility([d.derive_dynamics(p, EnvironmentSample(), 925e-9) for d in dots])
        for dots, p in ((full, p1), (lossy, p2))
    ]
    assert v[1] == pytest.approx(v[0], abs=2e-3)  # O(g2²) = 1.8e-3


def test_r2_b_01_spectral_and_gram_routes_agree() -> None:
    """頻率格點路徑與 Gram 路徑給出相同的 V / the frequency-grid route gives the Gram route's V."""
    dots, p = _dots("L1", t_p=10e-12, g_star=1e9, fiber_coupling_efficiency=0.5)
    ems = [d.derive_dynamics(p, EnvironmentSample(), 925e-9) for d in dots]
    assert _visibility(ems, spectral=True) == pytest.approx(_visibility(ems), abs=1e-12)


def test_r2_b_01_lone_photon_may_be_the_extra_one() -> None:
    """只剩一個光子時它是額外光子的機率，直接計數 / the probability that a lone photon is the extra one.

    量子點發出一般光子，並以機率 r = g2/2 再發一個額外光子；各自以 η 存活。剩一個光子的事件裡，額外光子的
    比例是 r η(1−η) / [(1−r) η + 2 r η(1−η)]。
    The dot emits a regular photon and, with probability r = g2/2, an extra one; each survives with η.
    """
    eta = 0.3
    dots, p = _dots("L1", t_p=5e-12, fiber_coupling_efficiency=eta)
    em = dots[0].derive_dynamics(p, EnvironmentSample(), 925e-9)
    r = dots[0].g2(p) / 2.0
    q = r * eta * (1.0 - eta) / ((1.0 - r) * eta + 2.0 * r * eta * (1.0 - eta))
    assert 1.0 - em.lone_photon_purity() == pytest.approx(q, rel=0.03)  # O(g2) = 2 %


def test_r2_b_01_laser_leakage_counts_as_extra_photons() -> None:
    """洩漏的雷射光子（比例 f）與量子點光子可區分：V = (1 − f)² − 2f / leaked laser photons."""
    f = 0.01
    dots, p = _dots("L1", t_p=5e-12, laser_leakage_fraction=f, reexcitation_coefficient=0.0)
    assert dots[0].hom_visibility(p) == pytest.approx((1.0 - f) ** 2 - 2.0 * f, rel=1e-12)
    ems = [d.derive_dynamics(p, EnvironmentSample(), 925e-9) for d in dots]
    assert _visibility(ems) == pytest.approx(dots[0].hom_visibility(p), abs=1e-3)


def test_r2_b_01_photons_of_one_spdc_emission_stay_identical() -> None:
    """SPDC 同一發射的光子仍共用一個內部態 / the photons of one SPDC emission still share one state."""
    em = SourceEmission(
        ("signal", "idler"),
        {(1, 1): 0.9, (0, 0): 0.1},
        {},
        1550e-9,
        0.0,
        "s",
        "L1",
        (),
        internal={"purity": 0.9},
    )
    assert em.lone_photon_purity() == pytest.approx(math.sqrt(0.9))
    eye = np.eye(4, dtype=np.complex128)
    out = _distinguishable(MixedInput(1.0, tuple(eye)), [0, 0, 1, 1], [em, em])
    for b in out:
        assert b.gram is not None
        assert b.gram[0, 1] == b.gram[2, 3] == 1.0


@pytest.mark.parametrize("route", ["gram", "internal"])
def test_r2_b_01_independent_photons_are_solved_separately(route: str) -> None:
    """不可能干涉的光子分開計算，結果與整體求解相同，且不受整體的 ``max_modes`` 限制。
    Photons that cannot interfere are solved separately with the same result as solving them together,
    and the mode limit applies to each problem solved."""
    rng = np.random.default_rng(3)
    s = np.linalg.qr(rng.normal(size=(4, 4)) + 1j * rng.normal(size=(4, 4)))[0] * 0.9
    names = tuple("abcd")
    net = LinearOpticalNetwork(s, names, names)
    eye = np.eye(4, dtype=np.complex128)
    a, b = np.array([1.0, 0.0, 0.0, 0.0]), np.array([0.6, 0.8j, 0.0, 0.0])
    xi = np.stack([a, b, eye[2], eye[3]], axis=1).astype(np.complex128)
    photons = (eye[0], eye[1], eye[0], eye[2])
    inp = (
        MixedInput(0.7, photons, gram=xi.conj().T @ xi)
        if route == "gram"
        else MixedInput(0.7, photons, internal=xi)
    )
    inputs = [inp, MixedInput(0.3, ()), MixedInput(1e-9, (eye[0],))]
    whole, below = FockEngine().mixed_output_distribution(net, inputs)
    occ = detector_occupations(net, inputs, FockEngine(max_modes=8))
    assert occ.below_w_min == below == 1e-9
    total = sum(whole.values())
    got = dict(zip(map(tuple, occ.occupations.tolist()), occ.probabilities, strict=True))
    assert set(got) == set(whole)
    for k, v in whole.items():
        assert got[k] == pytest.approx(v / total, abs=1e-12)
    with pytest.raises(SimulationError, match="SIM-E001"):
        detector_occupations(net, inputs, FockEngine(max_photons=3))
    with pytest.raises(SimulationError, match="SIM-E001"):
        detector_occupations(net, inputs, FockEngine(max_modes=7))  # 4 × 2 個內部模式 / internal modes
