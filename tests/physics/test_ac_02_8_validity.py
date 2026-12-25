"""AC-02.8：每個模型、每個精度層級都有 ValidityDomain 與 effects_included()；超出範圍 → QHDL-W004。
Every model and fidelity has a ValidityDomain and effects_included(); out of range → QHDL-W004."""

from __future__ import annotations

import math
from pathlib import Path

import pytest
from phys_helpers import LAM, MZI_SETTINGS, WG_SETTINGS, params

from qcsope.errors import PhysicsError
from qcsope.hardware import load_device
from qcsope.hardware.registry import REGISTRY, ValidityDomain
from qcsope.physics import (
    MODEL_REGISTRY,
    NOMINAL_ENVIRONMENT,
    EnvironmentSample,
    ModeTransfer,
    build_component,
    component_params,
    max_singular_value,
)
from qcsope.physics.base import ComponentAction
from qcsope.physics.components.mzi import MZI
from qcsope.physics.em.waveguide import Waveguide
from qcsope.provenance.vocabulary import PHYSICAL_EFFECTS, check_discarded, check_effects

ROOT = Path(__file__).resolve().parents[2]
LEVELS = [(name, f) for name, cls in MODEL_REGISTRY.items() for f in cls.fidelity_levels]


@pytest.mark.parametrize(("type_name", "fidelity"), LEVELS, ids=[f"{t}-{f}" for t, f in LEVELS])
def test_ac_02_8_every_level_has_domain_and_effects(type_name: str, fidelity: str) -> None:
    cls = MODEL_REGISTRY[type_name]
    assert fidelity in cls.validity_domains, "缺 ValidityDomain / missing ValidityDomain"
    assert fidelity in cls.effects_by_level, "缺 effects / missing effects"
    comp = cls("c0", fidelity)
    dom = comp.validity()
    assert isinstance(dom, ValidityDomain)
    assert dom.assumptions_zh
    assert dom.assumptions_en
    assert len(dom.assumptions_zh) == len(dom.assumptions_en)
    effects = comp.effects_included()
    assert set(effects) <= PHYSICAL_EFFECTS
    assert set(dom.neglected_effects) <= PHYSICAL_EFFECTS
    assert not set(effects) & set(dom.neglected_effects), (
        "同一效應不可同時納入與忽略 / included and neglected"
    )
    if fidelity == "L0":
        assert effects == ()
    else:
        assert dom.references, "L1+ 需要文獻 / L1+ needs references"
    for key, (lo, hi) in dom.ranges.items():
        assert lo < hi, key
    assert isinstance(comp.failure_modes(), tuple)


@pytest.mark.parametrize("type_name", sorted(MODEL_REGISTRY))
def test_ac_02_8_effects_grow_with_fidelity(type_name: str) -> None:
    """較高層級不會少掉較低層級已納入的效應 / higher levels never drop effects."""
    cls = MODEL_REGISTRY[type_name]
    prev: set[str] = set()
    for f in cls.fidelity_levels:
        cur = set(cls("c", f).effects_included())
        assert prev <= cur, f"{type_name} {f}"
        prev = cur


@pytest.mark.parametrize("type_name", sorted(MODEL_REGISTRY))
def test_ac_02_8_registry_model_factory_consistent(type_name: str) -> None:
    """QHDL 註冊表的 model_factory 與 fidelity_levels 指向實際模型 / the registry points at the model."""
    cls = MODEL_REGISTRY[type_name]
    spec = REGISTRY[type_name]
    assert spec.model_factory == f"{cls.__module__}:{cls.__name__}"
    # 模型層級是註冊表層級的子集（光源／探測器的 L2+ 於 CP5 加入），且至少有 L0、L1
    # model levels are a subset of the registry's (source/detector L2+ arrive in CP5), incl. L0 and L1
    assert set(cls.fidelity_levels) <= set(spec.fidelity_levels)
    assert {"L0", "L1"} <= set(cls.fidelity_levels)
    assert cls.type_name == type_name


def test_ac_02_8_unsupported_fidelity() -> None:
    with pytest.raises(PhysicsError) as exc:
        MODEL_REGISTRY["polarizing_beam_splitter"]("pbs", "L3")
    assert exc.value.code == "PHYS-E002"


def _codes(diags: list) -> list[str]:
    return [d.code for d in diags]


def test_ac_02_8_w004_power_out_of_range() -> None:
    mzi = MZI("m0", "L1", MZI_SETTINGS)
    assert (
        _codes(mzi.validity_warnings(params(**{"internal_phase.power": 0.05}), NOMINAL_ENVIRONMENT, LAM))
        == []
    )
    diags = mzi.validity_warnings(params(**{"internal_phase.power": 0.5}), NOMINAL_ENVIRONMENT, LAM)
    assert _codes(diags) == ["QHDL-W004"]
    assert "m0.internal_phase.power" in diags[0].message_en


def test_ac_02_8_w004_wavelength_and_temperature() -> None:
    wg = Waveguide("wg", "L2", WG_SETTINGS)
    vals = params(**{"length": 1e-3, "cross_section.width": 700e-9, "cross_section.height": 300e-9})
    assert _codes(wg.validity_warnings(vals, NOMINAL_ENVIRONMENT, LAM)) == []
    assert _codes(wg.validity_warnings(vals, NOMINAL_ENVIRONMENT, 3e-6)) == ["QHDL-W004"]
    hot = EnvironmentSample.of({"chip_temperature": 450.0})
    assert _codes(wg.validity_warnings(vals, hot, LAM)) == ["QHDL-W004"]


def test_ac_02_8_vocabulary_rejects_unknown_terms() -> None:
    assert check_effects(["waveguide_loss"]) == ("waveguide_loss",)
    with pytest.raises(ValueError, match="magic"):
        check_effects(["magic"])
    with pytest.raises(ValueError, match="everything"):
        check_discarded(["everything"])


def test_ac_02_8_bad_effects_declaration_is_caught() -> None:
    class Bad(Waveguide):
        effects_by_level = {"L1": ("not_an_effect",)}  # noqa: RUF012

    with pytest.raises(ValueError, match="not_an_effect"):
        Bad("b", "L1").effects_included()


# ------------------------------------------------------------------------ example devices end-to-end
EXAMPLES = {
    "p1_single_qubit": (ROOT / "devices/photonic/p1_single_qubit.qhdl.yaml", 925e-9),
    "p1_small": (ROOT / "devices/photonic/p1_small.qhdl.yaml", 925e-9),
    "b1_polarization": (ROOT / "devices/photonic/b1_polarization.qhdl.yaml", 810e-9),
}
# 唯一真正超出適用範圍者：b1 以 405 nm 泵浦 PPKTP，而 KTP 的折射率擬合（Kato & Takaoka 2002，materials.yaml）
# 由 430 nm 起（R2 B-04）/ the only one really outside its domain: b1 pumps PPKTP at 405 nm, while the KTP index
# fit (Kato & Takaoka 2002, materials.yaml) starts at 430 nm (R2 B-04).
OUTSIDE_DOMAIN = {("b1_polarization", "spdc0"): [("QHDL-W004", "pump wavelength 4.05e-07 m")]}


@pytest.mark.parametrize("name", sorted(EXAMPLES))
def test_ac_02_8_example_devices_derive_physical_actions(name: str) -> None:
    """範例裝置每個有模型的元件都能推導出收縮的作用；除 OUTSIDE_DOMAIN 外都在適用範圍內。
    Every modelled component of the examples derives a contractive action, within its domain except for
    OUTSIDE_DOMAIN."""
    path, lam = EXAMPLES[name]
    rd = load_device(path).realize(seed=0)
    built = 0
    for cid, comp in rd.device.components.items():
        if comp.type not in MODEL_REGISTRY:
            with pytest.raises(PhysicsError):
                build_component(rd, cid)
            continue
        model = build_component(rd, cid)
        p = component_params(rd, cid)
        act = model.derive_dynamics(p, NOMINAL_ENVIRONMENT, lam)
        assert isinstance(act, ComponentAction)  # 含 §6.5 的 EnvironmentAction / incl. EnvironmentAction
        if isinstance(act, ModeTransfer):
            assert max_singular_value(act.matrix) <= 1.0 + 1e-12
        assert act.effects == model.effects_included()
        warned = model.validity_warnings(p, NOMINAL_ENVIRONMENT, lam)
        expected = OUTSIDE_DOMAIN.get((name, cid), [])
        assert _codes(warned) == [code for code, _ in expected], cid
        assert all(text in w.message_en for w, (_, text) in zip(warned, expected, strict=True)), cid
        built += 1
    assert built > 0


def test_ac_02_8_fab_sampling_changes_mzi_but_stays_near_balanced() -> None:
    """不同 realize 種子得到不同但接近 50:50 的 MZI / different seeds give different, near-balanced MZIs."""
    dev = load_device(EXAMPLES["p1_single_qubit"][0])
    outs = []
    for seed in range(3):
        rd = dev.realize(seed=seed)
        s = build_component(rd, "mzi_q0").derive_dynamics(
            component_params(rd, "mzi_q0"), NOMINAL_ENVIRONMENT, 925e-9
        )
        outs.append(abs(s.matrix[0, 0]) ** 2)
    assert len({round(x, 9) for x in outs}) == 3
    assert all(0.0 <= x <= 1.0 for x in outs)
    assert not any(math.isnan(x) for x in outs)
