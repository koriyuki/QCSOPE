"""第二輪稽核 B-06…B-10：寫了卻默默沒有作用的 QHDL 輸入（編號見各測試的 docstring）。
Round-2 audit B-06 ... B-10: QHDL inputs that silently had no effect (IDs in the docstrings)."""

from __future__ import annotations

import copy
import datetime as dt
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from phys_helpers import params

from qcsope.hardware import QHDLValidationError, RealizedDevice, device_from_mapping
from qcsope.hardware.registry import get_spec
from qcsope.hardware.yamlio import safe_load
from qcsope.physics.base import SourceEmission
from qcsope.physics.components.fiber import FIBER_THERMAL_EXPANSION, FiberDelayLine
from qcsope.physics.components.free_space import FreeSpacePath
from qcsope.physics.em.coupler import fit_from_params
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.environment import EnvironmentSample, telegraph_correlation
from qcsope.physics.materials import get_material
from qcsope.physics.models import build_component, component_params

DEV = Path(__file__).resolve().parents[2] / "devices" / "photonic"
NOW = dt.datetime(2027, 3, 1, 12, tzinfo=dt.UTC)
LAM = 925e-9
Doc = dict[str, Any]


@pytest.fixture(scope="module")
def base() -> Doc:
    doc: Doc = safe_load((DEV / "p1_single_qubit.qhdl.yaml").read_text(encoding="utf-8"))
    doc["presets"] = {}
    doc.pop("overlays", None)
    return doc


@pytest.fixture
def doc(base: Doc) -> Doc:
    return copy.deepcopy(base)


def _realize(doc: Doc) -> RealizedDevice:
    return device_from_mapping(doc, now=NOW).realize(0)


def _design(doc: Doc, cid: str) -> Doc:
    d: Doc = next(c for c in doc["components"] if c["id"] == cid)["design"]
    return d


# ----------------------------------------------------------------------------------------- B-06
def test_r2_b_06_path_temperature_wins_over_the_room() -> None:
    """B-06：自由空間光路自己的溫度（runtime 或環境樣本）優先於室溫；n − 1 ∝ 1/T（理想氣體，±0.2 %）。
    B-06: the path's own temperature (runtime or environment sample) wins over the room's; n − 1 ∝ 1/T
    for an ideal gas (±0.2 %)."""
    path = FreeSpacePath("p", "L2")
    room = {"air_temperature": 293.15}

    def refractivity(env: dict[str, float], **own: float) -> float:
        return path.n_air(params(length=1.0, **own), EnvironmentSample.of(env), LAM) - 1.0

    at_room, hot = refractivity(room), refractivity({"air_temperature": 313.15})
    assert refractivity(room, temperature=313.15) == hot
    assert refractivity(room | {"p.temperature": 313.15}) == hot
    # 環境樣本優先於 runtime 參數 / the environment sample wins over the runtime parameter
    assert refractivity(room | {"p.temperature": 313.15}, temperature=300.0) == hot
    assert hot / at_room == pytest.approx(293.15 / 313.15, rel=2e-3)


# ----------------------------------------------------------------------------------------- B-07
def _slope(doc: Doc, **extra: Any) -> Doc:
    doc["templates"]["wg_sin_925"] |= {"n_eff": 1.74, "n_eff_slope": {"value": -4e5, "unit": "1/m"}, **extra}
    return doc


def _kappa(doc: Doc, **extra: Any) -> Doc:
    nm = {"unit": "nm"}
    doc["templates"]["dc_default"] |= {
        "kappa0": {"value": math.pi / 4 / 27.78e-6, "unit": "1/m"},
        "kappa_gap0": {"value": 300, **nm},
        "decay_length": {"value": 80, **nm},
        **extra,
    }
    return doc


def test_r2_b_07_a_fit_needs_its_reference_point(doc: Doc) -> None:
    """B-07：斜率沒有 ``reference_wavelength``、指數沒有 ``kappa_wavelength0`` 時原本默默被忽略。
    B-07: a slope without ``reference_wavelength`` and an exponent without ``kappa_wavelength0`` were
    silently dropped."""
    for broken, field, missing in (
        (_slope(copy.deepcopy(doc)), "n_eff_slope", "reference_wavelength"),
        (_kappa(copy.deepcopy(doc), wavelength_exponent=3.0), "wavelength_exponent", "kappa_wavelength0"),
        (_kappa(copy.deepcopy(doc), decay_length=None), "kappa0", "decay_length"),
    ):
        tmpl = broken["templates"]
        for t in ("wg_sin_925", "dc_default"):
            tmpl[t] = {k: v for k, v in tmpl[t].items() if v is not None}
        with pytest.raises(QHDLValidationError) as exc:
            _realize(broken)
        errors = [d for d in exc.value.diagnostics if d.severity == "error"]
        assert {d.code for d in errors} == {"QHDL-E011"}
        assert any(f"'{field}'" in d.message_en and missing in d.message_en for d in errors)


def test_r2_b_07_complete_fits_are_used(doc: Doc) -> None:
    """B-07：完整的擬合：n_g = n_eff − λ·dn/dλ，κ ∝ (λ/λ₀)^p / complete fits: the group index follows the slope
    and κ the power law."""
    lam0 = {"value": 925, "unit": "nm"}
    _slope(doc, reference_wavelength=lam0)
    _kappa(doc, wavelength_exponent=3.0, kappa_wavelength0=lam0)
    rd = _realize(doc)
    env = EnvironmentModel.from_device(rd).nominal()

    def act(cid: str, lam: float) -> Any:
        return build_component(rd, cid).derive_dynamics(component_params(rd, cid), env, lam)

    length = component_params(rd, "rail0")["length"].value_si
    group_index = act("rail0", LAM).group_delay_s[0] * 299_792_458.0 / length
    assert group_index == pytest.approx(1.74 + 4e5 * LAM, rel=1e-3)
    theta = [_coupler_angle(rd, lam) for lam in (900e-9, 925e-9, 950e-9)]
    assert theta[1] == pytest.approx(math.pi / 4, rel=1e-6)
    assert theta[0] / theta[1] == pytest.approx((900 / 925) ** 3, rel=1e-6)
    assert theta[2] / theta[1] == pytest.approx((950 / 925) ** 3, rel=1e-6)


def _coupler_angle(rd: RealizedDevice, lam: float) -> float:
    p = component_params(rd, "mzi_q0")
    fit = fit_from_params(p, "coupler_a.")
    assert fit is not None
    return fit.kappa(p["coupler_a.gap"].value_si, lam) * p["coupler_a.length"].value_si


def test_r2_b_07_a_component_may_complete_its_template(doc: Doc) -> None:
    """B-07：缺的參數可以由使用該 template 的元件補上；0 的斜率不需要參考點 / the component using a template may
    supply what the template lacks, and a zero slope needs no reference point."""
    fit = _slope(copy.deepcopy(doc))["templates"]["wg_sin_925"]
    doc["templates"]["wg_fit"] = fit
    _design(doc, "rail0")["cross_section"] = {"ref": "wg_fit"}
    with pytest.raises(QHDLValidationError, match="reference_wavelength"):
        _realize(doc)
    fit["n_eff_slope"]["value"] = 0
    _realize(doc)
    fit["n_eff_slope"]["value"] = -4e5
    _design(doc, "rail0")["reference_wavelength"] = {"value": 925, "unit": "nm"}
    _realize(doc)


@pytest.mark.parametrize(
    ("cid", "field", "value"),
    [
        ("det_r0", "jitter_tail_weight", 0.1),
        ("det_r0", "efficiency_half_temperature", {"value": 3, "unit": "K"}),
        ("qd0", "phonon", {"model": "super_ohmic", "alpha": {"value": 0.027, "unit": "ps^2"}}),
    ],
)
def test_r2_b_07_other_halves_of_a_pair(doc: Doc, cid: str, field: str, value: Any) -> None:
    """B-07 的同類：成對參數只給一半 / siblings: only one half of a pair of parameters is given."""
    _design(doc, cid)[field] = value
    with pytest.raises(QHDLValidationError, match="QHDL-E011"):
        _realize(doc)


# ----------------------------------------------------------------------------------------- B-08
def test_r2_b_08_a_zero_thermo_optic_coefficient_is_zero() -> None:
    """B-08：``dn_dT: 0`` 原本被當成沒給而換成熔融石英的值；此時只剩熱膨脹的相位 2π n α L ΔT/λ。
    B-08: ``dn_dT: 0`` used to be read as missing and replaced by silica's; only the thermal expansion phase
    2π n α L ΔT/λ is left."""
    fiber, length = FiberDelayLine("f", "L2"), 1.0

    def phase(temperature: float, **extra: float) -> float:
        env = EnvironmentSample.of({"chip_temperature": temperature})
        act = fiber.derive_dynamics(params(length=length, **extra), env, LAM)
        return float(np.angle(act.matrix[0, 0]))

    dT = 0.1
    silica = get_material("SiO2")
    expansion = 2 * math.pi / LAM * silica.n(LAM) * FIBER_THERMAL_EXPANSION * length * dT
    turn = 2 * math.pi
    zero = (phase(293.15 + dT, dn_dT=0.0) - phase(293.15, dn_dT=0.0)) % turn
    assert zero == pytest.approx(expansion % turn, abs=1e-6)
    default = (phase(293.15 + dT) - phase(293.15)) % turn
    assert default == pytest.approx((expansion + turn / LAM * silica.dn_dT() * length * dT) % turn, abs=1e-6)


# ----------------------------------------------------------------------------------------- B-09
def _blinking(doc: Doc, **rates: float) -> Doc:
    _design(doc, "qd0")["blinking"] = {k: {"value": v, "unit": "1/s"} for k, v in rates.items()}
    return doc


@pytest.mark.parametrize(("on", "off", "bright"), [(0.0, 1e4, 0.0), (1e4, 0.0, 1.0), (0.0, 0.0, 1.0)])
def test_r2_b_09_blinking_with_a_zero_rate(doc: Doc, on: float, off: float, bright: float) -> None:
    """B-09：平穩亮態機率為 k_on/(k_on + k_off)：on_rate = 0 時永遠暗，不是永遠亮；off_rate = 0 時永遠亮。
    B-09: the stationary on-probability is k_on/(k_on + k_off): with on_rate = 0 the dot is always dark, not
    always bright; with off_rate = 0 it is always bright."""
    rd = _realize(_blinking(doc, on_rate=on, off_rate=off))
    model = EnvironmentModel.from_device(rd)
    rng = np.random.default_rng(0)
    samples = [model.sample(rng) for _ in range(20)] + [model.nominal(), model.stream(1e-6).draw(rng)]
    assert {s.scalar("qd0.blink_state", 1.0) for s in samples} == {bright}
    em = build_component(rd, "qd0").derive_dynamics(component_params(rd, "qd0"), samples[0], LAM)
    assert isinstance(em, SourceEmission)
    assert (em.distribution.get((0,), 0.0) == 1.0) == (bright == 0.0)


@pytest.mark.parametrize("rate", ["on_rate", "off_rate"])
def test_r2_b_09_one_blinking_rate_alone_is_an_error(doc: Doc, rate: str) -> None:
    """B-09：只給一個速率時狀態機率沒有定義 / with one rate alone the state probabilities are undefined."""
    with pytest.raises(QHDLValidationError, match=r"blinking\.(on|off)_rate"):
        _realize(_blinking(doc, **{rate: 1e4}))


def test_r2_b_09_telegraph_correlation_without_switching() -> None:
    """B-09：不切換的過程沒有起伏 / a process that never switches does not fluctuate."""
    assert telegraph_correlation(0.0, 0.0, 1.0) == 0.0
    assert telegraph_correlation(0.0, 5.0, 1.0) == 0.0
    assert telegraph_correlation(1.0, 1.0, 0.0) == pytest.approx(0.25)


# ----------------------------------------------------------------------------------------- B-10
def _with_laser(doc: Doc, rms: float | None) -> Doc:
    design: Doc = {"wavelength": {"value": 920, "unit": "nm"}}
    if rms is not None:
        design["power_rms_fraction"] = rms
    doc["components"].append(
        {"id": "pump", "type": "pulsed_laser", "fidelity": "L1", "design": design,
         "ports": {"out": {"kind": "optical_out"}}}
    )  # fmt: skip
    return doc


def test_r2_b_10_unused_laser_noise_is_declared(doc: Doc) -> None:
    """B-10：雷射的 ``power_rms_fraction`` 沒有時間尺度，功率起伏由 ``environment.pump_drift`` 給定；沒給時
    manifest 要說明它沒有算進去。
    B-10: ``power_rms_fraction`` has no time scale, so ``environment.pump_drift`` gives the power
    fluctuation; the manifest says so when it is not applied."""

    def left_out(d: Doc) -> list[str]:
        rd = _realize(d)
        found = [a for a in rd.manifest_fields()["environment_assumptions"] if "power_rms_fraction" in a]
        assert [a for a in EnvironmentModel.from_device(rd).assumptions if "power_rms_fraction" in a] == found
        return found

    noisy = _with_laser(copy.deepcopy(doc), 0.005)
    (text,) = left_out(noisy)
    assert text.startswith("pump.power_rms_fraction not applied")
    noisy["environment"]["pump_drift"] = {"std": 0.005, "correlation_time": {"value": 1, "unit": "s"}}
    assert left_out(noisy) == []
    assert EnvironmentModel.from_device(_realize(noisy)).std("pump_power_factor") == pytest.approx(0.005)
    assert left_out(_with_laser(copy.deepcopy(doc), None)) == []
    assert left_out(_with_laser(copy.deepcopy(doc), 0.0)) == []


@pytest.mark.parametrize(
    ("ctype", "field"),
    [("pulsed_laser", "power_rms_fraction"), ("mzi", "visibility"), ("snspd", "bias_fraction")],
)
def test_r2_b_10_recorded_only_fields_are_listed(ctype: str, field: str) -> None:
    """B-10：只記錄、不影響模型的欄位列在該型別的 limitations / fields that no model reads are listed in the
    limitations of their type."""
    spec = get_spec(ctype)
    assert spec is not None
    assert any(field in text and "recorded only" in text for text in spec.limitations)
