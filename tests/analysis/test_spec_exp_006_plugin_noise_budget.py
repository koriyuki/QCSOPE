"""SPEC-EXP-006（spec §5.5、§17）：plugin override 通道讓 noise budget 在 plugin 架構上運作。

plugin 以 ``ComponentPlugin.noise_groups`` 登錄帶命名空間的群組；理想化的參數經
``simulate(program, rd, env, overrides)`` 與 ``component_params(..., overrides=)`` 作用在物理模型上。

The plug-in override channel makes the noise budget work on plug-in architectures: plug-ins register
namespaced groups in ``ComponentPlugin.noise_groups``, and the idealized parameters reach the physics
model through the extractor signature and ``component_params(..., overrides=)``.
"""

from __future__ import annotations

import math
import warnings
from pathlib import Path
from typing import Any

import pytest

from qcsope.analysis import noise_budget, probability_metric
from qcsope.analysis.noise_budget import device_groups, excluded_groups, group_overrides
from qcsope.backends import VirtualBackend
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device
from qcsope.hardware.registry.plugins import plugin_noise_exclusions, plugin_noise_groups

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
    """全理想時回到理想值 1（容許已知模型的校正殘餘 1e-5），各群組的消融貢獻 ≥ 0，且命名空間群組真的改變結果
    （spec §17 MUST）。All groups ideal gives the ideal value 1 (up to the known model's calibration residue
    of 1e-5), every ablation contribution is ≥ 0, and the namespaced groups do change the result."""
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
    assert math.isclose(nb.ideal.value, 1.0, abs_tol=1e-5)


def _p11(p: dict[str, float]) -> float:
    return p.get("11", 0.0)


@pytest.mark.parametrize(
    ("path", "module", "preset", "seed", "fabrication"),
    [
        (SC, "qcsope_superconducting", "literature_2026", 5, "sampled"),
        (SC, "qcsope_superconducting", "l2", 0, "known"),
        (ION, "qcsope_trapped_ion", "l2", 0, "sampled"),
    ],
)
def test_r2_i_02_all_groups_ideal_gives_the_ideal_bell_state(
    path: Path, module: str, preset: str, seed: int, fabrication: Any
) -> None:
    """R2-I-02：Bell 態的 P(11)，全部群組理想時為 0.5（spec §17 MUST）；每個實體都要成立，含抽樣的製程偏差與 L2
    的效應。修正前 SC 的這個實體是 0.0353。P(11) of the Bell state is 0.5 with every group ideal, on sampled
    instances and with the L2 effects too; before the fix this SC instance gave 0.0353."""
    pytest.importorskip(module)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # 未校正的頻率（R2-I-01）/ uncalibrated frequency
        be = VirtualBackend(path, preset=preset, seed=seed, fabrication=fabrication)
        nb = noise_budget(be, _bell(), probability_metric(_p11), shots=None, groups=(), metric_name="P(11)")
    assert math.isclose(nb.ideal.value, 0.5, abs_tol=1e-5)
    assert abs(nb.total.value - 0.5) > 1e-4
    # 每個群組不是計算就是附理由排除 / every group is either computed or excluded with a reason
    everything = device_groups(be.realized)
    assert {g for g in everything if g.startswith(be.architecture)} == {
        *plugin_noise_groups(be.architecture),
        *plugin_noise_exclusions(be.architecture),
    }


def test_r2_i_02_residual_coupling_is_excluded_with_a_reason() -> None:
    pytest.importorskip("qcsope_superconducting")
    name = "superconducting:residual_coupling"
    dev = load_device(SC, preset="literature_2026")
    reason = plugin_noise_exclusions("superconducting")[name][2]
    assert excluded_groups(dev.realize(0))[name] != reason  # 裝置上為 0 / zero on the shipped device
    coupled = dev.with_overrides({"c01.residual_coupling": {"value": 0.5, "unit": "MHz"}})
    assert excluded_groups(coupled.realize(0))[name] == reason
    # 製程偏差只在抽樣的實體上能理想化 / a fabrication offset exists on a sampled instance only
    freq = "superconducting:uncalibrated_frequency"
    rd = dev.realize(0)
    assert group_overrides(rd, freq) == {"q0": {"max_frequency": pytest.approx(5.6e9)}}
    assert "no sampled fabrication deviation" in excluded_groups(rd.known())[freq]


def test_r2_i_02_worse_readout_contributes_more() -> None:
    """spec §17 MUST：把群組的參數變差，貢獻單調增加；貢獻等於 erfc 公式的指派錯誤 / degrading a group's parameter
    increases its contribution; the contribution is the assignment error of the erfc formula."""
    pytest.importorskip("qcsope_superconducting")
    group = "superconducting:readout_assignment"
    # 只留讀出誤差 / readout errors only
    no_decay = {f"{q}.{t}": {"value": 1e6, "unit": "s"} for q in ("q0", "q1") for t in ("t1", "t2")}
    seen = []
    for photons in (8.0, 5.0, 3.0):
        dev = load_device(SC, preset="literature_2026").with_overrides(
            {"r0.readout_photons": photons, "r1.readout_photons": photons, **no_decay}
        )
        be = VirtualBackend(dev, fabrication="known")
        nb = noise_budget(be, _flip(), probability_metric(_p10), shots=None, groups=[group])
        # SNR = 2√(2ηκn̄τ)·sin(arctan(2χ/κ))，κ = 2π·2 MHz、χ/κ = 1/2、η = 0.3、τ = 300 ns
        snr = 2 * math.sqrt(2 * 0.3 * 2 * math.pi * 2e6 * photons * 300e-9) * math.sin(math.atan(1.0))
        eps = 0.5 * math.erfc(snr / (2 * math.sqrt(2)))
        assert nb.contributions[group].value == pytest.approx(1 - (1 - eps) ** 2, rel=1e-3)
        seen.append(nb.contributions[group].value)
    assert seen[0] < seen[1] < seen[2]


def test_r2_i_02_sensitivity_covers_the_plugin_parameters() -> None:
    """預設參數含 plugin 群組的（修正前為空）；∂P(10)/∂ln T1 為正 / the default parameters include those of the
    plug-in groups (they were empty before); ∂P(10)/∂ln T1 is positive."""
    pytest.importorskip("qcsope_superconducting")
    be = VirtualBackend(SC, preset="literature_2026", fabrication="known")
    groups = ("superconducting:energy_relaxation", "superconducting:readout_assignment")
    nb = noise_budget(be, _flip(), probability_metric(_p10), "sensitivity", shots=None, groups=groups)
    assert set(nb.contributions) == {"transmon.t1", "readout_resonator.readout_photons"}
    assert all(e.value > 0 for e in nb.contributions.values())
