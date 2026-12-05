"""SPEC-QHDL-003：``failure_modes()`` 回傳 §18 效果名稱，且正好是該型別可注入的效果。
SPEC-QHDL-004：註冊表宣告的精度層級與物理模型一致（qd L3 → QHDL-E007）。

SPEC-QHDL-003 (spec §6.5, §18): ``failure_modes()`` returns §18 effect names, exactly the effects
that can be injected into that component type. SPEC-QHDL-004 (§6.4, §6.6): the registry's fidelity
levels match the physics model, so an unsupported level raises QHDL-E007.
"""

from __future__ import annotations

import copy

import pytest

from qcsope.experiment.core.effects import EFFECTS
from qcsope.experiment.presets import device_path
from qcsope.hardware import device_from_mapping
from qcsope.hardware.diagnostics import QHDLValidationError
from qcsope.hardware.registry import REGISTRY
from qcsope.hardware.yamlio import safe_load
from qcsope.physics.models import MODEL_REGISTRY


@pytest.mark.parametrize("type_name", sorted(MODEL_REGISTRY))
def test_spec_qhdl_003_failure_modes_are_injectable_effects(type_name: str) -> None:
    cls = MODEL_REGISTRY[type_name]
    modes = cls.failure_modes_
    assert set(modes) <= set(EFFECTS), modes
    injectable = {e for e, eff in EFFECTS.items() if eff.target_for(type_name) is not None}
    assert set(modes) == injectable


@pytest.mark.parametrize("type_name", sorted(MODEL_REGISTRY))
def test_spec_qhdl_004_registry_levels_match_the_model(type_name: str) -> None:
    spec = REGISTRY.get(type_name)
    if spec is None:  # plugin 型別 / plug-in type
        pytest.skip("not a built-in type")
    assert tuple(spec.fidelity_levels) == tuple(MODEL_REGISTRY[type_name].fidelity_levels)


def test_spec_qhdl_004_qd_l3_is_rejected() -> None:
    path = device_path("p1_single_qubit")
    doc = dict(safe_load(path.read_text(encoding="utf-8")))
    doc = copy.deepcopy(doc)
    for comp in doc["components"]:
        if comp.get("type") == "qd_single_photon_source":
            comp["fidelity"] = "L3"
    with pytest.raises(QHDLValidationError) as e:
        device_from_mapping(doc, preset="literature_2026", base_dir=path.parent)
    assert "QHDL-E007" in {d.code for d in e.value.diagnostics}
