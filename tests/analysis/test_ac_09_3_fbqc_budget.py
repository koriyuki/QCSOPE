"""AC-09.3：FBQC 路線的 noise budget（ablation），指標為 P(success | accepted)。

AC-09.3: FBQC-route noise budget (ablation) on P(success | accepted).

所有群組理想時必須回到理想值；每個群組的貢獻 ≥ 0 或在統計誤差內。也檢查 P5 修正：L2 熱光相移器的
靜態相位（晶片溫度）由已知模型扣除，所以群組全理想時量測模組與 L0 相同。
With every group ideal the ideal value must be recovered; each contribution is ≥ 0 or within the
statistical error. Also checks the P5 fix: the static phase of the L2 thermo-optic phase shifter (chip
temperature) is subtracted using the known model, so with all groups ideal the measurement modules
match L0.
"""

from __future__ import annotations

import numpy as np
import pytest
from fbqc_helpers import p2_backend, p2_cached

from qcsope.algorithms import grover
from qcsope.analysis import applicable_groups, fbqc_noise_budget
from qcsope.analysis.fbqc import group_device_overrides
from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.modules import ModuleInstruments

GROUPS = ("distinguishability", "phase_error", "environment_drift", "detector_efficiency")


def _effects(mi: ModuleInstruments, kind: str, angle: float) -> dict[str, np.ndarray]:
    ins = mi.measurement(kind, angle)
    return {k: sum(x.conj().T @ x for x in v) for k, v in ins.outcomes.items() if k in ("0", "1")}


@pytest.mark.parametrize("kind", ["mx_static", "mx_eo"])
def test_ac_09_3_all_ideal_measurement_matches_l0(kind: str) -> None:
    lit = p2_cached("literature_2026")
    ov = group_device_overrides(lit, applicable_groups(lit))
    a = _effects(ModuleInstruments(lit, known=lit.known(), overrides=ov), kind, 0.7)
    b = _effects(ModuleInstruments(p2_cached("ideal")), kind, 0.7)
    for k in ("0", "1"):
        assert np.max(np.abs(a[k] - b[k])) < 1e-3, (kind, k)


def test_ac_09_3_literature_grover2_budget() -> None:
    vb = p2_backend("literature_2026", seed=3)
    nb = fbqc_noise_budget(vb, grover(2, "11"), 400, groups=GROUPS, options=CompileOptions(multiplexing=64))
    assert nb.metric == "P(11 | accepted)"
    assert nb.method == "ablation"
    # 全理想 → 理想值 1.0 / all ideal → the ideal value 1.0
    assert nb.ideal.value == pytest.approx(1.0, abs=1e-9)
    assert nb.total.value < 0.97
    assert set(nb.contributions) == set(GROUPS)
    for g, e in nb.contributions.items():
        assert e.value > -3 * e.std_error, (g, e)
    ranked = [g for g, _ in nb.ranked()]
    assert set(ranked[:2]) <= {"distinguishability", "phase_error", "environment_drift"}
    # 損耗群組只改 accepted_fraction，不改條件指標 / loss groups change only the accepted fraction
    assert nb.contributions["detector_efficiency"].value == pytest.approx(0.0, abs=1e-9)
    assert nb.accepted["detector_efficiency"] > nb.accepted["full"]
    assert nb.accepted["ideal"] > nb.accepted["full"]
    doc = nb.to_json()
    assert doc["ideal"]["value"] == nb.ideal.value
    assert "Shapley" in nb.show()


@pytest.mark.slow
def test_ac_09_3_literature_grover2_budget_all_groups() -> None:
    vb = p2_backend("literature_2026", seed=3)
    nb = fbqc_noise_budget(vb, grover(2, "11"), 600, options=CompileOptions(multiplexing=64))
    assert nb.ideal.value == pytest.approx(1.0, abs=1e-9)
    for g, e in nb.contributions.items():
        assert e.value > -3 * e.std_error, (g, e)
