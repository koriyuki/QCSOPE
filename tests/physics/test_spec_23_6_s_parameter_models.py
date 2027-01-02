"""spec §23.6 PR-7：由 S 參數檔描述的元件——與解析模型的差分比對、被動性、頻帶與內插。

spec §23.6 PR-7: parts described by S-parameter files: differential comparison with the analytic models,
passivity, band and interpolation.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from s_parameter_helpers import (
    DESIGNS,
    LAM,
    TEMPLATES,
    act,
    bound,
    document,
    load,
    nodes,
    part,
    um,
    write_snp,
)
from scipy.interpolate import CubicSpline

from qcsope.errors import PhysicsError
from qcsope.hardware.model import ComponentDecl
from qcsope.hardware.registry import get_spec
from qcsope.hardware.s_parameters import LOSS_SCALE, SParameterTable, replaced_by_file
from qcsope.physics import max_singular_value, unitarity_error
from qcsope.physics.base import C_LIGHT
from qcsope.physics.em.coupler import coupler_matrix
from qcsope.physics.em.s_parameters import MAX_INTERPOLATION_ERROR, file_transfer
from qcsope.physics.models import build_component, component_params, model_validity_warnings

#: 平滑的色散：n_eff 與 κ 以擬合給定，沒有模式求解器的數值誤差 / smooth dispersion: n_eff and κ given as fits,
#: without the numerical error of the mode solver
N_EFF = {
    "n_eff": 1.75,
    "n_eff_slope": {"value": -1.2e5, "unit": "1/m"},
    "n_eff_curvature": {"value": 1e11, "unit": "1/m^2"},
    "reference_wavelength": {"value": 925, "unit": "nm"},
}
KAPPA = {
    "kappa0": {"value": 28274.0, "unit": "1/m"},
    "kappa_gap0": um(0.3),
    "decay_length": um(0.08),
    "kappa_wavelength0": {"value": 925, "unit": "nm"},
    "wavelength_exponent": 3.0,
}
SMOOTH = {"wg": {**TEMPLATES["wg"], **N_EFF}, "dc": {**TEMPLATES["dc"], **KAPPA}}
TYPES = tuple(DESIGNS)
TWO = (("out0", "out1"), ("in0", "in1"))
#: σ_max 的上限，與 AC-02.3 和 ``dilate`` 相同：1 加上捨入誤差 / the limit of σ_max, as in AC-02.3 and ``dilate``: 1 plus
#: rounding errors
CONTRACTION = 1.0 + 1e-12


def _distance(a: Any, b: Any) -> float:
    assert (a.modes_in, a.modes_out) == (b.modes_in, b.modes_out)
    return float(np.linalg.norm(a.matrix - b.matrix))


# ------------------------------------------------------------------------------ differential tests
@pytest.mark.parametrize("type_name", TYPES)
def test_spec_23_6_round_trip_equals_the_analytic_model_everywhere(type_name: str, tmp_path: Path) -> None:
    """解析模型 → .sNp → 匯入：整個頻帶內 ‖S_snp − S_analytic‖_F < 1e-9，延遲也相同 / analytic model → .sNp →
    import: below 1e-9 over the whole band, with the same delays."""
    doc = document(part(type_name, **(KAPPA if type_name == "directional_coupler" else {})), **SMOOTH)
    rd = load(doc, tmp_path).realize(seed=0)
    back = bound(rd, doc, tmp_path).realize(seed=0)
    assert type(build_component(back, "x")).__name__.startswith("File")
    for lam in np.linspace(LAM - 1.99e-9, LAM + 1.99e-9, 41):
        a, b = act(rd, lam=lam), act(back, lam=lam)
        assert _distance(a, b) < 1e-9
        np.testing.assert_allclose(b.group_delay_s, a.group_delay_s, rtol=1e-6, atol=1e-18)


@pytest.mark.parametrize("level", ["L0", "L1", "L2", "L3"])
@pytest.mark.parametrize("type_name", TYPES)
def test_spec_23_6_round_trip_of_every_level(type_name: str, level: str, tmp_path: Path) -> None:
    """每個層級在取樣的波長（含工作波長）都與匯出的模型相同 / every level equals the exported model at the sampled
    wavelengths, the working wavelength included."""
    small = {"length": um(100)} if type_name == "waveguide" else {"arm_length": um(50)}
    doc = document(part(type_name, level, **(small if type_name != "directional_coupler" else {})))
    rd = load(doc, tmp_path).realize(seed=0)
    dev = bound(rd, doc, tmp_path, points=3, bandwidth_m=0.2e-9)
    for c in dev.components.values():
        assert c.fidelity == level
    # L0 的元件不讀檔案，所以以 L1 執行 / an L0 part does not read its file, hence run at L1
    back = dev.realize(seed=0).with_run_overrides(None, {"x": "L1"})
    for lam in (LAM, *nodes(dev)):
        assert _distance(act(rd, lam=lam), act(back, lam=lam)) < 1e-9
    if level == "L0":
        assert _distance(act(dev.realize(seed=0)), act(rd)) == 0.0


def test_spec_23_6_fabricated_instance_survives_the_round_trip(tmp_path: Path) -> None:
    """檔案是做出來的那一個元件，包括它的製程偏差 / the file is the part as made, deviations included."""
    m = part("mzi", "L2")
    m["fabrication"] = {
        "coupler_gap_deviation": {"distribution": "normal", "sigma": 10, "unit": "nm"},
        "arm_length_mismatch": {"distribution": "normal", "sigma": 100, "unit": "nm"},
    }
    doc = document(m)
    rd = load(doc, tmp_path).realize(seed=5)
    clean = document(part("mzi", "L2"))
    back = bound(rd, clean, tmp_path).realize(seed=0)
    assert _distance(act(rd), act(back)) < 1e-9
    assert _distance(act(load(clean, tmp_path).realize(seed=0)), act(back)) > 1e-2


@pytest.mark.parametrize("level", ["L1", "L2"])
def test_spec_23_6_heaters_and_calibrations_act_on_the_file(level: str, tmp_path: Path) -> None:
    """MZI 的檔案是加熱器關閉時的矩陣：加熱與校正的作用都與解析模型相同 / the file of an MZI is its matrix with the
    heaters off: heating and calibrations act as on the analytic model."""
    doc = document(part("mzi", level), **SMOOTH)
    rd = load(doc, tmp_path).realize(seed=0)
    back = bound(rd, doc, tmp_path).realize(seed=0)
    given: list[dict[str, float]] = [
        {"internal_phase__power": 12e-3},
        {"internal_phase__power": 31e-3, "external_phase__power": 7e-3},
        {"internal_phase__target": 1.1, "external_phase__target": -0.4},
        {"internal_phase__offset": 0.7, "internal_phase__power_per_pi": 20e-3, "internal_phase__power": 5e-3},
        {"external_phase__offset": -1.2, "external_phase__power_per_pi": 21e-3},
        {"coupler_a__coupling_angle": 0.7, "coupler_b__coupling_angle": 0.9, "internal_phase__power": 9e-3},
    ]
    # L2 的耦合角由模式求解器逐波長算出，鄰近波長間有約 1e-4 的數值跳動，所以只在取樣的波長比對
    # the coupling angle at L2 comes from a mode solver per wavelength, with numerical jitter of about 1e-4 between
    # neighbouring wavelengths, hence compared at a sampled wavelength only
    for lam in (LAM, LAM + 0.7e-9) if level == "L1" else (LAM,):
        for kw in given:
            assert _distance(act(rd, lam=lam, **kw), act(back, lam=lam, **kw)) < 1e-9, kw


def test_spec_23_6_files_of_the_couplers_inside_an_mzi(tmp_path: Path) -> None:
    """只有耦合器有檔案的 MZI：兩臂與加熱器仍是解析模型 / an MZI whose couplers have files: arms and heaters stay
    analytic."""
    coupler = document(part("directional_coupler", **KAPPA), **SMOOTH)
    rd = load(coupler, tmp_path).realize(seed=0)
    dev = bound(rd, coupler, tmp_path)
    file = dev.components["x"].layer("design")["s_parameters"]
    assert file.table is not None
    templates = {**SMOOTH, "measured": {**SMOOTH["dc"], "s_parameters": {"file": file.table.file}}}
    analytic = load(document(part("mzi"), **SMOOTH), tmp_path).realize(seed=0)
    for which in (("coupler_a",), ("coupler_a", "coupler_b")):
        design = {c: {"ref": "measured"} for c in which}
        mine = load(document(part("mzi", **design), **templates), tmp_path).realize(seed=0)
        for kw in ({}, {"internal_phase__power": 8e-3}, {"coupler_a__coupling_angle": 0.6}):
            assert _distance(act(analytic, **kw), act(mine, **kw)) < 1e-9


# ------------------------------------------------------------------------------ passivity
def _random_s(rng: np.random.Generator, top: float, n: int = 4) -> np.ndarray:
    """最大奇異值為 ``top`` 的隨機矩陣 / a random matrix whose largest singular value is ``top``."""
    a = rng.normal(size=(n, n)) + 1j * rng.normal(size=(n, n))
    v, sigma, wh = np.linalg.svd(a)
    return np.asarray((v * (sigma / sigma[0] * top)) @ wh)


def _through(t: np.ndarray) -> np.ndarray:
    """沒有反射的四埠矩陣，由輸入到輸出為 ``t``（最後兩軸）/ the matrix of a four-port without reflections, ``t`` (last two
    axes) from the inputs to the outputs."""
    s = np.zeros((*t.shape[:-2], 4, 4), dtype=complex)
    s[..., 2:, :2], s[..., :2, 2:] = t, np.swapaxes(t, -1, -2)
    return s


def _table(s: np.ndarray, span: float = 1e12) -> SParameterTable:
    f0 = C_LIGHT / LAM
    f = f0 + span * np.linspace(-1.0, 1.0, len(s))
    return SParameterTable.build("t.s4p", "", "exp(-iwt)", ("in0", "in1", "out0", "out1"), f, np.asarray(s))


def test_spec_23_6_every_non_passive_matrix_is_refused() -> None:
    """σ_max > 1 + 1e-6 一律拒絕；σ_max ≤ 1 + 1e-6 接受，而且結果不放大光 / σ_max > 1 + 1e-6 is always refused;
    anything up to that is accepted, and the result amplifies nothing."""
    rng = np.random.default_rng(36)
    for k in range(200):
        excess = 1.001e-6 * 10.0 ** rng.uniform(0.0, 6.0)
        table = _table(np.repeat(_random_s(rng, 1.0 + excess)[None], 3, axis=0))
        with pytest.raises(PhysicsError) as exc:
            file_transfer(table, *TWO, LAM, "x")
        assert exc.value.code == "PHYS-E004", k
    for top in (0.3, 1.0, 1.0 + 0.99e-6):
        s = _through(_random_s(rng, top, 2))
        t = file_transfer(_table(np.repeat(s[None], 3, axis=0)), *TWO, LAM, "x")
        assert max_singular_value(t.matrix) == pytest.approx(min(top, 1.0), rel=1e-12)
        assert max_singular_value(t.matrix) <= CONTRACTION


def test_spec_23_6_only_the_working_wavelength_has_to_be_passive() -> None:
    """頻帶一端不被動時，只拒絕它旁邊的波長 / one non-passive end of the band only rules out the wavelengths next to
    it."""
    rng = np.random.default_rng(1)
    m = _random_s(rng, 0.9)
    s = np.repeat(m[None], 9, axis=0)
    s[0] *= 1.2
    table = _table(s)
    f = table.frequency_hz
    assert file_transfer(table, *TWO, LAM, "x").matrix == pytest.approx(m[2:, :2], abs=1e-12)
    for at in (f[0], 0.5 * (f[0] + f[1])):
        with pytest.raises(PhysicsError, match="not passive"):
            file_transfer(table, *TWO, C_LIGHT / at, "x")


def test_spec_23_6_interpolation_never_amplifies() -> None:
    """分光比在取樣之間折返時，三次樣條會超過 1；求得的矩陣仍然不放大光 / where a splitting ratio turns around between the
    samples, a cubic spline overshoots 1; the matrix that is returned amplifies nothing all the same."""
    x = np.linspace(-1.0, 1.0, 9)
    table = _table(_through(np.stack([coupler_matrix(0.6 + 0.5 * v * v) for v in x])))
    f = table.frequency_hz
    spline = CubicSpline(f, table.s[:, 2:, :2])
    between = np.linspace(f[0], f[-1], 201)[1:-1]
    assert max(max_singular_value(spline(v)) for v in between) > 1.0 + 1e-6
    for v in between:
        t = file_transfer(table, *TWO, C_LIGHT / float(v), "x").matrix
        assert max_singular_value(t) <= CONTRACTION
        assert unitarity_error(t) < 2.0 * MAX_INTERPOLATION_ERROR


def test_spec_23_6_a_lossless_mzi_stays_lossless(tmp_path: Path) -> None:
    """無損的 MZI 在取樣之間仍然無損 / a lossless MZI stays lossless between the samples."""
    quiet = {"loss": {"value": 0, "unit": "1/m"}}
    doc = document(
        part("mzi"),
        wg={**SMOOTH["wg"], **quiet},
        dc={**SMOOTH["dc"], "excess_loss": {"value": 0, "unit": "dB"}},
    )
    rd = load(doc, tmp_path).realize(seed=0)
    back = bound(rd, doc, tmp_path).realize(seed=0)
    for lam in np.linspace(LAM - 1.9e-9, LAM + 1.9e-9, 101):
        s = act(back, lam=lam).matrix
        assert max_singular_value(s) <= CONTRACTION
        assert unitarity_error(s) < 1e-9


# ------------------------------------------------------------------------------ band and sampling
def test_spec_23_6_never_extrapolates(tmp_path: Path) -> None:
    """頻帶外 PHYS-E004，邊緣可用；manifest 的適用範圍檢查為 QHDL-W004 / PHYS-E004 outside the band, its edges
    are usable, and the validity check for the manifest says QHDL-W004."""
    doc = document(part("mzi"), **SMOOTH)
    dev = bound(load(doc, tmp_path).realize(seed=0), doc, tmp_path)
    rd, lam = dev.realize(seed=0), nodes(dev)
    for edge in (lam[0], lam[-1]):
        act(rd, lam=float(edge))
    for outside in (lam[0] * (1 + 1e-9), lam[-1] * (1 - 1e-9), 780e-9, 1550e-9):
        with pytest.raises(PhysicsError) as exc:
            act(rd, lam=float(outside))
        assert exc.value.code == "PHYS-E004"
        assert "never extrapolated" in exc.value.message_en
        found = model_validity_warnings(rd, float(outside))
        assert any(w["code"] == "QHDL-W004" and "never extrapolated" in w["message_en"] for w in found)
    assert model_validity_warnings(rd, LAM) == []


@pytest.mark.parametrize("type_name", ["waveguide", "mzi"])
def test_spec_23_6_coarse_sweeps_are_refused_and_the_hint_helps(type_name: str, tmp_path: Path) -> None:
    """取樣太疏時拒絕，照提示的點數重新匯出就能用 / a coarse sweep is refused, and the number of points in the hint is
    enough."""
    doc = document(part(type_name), **SMOOTH)
    rd = load(doc, tmp_path).realize(seed=0)
    coarse = bound(rd, doc, tmp_path, points=5).realize(seed=0)
    with pytest.raises(PhysicsError) as exc:
        act(coarse, lam=LAM + 0.3e-9)
    assert exc.value.code == "PHYS-E004"
    points = int(exc.value.hint_en.split("some ")[1].split(" points")[0])
    fine = bound(rd, doc, tmp_path, points=points).realize(seed=0)
    lam = LAM + 0.3e-9
    assert _distance(act(rd, lam=lam), act(fine, lam=lam)) < MAX_INTERPOLATION_ERROR


def test_spec_23_6_accepted_interpolation_is_as_accurate_as_it_says() -> None:
    """未拒絕的內插，實際誤差都在 MAX_INTERPOLATION_ERROR 內（兩條路徑的干涉與彎曲的耦合角）/ whatever is not refused
    is within MAX_INTERPOLATION_ERROR (two-path interference and a curved coupling angle)."""
    f0 = C_LIGHT / LAM

    def truth(f: np.ndarray, kind: str, tau: float) -> np.ndarray:
        phi = 2.0 * np.pi * (f - f0) * tau
        out = np.zeros((len(f), 4, 4), dtype=complex)
        if kind == "paths":  # 兩個 50:50 耦合器之間的兩臂 / two arms between two 50:50 couplers
            turn = np.exp(1j * phi)
            out[:, 2, 0], out[:, 3, 1] = 0.5 * (turn - 1.0), 0.5 * (1.0 - turn)
            out[:, 2, 1] = out[:, 3, 0] = 0.5j * (turn + 1.0)
        else:
            theta = 0.8 + 0.4 * phi + 0.3 * phi**2
            out[:, 2, 0] = out[:, 3, 1] = np.cos(theta)
            out[:, 2, 1] = out[:, 3, 0] = 1j * np.sin(theta)
        return np.asarray(0.99 * out * np.exp(2j * np.pi * (f - f0) * 1e-13)[:, None, None])

    used = 0
    for kind in ("paths", "curved"):
        for tau in (0.02e-12, 0.13e-12, 0.47e-12):
            for points in (2, 3, 4, 5, 8, 16, 41):
                f = f0 + 1e12 * np.linspace(-1.0, 1.0, points)
                table = SParameterTable.build(
                    "t.s4p", "", "exp(-iwt)", ("in0", "in1", "out0", "out1"), f, truth(f, kind, tau)
                )
                at = f0 + 1e12 * np.linspace(-0.999, 0.999, 67)
                exact = truth(at, kind, tau)
                for freq, want in zip(at, exact, strict=True):
                    try:
                        got = file_transfer(table, *TWO, C_LIGHT / freq, "x").matrix
                    except PhysicsError:
                        continue
                    used += 1
                    size = float(np.linalg.norm(want[2:, :2]))
                    assert float(np.linalg.norm(got - want[2:, :2])) < MAX_INTERPOLATION_ERROR * size
    assert used > 1000


def test_spec_23_6_long_waveguide_with_an_aliased_phase(tmp_path: Path) -> None:
    """每步剛好多轉整數圈的檔案看起來很平滑；由長度就知道取樣太疏 / a file whose phase turns a whole number of times
    per step looks smooth; the length of the part reveals it."""
    f = C_LIGHT / LAM + 2e12 * np.linspace(-1.0, 1.0, 11)
    step = f[1] - f[0]
    smooth = np.exp(2j * np.pi * (f - f[0]) * 0.02 / step)  # 實際還有 k 整圈 / plus k whole turns in reality
    s = np.zeros((11, 2, 2), dtype=complex)
    s[:, 1, 0] = s[:, 0, 1] = smooth
    write_snp(tmp_path / "w.s2p", f, np.conj(s))
    wg = {"s_parameters": {"file": "w.s2p"}}
    for length, fine in ((um(0.1), True), ({"value": 5, "unit": "mm"}, False)):
        rd = load(document(part("waveguide", length=length, **wg)), tmp_path).realize(seed=0)
        if fine:
            act(rd)
            continue
        with pytest.raises(PhysicsError, match="too coarsely"):
            act(rd)


# ------------------------------------------------------------------------------ loss, calibration, warnings
def test_spec_23_6_loss_scale(tmp_path: Path) -> None:
    """``s_parameter_loss_scale`` 乘上 dB 損耗：0 為無損，2 為兩倍 dB；相位與延遲不變 / it multiplies the loss in dB:
    0 is lossless, 2 doubles the dB; phases and delays stay."""
    doc = document(part("waveguide"), **SMOOTH)
    rd = bound(load(doc, tmp_path).realize(seed=0), doc, tmp_path).realize(seed=0)
    one, none, two = (act(rd, s_parameter_loss_scale=x) for x in (1.0, 0.0, 2.0))
    t1, t0, t2 = (complex(a.matrix[0, 0]) for a in (one, none, two))
    assert abs(t0) == pytest.approx(1.0, abs=1e-14)
    assert math.log(abs(t2)) == pytest.approx(2.0 * math.log(abs(t1)), rel=1e-12)
    for t in (t0, t2):
        assert np.angle(t / t1) == pytest.approx(0.0, abs=1e-12)
    assert none.group_delay_s == pytest.approx(one.group_delay_s, rel=1e-9)
    assert two.group_delay_s == pytest.approx(one.group_delay_s, rel=1e-9)
    assert act(rd, s_parameter_loss_scale=1.0).matrix == pytest.approx(act(rd).matrix, abs=0.0)


def test_spec_23_6_calibration_wins_over_the_file(tmp_path: Path) -> None:
    """校正 ≻ 檔案：波導的 ``loss`` 是總衰減，耦合器的 ``coupling_angle`` 取代分光比 / calibration ≻ file: ``loss`` is
    the total attenuation of a waveguide, ``coupling_angle`` the splitting of a coupler."""
    doc = document(part("waveguide"), **SMOOTH)
    rd = bound(load(doc, tmp_path).realize(seed=0), doc, tmp_path).realize(seed=0)
    s = act(rd, loss=100.0).matrix[0, 0]
    assert abs(s) ** 2 == pytest.approx(math.exp(-100.0 * 2e-3), rel=1e-12)
    assert np.angle(s / act(rd).matrix[0, 0]) == pytest.approx(0.0, abs=1e-12)
    doc = document(part("directional_coupler", **KAPPA), **SMOOTH)
    analytic = load(doc, tmp_path).realize(seed=0)
    filed = bound(analytic, doc, tmp_path).realize(seed=0)
    for angle in (0.2, 0.9):
        assert _distance(act(analytic, coupling_angle=angle), act(filed, coupling_angle=angle)) < 1e-9


def test_spec_23_6_implausible_delays_are_warned_about(tmp_path: Path) -> None:
    """時間慣例寫反（負延遲），或檔案不屬於這個長度的波導 / a wrong time convention (negative delay), or a file that
    belongs to another length."""
    doc = document(part("waveguide"), **SMOOTH)
    rd = load(doc, tmp_path).realize(seed=0)
    bound(rd, doc, tmp_path)
    for design, text in (
        ({"s_parameters": {"file": "x.s2p", "time_convention": "exp(-iwt)"}}, "a passive part cannot have"),
        ({"s_parameters": {"file": "x.s2p"}, "length": um(300)}, "group index"),
    ):
        mine = load(document(part("waveguide", **design), **SMOOTH), tmp_path).realize(seed=0)
        found = model_validity_warnings(mine, LAM)
        assert [w["code"] for w in found] == ["QHDL-W004"]
        assert text in found[0]["message_en"]


# ------------------------------------------------------------------------------ subcircuits, unused ports
def _subcircuit(level: str, file: str, ports: dict[str, str], names: list[Any] | None) -> dict[str, Any]:
    block = {"file": file, "time_convention": "exp(-iwt)", **({"ports": names} if names else {})}
    return {
        "id": "x",
        "type": "photonic_subcircuit",
        "fidelity": level,
        "design": {"s_parameters": block},
        "ports": {n: {"kind": k} for n, k in ports.items()},
    }


def test_spec_23_6_subcircuit_with_declared_ports(tmp_path: Path) -> None:
    """三進二出的子電路：埠依 QHDL 的宣告，沒有使用的檔案埠算損耗，L0 為最接近的無損矩陣 / a subcircuit with three
    inputs and two outputs: ports as declared, light to an unused file port is lost, L0 is the nearest lossless
    matrix."""
    rng = np.random.default_rng(3)
    m = _random_s(rng, 0.95, 6)
    f = C_LIGHT / LAM + 1e12 * np.linspace(-1.0, 1.0, 5)
    write_snp(tmp_path / "sub.s6p", f, np.repeat(m[None], 5, axis=0))
    ports = {"a": "optical_in", "b": "optical_in", "c": "optical_in", "y": "optical_out", "z": "optical_out"}
    names = ["z", "c", None, "a", "y", "b"]
    rd = load(document(_subcircuit("L1", "sub.s6p", ports, names)), tmp_path).realize(seed=0)
    got = act(rd)
    assert got.modes_in == ("a", "b", "c")
    assert got.modes_out == ("y", "z")
    want = m[np.ix_([names.index("y"), names.index("z")], [names.index(x) for x in "abc"])]
    np.testing.assert_allclose(got.matrix, want, atol=1e-14)
    ideal = act(load(document(_subcircuit("L0", "sub.s6p", ports, names)), tmp_path).realize(seed=0)).matrix
    np.testing.assert_allclose(ideal @ ideal.conj().T, np.eye(2), atol=1e-12)
    v, _, wh = np.linalg.svd(want, full_matrices=False)
    np.testing.assert_allclose(ideal, v @ wh, atol=1e-12)


# ------------------------------------------------------------------------------ what a file replaces
def _numbers(comp: ComponentDecl) -> list[str]:
    spec = get_spec(comp.type)
    assert spec is not None
    fields = {**spec.design_fields, **spec.calibration_fields, **spec.runtime_fields}
    out = [name for name, fs in fields.items() if fs.kind in ("quantity", "number")]
    out += ["coupler_gap_deviation", "arm_length_mismatch"] if comp.type == "mzi" else []
    return [n for n in out if n != "visibility"]  # 只記錄 / recorded only


@pytest.mark.parametrize("type_name", TYPES)
def test_spec_23_6_the_rule_for_replaced_parameters_matches_the_models(
    type_name: str, tmp_path: Path
) -> None:
    """``replaced_by_file`` 說檔案取代的參數，覆寫後元件的作用不變；說仍作用的會改變它 / overriding a parameter that
    ``replaced_by_file`` calls replaced changes nothing, and any other changes the action."""
    doc = document(part(type_name, "L2"))
    dev = bound(load(doc, tmp_path).realize(seed=0), doc, tmp_path)
    rd = dev.realize(seed=0)
    comp = dev.components["x"]
    heated = {"internal_phase.power": 6e-3, "external_phase.power": 4e-3}
    params = component_params(rd, "x")
    names = [*_numbers(comp), LOSS_SCALE]
    if type_name == "mzi":
        names += ["control.internal_phase.thermal_resistance", "coupler_a.gap", "waveguide.loss"]
    checked = 0
    for name in names:
        old = params[name].value_si if name in params else 0.0
        # 檔案是加熱器關閉時的矩陣 / the file is the matrix with the heaters off
        rest = heated if name.startswith(("internal", "external", "control", "temperature")) else {}
        new = {**rest, name: old * 0.99 + 1e-3}
        try:
            base = act(rd, **{k.replace(".", "__"): v for k, v in rest.items()}).matrix
            moved = act(rd, **{k.replace(".", "__"): v for k, v in new.items()}).matrix
        except PhysicsError:  # 例如 length：取樣檢查 / e.g. length: the check of the sampling
            assert replaced_by_file(comp, dev.templates, name)
            continue
        changed = bool(np.linalg.norm(moved - base) > 1e-12)
        if name.endswith("target"):
            continue  # 給了功率時不讀 / not read when a power is given
        assert changed == (not replaced_by_file(comp, dev.templates, name)), name
        checked += 1
    assert checked >= 4
