"""AC-11.9：相關錯誤群組（spec §14.2、§7.16 測試 (c)）/ correlated QEC errors.

* 共變異數：泵浦功率漂移（所有量子點共用一條 OU 過程，§7.16）使整個 shot 的 fusion erasure 一起
  變動；``CorrelatedErrorGroup`` 模型的邊 erasure 共變異數（同一 fusion 的 primal/dual、不同 fusion
  之間）與直接抽樣（每個 shot 抽環境 → T1 層的 fusion instrument → 光子遺失與結果）一致。
  Covariances under the group model match direct sampling (environment per shot → T1-tier fusion
  instrument → photon loss and outcomes), within a fusion and between fusions.
* §7.16 (c)：同一記憶實驗以相關模型與宣告的 i.i.d. 模型執行，差異可被偵測並寫入結果。
  The same memory experiment with the correlated and the declared i.i.d. model differs detectably.
"""

from __future__ import annotations

import numpy as np
from conftest import pump_drift_device

from qcsope.compiler.modules import ModuleInstruments
from qcsope.qec import build_fbqc_lattice, device_qec_model, lattice_model, memory_experiment
from qcsope.qec.experiment import direct_fusion_erasures


def _stats(a: np.ndarray) -> tuple[float, float, float]:
    """(平均 erasure, 同 fusion 的 primal–dual 共變異數, 不同 fusion 的平均共變異數) / summary."""
    a = a.astype(float)
    mean = float(a.mean())
    within = float(np.mean((a[:, :, 0] - a[:, :, 0].mean(0)) * (a[:, :, 1] - a[:, :, 1].mean(0))))
    rate = a.mean(axis=(1, 2))
    k = a.shape[1] * 2
    # Var(平均) = 共享部分 + 每邊變異/k（忽略同 fusion 項的小修正）/ Var(mean) = shared + per-edge/k
    between = float(rate.var() - (mean * (1 - mean) + within) / k)
    return mean, within, between


def test_ac_11_9_group_covariance_matches_direct_sampling() -> None:
    rd = pump_drift_device(0.1)
    mi = ModuleInstruments(rd, known=rd.known())
    model = device_qec_model(rd, mods=mi)
    assert model.drift_nodes is not None
    lat = build_fbqc_lattice(3, 3, "ring6")
    lem = lattice_model(lat, model)
    assert len(lem.groups) == 1
    assert lem.groups[0].cause == "env:pump_power_factor"
    rng = np.random.default_rng(42)
    ep, _, ed, _ = lem.sample(4000, rng)
    order = np.argsort(lat.dual_fusion)
    m = _stats(np.stack([ep, ed[:, order]], axis=2))
    d = _stats(direct_fusion_erasures(mi, model, lat.n_fusions, 2000, rng))
    assert abs(m[0] - d[0]) < 0.01, (m, d)
    assert abs(m[1] - d[1]) < 0.15 * d[1] + 3e-4, (m, d)
    assert d[2] > 3e-4  # 共享漂移確實產生跨 fusion 的共變異數 / the drift does correlate fusions
    assert abs(m[2] - d[2]) < 0.25 * d[2], (m, d)
    # i.i.d. 模型沒有任何共變異數 / the i.i.d. model has none
    ip, _, idd, _ = lem.iid_model().sample(4000, rng)
    i = _stats(np.stack([ip, idd[:, order]], axis=2))
    assert abs(i[1]) < 1e-3
    assert abs(i[2]) < 1.5e-4


def test_ac_11_9_c_correlated_vs_iid_detectable() -> None:
    rd = pump_drift_device(0.2, near_threshold=True)
    model = device_qec_model(rd)
    kw = {"resource": "ring6_encoded22", "model": model, "seed": 3}
    corr = memory_experiment(rd, 3, 3, 3000, correlated=True, **kw)  # type: ignore[arg-type]
    iid = memory_experiment(rd, 3, 3, 3000, correlated=False, **kw)  # type: ignore[arg-type]
    assert corr.correlated
    assert not iid.correlated
    assert iid.independence_assumptions
    assert not corr.independence_assumptions
    assert iid.to_json()["independence_assumptions"]
    assert any(t.method == "pump_drift_moment_matching" for t in corr.trace)
    # 邊際相同 / identical marginals
    assert abs(corr.physical_summary["mean_p_erase"] - iid.physical_summary["mean_p_erase"]) < 1e-12
    diff = corr.p_logical.value - iid.p_logical.value
    se = np.hypot(corr.p_logical.std_error, iid.p_logical.std_error)
    assert abs(diff) > 3 * se, (corr.p_logical, iid.p_logical)
    js = corr.to_json()
    assert js["correlated"] is True
    assert "p_logical" in js
