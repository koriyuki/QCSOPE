"""R2-I-05：測試 A 的多光子基元（spec §24.3 規則 3）：每個物理參數改變 1 % 都必須改變萃取出的 instrument
（‖ΔChoi‖ > 1e-6），方向與有限差分一致；沒有作用的參數必須列在 :data:`EXEMPT` 並說明理由。

R2-I-05: Test A for the multi-photon primitives (spec §24.3 rule 3): a 1 % change of any physical parameter
must change the extracted instrument (‖ΔChoi‖ > 1e-6) in the direction finite differences predict; a
parameter without effect must be in :data:`EXEMPT` with its reason.
"""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray

from qcsope.channels import extract_instrument, extract_preparation
from qcsope.channels.primitives import P1_PRIMITIVES
from qcsope.compiler.modules import ModuleInstruments
from qcsope.hardware import RealizedDevice, load_device
from qcsope.physics import NOMINAL_ENVIRONMENT, ModeTransfer, build_component, component_params
from qcsope.physics.models import source_wavelength

PHOTONIC = Path(__file__).resolve().parents[2] / "devices/photonic"
THRESHOLD = 1e-6

#: (元件型別, 參數的正規表示式, 理由) / (component type, regular expression of the parameter, reason)
EXEMPT = (
    (
        "directional_coupler|mzi",
        r"(coupler_[ab]\.)?waveguide\.length",
        "template 自己的長度；耦合器與臂用各自的 length、arm_length / the template's own length; couplers and "
        "arms use their own length and arm_length",
    ),
    (
        "directional_coupler|mzi",
        r"(?!waveguide\.loss)(coupler_[ab]\.)waveguide\.loss",
        "已含在 excess_loss（耦合器的總額外損耗，§7.3）/ part of excess_loss, the coupler's total loss (§7.3)",
    ),
    (
        "directional_coupler",
        r"waveguide\.loss",
        "同上 / as above",
    ),
    (
        "mzi|thermo_optic_phase_shifter",
        r"(control\.(internal|external)_phase\.)?(length|thermal_resistance|time_constant)",
        "相位由校正後的目標值給定，致動器只決定要多少功率、多久到位；以功率控制時的作用見 AC-03.4 / the phase "
        "is a calibrated target and the actuator only sets the power and settling time it takes; their "
        "effect under power control is tested by AC-03.4",
    ),
    (
        "snspd",
        r"reset_time",
        "作用在 shot 之間（死時間），單一 shot 的 instrument 看不到；見 tests/backends/test_ac_04_5_detector_memory.py"
        " / acts between shots (dead time), which a single-shot instrument does not see",
    ),
    (
        "snspd",
        r"timing_jitter_fwhm",
        "只移動時間標記，instrument 只有點擊的有無；見 tests/physics/test_ac_04_5_detectors.py / moves the time "
        "tag only; the instrument records whether a detector clicked",
    ),
    ("snspd", r"pnr_levels", "整數，沒有 1 % 的變化 / an integer; 1 % of it has no meaning"),
    (
        "snspd",
        r"dark_count_rate",
        "1 Hz × 1 ns 視窗 = 1e-9，1 % 遠低於門檻；較高的計數率見 test_r2_i_05_dark_counts / 1 Hz × a 1 ns window "
        "= 1e-9, 1 % of it is far below the threshold; higher rates: test_r2_i_05_dark_counts",
    ),
)

#: 光程（1 % 是幾十 rad）：方向在小得多的步階比較 / optical path lengths (1 % is tens of rad): the direction is
#: compared at a much smaller step
PATHS = r"arm_length|waveguide\.(width|height)"

#: 完整檢查的基元（萃取 < 0.1 s）/ primitives checked in full (an extraction takes < 0.1 s)
FULL = ("fusion_II", "cz_postselected", "bell_pair_heralded")
#: 萃取較慢，元件型別與上面相同，只檢查代表參數 / slower extractions of the same component types:
#: representative parameters
PARTIAL = (
    ("fusion_II_boosted", "bf_c0", "gap"),
    ("fusion_II_boosted", "bf_c0", "excess_loss"),
    ("fusion_II_boosted", "bf_ps0", "target_phase"),
    ("fusion_II_boosted", "bf_d10", "system_efficiency"),
    ("ghz3_heralded", "gz_p0", "gap"),
    ("ghz3_heralded", "gz_d00", "system_efficiency"),
)


@cache
def _device() -> RealizedDevice:
    return load_device(PHOTONIC / "p1_primitives.qhdl.yaml", preset="literature_2026").realize(0)


def _extract(name: str, overrides: dict[str, dict[str, float]] | None = None) -> NDArray[np.complex128]:
    """基元的所有 Choi 矩陣（製備則為預告機率 × 態與誤預告率），攤平 / every Choi matrix of the primitive,
    flattened (for a preparation: herald probability × state, and the false-herald fraction)."""
    rd = _device()
    if P1_PRIMITIVES[name].kind == "preparation":
        g = extract_preparation(rd, name, overrides=overrides, cache_dir=False)
        parts = [g.herald_prob * np.ravel(g.state_given_herald), [g.herald_prob, g.false_herald_fraction]]
    else:
        ins = extract_instrument(rd, name, overrides=overrides, cache_dir=False)
        parts = [np.ravel(ins.choi(m)) for m in sorted(ins.outcomes)]
    return np.concatenate(parts).astype(np.complex128)


@cache
def _nominal(name: str) -> NDArray[np.complex128]:
    return _extract(name)


def _step(name: str, cid: str, param: str, rel: float) -> NDArray[np.complex128]:
    """參數改變 ``rel``（值為 0 的角度改變 ``rel`` rad）造成的 ΔChoi / ΔChoi for a relative change ``rel`` (an
    angle whose value is 0 changes by ``rel`` rad)."""
    v = component_params(_device(), cid)[param].value_si
    return _extract(name, {cid: {param: v * (1.0 + rel) if v else rel}}) - _nominal(name)


def _exempt(ctype: str, param: str) -> bool:
    return any(re.fullmatch(t, ctype) and re.fullmatch(p, param) for t, p, _ in EXEMPT)


def _cases() -> list[tuple[str, str, str]]:
    """每個基元中每種元件的第一個，以及供應光子的光源，的所有參數 / all parameters of the first component of
    each type of every primitive and of the source that feeds it."""
    out = []
    rd = _device()
    for name in FULL:
        prim = P1_PRIMITIVES[name]
        first: dict[str, str] = {}
        for cid in (*prim.components, *([prim.source] if prim.source else [])):
            first.setdefault(rd.device.components[cid].type, cid)
        out.extend((name, cid, p) for cid in first.values() for p in component_params(rd, cid))
    return out


def _check_active(name: str, cid: str, param: str) -> None:
    assert np.linalg.norm(_step(name, cid, param, 0.01)) > THRESHOLD
    rel = 1e-5 if re.fullmatch(PATHS, param) and _device().device.components[cid].type == "mzi" else 0.01
    full = _step(name, cid, param, rel)
    up, down = _step(name, cid, param, rel / 2), _step(name, cid, param, -rel / 2)
    # 由 ±半步的中央差分（斜率與曲率）預測整步；曲率不可省：50:50 耦合器、π 脈衝都在極值上 / the full step
    # predicted by central differences at ± half a step, slope and curvature: a 50:50 coupler and a π pulse sit
    # at an extremum, where the slope vanishes
    predicted = (up - down) + 2.0 * (up + down)
    assert np.linalg.norm(full - predicted) < 0.1 * np.linalg.norm(full)


@pytest.mark.parametrize(("name", "cid", "param"), _cases())
def test_r2_i_05_one_percent_changes_the_instrument(name: str, cid: str, param: str) -> None:
    if _exempt(_device().device.components[cid].type, param):
        # 豁免表不得過期：模型開始使用該參數時此處會失敗 / the list must not go stale: this fails once a model
        # starts to use the parameter
        assert np.linalg.norm(_step(name, cid, param, 0.01)) <= THRESHOLD
    else:
        _check_active(name, cid, param)


@pytest.mark.parametrize(("name", "cid", "param"), PARTIAL)
def test_r2_i_05_boosted_fusion_and_ghz(name: str, cid: str, param: str) -> None:
    _check_active(name, cid, param)


def test_r2_i_05_efficiency_acts_as_the_square_on_fusion() -> None:
    """獨立的方向檢查：type-II fusion 成功需要兩個探測器各點擊一次，所以成功機率 ∝ η²（暗計數 1e-9 可忽略）。
    An independent check of the direction: a type-II fusion succeeds when two detectors click once each, so
    its success probability goes as η² (dark counts, 1e-9, are negligible)."""
    dets = P1_PRIMITIVES["fusion_II"].detectors
    eta = component_params(_device(), dets[0])["system_efficiency"].value_si

    def success(factor: float) -> float:
        ov = {d: {"system_efficiency": eta * factor} for d in dets}
        ins = extract_instrument(_device(), "fusion_II", overrides=ov, cache_dir=False)
        return sum(float(np.trace(ins.choi(m)).real) for m in ins.outcomes if m.startswith("success"))

    assert success(1.01) / success(1.0) == pytest.approx(1.01**2, rel=1e-6)


def test_r2_i_05_dark_counts() -> None:
    """暗計數在較高的計數率下作用為線性 / dark counts act, linearly, at a higher rate."""
    cid = P1_PRIMITIVES["fusion_II"].detectors[0]
    base = _extract("fusion_II", {cid: {"dark_count_rate": 1e6}})
    full = _extract("fusion_II", {cid: {"dark_count_rate": 1.01e6}}) - base
    half = _extract("fusion_II", {cid: {"dark_count_rate": 1.005e6}}) - base
    assert np.linalg.norm(full) > THRESHOLD
    assert np.linalg.norm(full - 2.0 * half) < 0.1 * np.linalg.norm(full)


def test_r2_i_05_excess_loss_is_the_total_loss_of_a_coupler() -> None:
    """``waveguide.loss`` 的豁免理由：耦合器的總透射就是 10^(−excess_loss/10)，且出貨裝置給的值不小於耦合長度
    上的傳播損耗。The reason ``waveguide.loss`` is exempt: a coupler transmits 10^(−excess_loss/10) in all,
    and no shipped device gives less than the propagation loss over the coupling length."""
    checked = 0
    for path in sorted(PHOTONIC.glob("p[12]_*.qhdl.yaml")):
        rd = load_device(path).realize(0)
        for cid, comp in rd.device.components.items():
            if comp.type != "directional_coupler":
                continue
            p = component_params(rd, cid)
            loss_db = p["excess_loss"].value_si
            act = build_component(rd, cid).derive_dynamics(p, NOMINAL_ENVIRONMENT, source_wavelength(rd))
            assert isinstance(act, ModeTransfer)
            total = float(np.sum(np.abs(act.matrix[:, 0]) ** 2))
            assert total == pytest.approx(10 ** (-loss_db / 10), rel=1e-12)
            assert total <= np.exp(-p["waveguide.loss"].value_si * p["length"].value_si)
            checked += 1
    assert checked > 0


def test_r2_i_05_primitives_work_at_the_wavelength_of_the_source() -> None:
    """修正前所有基元都在 925 nm 萃取，光源波長沒有作用 / before the fix every primitive was extracted at 925 nm
    and the wavelength of the source had no effect."""
    dev = load_device(
        PHOTONIC / "p2_fbqc_small.qhdl.yaml", overrides={"qd_gen.wavelength": {"value": 935, "unit": "nm"}}
    )
    rd = dev.realize(0)
    default = extract_preparation(rd, "bell_pair_heralded", cache_dir=False)
    given = extract_preparation(rd, "bell_pair_heralded", wavelength_m=935e-9, cache_dir=False)
    at_925 = extract_preparation(rd, "bell_pair_heralded", wavelength_m=925e-9, cache_dir=False)
    assert default.herald_prob == pytest.approx(given.herald_prob, rel=1e-12)
    assert abs(default.herald_prob - at_925.herald_prob) > 1e-3
    mods = ModuleInstruments(rd, known=rd.known())
    assert mods.wavelength_m == pytest.approx(935e-9, rel=1e-12)
    assert (
        mods.preparation("ghz3").herald_prob
        != ModuleInstruments(rd, known=rd.known(), wavelength_m=925e-9).preparation("ghz3").herald_prob
    )


def test_r2_i_05_controls_use_the_known_wavelength() -> None:
    """控制系統不知道實際波長：控制量以已知波長合成 / the control system does not know the actual wavelength:
    the controls are synthesized at the known one."""
    rd = load_device(PHOTONIC / "p2_fbqc_small.qhdl.yaml").realize(0)
    shifted = {"qd_gen": {"wavelength": 926e-9}}
    mods = ModuleInstruments(rd, known=rd.known(), overrides=shifted)
    assert mods.wavelength_m == pytest.approx(926e-9, rel=1e-12)
    assert mods.known_wavelength_m == pytest.approx(925e-9, rel=1e-12)
