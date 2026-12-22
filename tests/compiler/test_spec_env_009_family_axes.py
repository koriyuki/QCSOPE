"""SPEC-ENV-009（spec §7.16、§9.6）：T1 的製備與 fusion 對作用在其元件上的**每個**共享環境過程條件化。

先前只對一維 ``pump_power_factor`` 條件化，閃爍、頻譜擴散、σ_tune、溫漂、振動與 ``plugin:`` 產生器在
T1 中被靜默丟棄。現在 family 的軸是作用在產生器／fusion 模組元件上的所有過程；端點差可忽略的軸不展開，
其差計入內插誤差（不再靜默）。

SPEC-ENV-009: T1 preparations and fusions are conditioned on every shared environment process acting
on their components, not only the pump drift. Negligible axes are not expanded and their difference
joins the interpolation error instead of being dropped silently.
"""

from __future__ import annotations

from typing import Any

import pytest
from fbqc_helpers import p2_device

from qcsope.compiler.modules import ModuleInstruments


def _with_qd_processes(doc: dict[str, Any]) -> None:
    for comp in doc["components"]:
        if comp["id"] == "qd_gen":
            comp["design"]["stark_tuning_residual"] = {"value": 2.0, "unit": "GHz"}
            comp["design"]["blinking"] = {
                "on_rate": {"value": 1e3, "unit": "1/s"},
                "off_rate": {"value": 1e2, "unit": "1/s"},
            }


@pytest.fixture(scope="module")
def mods() -> ModuleInstruments:
    return ModuleInstruments(
        p2_device("literature_2026", edit=_with_qd_processes), cache_dir=False, env_points=3
    )


def test_spec_env_009_qd_processes_become_family_axes(mods: ModuleInstruments) -> None:
    names = {p.name for p in mods.env_model.processes}
    assert {"qd_gen.tuning_offset", "qd_gen.blink_state"} <= names
    axes = mods.env_axes(("qd_gen",))
    assert set(axes) >= {"qd_gen.tuning_offset", "qd_gen.blink_state"}
    assert list(axes["qd_gen.blink_state"]) == [0.0, 1.0]
    fam = mods.preparation_family("ghz3")
    assert fam is not None
    # 閃爍是展開的軸；單一量子點的共同頻移對產生器可忽略，只計入誤差界 / blinking is an expanded axis;
    # a common shift of the single dot is negligible for the generator and only joins the error bound
    assert "qd_gen.blink_state" in fam.axes
    assert "qd_gen.tuning_offset" not in fam.axes
    assert fam.interpolation_error <= 1e-6


def test_spec_env_009_preparation_follows_blinking_and_detuning(mods: ModuleInstruments) -> None:
    """暗態量子點 → 預告機率趨近 0；亮態 = 名義值 / a dark dot kills the herald; bright is nominal."""
    nominal = mods.preparation("ghz3")
    dark = mods.preparation("ghz3", mods.processes_env({"qd_gen.blink_state": 0.0}))
    bright = mods.preparation("ghz3", mods.processes_env({"qd_gen.blink_state": 1.0}))
    assert dark.herald_prob < 1e-3 * bright.herald_prob
    assert bright.herald_prob == pytest.approx(nominal.herald_prob, rel=1e-9)
    # 環境樣本沒有閃爍鍵時取亮態（名義值），不是網格起點 / a sample without the key is bright
    unset = mods.preparation("ghz3", mods.processes_env({}))
    assert unset.herald_prob == pytest.approx(nominal.herald_prob, rel=1e-9)
    half = mods.preparation("ghz3", mods.processes_env({"qd_gen.blink_state": 0.5}))
    assert half.herald_prob == pytest.approx(0.5 * (dark.herald_prob + bright.herald_prob), rel=1e-9)


def test_spec_env_009_negligible_axes_are_counted_not_dropped() -> None:
    """名義 p2（只有 1 mK 晶片溫漂）：軸可忽略而不展開，但 family 存在且誤差界有記錄。
    Nominal P2 (1 mK chip drift only): the axis is negligible, yet the family exists and records it."""
    m = ModuleInstruments(p2_device("literature_2026"), cache_dir=False, env_points=3)
    assert "chip_temperature" in {p.name for p in m.env_model.processes}
    fam = m.fusion_family("II_boosted")
    assert fam is not None
    assert dict(fam.axes) == {}
    got = fam.at(m.processes_env({"chip_temperature": 300.0}))
    assert got.approximations[-1].error_bound == fam.interpolation_error


def test_spec_env_009_axis_screen_skips_extractions_that_cannot_change(
    mods: ModuleInstruments, monkeypatch: pytest.MonkeyPatch
) -> None:
    """軸篩選先比對萃取用到的元件動作：動作不變的端點（晶片溫漂對 L0 被動元件）不萃取；改變的（閃爍）
    照常萃取 / the axis screen compares the component actions first: end points that leave every
    action unchanged (chip drift on L0 passive parts) are not extracted, changed ones (blinking) are."""
    from qcsope.channels.primitives import P1_PRIMITIVES, environment_changes_primitive

    prim = P1_PRIMITIVES[mods.inv.generators["ghz3"][0]]
    hot = mods.processes_env({"chip_temperature": 298.154})
    dark = mods.processes_env({"qd_gen.blink_state": 0.0})
    kw = {"reference": mods._env_nominal, "wavelength_m": mods.wavelength_m}
    assert not environment_changes_primitive(mods.rd, prim, hot, **kw)
    assert environment_changes_primitive(mods.rd, prim, dark, **kw)

    import qcsope.compiler.modules as m

    calls: list[object] = []
    real = m.extract_preparation

    def counted(*a: object, **k: object) -> object:
        calls.append(k.get("env"))
        return real(*a, **k)

    monkeypatch.setattr(m, "extract_preparation", counted)
    fresh = ModuleInstruments(mods.rd, cache_dir=False, env_points=3)
    fresh._nominal_preparation("ghz3")
    calls.clear()
    fam = fresh.preparation_family("ghz3")
    assert fam is not None
    assert "chip_temperature" not in fam.axes
    from qcsope.channels.primitives import _same_value

    grid = fresh.env_axes(prim.components)["chip_temperature"]
    ends = [fresh.processes_env({"chip_temperature": float(g)}) for g in (grid[0], grid[-1])]
    assert calls  # 閃爍軸照常萃取 / the blinking axis is still extracted
    assert not any(_same_value(c.values, e.values) for c in calls for e in ends)  # type: ignore[union-attr]
