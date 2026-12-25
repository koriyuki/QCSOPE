"""§12.5 的校正流程 / the §12.5 calibration routines.

每個流程只透過 :class:`~qcsope.calibration.session.LabSession`（驅動介面）量測，用控制系統的
模型決定掃描範圍與光路，擬合後回傳參數、不確定度，以及要寫入 calibration overlay 的項目。
Each routine measures only through a :class:`~qcsope.calibration.session.LabSession` (the driver
interfaces), uses the control system's model for scan ranges and topology, and returns fitted
parameters, uncertainties and the entries to write into a calibration overlay.

擬合模型（全部為實驗室常用的解析式，與 T0 物理在對應假設下一致）/ fit models (standard lab
formulas; consistent with the T0 physics under the stated assumptions)::

    mzi_fringe         單軌輸入 / single-rail input:
                       I_cross = (1 − X + Y cos φ)/2,  I_bar = 1 − I_cross,  φ = φ0 + π P / P_π
                       X = cos2θa cos2θb, Y = sin2θa sin2θb；q_d = ε_d I_d
                       P(no click) = (1 − p_dark) G(1 − q)，G = 光源光子數生成函數 / photon-number PGF
    thermal_crosstalk  φ_B = φ0 + π P_B / P_π,B + (dφ/dT)_B R_th[B,A] P_A
    eo_vpi             q_d = C_d (1 + s_d V_d cos(φ0 + π V / V_π))，s_0 = −1, s_1 = +1
    hom_dip            P_cc(x) = A (1 − V exp(−n_g |x − x0| / (c T)))
    source_tuning      P_cc(V) = A (1 − V_h w² / (w² + (V − V*)²))，w = γ / (2π k)
    waveplate_offset   Jones：H → HWP(θ_h + δ_h, Γ_h) → QWP(θ_q + δ_q, Γ_q) → PBS（設計消光比）
    detector_efficiency 推廣的 Klyshko：熱對數分布 G(x; μ)、預告與信號單計數、符合計數
                       generalised Klyshko with the model's pair-number PGF

``hom_dip`` 與 ``source_tuning`` 假設兩個量子點的輻射壽命相同（指數波包，spec §7.10）。
``hom_dip`` and ``source_tuning`` assume equal radiative lifetimes of the two dots.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, TypeAlias

import numpy as np
from numpy.typing import NDArray

from qcsope.backends.executor import batch_physics
from qcsope.calibration.fitting import CountFit, fit_counts, multinomial_fit
from qcsope.calibration.session import Counts, LabSession
from qcsope.engines.t0.detection import capture_probability, click_pattern_distribution
from qcsope.errors import QCSOPEError
from qcsope.hardware import RealizedDevice
from qcsope.hardware.device import ResolvedParam, _sample
from qcsope.hardware.thermal import CrosstalkLink
from qcsope.jsontypes import JSONValue
from qcsope.physics.base import DetectorPOVM, SourceEmission, overrides_model
from qcsope.physics.env_model import EnvironmentModel

__all__ = [
    "ROUTINES",
    "CalibrationError",
    "Parameter",
    "RoutineResult",
    "detector_efficiency",
    "eo_vpi",
    "hom_dip",
    "mzi_fringe",
    "source_tuning",
    "thermal_crosstalk",
    "waveplate_offset",
]


class CalibrationError(QCSOPEError):
    """校正流程無法執行（CAL-E002）/ a calibration routine cannot run (CAL-E002)."""


@dataclass(frozen=True, slots=True)
class Parameter:
    """擬合參數 / a fitted parameter.

    Attributes:
        value: 最佳值（SI）/ best value (SI).
        sigma: 1σ 不確定度 / 1σ uncertainty.
        unit: overlay 用的單位（無因次為 None）/ unit for the overlay (None if dimensionless).
    """

    value: float
    sigma: float
    unit: str | None = None


#: 校正常式的原始資料：量測陣列或 JSON 值（spec §23.5 規則 2）/ a routine's raw data: measured arrays
#: or JSON values
RoutineData: TypeAlias = (
    "Mapping[str, NDArray[np.float64] | NDArray[np.int64] | NDArray[np.complex128] | JSONValue]"
)


@dataclass(frozen=True, slots=True)
class RoutineResult:
    """一次校正流程的結果 / the result of one routine run.

    Attributes:
        routine: 流程名稱 / routine name.
        target: 對象（元件或鏈）/ target (component or link).
        params: 擬合參數 / fitted parameters.
        entries: 寫入 calibration overlay 的項目 ``元件.欄位`` / overlay entries.
        thermal: 寫入 overlay ``thermal`` 區塊的串擾鏈 / crosstalk links for the overlay.
        chi2_red: χ²/ν；shots: 使用的 shot 數 / shots used.
        dof: χ² 的自由度 ν（0 = 無擬合）/ the χ² degrees of freedom (0 = no fit).
        data: 原始掃描資料（作圖用）/ raw scan data (for plots).
        undetermined: 資料決定不了、因此不寫入 overlay 的項目 / entries the data do not determine, which
            therefore stay out of the overlay.
    """

    routine: str
    target: str
    params: Mapping[str, Parameter]
    entries: Mapping[str, Parameter] = field(default_factory=dict)
    thermal: tuple[CrosstalkLink, ...] = ()
    chi2_red: float = 0.0
    shots: int = 0
    data: RoutineData = field(default_factory=dict)
    dof: int = 0
    undetermined: Mapping[str, Parameter] = field(default_factory=dict)


Routine = Callable[..., list[RoutineResult]]


# ------------------------------------------------------------------------------------- helpers
def _wrap(phi: float) -> float:
    return float((phi + math.pi) % (2 * math.pi) - math.pi)


def _upstream_source(model: RealizedDevice, port: str, depth: int = 0) -> str | None:
    """沿連線往上游找光源 / walk upstream to a source."""
    if depth > 64:
        return None
    for e in model.device.graph.incoming(port):
        cid = e.src.split(".", 1)[0]
        comp = model.device.components[cid]
        if comp.type in ("qd_single_photon_source", "spdc_source"):
            return cid
        for p in comp.ports:
            if p.kind == "optical_in":
                hit = _upstream_source(model, f"{cid}.{p.name}", depth + 1)
                if hit is not None:
                    return hit
    return None


def _downstream_detector(model: RealizedDevice, port: str, depth: int = 0) -> str | None:
    """沿連線往下游找探測器（單一路徑）/ walk downstream to a detector (single path)."""
    if depth > 64:
        return None
    for e in model.device.graph.outgoing(port):
        cid = e.dst.split(".", 1)[0]
        comp = model.device.components[cid]
        if comp.type in ("snspd", "spad"):
            return cid
        outs = [p.name for p in comp.ports if p.kind == "optical_out"]
        if len(outs) == 1:
            return _downstream_detector(model, f"{cid}.{outs[0]}", depth + 1)
    return None


def _pgf(
    model: RealizedDevice, session: LabSession, source: str, controls: Mapping[str, float]
) -> Callable[[Any], Any]:
    """光源光子數的生成函數 G(x) = Σ p_n x^n（模型的光源）/ photon-number PGF of the model source."""
    nb = session.builder(controls, source)
    em = nb.action(source)
    assert isinstance(em, SourceEmission)
    probs: dict[int, float] = {}
    for config, p in em.distribution.items():
        probs[config[0]] = probs.get(config[0], 0.0) + p
    ns = np.array(sorted(probs))
    ps = np.array([probs[n] for n in ns])

    def g(x: Any) -> Any:
        xa = np.asarray(x, dtype=float)
        return np.sum(ps[:, None] * xa.reshape(1, -1) ** ns[:, None], axis=0).reshape(xa.shape)

    return g


def _dark_probability(session: LabSession, pir_windows: Mapping[str, tuple[float, float]], det: str) -> float:
    nb = session.builder({}, _any_source(session.model))
    resp = nb.action(det)
    assert isinstance(resp, DetectorPOVM)
    return 1.0 - math.exp(-resp.dark_count_rate_hz * pir_windows[det][1])


def _any_source(model: RealizedDevice) -> str:
    for cid, comp in sorted(model.device.components.items()):
        if comp.type in ("qd_single_photon_source", "spdc_source"):
            return cid
    raise CalibrationError(
        "CAL-E002",
        "裝置沒有光源",
        "the device has no source",
        "在 QHDL 加入 type 為 qd_single_photon_source 或 spdc_source 的元件，或在有光源的裝置上執行此流程",
        "add a component of type qd_single_photon_source or spdc_source to the QHDL, or run this routine "
        "on a device that has a source",
    )


def _two_detector_cells(
    q0: NDArray[np.float64], q1: NDArray[np.float64], a0: float, a1: float, g: Callable[[Any], Any]
) -> NDArray[np.float64]:
    """(00, 10, 01, 11) 的機率；每個光子獨立地到 d0（q0）、d1（q1）或遺失 / cell probabilities."""
    n0 = (1.0 - a0) * g(1.0 - q0)
    n1 = (1.0 - a1) * g(1.0 - q1)
    n01 = (1.0 - a0) * (1.0 - a1) * g(1.0 - q0 - q1)
    return np.stack([n01, n1 - n01, n0 - n01, 1.0 - n0 - n1 + n01], axis=1)


def _control(counts: Sequence[Counts], key: str) -> NDArray[np.float64]:
    """每個取樣點實際的控制量 / the control value actually used at each point."""
    return np.array([c.controls[key] for c in counts], dtype=float)


def _shots(counts: Sequence[Counts]) -> NDArray[np.float64]:
    return np.array([c.shots for c in counts], dtype=float)


def _cells(counts: Sequence[Counts]) -> NDArray[np.float64]:
    return np.array(
        [
            [c.cell((False, False)), c.cell((True, False)), c.cell((False, True)), c.cell((True, True))]
            for c in counts
        ],
        dtype=float,
    )


def exact_cells(
    session: LabSession, sources: Sequence[str], detectors: Sequence[str], controls: Mapping[str, float]
) -> NDArray[np.float64]:
    """模型的精確點擊樣式機率（以 ``detectors`` 的順序，二元編碼 d0 為最低位）/ exact model pattern probabilities."""
    pir = session.pir(sources, detectors, controls)
    env = EnvironmentModel.from_device(session.model).nominal()
    phys = batch_physics(session.model, pir, env)
    eff = np.array(
        [
            phys.responses[d].efficiency
            * capture_probability(phys.responses[d], phys.arrival_s[d], phys.windows[d])
            for d in phys.detectors
        ]
    )
    p_dark = np.array([phys.responses[d].dark_probability(phys.windows[d][1]) for d in phys.detectors])
    patterns, probs = click_pattern_distribution(phys.occupations, phys.probabilities, eff, p_dark)
    idx = [phys.detectors.index(d) for d in detectors]
    out = np.zeros(1 << len(detectors))
    for pat, p in zip(patterns, probs, strict=True):
        code = sum(1 << j for j, i in enumerate(idx) if pat[i])
        out[code] += p
    return out


# ------------------------------------------------------------------------------------- mzi_fringe
@dataclass(frozen=True, slots=True)
class _MZIPath:
    mzi: str
    source: str
    in_port: int
    det_out0: str
    det_out1: str


def _mzi_paths(model: RealizedDevice) -> list[_MZIPath]:
    out = []
    for cid, comp in sorted(model.device.components.items()):
        if comp.type != "mzi":
            continue
        src, port = None, -1
        for k in (0, 1):
            s = _upstream_source(model, f"{cid}.in{k}")
            if s is not None:
                src, port = s, k
                break
        d0 = _downstream_detector(model, f"{cid}.out0")
        d1 = _downstream_detector(model, f"{cid}.out1")
        if src is not None and d0 is not None and d1 is not None:
            out.append(_MZIPath(cid, src, port, d0, d1))
    return out


def _power_per_pi_guess(model: RealizedDevice, mzi: str, wavelength_m: float) -> float:
    cal = None
    try:
        cal = model.resolve(f"{mzi}.internal_phase.power_per_pi").value_si
    except QCSOPEError:
        cal = None
    if cal is not None:
        return cal
    from qcsope.physics.components.phase_shifter import heater_from_params
    from qcsope.physics.models import build_component, component_params

    m = build_component(model, mzi)
    return heater_from_params(
        component_params(model, mzi), "control.internal_phase.", m.settings
    ).power_per_pi(wavelength_m)


def _heater_powers(model: RealizedDevice, shifter: str, full: float, points: int) -> NDArray[np.float64]:
    """0 到 ``full`` 的加熱功率，不超過設計宣告的 ``range`` / heater powers from 0 to ``full`` within the
    ``range`` the design declares.

    ``shifter`` 為 ``<mzi>.internal_phase`` 或 ``<mzi>.external_phase`` / the shifter's name.
    """
    mzi, name = shifter.split(".", 1)
    declared = model.device.components[mzi].layer("design").get(f"control.{name}")
    if declared is not None and declared.range_si is not None:
        full = min(full, declared.range_si[1])
    return np.linspace(0.0, full, points)


def _fringe_fit(
    path: _MZIPath,
    powers: NDArray[np.float64],
    cells: NDArray[np.float64],
    shots: NDArray[np.float64],
    g: Callable[[Any], Any],
    a0: float,
    a1: float,
    ppi0: float,
    extra: NDArray[np.float64] | None = None,
) -> CountFit:
    """MZI 條紋的多項分布擬合；``extra`` 為額外的相位項係數（熱串擾）/ multinomial fringe fit."""
    cross_is_out1 = path.in_port == 0

    def model(theta: NDArray[np.float64]) -> NDArray[np.float64]:
        phi0, ppi, x, y, e0, e1 = theta[:6]
        phi = phi0 + math.pi * powers / ppi
        if extra is not None:
            phi = phi + theta[6] * extra
        cross = 0.5 * (1.0 - x + y * np.cos(phi))
        i1 = cross if cross_is_out1 else 1.0 - cross
        return _two_detector_cells(e0 * (1.0 - i1), e1 * i1, a0, a1, g)

    # 粗估：取 d1 的計數相位作為 φ0 初值 / coarse phase guess from a grid
    best, x0 = math.inf, None
    tot = cells.sum(axis=1)
    frac1 = (cells[:, 2] + cells[:, 3]) / tot
    frac0 = (cells[:, 1] + cells[:, 3]) / tot
    # 雙擊（格子 3）在 frac0 與 frac1 都計入，粗估可能超過 1；夾在效率的界內 / double clicks (cell 3)
    # count in both fractions, so the guess can exceed 1; clamp it into the efficiency bounds
    e_guess = float(np.clip(np.max(frac0 + frac1), 1e-6, 1.0))
    names = ["offset", "power_per_pi", "X", "Y", "eff0", "eff1"] + (
        ["crosstalk"] if extra is not None else []
    )
    for phi0 in np.linspace(-math.pi, math.pi, 24, endpoint=False):
        for ppi in (ppi0 * 0.85, ppi0, ppi0 * 1.15):
            th = np.array([phi0, ppi, 0.0, 0.99, e_guess, e_guess] + ([0.0] if extra is not None else []))
            p = model(th)
            r = float(np.sum((cells - shots[:, None] * p) ** 2 / np.maximum(shots[:, None] * p, 1.0)))
            if r < best:
                best, x0 = r, th
    assert x0 is not None
    lo = [-4 * math.pi, 0.3 * ppi0, -1.0, 0.0, 1e-6, 1e-6] + ([-np.inf] if extra is not None else [])
    hi = [4 * math.pi, 3.0 * ppi0, 1.0, 1.0, 1.0, 1.0] + ([np.inf] if extra is not None else [])

    def flat(theta: NDArray[np.float64]) -> NDArray[np.float64]:
        return np.asarray(model(theta) * shots[:, None] / shots.sum()).ravel()

    return multinomial_fit(
        names, flat, cells.ravel(), float(shots.sum()), x0, (lo, hi), groups=cells.shape[0]
    )


def _angles_from_xy(x: float, y: float) -> tuple[float, float]:
    """X = cos2a cos2b、Y = sin2a sin2b → 四個解中 a ≥ b、a + b ≤ π/2 的一個。
    Coupler angles from X, Y: the solution with a ≥ b and a + b ≤ π/2 out of the four."""
    s = math.acos(min(max(x - y, -1.0), 1.0))  # 2a + 2b
    d = math.acos(min(max(x + y, -1.0), 1.0))  # 2a − 2b
    return (s + d) / 4.0, (s - d) / 4.0


#: 設計與製程排除一個耦合角解所需的標準差數 / standard deviations at which the design and its
#: fabrication spread rule out a solution for the coupler angles
_BRANCH_SIGMAS = 5.0


def _fringe_angles(fit: CountFit) -> tuple[tuple[tuple[float, float], ...], tuple[float, float]]:
    """條紋的四個耦合角解 (a, b) 與統計標準差 / the fringe's four solutions (a, b) and their statistical σ.

    X、Y 在交換 a、b，以及 (a, b) → (π/2 − b, π/2 − a) 之下不變，所以單軌條紋分不出這四個解。
    acos 在 ±1 附近（a ≈ b、a + b ≈ π/2，也就是設計的 50/50）不是線性的，所以用 1σ 寬的割線斜率。
    X and Y are unchanged by swapping a and b and by (a, b) → (π/2 − b, π/2 − a), so a single-rail
    fringe cannot tell these four apart. acos is not linear near ±1 (a ≈ b, a + b ≈ π/2: the 50/50
    design), so its slope is taken over 1σ.
    """
    i, j = fit.names.index("X"), fit.names.index("Y")
    x, y = float(fit.values[i]), float(fit.values[j])
    vx, vy, cxy = float(fit.cov[i, i]), float(fit.cov[j, j]), float(fit.cov[i, j])

    def slope(u: float, var: float) -> float:
        h = max(math.sqrt(max(var, 0.0)), 1e-9)
        c = min(max(u, -1.0), 1.0)
        return max(abs(math.acos(min(max(c + e, -1.0), 1.0)) - math.acos(c)) for e in (h, -h)) / h

    vs, vd = vx + vy - 2.0 * cxy, vx + vy + 2.0 * cxy
    ks, kd = slope(x - y, vs), slope(x + y, vd)
    cross = 2.0 * ks * kd * (vx - vy)
    square = ks * ks * vs + kd * kd * vd
    a, b = _angles_from_xy(x, y)
    sa, sb = (math.sqrt(max(square + sign * cross, 0.0)) / 4.0 for sign in (1.0, -1.0))
    h = math.pi / 2.0
    return ((a, b), (b, a), (h - b, h - a), (h - a, h - b)), (sa, sb)


def _coupler_prior(session: LabSession, path: _MZIPath) -> tuple[tuple[float, float], tuple[float, float]]:
    """模型對兩個耦合角的事前值與標準差 / the model's prior value and σ of both coupling angles.

    已校正或實測的角用它自己的不確定度；否則由 ``coupler_gap_deviation`` 的製程分布換算。
    A calibrated or measured angle brings its own uncertainty; otherwise the fabrication
    distribution of ``coupler_gap_deviation`` is converted to an angle.
    """
    nb = session.builder({}, path.source)
    comp, prm = nb.model(path.mzi), dict(nb.params(path.mzi))
    lam = session.wavelength(path.source)
    centre = comp.coupler_thetas(prm, nb.env, lam)  # type: ignore[attr-defined]
    fab = session.model.device.components[path.mzi].layer("fabrication").get("coupler_gap_deviation")
    known = [prm.pop(f"{c}.coupling_angle", None) for c in ("coupler_a", "coupler_b")]
    spread = [0.0, 0.0]
    if fab is not None and fab.distribution is not None:
        name = "coupler_gap_deviation"
        lo, hi = (
            comp.coupler_thetas(  # type: ignore[attr-defined]
                {
                    **prm,
                    name: ResolvedParam(name, _sample(fab.distribution, 0.0, z), None, "design", "prior"),
                },
                nb.env,
                lam,
            )
            for z in (-1.0, 1.0)
        )
        spread = [abs(hi[k] - lo[k]) / 2.0 for k in (0, 1)]
    sigma = [
        r.uncertainty_si if r is not None and r.uncertainty_si else s
        for r, s in zip(known, spread, strict=True)
    ]
    return (float(centre[0]), float(centre[1])), (float(sigma[0]), float(sigma[1]))


def _resolve_couplers(
    solutions: Sequence[tuple[float, float]],
    stat: tuple[float, float],
    prior: tuple[tuple[float, float], tuple[float, float]],
) -> tuple[Parameter, Parameter]:
    """選出最接近模型的解；模型排除不了的其他解計入 σ。
    Pick the solution nearest the model; solutions the model cannot rule out widen σ.

    與模型的距離以事前標準差計；最近的解本身離模型較遠時，以那個距離為標準差（模型比它宣稱的更不準）。
    距離在 ``_BRANCH_SIGMAS`` 以內的解都還可能是真的，所以 σ² = σ_stat² +（到最遠的可能解的差）²。
    Distances are in prior σ; when even the nearest solution lies further away, that distance is the
    σ (the model is less accurate than it claims). Every solution within ``_BRANCH_SIGMAS`` may be the
    true one, so σ² = σ_stat² + (difference to the furthest possible solution)².
    """
    centre, sigma = prior

    def miss(q: tuple[float, float]) -> float:
        return max(abs(q[0] - centre[0]), abs(q[1] - centre[1]))

    # 平手時（設計在正中間）取列在前面的解：a ≥ b、a + b ≤ π/2 / ties go to the first listed solution
    best = min(solutions, key=lambda q: round(miss(q), 9))
    width = max(miss(best), *sigma, *stat)
    alive = [q for q in solutions if miss(q) <= _BRANCH_SIGMAS * width]
    sig = [math.hypot(stat[k], max(abs(q[k] - best[k]) for q in alive)) for k in (0, 1)]
    return Parameter(best[0], sig[0], "rad"), Parameter(best[1], sig[1], "rad")


def mzi_fringe(
    session: LabSession,
    targets: Sequence[str] | None = None,
    points: int = 41,
    shots: int = 20_000,
    **_: Any,
) -> list[RoutineResult]:
    """掃描內部加熱功率，擬合 cos² 條紋：φ offset、P_π、可見度（耦合角）與端到端效率。

    Sweep the internal heater power and fit the cos² fringe: φ offset, P_π, visibility (coupling
    angles) and end-to-end efficiencies. 外部相位對單軌輸入的強度沒有影響，維持 0 /
    the external phase does not affect single-rail intensities and stays at 0.

    單軌條紋只決定 X、Y（可見度）：兩個耦合角的四組解 (a, b)、(b, a)、(π/2 − b, π/2 − a)、
    (π/2 − a, π/2 − b) 給出同一條紋。寫入的是最接近模型的一組；設計與製程公差排除不了的其他解計入
    耦合角的 σ，全部的解在 ``data["coupling_angle_solutions"]``。要分辨它們，需以其他量測把
    ``coupling_angle`` 寫入校正（之後的執行會沿用那個分支）。
    A single-rail fringe only fixes X and Y (the visibility): the four pairs of coupler angles
    (a, b), (b, a), (π/2 − b, π/2 − a), (π/2 − a, π/2 − b) give the same fringe. The pair nearest the
    model is written; pairs that the design and its fabrication tolerance cannot rule out are
    included in the σ of the angles, and ``data["coupling_angle_solutions"]`` lists all of them. To
    tell them apart, put a ``coupling_angle`` measured another way into the calibration (later runs
    keep that branch).

    寫入 / writes: ``internal_phase.offset``、``internal_phase.power_per_pi``、
    ``coupler_a.coupling_angle``、``coupler_b.coupling_angle``，以及兩個探測器的
    ``system_efficiency``（把端到端效率與模型的比值折算到探測器上）/ and both detectors'
    ``system_efficiency`` (the ratio of measured to modelled end-to-end efficiency folded into the
    detector).
    """
    out = []
    for path in _mzi_paths(session.model):
        if (targets is not None and path.mzi not in targets) or not session.available(path.mzi):
            continue
        lam = session.wavelength(path.source)
        ppi0 = _power_per_pi_guess(session.model, path.mzi, lam)
        powers = _heater_powers(session.model, f"{path.mzi}.internal_phase", 2.6 * ppi0, points)
        dets = (path.det_out0, path.det_out1)
        base = {f"{path.mzi}.external_phase.power": 0.0}
        key = f"{path.mzi}.internal_phase.power"
        counts = session.scan(path.mzi, [path.source], dets, [{**base, key: float(p)} for p in powers], shots)
        session.restore()
        powers = _control(counts, key)
        cells = _cells(counts)
        n = _shots(counts)
        g = _pgf(session.model, session, path.source, base)
        win = session.pir([path.source], dets, base).windows()
        a0, a1 = _dark_probability(session, win, dets[0]), _dark_probability(session, win, dets[1])
        fit = _fringe_fit(path, powers, cells, n, g, a0, a1, ppi0)
        out.append(_fringe_result(session, path, fit, powers, cells, int(n.sum()), g, a0, a1))
    return out


def _fringe_result(
    session: LabSession,
    path: _MZIPath,
    fit: CountFit,
    powers: NDArray[np.float64],
    cells: NDArray[np.float64],
    shots_used: int,
    g: Callable[[Any], Any],
    a0: float,
    a1: float,
) -> RoutineResult:
    solutions, stat = _fringe_angles(fit)
    angle_a, angle_b = _resolve_couplers(solutions, stat, _coupler_prior(session, path))
    params = {
        "offset": Parameter(_wrap(fit["offset"]), fit.sigma("offset"), "rad"),
        "power_per_pi": Parameter(fit["power_per_pi"], fit.sigma("power_per_pi"), "W"),
        "X": Parameter(fit["X"], fit.sigma("X")),
        "Y": Parameter(fit["Y"], fit.sigma("Y")),
        "coupling_angle_a": angle_a,
        "coupling_angle_b": angle_b,
        "visibility_out0": Parameter(*fit.propagate(lambda v: v[3] / (1.0 + abs(v[2])))),
        f"end_to_end_efficiency.{path.det_out0}": Parameter(fit["eff0"], fit.sigma("eff0")),
        f"end_to_end_efficiency.{path.det_out1}": Parameter(fit["eff1"], fit.sigma("eff1")),
    }
    m = path.mzi
    # 元件模型在校正 offset 之外仍加上晶片溫度項（L2+）；寫入的 offset 須扣除它，使模型相位 = 擬合相位。
    # The component adds the chip-temperature term (L2+) on top of a calibrated offset; subtract it so
    # that the modelled phase equals the fitted one.
    extra = _mzi_extra_phase(session, path)
    offset = Parameter(_wrap(params["offset"].value - extra), params["offset"].sigma, "rad")
    entries = {
        f"{m}.internal_phase.offset": offset,
        f"{m}.internal_phase.power_per_pi": params["power_per_pi"],
        f"{m}.coupler_a.coupling_angle": params["coupling_angle_a"],
        f"{m}.coupler_b.coupling_angle": params["coupling_angle_b"],
    }
    # 探測器效率：以更新後的模型計算端到端效率，比值折算到探測器 / fold the efficiency ratio into the detector
    probe = session.model.with_calibration(
        _overlay_of(session.model, entries), session.model.device.reference_time
    )
    sub = session.derive(model=probe)
    model_eff = _model_end_to_end(sub, path, g, a0, a1)
    for det, key in ((path.det_out0, "eff0"), (path.det_out1, "eff1")):
        eta = probe.resolve(f"{det}.system_efficiency").value_si
        ratio = fit[key] / model_eff[det]
        val, sig = eta * ratio, eta * fit.sigma(key) / model_eff[det]
        entries[f"{det}.system_efficiency"] = Parameter(min(val, 1.0), sig)
    return RoutineResult(
        "mzi_fringe",
        m,
        params,
        entries,
        chi2_red=fit.chi2_red,
        shots=shots_used,
        data={"power_w": powers, "cells": cells, "coupling_angle_solutions": np.array(solutions)},
        dof=fit.dof,
    )


def _mzi_extra_phase(session: LabSession, path: _MZIPath) -> float:
    """模型 MZI 在 offset = 0、P = 0 時的內部相位（晶片溫度等附加項）/ the model's internal phase at zero
    offset and power (chip temperature and other additive terms)."""
    from qcsope.hardware.device import ResolvedParam

    nb = session.builder({f"{path.mzi}.internal_phase.power": 0.0}, path.source)
    comp = nb.model(path.mzi)
    prm = dict(nb.params(path.mzi))
    prm["internal_phase.offset"] = ResolvedParam(
        f"{path.mzi}.internal_phase.offset", 0.0, None, "calibration", "probe"
    )
    if "internal_phase.power_per_pi" not in prm:
        ppi = _power_per_pi_guess(session.model, path.mzi, session.wavelength(path.source))
        prm["internal_phase.power_per_pi"] = ResolvedParam(
            f"{path.mzi}.internal_phase.power_per_pi", ppi, None, "calibration", "probe"
        )
    phi_int, _ = comp.phases(prm, nb.env, session.wavelength(path.source))  # type: ignore[attr-defined]
    return float(phi_int)


def _model_end_to_end(
    session: LabSession, path: _MZIPath, g: Callable[[Any], Any], a0: float, a1: float
) -> dict[str, float]:
    """模型的端到端效率（以同一擬合模型擬合模型的精確機率）/ modelled end-to-end efficiencies."""
    ppi0 = _power_per_pi_guess(session.model, path.mzi, session.wavelength(path.source))
    powers = np.linspace(0.0, 2.0 * ppi0, 9)
    dets = (path.det_out0, path.det_out1)
    big = 1e12
    cells = np.array(
        [
            exact_cells(
                session,
                [path.source],
                dets,
                {f"{path.mzi}.internal_phase.power": float(p), f"{path.mzi}.external_phase.power": 0.0},
            )
            for p in powers
        ]
    )
    # 編碼 0=00, 1=10, 2=01, 3=11（d0 為最低位）與 _cells 相同 / same cell order as _cells
    fit = _fringe_fit(path, powers, cells * big, np.full(len(powers), big), g, a0, a1, ppi0)
    return {dets[0]: fit["eff0"], dets[1]: fit["eff1"]}


def _overlay_of(model: RealizedDevice, entries: Mapping[str, Parameter]) -> Any:
    from qcsope.calibration.calset import overlay_from_entries

    return overlay_from_entries(model, entries, (), "probe")


# ------------------------------------------------------------------------------------- thermal_crosstalk
def _heater_dphi_dt(model: RealizedDevice, mzi: str, wavelength_m: float) -> float:
    from qcsope.physics.components.phase_shifter import heater_from_params
    from qcsope.physics.models import build_component, component_params

    m = build_component(model, mzi)
    h = heater_from_params(component_params(model, mzi), "control.internal_phase.", m.settings)
    return h.phase_per_kelvin(wavelength_m)


def thermal_crosstalk(
    session: LabSession,
    heater_levels: int = 5,
    points: int = 21,
    shots: int = 10_000,
    **_: Any,
) -> list[RoutineResult]:
    """逐一加熱、量測鄰近 MZI 的相位：R_th[target, heater]（spec §7.4）。

    Heat one shifter and measure the neighbour's fringe phase: R_th[target, heater] (spec §7.4).
    ``R_th = c / (dφ/dT)``，c 為鄰居相位對加熱功率的斜率（rad/W），dφ/dT = 2π (dn/dT) L / λ 取自
    相移器設計 / c is the slope of the neighbour's phase versus heater power and dφ/dT comes from the
    shifter design. 熱串擾只在 L2 起的 MZI 模型中生效 / crosstalk acts from the L2 MZI model on.
    """
    paths = {p.mzi: p for p in _mzi_paths(session.model)}
    out = []
    for link in session.model.crosstalk_links():
        tgt_mzi, tgt_shifter = link.target.split(".", 1)
        heat_mzi, heat_shifter = link.heater.split(".", 1)
        if tgt_mzi not in paths or tgt_shifter != "internal_phase" or heat_mzi == tgt_mzi:
            continue
        name = f"{link.heater}->{link.target}"
        if not session.available(name):
            continue
        path = paths[tgt_mzi]
        lam = session.wavelength(path.source)
        ppi_b = _power_per_pi_guess(session.model, tgt_mzi, lam)
        ppi_a = _power_per_pi_guess(session.model, heat_mzi, lam) if heat_mzi in paths else ppi_b
        p_heat = _heater_powers(session.model, link.heater, 3.0 * ppi_a, heater_levels)
        p_b = _heater_powers(session.model, f"{tgt_mzi}.internal_phase", 2.6 * ppi_b, points)
        dets = (path.det_out0, path.det_out1)
        key_a, key_b = f"{heat_mzi}.{heat_shifter}.power", f"{tgt_mzi}.internal_phase.power"
        grid = [
            {key_a: float(pa), key_b: float(pb), f"{tgt_mzi}.external_phase.power": 0.0}
            for pa in p_heat
            for pb in p_b
        ]
        rows = session.scan(name, [path.source], dets, grid, shots)
        session.restore()
        pa_all, pb_all = _control(rows, key_a), _control(rows, key_b)
        cells = _cells(rows)
        n = _shots(rows)
        g = _pgf(session.model, session, path.source, {})
        win = session.pir([path.source], dets, {}).windows()
        a0, a1 = _dark_probability(session, win, dets[0]), _dark_probability(session, win, dets[1])
        fit = _fringe_fit(path, pb_all, cells, n, g, a0, a1, ppi_b, extra=pa_all)
        if fit.sigma("crosstalk") * float(np.max(pa_all)) >= math.pi / math.sqrt(3.0):
            # 掃描範圍內的相位移完全未知 / the phase shift within the scan is entirely unknown
            raise CalibrationError(
                "CAL-E001",
                f"{name}：資料無法決定熱串擾（± {fit.sigma('crosstalk'):.2g} rad/W）",
                f"{name}: the data do not determine the thermal crosstalk (± {fit.sigma('crosstalk'):.2g} rad/W)",
                "確認光有到達探測器，再增加 shots 或掃描點",
                "check that light reaches the detectors, then use more shots or scan points",
            )
        dphi_dt = _heater_dphi_dt(session.model, tgt_mzi, lam)
        r_th, r_sig = fit["crosstalk"] / dphi_dt, fit.sigma("crosstalk") / abs(dphi_dt)
        out.append(
            RoutineResult(
                "thermal_crosstalk",
                name,
                {
                    "r_th": Parameter(r_th, r_sig, "K/W"),
                    "phase_per_watt": Parameter(fit["crosstalk"], fit.sigma("crosstalk"), "rad/W"),
                },
                {},
                (CrosstalkLink(link.heater, link.target, r_th, r_sig, "calibration"),),
                fit.chi2_red,
                int(n.sum()),
                {"heater_w": pa_all, "power_w": pb_all, "cells": cells},
                dof=fit.dof,
            )
        )
    return out


# ------------------------------------------------------------------------------------- eo_vpi
@dataclass(frozen=True, slots=True)
class _EOPath:
    eo: str
    arm: str
    source: str
    dc_in: str
    dc_out: str
    det0: str
    det1: str


def _eo_paths(model: RealizedDevice) -> list[_EOPath]:
    g = model.device.graph
    out = []
    for cid, comp in sorted(model.device.components.items()):
        if comp.type != "eo_phase_modulator":
            continue
        ins = g.incoming(f"{cid}.in")
        outs = g.outgoing(f"{cid}.out")
        if not ins or not outs:
            continue
        dc_in, dc_out = ins[0].src.split(".", 1)[0], outs[0].dst.split(".", 1)[0]
        if model.device.components[dc_in].type != "directional_coupler":
            continue
        other = [e.dst.split(".", 1)[0] for e in g.outgoing(f"{dc_in}.out0") + g.outgoing(f"{dc_in}.out1")]
        arm = next((a for a in other if a != cid), None)
        src = _upstream_source(model, f"{dc_in}.in0") or _upstream_source(model, f"{dc_in}.in1")
        d0 = _downstream_detector(model, f"{dc_out}.out0")
        d1 = _downstream_detector(model, f"{dc_out}.out1")
        if arm and src and d0 and d1:
            out.append(_EOPath(cid, arm, src, dc_in, dc_out, d0, d1))
    return out


def _eo_relative_phase(session: LabSession, path: _EOPath) -> float:
    """模型在 V = 0、offset = 0 時 EO 臂相對另一臂的相位 / model phase of the EO arm vs the other arm."""
    nb = session.builder({f"{path.eo}.voltage": 0.0}, path.source)
    eo = nb.action(path.eo)
    arm = nb.action(path.arm)
    from qcsope.physics.base import ModeTransfer

    assert isinstance(eo, ModeTransfer)
    assert isinstance(arm, ModeTransfer)
    off = 0.0
    try:
        p = session.model.resolve(f"{path.eo}.offset")
        off = p.value_si if overrides_model(p) else 0.0
    except QCSOPEError:
        off = 0.0
    return float(np.angle(eo.matrix[0, 0]) - off - np.angle(arm.matrix[0, 0]))


def eo_vpi(session: LabSession, points: int = 41, shots: int = 20_000, **_: Any) -> list[RoutineResult]:
    """掃描 EO 電壓，擬合干涉條紋：V_π 與相位 offset / sweep the EO voltage: V_π and phase offset.

    寫入 / writes ``<eo>.v_pi`` 與 ``<eo>.offset``（使模型的條紋相位與量測一致）/ and ``<eo>.offset``
    (so the model's fringe phase matches the measurement).
    """
    out = []
    for path in _eo_paths(session.model):
        if not session.available(path.eo):
            continue
        v_pi0 = session.model.resolve(f"{path.eo}.v_pi").value_si
        volts = np.linspace(-1.3 * v_pi0, 1.3 * v_pi0, points)
        dets = (path.det0, path.det1)
        key = f"{path.eo}.voltage"
        counts = session.scan(path.eo, [path.source], dets, [{key: float(v)} for v in volts], shots)
        session.restore()
        volts = _control(counts, key)
        cells = _cells(counts)
        n = _shots(counts)
        g = _pgf(session.model, session, path.source, {})
        win = session.pir([path.source], dets, {}).windows()
        a0, a1 = _dark_probability(session, win, dets[0]), _dark_probability(session, win, dets[1])

        def model(theta: NDArray[np.float64]) -> NDArray[np.float64]:
            phi0, vpi, c0, c1, v0, v1 = theta
            psi = phi0 + math.pi * volts / vpi
            return _two_detector_cells(c0 * (1 + v0 * np.cos(psi)), c1 * (1 - v1 * np.cos(psi)), a0, a1, g)

        tot = cells.sum(axis=1)
        f0 = float(np.mean((cells[:, 1] + cells[:, 3]) / tot))
        f1 = float(np.mean((cells[:, 2] + cells[:, 3]) / tot))
        best, x0 = math.inf, None
        for phi0 in np.linspace(-math.pi, math.pi, 24, endpoint=False):
            for vpi in (0.85 * v_pi0, v_pi0, 1.15 * v_pi0):
                th = np.array([phi0, vpi, f0, f1, 0.9, 0.9])
                p = model(th)
                r = float(np.sum((cells - n[:, None] * p) ** 2 / np.maximum(n[:, None] * p, 1.0)))
                if r < best:
                    best, x0 = r, th
        assert x0 is not None

        def flat(
            theta: NDArray[np.float64], model: Callable[..., NDArray[np.float64]] = model
        ) -> NDArray[np.float64]:
            return np.asarray(model(theta) * n[:, None] / n.sum()).ravel()

        fit = multinomial_fit(
            ["offset", "v_pi", "c0", "c1", "vis0", "vis1"],
            flat,
            cells.ravel(),
            float(n.sum()),
            x0,
            (
                [-4 * math.pi, 0.3 * v_pi0, 1e-6, 1e-6, 0.0, -1.0],
                [4 * math.pi, 3 * v_pi0, 1.0, 1.0, 1.0, 1.0],
            ),
            groups=len(n),
        )
        phi_fit = _wrap(fit["offset"])
        # ψ = φ_rel + π（out0 在 φ_rel = π 時最大）/ out0 peaks at φ_rel = π
        cal_off = _wrap(phi_fit - math.pi - _eo_relative_phase(session, path))
        params = {
            "v_pi": Parameter(fit["v_pi"], fit.sigma("v_pi"), "V"),
            "fringe_phase": Parameter(phi_fit, fit.sigma("offset"), "rad"),
            "offset": Parameter(cal_off, fit.sigma("offset"), "rad"),
            "visibility_out0": Parameter(fit["vis0"], fit.sigma("vis0")),
            "visibility_out1": Parameter(fit["vis1"], fit.sigma("vis1")),
        }
        entries = {f"{path.eo}.v_pi": params["v_pi"], f"{path.eo}.offset": params["offset"]}
        out.append(
            RoutineResult(
                "eo_vpi",
                path.eo,
                params,
                entries,
                (),
                fit.chi2_red,
                int(n.sum()),
                {"volts": volts, "cells": cells},
                dof=fit.dof,
            )
        )
    return out


# ------------------------------------------------------------------------------------- HOM pairs
@dataclass(frozen=True, slots=True)
class _HOMPath:
    dc: str
    sources: tuple[str, str]
    detectors: tuple[str, str]
    stage: str | None
    stage_input: int
    tunable: str | None


def _upstream_chain(model: RealizedDevice, port: str) -> list[str]:
    chain: list[str] = []
    cur = port
    for _ in range(64):
        ins = model.device.graph.incoming(cur)
        if not ins:
            break
        cid = ins[0].src.split(".", 1)[0]
        chain.append(cid)
        comp = model.device.components[cid]
        inputs = [p.name for p in comp.ports if p.kind == "optical_in"]
        if len(inputs) != 1:
            break
        cur = f"{cid}.{inputs[0]}"
    return chain


def _hom_paths(model: RealizedDevice) -> list[_HOMPath]:
    out = []
    for cid, comp in sorted(model.device.components.items()):
        if comp.type != "directional_coupler":
            continue
        chains = [_upstream_chain(model, f"{cid}.in{k}") for k in (0, 1)]
        srcs = [
            next((c for c in ch if model.device.components[c].type == "qd_single_photon_source"), None)
            for ch in chains
        ]
        if srcs[0] is None or srcs[1] is None or srcs[0] == srcs[1]:
            continue
        d0 = _downstream_detector(model, f"{cid}.out0")
        d1 = _downstream_detector(model, f"{cid}.out1")
        if d0 is None or d1 is None:
            continue
        stage, stage_in = None, -1
        for k, ch in enumerate(chains):
            for c in ch:
                if model.device.components[c].type == "free_space_path" and model.device.runtime_state().has(
                    f"{c}.delay_stage"
                ):
                    stage, stage_in = c, k
        tunable = None
        for s in srcs:
            assert s is not None
            if model.device.runtime_state().has(f"{s}.stark_voltage"):
                try:
                    if model.resolve(f"{s}.stark_tuning_coefficient").value_si == 0.0:
                        continue  # 電壓改變不了頻率 / the voltage does not move the frequency
                except QCSOPEError:
                    continue
                tunable = s
        out.append(_HOMPath(cid, (srcs[0], srcs[1]), (d0, d1), stage, stage_in, tunable))
    return out


def _arrivals(session: LabSession, path: _HOMPath, controls: Mapping[str, float]) -> tuple[float, float]:
    nb = session.builder(controls, path.sources[0])
    from qcsope.engines.t0.network import PortMode

    starts = []
    for s in path.sources:
        em = nb.action(s)
        assert isinstance(em, SourceEmission)
        starts.append(PortMode(f"{s}.{em.modes_out[0]}", em.polarization.get(em.modes_out[0], "")))
    net = nb.network(starts)
    return float(net.input_delays_s[0]), float(net.input_delays_s[1])


def _zero_delay(session: LabSession, path: _HOMPath, controls: Mapping[str, float]) -> tuple[float, float]:
    """模型的零延遲平移台位置與 dt/dx / the model's zero-delay stage position and dt/dx."""
    assert path.stage is not None
    key = f"{path.stage}.delay_stage"
    a0 = _arrivals(session, path, {**controls, key: 0.0})
    a1 = _arrivals(session, path, {**controls, key: 1e-3})
    k = path.stage_input
    slope = (a1[k] - a0[k]) / 1e-3
    other = a0[1 - k]
    return (other - a0[k]) / slope, slope


def _aligned_voltage(session: LabSession, path: _HOMPath) -> dict[str, float]:
    """模型中使兩個量子點頻率相同的 Stark 電壓 / Stark voltage that aligns the model's dots."""
    if path.tunable is None:
        return {}
    from qcsope.physics.models import build_component, component_params

    ref = next(s for s in path.sources if s != path.tunable)
    nu = {}
    for s in path.sources:
        m = build_component(session.model, s)
        prm = component_params(session.model, s)
        nu[s] = m.center_frequency(prm, session.model.resolve(f"{s}.wavelength").value_si)  # type: ignore[attr-defined]
    k = session.model.resolve(f"{path.tunable}.stark_tuning_coefficient").value_si
    v_now = session.model.device.runtime_state().get(f"{path.tunable}.stark_voltage")
    return {f"{path.tunable}.stark_voltage": (nu[ref] - nu[path.tunable]) / k + v_now}


def _coincidence_fit(
    names: Sequence[str],
    shape: Callable[[NDArray[np.float64], NDArray[np.float64]], NDArray[np.float64]],
    x: NDArray[np.float64],
    k: NDArray[np.float64],
    n: NDArray[np.float64],
    x0: Sequence[float],
    bounds: tuple[Sequence[float], Sequence[float]],
) -> CountFit:
    return fit_counts(names, lambda th: shape(th, x), k, n, x0, bounds)


#: 視為看到 HOM dip 所需的可見度顯著性（σ）：位置也是擬合的，平坦資料裡最深的起伏常有 2–3σ / visibility
#: significance (σ) that counts as a dip: its position is fitted too, and the deepest fluctuation of flat
#: data is often 2–3σ
_DIP_SIGMAS = 5.0


def _require_dip(fit: CountFit, position: str, x: NDArray[np.float64], target: str) -> None:
    """沒有看到落在掃描範圍內的 dip 時為 CAL-E001 / CAL-E001 unless a dip was seen inside the scan.

    平坦的資料也能擬合出一個位置，把它寫入校正會把元件移到隨機的地方。
    Flat data also fit some position; writing it into the calibration would move the component to a
    random place.
    """
    vis, sigma, where = fit["visibility"], fit.sigma("visibility"), fit[position]
    if vis < _DIP_SIGMAS * sigma:
        raise CalibrationError(
            "CAL-E001",
            f"{target} 的掃描沒有看到 HOM dip（可見度 {vis:.3g} ± {sigma:.2g}，需要 {_DIP_SIGMAS:g}σ）",
            f"no HOM dip in the scan of {target} (visibility {vis:.3g} ± {sigma:.2g}, {_DIP_SIGMAS:g}σ needed)",
            hint_zh="先使兩個光源頻率一致（source_tuning），或增加 shots",
            hint_en="align the two sources first (source_tuning) or use more shots",
        )
    lo, hi = np.sort(x)[[1, -2]]
    if not lo <= where <= hi:
        raise CalibrationError(
            "CAL-E001",
            f"{target} 的 HOM dip 最低點在掃描範圍的邊緣，位置無法決定",
            f"the minimum of the HOM dip of {target} is at the edge of the scan, so its position is unknown",
            hint_zh="擴大掃描範圍",
            hint_en="widen the scan",
        )


def hom_dip(
    session: LabSession, points: int = 41, shots: int = 20_000, span_taus: float = 3.0, **_: Any
) -> list[RoutineResult]:
    """掃描延遲台，擬合 HOM dip：零延遲位置 x0、可見度 V、相干時間 T / sweep the delay stage.

    擬合在無因次座標 u = (x − x_model)·(dt/dx)/τ 中進行（參數皆為 O(1)）。
    The fit runs in the dimensionless coordinate u = (x − x_model)·(dt/dx)/τ (all parameters O(1)).

    寫入 / writes ``<path>.length``（使模型的零延遲位置與量測一致）/ so the model's zero delay matches.

    Raises:
        CalibrationError: CAL-E001，沒有看到顯著且在掃描範圍內的 dip / no significant dip inside the scan.
    """
    out = []
    for path in _hom_paths(session.model):
        if path.stage is None or not session.available(path.dc):
            continue
        sub = session.derive(window_s=max(session.window_s, 4e-9))
        tune = _aligned_voltage(sub, path)
        x_model, slope = _zero_delay(sub, path, tune)
        tau = session.model.resolve(f"{path.sources[0]}.radiative_lifetime").value_si
        scale = tau / slope  # 1 個 τ 對應的平移量 / stage travel per τ
        us = np.linspace(-span_taus, span_taus, points)
        xs = x_model + us * scale
        key = f"{path.stage}.delay_stage"
        plan = [{**tune, key: float(x)} for x in xs]
        counts = sub.scan(path.dc, list(path.sources), path.detectors, plan, shots)
        sub.restore()
        xs = _control(counts, key)
        us = (xs - x_model) / scale
        k = np.array([c.coincidences(*path.detectors) for c in counts], dtype=float)
        n = _shots(counts)

        # 兩個指數波包的重疊 |⟨a|b⟩|² 在 Δt 兩側以不同速率衰減（較晚到達者的 γ），故兩側各一個寬度。
        # The overlap of two exponential wavepackets decays on each side of Δt = 0 with the rate of the
        # later photon, hence one width per side.
        def shape(th: NDArray[np.float64], u: NDArray[np.float64]) -> NDArray[np.float64]:
            a, vis, u0, tp, tm = th
            d = u - u0
            return np.asarray(a * (1.0 - vis * np.exp(-np.where(d >= 0.0, d / tp, -d / tm))))

        a_guess = float(np.max(k / n))
        norm = _coincidence_fit(
            ["A", "visibility", "u0", "t_plus", "t_minus"],
            shape,
            us,
            k,
            n,
            [a_guess, 0.8, float(us[int(np.argmin(k / n))]) + 0.01, 1.0, 1.0],
            ([0.0, 0.0, float(np.min(us)), 0.05, 0.05], [1.0, 1.0, float(np.max(us)), 20.0, 20.0]),
        )
        _require_dip(norm, "u0", us, path.dc)
        x0, x0_sig = x_model + norm["u0"] * scale, norm.sigma("u0") * scale
        t_mean, t_sig = norm.propagate(lambda v: 0.5 * (v[3] + v[4]) * tau)
        fit = {"x0": x0, "T": t_mean, "visibility": norm["visibility"]}
        sig = {"x0": x0_sig, "T": t_sig, "visibility": norm.sigma("visibility")}
        length = session.model.resolve(f"{path.stage}.length").value_si
        # 模型零延遲移到 x0：路徑長度改變 x_model − x0 / move the model's zero delay to x0
        new_len = length + (x_model - fit["x0"])
        params = {
            "zero_delay_position": Parameter(fit["x0"], sig["x0"], "m"),
            "visibility": Parameter(fit["visibility"], sig["visibility"]),
            "coherence_time": Parameter(fit["T"], sig["T"], "s"),
            "path_length": Parameter(new_len, sig["x0"], "m"),
        }
        out.append(
            RoutineResult(
                "hom_dip",
                path.dc,
                params,
                {f"{path.stage}.length": params["path_length"]},
                (),
                norm.chi2_red,
                int(n.sum()),
                {"stage_m": xs, "coincidences": k, "shots": n},
                dof=norm.dof,
            )
        )
    return out


def source_tuning(
    session: LabSession,
    coarse_points: int = 101,
    coarse_shots: int = 4_000,
    points: int = 41,
    shots: int = 20_000,
    v_range: float = 2.5,
    **_: Any,
) -> list[RoutineResult]:
    """Stark 掃描使兩個量子點頻率一致：調諧電壓 V*、Stark 係數 k / align two dots by a Stark scan.

    先粗掃找到 HOM 符合計數的最低點，再細掃擬合 Lorentzian（寬度 w = γ / (2π k)）。
    A coarse scan finds the HOM coincidence minimum; a fine scan fits a Lorentzian (w = γ / (2π k)).
    dip 對電壓對稱，量不到 k 的正負號，所以沿用模型的正負號 / the dip is symmetric in voltage and does
    not show the sign of k, so the model's sign is kept.
    寫入 / writes ``<qd>.stark_tuning_coefficient`` 與 ``<qd>.center_frequency_offset = −k V*``。

    Raises:
        CalibrationError: CAL-E001，沒有看到顯著且在掃描範圍內的 dip / no significant dip inside the scan.
    """
    out = []
    for path in _hom_paths(session.model):
        if path.tunable is None or not session.available(path.tunable):
            continue
        sub = session.derive(window_s=max(session.window_s, 4e-9))
        delay = {}
        if path.stage is not None:
            delay = {f"{path.stage}.delay_stage": _zero_delay(sub, path, {})[0]}
        key = f"{path.tunable}.stark_voltage"
        vs = np.linspace(-v_range, v_range, coarse_points)
        srcs = list(path.sources)
        coarse = sub.scan(
            f"{path.tunable}:coarse",
            srcs,
            path.detectors,
            [{**delay, key: float(v)} for v in vs],
            coarse_shots,
        )
        vs, nc = _control(coarse, key), _shots(coarse)
        kc = np.array([c.coincidences(*path.detectors) for c in coarse], dtype=float)
        # 以三點平滑找最低點 / smoothed minimum
        smooth = np.convolve(kc / nc, np.ones(3) / 3.0, mode="same")
        v_c = float(vs[int(np.argmin(smooth[1:-1])) + 1])
        tau = session.model.resolve(f"{path.tunable}.radiative_lifetime").value_si
        k0 = session.model.resolve(f"{path.tunable}.stark_tuning_coefficient").value_si
        sign = math.copysign(1.0, k0)
        w0 = 1.0 / (2.0 * math.pi * tau * abs(k0))
        xs = v_c + np.linspace(-8 * w0, 8 * w0, points)
        fine = sub.scan(path.tunable, srcs, path.detectors, [{**delay, key: float(v)} for v in xs], shots)
        sub.restore()
        xs = _control(fine, key)
        k = np.array([c.coincidences(*path.detectors) for c in fine], dtype=float)
        n = _shots(fine)

        def shape(th: NDArray[np.float64], x: NDArray[np.float64]) -> NDArray[np.float64]:
            a, vis, v0, w = th
            return np.asarray(a * (1.0 - vis * w * w / (w * w + (x - v0) ** 2)))

        a_guess = float(np.max(kc / nc))
        fit = _coincidence_fit(
            ["A", "visibility", "v_star", "width"],
            shape,
            xs,
            k,
            n,
            [a_guess, 0.8, v_c, w0],
            ([0.0, 0.0, float(np.min(xs)), 0.1 * w0], [1.0, 1.0, float(np.max(xs)), 10 * w0]),
        )
        _require_dip(fit, "v_star", xs, path.tunable)
        k_fit, k_sig = fit.propagate(lambda v: sign / (2.0 * math.pi * tau * v[3]))
        off, off_sig = fit.propagate(lambda v: -sign * v[2] / (2.0 * math.pi * tau * v[3]))
        params = {
            "tuning_voltage": Parameter(fit["v_star"], fit.sigma("v_star"), "V"),
            "stark_tuning_coefficient": Parameter(k_fit, k_sig, "Hz/V"),
            "center_frequency_offset": Parameter(off, off_sig, "Hz"),
            "visibility": Parameter(fit["visibility"], fit.sigma("visibility")),
        }
        entries = {
            f"{path.tunable}.stark_tuning_coefficient": params["stark_tuning_coefficient"],
            f"{path.tunable}.center_frequency_offset": params["center_frequency_offset"],
        }
        out.append(
            RoutineResult(
                "source_tuning",
                path.tunable,
                params,
                entries,
                (),
                fit.chi2_red,
                int(nc.sum() + n.sum()),
                {"volts": xs, "coincidences": k, "coarse_volts": vs, "coarse_coincidences": kc},
                dof=fit.dof,
            )
        )
    return out


# ------------------------------------------------------------------------------------- polarization
@dataclass(frozen=True, slots=True)
class _PolPath:
    source: str
    plates: tuple[str, ...]  # 由光源往 PBS 的順序 / in order from the source to the PBS
    pbs: str
    det_t: str
    det_r: str
    herald: str | None


_PLATES = ("half_wave_plate", "quarter_wave_plate")


def _pol_paths(model: RealizedDevice) -> list[_PolPath]:
    out = []
    for cid, comp in sorted(model.device.components.items()):
        if comp.type != "polarizing_beam_splitter":
            continue
        chain = _upstream_chain(model, f"{cid}.in")
        src = next((c for c in chain if model.device.components[c].type == "spdc_source"), None)
        if src is None:
            src = next(
                (c for c in chain if model.device.components[c].type == "qd_single_photon_source"), None
            )
        if src is None:
            continue
        plates = tuple(reversed([c for c in chain if model.device.components[c].type in _PLATES]))
        d_t = _downstream_detector(model, f"{cid}.out_t")
        d_r = _downstream_detector(model, f"{cid}.out_r")
        if d_t is None or d_r is None:
            continue
        herald = None
        if model.device.components[src].type == "spdc_source":
            herald = _downstream_detector(model, f"{src}.idler")
        out.append(_PolPath(src, plates, cid, d_t, d_r, herald))
    return out


def _pbs_leakage(session: LabSession, path: _PolPath) -> tuple[float, float]:
    """模型 PBS 的 (ε_p, ε_s)：H 漏到 r、V 漏到 t 的比例 / the model PBS leakages."""
    nb = session.builder({}, path.source)
    act = nb.action(path.pbs)
    from qcsope.physics.base import ModeTransfer

    assert isinstance(act, ModeTransfer)
    m = np.abs(act.matrix) ** 2  # 列：out_t.H, out_t.V, out_r.H, out_r.V；行：in.H, in.V
    eps_p = float(m[2, 0] / (m[0, 0] + m[2, 0]))
    eps_s = float(m[1, 1] / (m[1, 1] + m[3, 1]))
    return eps_p, eps_s


def _input_jones(session: LabSession, source: str) -> NDArray[np.complex128]:
    nb = session.builder({}, source)
    em = nb.action(source)
    assert isinstance(em, SourceEmission)
    pol = em.polarization.get(em.modes_out[0], "H")
    return np.array([1.0, 0.0], dtype=complex) if pol != "V" else np.array([0.0, 1.0], dtype=complex)


def _plate_model(session: LabSession, plate: str, lam: float) -> tuple[float, float]:
    """(Γ_model(λ), Γ_model(λ_design))，不含已有的 retardance 校正 / modelled retardances without calibration."""
    from qcsope.physics.models import build_component, component_params

    m = build_component(session.model, plate)
    prm = {k: v for k, v in component_params(session.model, plate).items() if k != "retardance"}
    env = EnvironmentModel.from_device(session.model).nominal()
    lam_d = session.model.resolve(f"{plate}.design_wavelength").value_si
    return m.retardance(prm, env, lam), m.retardance(prm, env, lam_d)  # type: ignore[attr-defined]


def waveplate_offset(
    session: LabSession, grid: int = 9, shots: int = 40_000, **_: Any
) -> list[RoutineResult]:
    """二維掃描波片角度，以 Jones 模型 + 模型 PBS 擬合每片波片的角度偏移 δ 與相位差 Γ。

    Sweep the wave-plate angles on a 2D grid and fit, with the Jones model and the model PBS, each
    plate's angle offset δ and retardance Γ (plus the two end-to-end efficiencies).

    寫入 / writes ``<plate>.angle_offset`` 與 ``<plate>.retardance``（換算到設計波長 / referred to the
    design wavelength, as the plate model expects).
    """
    from qcsope.physics.components.waveplate import jones_waveplate

    out = []
    for path in _pol_paths(session.model):
        if not path.plates or len(path.plates) > 2 or not session.available(",".join(path.plates)):
            continue
        lam = session.wavelength(path.source)
        nominal = [
            math.pi if session.model.device.components[p].type == "half_wave_plate" else math.pi / 2
            for p in path.plates
        ]
        spans = [math.pi / 2 if g == math.pi else math.pi for g in nominal]
        axes = [np.linspace(0.0, sp, grid, endpoint=False) for sp in spans]
        mesh = np.array(np.meshgrid(*axes, indexing="ij")).reshape(len(axes), -1).T
        dets = (path.det_t, path.det_r)
        keys = [f"{p}.fast_axis_angle" for p in path.plates]
        plan = [dict(zip(keys, map(float, row), strict=True)) for row in mesh]
        counts = session.scan(",".join(path.plates), [path.source], dets, plan, shots)
        session.restore()
        mesh = np.stack([_control(counts, k) for k in keys], axis=1)
        n = _shots(counts)
        cells = _cells(counts)
        n_pts = len(mesh)
        g = _pgf(session.model, session, path.source, {})
        win = session.pir([path.source], dets, {}).windows()
        a0, a1 = _dark_probability(session, win, dets[0]), _dark_probability(session, win, dets[1])
        eps_p, eps_s = _pbs_leakage(session, path)
        e_in = _input_jones(session, path.source)
        n_pl = len(path.plates)

        def model(theta: NDArray[np.float64]) -> NDArray[np.float64]:
            off, gam, ct, cr = theta[:n_pl], theta[n_pl : 2 * n_pl], theta[2 * n_pl], theta[2 * n_pl + 1]
            ph = np.empty(n_pts)
            for i, row in enumerate(mesh):
                e = e_in
                for j in range(n_pl):
                    e = jones_waveplate(float(row[j] + off[j]), float(gam[j])) @ e
                ph[i] = abs(e[0]) ** 2
            pv = 1.0 - ph
            qt = ct * ((1.0 - eps_p) * ph + eps_s * pv)
            qr = cr * (eps_p * ph + (1.0 - eps_s) * pv)
            return _two_detector_cells(qt, qr, a0, a1, g)

        tot = cells.sum(axis=1)
        ct0 = float(np.max((cells[:, 1] + cells[:, 3]) / tot))
        cr0 = float(np.max((cells[:, 2] + cells[:, 3]) / tot))
        g1 = 1.0 - float(g(np.array([0.0]))[0])  # P(n ≥ 1)
        x0 = [0.0] * n_pl + nominal + [min(ct0 / g1, 1.0), min(cr0 / g1, 1.0)]
        lo = [-0.3] * n_pl + [0.5 * v for v in nominal] + [1e-6, 1e-6]
        hi = [0.3] * n_pl + [1.5 * v for v in nominal] + [1.0, 1.0]

        def flat(
            theta: NDArray[np.float64], model: Callable[..., NDArray[np.float64]] = model
        ) -> NDArray[np.float64]:
            return np.asarray(model(theta) * n[:, None] / n.sum()).ravel()

        names = (
            [f"offset.{p}" for p in path.plates] + [f"retardance.{p}" for p in path.plates] + ["c_t", "c_r"]
        )
        fit = multinomial_fit(names, flat, cells.ravel(), float(tot.sum()), x0, (lo, hi), groups=n_pts)
        params: dict[str, Parameter] = {}
        entries: dict[str, Parameter] = {}
        for p in path.plates:
            off = Parameter(fit[f"offset.{p}"], fit.sigma(f"offset.{p}"), "rad")
            gam = Parameter(fit[f"retardance.{p}"], fit.sigma(f"retardance.{p}"), "rad")
            g_lam, g_d = _plate_model(session, p, lam)
            params[f"{p}.angle_offset"] = off
            params[f"{p}.retardance_at_wavelength"] = gam
            entries[f"{p}.angle_offset"] = off
            entries[f"{p}.retardance"] = Parameter(gam.value * g_d / g_lam, gam.sigma * g_d / g_lam, "rad")
        params["end_to_end_t"] = Parameter(fit["c_t"], fit.sigma("c_t"))
        params["end_to_end_r"] = Parameter(fit["c_r"], fit.sigma("c_r"))
        out.append(
            RoutineResult(
                "waveplate_offset",
                ",".join(path.plates),
                params,
                entries,
                (),
                fit.chi2_red,
                int(n.sum()),
                {"angles_rad": mesh, "cells": cells},
                dof=fit.dof,
            )
        )
    return out


# ------------------------------------------------------------------------------------- detector_efficiency
def _pair_pgf(session: LabSession, source: str) -> Callable[[Any, Any], Any]:
    """光子對的聯合 PGF G(x, y) = Σ p(n_s, n_i) x^n_s y^n_i（模型光源）/ joint PGF of the model source."""
    nb = session.builder({}, source)
    em = nb.action(source)
    assert isinstance(em, SourceEmission)
    cfg = np.array([c[:2] if len(c) >= 2 else (c[0], 0) for c in em.distribution], dtype=float)
    ps = np.array(list(em.distribution.values()), dtype=float)

    def g(x: Any, y: Any) -> Any:
        return float(
            np.sum(ps * np.asarray(x, dtype=float) ** cfg[:, 0] * np.asarray(y, dtype=float) ** cfg[:, 1])
        )

    return g


def _herald_cells(
    q: Sequence[float] | NDArray[np.float64], a: Sequence[float], scale: float, g: Callable[[Any, Any], Any]
) -> NDArray[np.float64]:
    """三個探測器（t, r, herald）的 8 格機率（d0 為最低位）；泵浦縮放 G_s = G^s。

    Eight cell probabilities for (t, r, herald), d0 the low bit; pump scaling G_s = G^s (exact for
    Poisson statistics, first order otherwise).
    """
    none = np.zeros(8)
    for sub in range(8):  # sub = 一組「必須不點擊」的探測器 / a set of detectors required silent
        xs = 1.0 - (q[0] if sub & 1 else 0.0) - (q[1] if sub & 2 else 0.0)
        ys = 1.0 - (q[2] if sub & 4 else 0.0)
        dark = math.prod(1.0 - a[j] for j in range(3) if sub & (1 << j))
        none[sub] = dark * max(g(xs, ys), 1e-300) ** scale
    # 容斥：P(恰好點擊集合 C) = Σ_{S ⊇ ~C} (−1)^{|S ∩ C|} none[S] / inclusion–exclusion
    cells = np.zeros(8)
    for c in range(8):
        silent = 7 & ~c
        total = 0.0
        for extra in range(8):
            if extra & ~c & 7:
                continue
            total += (-1) ** bin(extra).count("1") * none[silent | extra]
        cells[c] = total
    return cells


_KLYSHKO = ("q_t_H", "q_r_H", "q_t_V", "q_r_V", "q_herald", "pump_scale")


def _klyshko_cells(
    theta: NDArray[np.float64], a: Sequence[float], g: Callable[[Any, Any], Any]
) -> NDArray[np.float64]:
    """兩個設定（H、V）的 16 格（每組歸一，再各除以 2）/ 16 cells of the H and V settings (each /2)."""
    q_h, s = float(theta[4]), float(theta[5])
    one = _herald_cells([theta[0], theta[1], q_h], a, s, g)
    two = _herald_cells([theta[2], theta[3], q_h], a, s, g)
    return np.concatenate([one, two]) / 2.0


def _klyshko_fit(
    cells: NDArray[np.float64],
    n_total: float,
    a: Sequence[float],
    g: Callable[[Any, Any], Any],
    x0: Sequence[float],
) -> CountFit:
    return multinomial_fit(
        list(_KLYSHKO),
        lambda th: _klyshko_cells(th, a, g),
        cells,
        n_total,
        x0,
        ([1e-6] * 5 + [0.1], [1.0] * 5 + [10.0]),
        groups=2,
    )


def _plate_settings(model: RealizedDevice, path: _PolPath) -> tuple[dict[str, float], dict[str, float]]:
    """使光子全部進入 PBS t 路（H）或 r 路（V）的波片角度（模型，含已校正的偏移）。

    Plate angles sending the photon to the PBS t port (H) or r port (V) in the model (with calibrated
    offsets). 第一片為 HWP 時轉 π/4 交換 H/V；其餘波片轉到 0（H、V 為本徵態）/ a leading HWP at π/4
    swaps H and V; the other plates sit at 0 (H and V are eigenstates).
    """
    off = {
        p: model.resolve(f"{p}.angle_offset").value_si if _has(model, f"{p}.angle_offset") else 0.0
        for p in path.plates
    }
    h = {f"{p}.fast_axis_angle": -off[p] for p in path.plates}
    v = dict(h)
    if path.plates and model.device.components[path.plates[0]].type == "half_wave_plate":
        v[f"{path.plates[0]}.fast_axis_angle"] = math.pi / 4 - off[path.plates[0]]
    return h, v


def detector_efficiency(
    session: LabSession,
    shots: int = 2_000_000,
    dark_s: float = 1.0,
    **_: Any,
) -> list[RoutineResult]:
    """廣義 Klyshko：預告探測器與兩個 PBS 輸出的符合計數 → 各探測器的絕對效率與泵浦尺度。

    Generalised Klyshko: coincidences of the herald with both PBS outputs → each detector's absolute
    efficiency and the pump scale. 兩個設定：光子全進 t 路（H）與全進 r 路（V），各 ``shots`` 次；
    在消光點附近，殘餘的波片誤差只造成二階偏差 / two settings, photon to the t port (H) and to the r
    port (V), ``shots`` each; near extinction residual plate errors bias only at second order.
    暗計數率由光源關閉的自由計數量得 / dark-count rates come from free-running counts with the sources off.

    寫入 / writes ``<det>.system_efficiency``（量得的端到端效率 / 模型的端到端效率 × 模型效率 / measured
    over modelled end-to-end efficiency times the model efficiency）與 / and ``<det>.dark_count_rate``.
    """
    out = []
    for path in _pol_paths(session.model):
        if path.herald is None:
            continue
        dets = (path.det_t, path.det_r, path.herald)
        if not session.available(",".join(dets)):
            continue
        darks, dark_s = session.dark_scan(dets, dark_s)
        rates = {d: Parameter(darks[d] / dark_s, math.sqrt(max(darks[d], 1)) / dark_s, "Hz") for d in dets}
        settings = _plate_settings(session.model, path)
        cells = np.zeros(16)
        measured = session.scan(",".join(dets), [path.source], dets, settings, shots)
        n = _shots(measured)
        if len(measured) != 2 or n[0] != n[1]:
            raise CalibrationError(
                "CAL-E002",
                "detector_efficiency 需要兩個 shot 數相同的設定（先 H 後 V）",
                "detector_efficiency needs two settings (H, then V) with equal shots",
                f"依序量測 H 與 V 兩個設定，且 shots 相同；收到 {len(measured)} 個設定，shots 為 "
                f"{[int(x) for x in n]}（重播紀錄時請使用同一次執行的完整紀錄）",
                f"measure the H setting and then the V setting with the same shots; got {len(measured)} "
                f"setting(s) with shots {[int(x) for x in n]} (when replaying, use the complete record of "
                "one run)",
            )
        settings = (dict(measured[0].controls), dict(measured[1].controls))
        for i, c in enumerate(measured):
            cells[8 * i : 8 * i + 8] = [
                c.cell(tuple(bool(code >> j & 1) for j in range(3))) for code in range(8)
            ]
        session.restore()
        win = session.pir([path.source], dets, settings[0]).windows()
        a = [1.0 - math.exp(-rates[d].value * win[d][1]) for d in dets]
        g = _pair_pgf(session, path.source)
        x0 = _klyshko_guess(cells, g)
        fit = _klyshko_fit(cells, float(cells.sum()), a, g, x0)
        model_q = _model_q(session, path, dets, settings, a, g)
        params = {k: Parameter(fit[k], fit.sigma(k)) for k in _KLYSHKO}
        entries: dict[str, Parameter] = {}
        for d, k in zip(dets, ("q_t_H", "q_r_V", "q_herald"), strict=True):
            eta = session.model.resolve(f"{d}.system_efficiency").value_si
            val, sig = eta * fit[k] / model_q[k], eta * fit.sigma(k) / model_q[k]
            entries[f"{d}.system_efficiency"] = Parameter(min(val, 1.0), sig)
            entries[f"{d}.dark_count_rate"] = rates[d]
        params.update(entries)
        out.append(
            RoutineResult(
                "detector_efficiency",
                ",".join(dets),
                params,
                entries,
                (),
                fit.chi2_red,
                int(n.sum()),
                {"cells": cells, "dark_counts": darks, "settings": settings},
                dof=fit.dof,
            )
        )
    return out


def _klyshko_guess(cells: NDArray[np.float64], g: Callable[[Any, Any], Any]) -> list[float]:
    """以單計數與符合計數的比值給初值 / starting values from singles and coincidence ratios."""
    p1 = max(1.0 - g(0.0, 0.0), 1e-12)
    out = []
    n_h_all = 0.0
    s_all = []
    for i in range(2):
        f = cells[8 * i : 8 * i + 8] / max(cells[8 * i : 8 * i + 8].sum(), 1.0)
        n_t, n_r, n_h = (sum(f[k] for k in range(8) if k >> j & 1) for j in range(3))
        c_t = sum(f[k] for k in range(8) if k & 1 and k & 4)
        c_r = sum(f[k] for k in range(8) if k & 2 and k & 4)
        q_t, q_r = c_t / max(n_h, 1e-12), c_r / max(n_h, 1e-12)
        out += [min(max(q_t, 1e-4), 1.0), min(max(q_r, 1e-4), 1.0)]
        n_h_all += n_h / 2
        q_s = max(q_t + q_r, 1e-4)
        s_all.append((n_t + n_r) / (q_s * p1))
    s0 = float(np.clip(np.mean(s_all), 0.2, 5.0))
    q_h = float(np.clip(n_h_all / (s0 * p1), 1e-4, 1.0))
    return [*out, q_h, s0]


def _has(model: RealizedDevice, path: str) -> bool:
    try:
        model.resolve(path)
    except QCSOPEError:
        return False
    return True


def _model_q(
    session: LabSession,
    path: _PolPath,
    dets: Sequence[str],
    settings: Sequence[Mapping[str, float]],
    a: Sequence[float],
    g: Callable[[Any, Any], Any],
) -> dict[str, float]:
    """以同一 Klyshko 估計器擬合模型的精確機率 / the same estimator applied to the model's exact cells."""
    big = 1e12
    exact = np.concatenate([exact_cells(session, [path.source], dets, ctrl) for ctrl in settings]) * big
    fit = _klyshko_fit(exact, 2 * big, a, g, _klyshko_guess(exact, g))
    return {k: fit[k] for k in _KLYSHKO}


# ------------------------------------------------------------------------------------- registry
ROUTINES: dict[str, Routine] = {
    "mzi_fringe": mzi_fringe,
    "thermal_crosstalk": thermal_crosstalk,
    "eo_vpi": eo_vpi,
    "source_tuning": source_tuning,
    "hom_dip": hom_dip,
    "waveplate_offset": waveplate_offset,
    "detector_efficiency": detector_efficiency,
}
