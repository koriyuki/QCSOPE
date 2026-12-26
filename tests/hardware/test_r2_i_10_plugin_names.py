"""R2-I-10：名稱重複的 plugin 必須報錯並指出雙方，不得默默忽略其中一個（spec §5.5）。

R2-I-10: plug-ins with a duplicate name must fail and name both sides instead of one being silently
ignored (spec §5.5).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from importlib.metadata import EntryPoint
from typing import Any

import pytest

from qcsope.compiler import dialects
from qcsope.hardware.registry import REGISTRY, load_plugins, plugins
from qcsope.hardware.registry.plugins import (
    ComponentPlugin,
    load_component_specs,
    plugin_objects,
    register_plugin_object,
    reset_plugin_cache,
)
from qcsope.physics import models

GROUP = "qcsope.components"


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    load_plugins()
    yield
    for table in plugins._MANUAL.values():
        table.pop("r2_i_10", None)
    reset_plugin_cache()


def _register(plugin: Any, group: str = GROUP) -> None:
    register_plugin_object(group, "r2_i_10", lambda: plugin)


@pytest.mark.parametrize(("taken", "owner"), [("transmon", "'superconducting'"), ("mzi", "QCSOPE itself")])
def test_r2_i_10_a_taken_component_type_is_refused(taken: str, owner: str) -> None:
    spec = replace(REGISTRY[taken], principle_en="another model")
    _register(ComponentPlugin((spec,), {}, (), spec.architecture))
    with pytest.raises(ValueError, match=taken) as e:
        load_component_specs(dict(REGISTRY))
    assert "'r2_i_10'" in str(e.value)
    assert owner in str(e.value)


def test_r2_i_10_the_same_type_twice_is_refused_even_if_equal() -> None:
    """兩個 plugin 的模型可能不同，所以相同的規格也不行 / their models may differ, so equal specs do not help."""
    _register(ComponentPlugin((REGISTRY["transmon"],), {}, (), "superconducting"))
    with pytest.raises(ValueError, match="'superconducting'"):
        load_component_specs({})


def test_r2_i_10_loading_again_changes_nothing() -> None:
    before = dict(REGISTRY)
    assert load_plugins() == ()
    assert before == REGISTRY


def test_r2_i_10_a_new_type_is_still_accepted() -> None:
    _register(
        ComponentPlugin((replace(REGISTRY["transmon"], type_name="r2_i_10_part"),), {}, (), "superconducting")
    )
    registry = dict(REGISTRY)
    assert load_component_specs(registry) == ("r2_i_10_part",)


def test_r2_i_10_the_namespace_is_checked_without_effects_too() -> None:
    """命名空間錯誤的 noise group 之前不會出現在任何預算裡，也沒有訊息 / noise groups under a wrong namespace
    used to vanish from every budget without a message."""
    spec = replace(REGISTRY["transmon"], type_name="r2_i_10_part")
    groups = {"other:t1": ((spec.type_name, "t1", 1.0),)}
    _register(ComponentPlugin((spec,), {}, (), "other", groups))
    with pytest.raises(ValueError, match="'other'"):
        load_component_specs(dict(REGISTRY))


def test_r2_i_10_a_core_model_or_dialect_cannot_be_replaced(monkeypatch: pytest.MonkeyPatch) -> None:
    models.load_model_plugins()
    dialects.load_dialect_plugins()
    monkeypatch.setattr(models, "_PLUGINS_LOADED", False)
    monkeypatch.setattr(dialects, "_LOADED", False)
    spec = replace(REGISTRY["transmon"], type_name="r2_i_10_part")
    _register(ComponentPlugin((spec,), {"mzi": models.MODEL_REGISTRY["waveguide"]}, (), "superconducting"))
    monkeypatch.setattr(models, "load_plugins", lambda: ())
    with pytest.raises(ValueError, match="component model 'mzi'"):
        models.load_model_plugins()
    fake = replace(dialects.PIR_DIALECTS["photonic"], operations=())
    _register(fake, "qcsope.pir_dialects")
    with pytest.raises(ValueError, match="PIR dialect 'photonic'"):
        dialects.load_dialect_plugins()
    assert dialects.PIR_DIALECTS["photonic"].operations


def test_r2_i_10_two_installed_plugins_with_one_entry_point_name(monkeypatch: pytest.MonkeyPatch) -> None:
    def installed(*values: str) -> None:
        eps = [EntryPoint("sc", v, GROUP) for v in values]
        monkeypatch.setattr(plugins, "entry_points", lambda group: eps)
        reset_plugin_cache()

    # 同一個套件被看到兩次不是衝突 / one package seen twice is no conflict
    installed("math:sin", "math:sin")
    assert "sc" in plugin_objects(GROUP)
    installed("math:sin", "math:cos")
    with pytest.raises(ValueError, match="two installed plug-ins") as e:
        plugin_objects(GROUP)
    assert "math:sin" in str(e.value)
    assert "math:cos" in str(e.value)
