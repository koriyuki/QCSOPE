"""SPEC-EXP-006（spec §5.5、§17）：plugin override 通道讓 noise budget 在 plugin 架構上運作。

plugin 以 ``ComponentPlugin.noise_groups`` 登錄帶命名空間的群組；理想化的參數經
``simulate(program, rd, env, overrides)`` 與 ``component_params(..., overrides=)`` 作用在物理模型上。

The plug-in override channel makes the noise budget work on plug-in architectures: plug-ins register
namespaced groups in ``ComponentPlugin.noise_groups``, and the idealized parameters reach the physics
model through the extractor signature and ``component_params(..., overrides=)``.
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from qcsope.analysis import noise_budget, probability_metric
from qcsope.analysis.noise_budget import device_groups, excluded_groups, group_overrides
from qcsope.backends import VirtualBackend
from qcsope.frontend import QuantumCircuit
from qcsope.hardware.registry.plugins import plugin_noise_groups

ROOT = Path(__file__).resolve().parents[2]
SC = ROOT / "devices/superconducting/sc_minimal.qhdl.yaml"
ION = ROOT / "devices/trapped_ion/ion_minimal.qhdl.yaml"


def _bell() -> QuantumCircuit:
    qc = QuantumCircuit(2, 2, name="bell")
    qc.h(0).cx(0, 1)
    qc.measure(0, 0)
    qc.measure(1, 1)
    return qc


def _parity(p: dict[str, float]) -> float:
    return p.get("00", 0.0) + p.get("11", 0.0)


def _flip() -> QuantumCircuit:
    """單 qubit：X 後量測（不需雙 qubit 閘，跑得快）/ one qubit: X then measure (no two-qubit gate)."""
    qc = QuantumCircuit(2, 2, name="flip")
    qc.x(0)
    qc.measure(0, 0)
    qc.measure(1, 1)
    return qc


def _p10(p: dict[str, float]) -> float:
    return p.get("10", 0.0)


@pytest.mark.parametrize(
    ("path", "module", "ns"),
    [(SC, "qcsope_superconducting", "superconducting"), (ION, "qcsope_trapped_ion", "trapped_ion")],
)
def test_spec_exp_006_plugin_noise_groups_are_namespaced_and_used(path: Path, module: str, ns: str) -> None:
    pytest.importorskip(module)
    be = VirtualBackend(path, preset="literature_2026", fabrication="known")
    groups = plugin_noise_groups(ns)
    assert groups
    assert all(g.startswith(f"{ns}:") for g in groups)
    known = device_groups(be.realized)
    assert set(groups) <= set(known)
    usable = [g for g in groups if g not in excluded_groups(be.realized, known)]
    assert usable  # 至少一個群組在此裝置上有參數 / at least one group acts on the device
    for g in usable:
        assert group_overrides(be.realized, g)


@pytest.mark.parametrize(
    ("path", "module", "ns", "groups"),
    [
        (SC, "qcsope_superconducting", "superconducting", ("energy_relaxation", "pure_dephasing")),
        (ION, "qcsope_trapped_ion", "trapped_ion", ("dephasing", "detection_background")),
    ],
)
def test_spec_exp_006_plugin_noise_budget_ablation(
    path: Path, module: str, ns: str, groups: tuple[str, ...]
) -> None:
    """全理想時回到理想值，各群組的消融貢獻 ≥ 0，且命名空間群組真的改變結果（spec §17 MUST）。
    All groups ideal gives the ideal value, every ablation contribution is ≥ 0, and the namespaced
    groups do change the result."""
    pytest.importorskip(module)
    be = VirtualBackend(path, preset="literature_2026", fabrication="known")
    # 只算兩個 plugin 群組，用單 qubit 電路（每次主方程式約 3 s；核心群組在這些裝置上沒有參數）/ two
    # plug-in groups on a one-qubit circuit (a master-equation run takes ~3 s; core groups do not apply)
    names = tuple(f"{ns}:{g}" for g in groups)
    assert set(names) <= set(plugin_noise_groups(ns))
    nb = noise_budget(be, _flip(), probability_metric(_p10), shots=None, groups=names, metric_name="P(10)")
    assert set(nb.contributions) == set(names)
    assert all(e.value >= -1e-9 for e in nb.contributions.values())
    # 文獻值的離子很接近理想（偵測背景約 5e-5）/ literature ions are near ideal (detection ~5e-5)
    assert sum(e.value for e in nb.contributions.values()) > 1e-5
    assert nb.ideal.value >= nb.total.value
    assert math.isfinite(nb.ideal.value)
    assert nb.ideal.value <= 1.0 + 1e-9
