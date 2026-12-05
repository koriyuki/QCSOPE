"""CP11 錯誤模型與晶格的單元測試 / unit tests of the CP11 error models and lattices."""

from __future__ import annotations

import json

import numpy as np
import pytest
from fbqc_helpers import p2_cached

from qcsope.calibration.literature import load_literature
from qcsope.compiler.modules import ModuleInstruments
from qcsope.qec import (
    build_fbqc_lattice,
    device_qec_model,
    encoded22,
    fusion_outcome_model,
    memory_experiment,
    syndrome_error_model,
)
from qcsope.qec.errors import ERASE, FusionOutcomeModel


def test_cp11_lattice_pairing() -> None:
    lat = build_fbqc_lattice(3, 4, "ring6")
    assert lat.primal.n_edges == lat.dual.n_edges == lat.n_fusions == 6 * 36
    # 每個 fusion 恰好一條 primal 邊與一條 dual 邊 / one primal and one dual edge per fusion
    assert np.array_equal(np.sort(lat.primal_fusion), np.arange(lat.n_fusions))
    assert np.array_equal(np.sort(lat.dual_fusion), np.arange(lat.n_fusions))
    # primal 軸向 ↔ dual 對角，型別依 fusion 位置的幾何（SPEC-QEC-001 電路層驗證）
    # primal axis ↔ dual diagonal; types follow the fusion-site geometry (verified at circuit level)
    t_dual_of = lat.dual.edge_type[np.argsort(lat.dual_fusion)]
    assert np.array_equal(t_dual_of >= 3, lat.primal.edge_type < 3)
    assert np.array_equal(t_dual_of, np.asarray([4, 5, 3, 2, 0, 1])[lat.primal.edge_type])
    assert lat.summary()["resource_states"] == 2 * 36


def test_cp11_encoded22_matches_bartolucci_b2() -> None:
    """無翻轉時編碼 erasure = 論文附錄 B2 的公式；p0 = 1/8 → 0.043（verified）/ App. B2."""
    ref = load_literature()["Bartolucci2023"].data["encoded22_penc"]
    for p0 in (0.05, 0.125, 0.2):
        j = np.zeros((3, 3))
        # 每個結果以 p0 邊際抹除，失敗只抹一個（隨機基底）/ marginal p0 per outcome
        j[ERASE, 0] = j[0, ERASE] = p0
        j[0, 0] = 1 - 2 * p0
        enc = encoded22(FusionOutcomeModel(j)).symmetrized()
        penc = ((1 - (1 - p0) ** 2) ** 2 + 1 - (1 - p0**2) ** 2) / 2
        assert enc.p_erase(0) == pytest.approx(penc, abs=1e-12)
        if p0 == 0.125:
            assert enc.p_erase(0) == pytest.approx(ref.value, abs=float(ref.tolerance))  # type: ignore[arg-type]


def test_cp11_fusion_model_l0_boosted() -> None:
    """L0 boosted fusion：成功 3/4、失敗 1/4 只得到 ZZ；隨機基底 → 每個結果邊際 erasure 1/8、無翻轉。"""
    mi = ModuleInstruments(p2_cached("ideal"))
    fm = fusion_outcome_model(mi.fusion("II_boosted"))
    assert fm.joint[0, 0] == pytest.approx(0.75, abs=1e-9)
    assert fm.p_erase(0) == pytest.approx(0.125, abs=1e-9)
    assert fm.p_erase(1) == pytest.approx(0.125, abs=1e-9)
    assert fm.p_flip(0) < 1e-9
    fixed = fusion_outcome_model(mi.fusion("II_boosted"), randomize_failure_basis=False)
    assert fixed.p_erase(0) == pytest.approx(0.25, abs=1e-9)
    assert fixed.p_erase(1) == pytest.approx(0.0, abs=1e-9)


def test_cp11_syndrome_error_model_interface() -> None:
    mi = ModuleInstruments(p2_cached("ideal"))
    lat = build_fbqc_lattice(3, 3, "ring6")
    p, d = syndrome_error_model(lat, mi.fusion("II_boosted"), mi.preparation("ghz3"), 1e-6, 3e-3)
    assert p.p_erase.shape == (lat.primal.n_edges,)
    assert d.p_flip.shape == (lat.dual.n_edges,)
    # 1 µs 光纖：η = 0.868、兩個光子 → 1 − 0.868² 的額外 erasure / 1 µs of fiber on both photons
    eta = 10 ** (-3e-3 * 299_792_458 * 1e-6 / 1.468 / 10)
    expect = 1 - (1 - 0.125) * eta**2
    assert p.p_erase.mean() == pytest.approx(expect, abs=1e-6)
    assert np.all(p.weights() > 0)


def test_cp11_memory_result_json_and_sweep() -> None:
    rd = p2_cached("ideal")
    model = device_qec_model(rd)
    r = memory_experiment(
        rd,
        3,
        3,
        200,
        resource="ring6_encoded22",
        model=model,
        sweep={"decoder.f_clk_scale": [0.1, 1.0]},
        pilot_shots=50,
    )
    js = json.loads(json.dumps(r.to_json()))
    assert js["schema"] == "qcsope.qec_result/0.1"
    assert len(js["sweep"]) == 2
    assert js["decoder_latency"]["f_clk_hz"] == pytest.approx(250e6)
    assert 0.0 <= r.p_logical.value <= 1.0
