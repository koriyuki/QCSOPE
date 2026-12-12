"""SPEC-ENG-015（spec §9.4）：``fusion_II_boosted`` = Bell 對輔助的 boosted fusion（3/4）。

規格表：``fusion_II_boosted`` 為「+ Bell 對輔助（3/4）」、4 個光子、Instrument(2→0)。輔助 Bell 對是
``bell_pair_heralded`` 在同一裝置與環境下的預告後態（糾纏輸入以特徵分支疊加注入）；假預告以「沒有輔助
光子」近似並計入近似誤差上界。Ewert–van Loock 的單光子輔助版本保留為 ``fusion_II_boosted_evl``。

Spec table: ``fusion_II_boosted`` is "+ Bell-pair ancilla (3/4)", 4 photons, Instrument(2→0). The
ancilla Bell pair is the heralded state of ``bell_pair_heralded`` on the same device and
environment (the entangled input is injected eigen-branch by eigen-branch); a false herald is
approximated by an absent ancilla and enters the approximation bound. The Ewert–van Loock variant with
single-photon ancillae stays available as ``fusion_II_boosted_evl``.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

import numpy as np
import pytest

from qcsope.channels import extract_instrument, extract_preparation
from qcsope.channels.primitives import P1_PRIMITIVES
from qcsope.hardware import RealizedDevice, load_device
from qcsope.validation.ideal import bell_state

DEVICE = Path(__file__).resolve().parents[2] / "devices" / "photonic" / "p1_primitives.qhdl.yaml"


@cache
def _rd(preset: str | None) -> RealizedDevice:
    return load_device(DEVICE, preset=preset).realize(seed=0)


def _p_success(instr, rho: np.ndarray) -> float:
    return sum(instr.probability(m, rho) for m in instr.outcomes if m.startswith("success"))


def test_spec_eng_015_boosted_fusion_uses_a_bell_pair_ancilla() -> None:
    prim = P1_PRIMITIVES["fusion_II_boosted"]
    assert prim.ancilla_state == "bell_pair_heralded"
    assert prim.n_photons == 4  # 2 個輸入 + Bell 對的 2 個光子 / two inputs + the pair's two photons
    assert len(prim.detectors) == 8
    evl = P1_PRIMITIVES["fusion_II_boosted_evl"]
    assert evl.ancilla_state is None
    assert evl.n_photons == 6


@pytest.mark.parametrize("name", ["fusion_II_boosted", "fusion_II_boosted_evl"])
def test_spec_eng_015_l0_success_is_three_quarters(name: str) -> None:
    inst = extract_instrument(_rd("ideal"), name)
    for xx in (0, 1):
        for zz in (0, 1):
            b = bell_state(xx, zz)
            rho = np.outer(b, b.conj())
            p = _p_success(inst, rho)
            # Ψ±（ZZ 奇宇稱）永遠成功、Φ± 一半 / Ψ± always succeed, Φ± half the time
            assert p == pytest.approx(1.0 if zz == 1 else 0.5, abs=1e-10), (xx, zz)
    assert (
        sum(inst.probability(m, np.eye(4) / 4) for m in ("erased", "invalid") if m in inst.outcomes) < 1e-12
    )
    assert inst.approximations[0].error_bound == pytest.approx(0.0, abs=1e-12)


def test_spec_eng_015_ancilla_false_herald_enters_the_bound() -> None:
    rd = _rd(None)
    inst = extract_instrument(rd, "fusion_II_boosted")
    pair = extract_preparation(rd, "bell_pair_heralded")
    (step,) = inst.approximations
    assert "inter_primitive_mode_entanglement" in step.discarded
    assert step.error_bound >= pair.false_herald_fraction - 1e-9
    assert pair.false_herald_fraction > 0.1  # L1 光源效率 < 1 / lossy L1 sources
    # 產生器的元件與效應進入 provenance / the generator's components and effects are recorded
    assert any(c.startswith("gb_") for c in inst.provenance.component_ids)
    assert "source_inefficiency" in inst.effects_included
    # 輔助態缺光子 → 偵測到的光子不足 → erasure 佔多數 / missing ancilla photons mostly erase
    mixed = np.eye(4) / 4
    assert inst.probability("erased", mixed) > 0.5
    tot = sum(inst.probability(m, mixed) for m in inst.outcomes)
    assert tot == pytest.approx(1.0, abs=1e-9)
