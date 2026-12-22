"""SPEC-ENV-011：``cost_model_tier="analytic"`` 以 L1 效率鏈計算，並帶不確定度（spec §10.6、§7.17）。

SPEC-ENV-011: the analytic cost tier uses the L1 efficiency chain and carries an uncertainty. Before, it
returned the L0 constants (1/32, 1/2 or 3/4, lossless measurements) with ``uncertainty = 0``.
"""

from __future__ import annotations

from functools import cache
from typing import Any

import numpy as np
import pytest
from fbqc_helpers import bell, p2_cached, p2_device

from qcsope.channels.primitives import fusion_quality, preparation_quality, xy_measurement_quality
from qcsope.compiler.analytic_cost import HERALD_TERM, MODEL_TERM, AnalyticCostModel
from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.mbqc import compile_mbqc
from qcsope.compiler.modules import ModuleInstruments


@cache
def _models(preset: str, detector_sigma: float = 0.0) -> tuple[ModuleInstruments, AnalyticCostModel]:
    def edit(doc: dict[str, Any]) -> None:
        def walk(x: Any) -> None:
            if isinstance(x, dict):
                for k, v in list(x.items()):
                    if k == "system_efficiency" and not isinstance(v, dict):
                        x[k] = {"value": v, "uncertainty": detector_sigma}
                    else:
                        walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)

        walk(doc)

    rd = p2_device(preset, edit=edit if detector_sigma else None) if detector_sigma else p2_cached(preset)
    m = ModuleInstruments(rd, cache_dir=False)
    a = AnalyticCostModel(
        rd,
        m.inv,
        m.wavelength_m,
        lambda kind, angle: m.controls(kind, angle, 0),
        lambda kind: m._ports(kind, m.module_prefix(kind, 0)),
    )
    return m, a


def test_spec_env_011_analytic_is_exact_on_the_ideal_device() -> None:
    _, a = _models("ideal")
    assert a.preparation("ghz3").values == pytest.approx((1 / 32, 0.0, 1.0), abs=1e-12)
    assert a.fusion("II").values == pytest.approx((0.5, 0.0, 1.0), abs=1e-12)
    assert a.fusion("II_boosted").values == pytest.approx((0.75, 0.0, 1.0), abs=1e-12)
    for kind in ("mx_static", "mx_eo"):
        assert a.measurement(kind, 0.3).values == pytest.approx((0.0, 0.0), abs=1e-12)
    for q in (a.preparation("ghz3"), a.fusion("II_boosted")):
        assert q.sigma() == pytest.approx((0.0, 0.0, 0.0), abs=1e-12)


def test_spec_env_011_analytic_follows_the_efficiency_chain() -> None:
    """文獻預設：真預告機率、fusion II 與量測和 T0 一致；區間量涵蓋 T0 / literature preset."""
    m, a = _models("literature_2026")
    for kind in ("ghz3", "ghz3h"):
        q, t = a.preparation(kind), preparation_quality(m.preparation(kind))
        p_true = q.values[0] * (1.0 - q.values[1])
        assert p_true == pytest.approx(t[0] * (1.0 - t[1]), rel=0.06)
        for v, s, ref in zip(q.values, q.sigma(), t, strict=True):
            assert abs(v - ref) <= 2.0 * s
        assert q.values[0] < 1 / 32  # 不再是 L0 常數 / no longer the L0 constant
    assert a.fusion("II").values[0] == pytest.approx(fusion_quality(m.fusion("II"))[0], rel=1e-6)
    qb, tb = a.fusion("II_boosted"), fusion_quality(m.fusion("II_boosted"))
    assert abs(qb.values[0] - tb[0]) <= 2.0 * qb.sigma()[0]
    assert abs(qb.values[2] - tb[2]) <= 2.0 * qb.sigma()[2]
    for kind in ("mx_static", "mx_eo"):
        an = a.measurement(kind, 0.3).values
        t0 = xy_measurement_quality(m.measurement(kind, 0.3), 0.3)
        assert an == pytest.approx(t0, rel=1e-3, abs=1e-6)
    assert {MODEL_TERM, HERALD_TERM} <= set(a.preparation("ghz3").deltas)


def test_spec_env_011_parameter_uncertainty_propagates() -> None:
    """探測器效率 σ = 0.01 → fusion II 成功率的 σ = p_s σ/η（四個探測器平均）/ propagated σ."""
    _, a0 = _models("literature_2026")
    _, a = _models("literature_2026", 0.01)
    q = a.fusion("II")
    assert a0.fusion("II").sigma()[0] == 0.0
    det_terms = [k for k in q.deltas if k.endswith("system_efficiency")]
    assert len(det_terms) == 4
    assert q.sigma()[0] == pytest.approx(q.values[0] * 0.01 / 0.95, rel=0.05)


def test_spec_env_011_analytic_tier_cost_has_uncertainty() -> None:
    opts = dict(multiplexing=4, min_success_probability=1e-30)
    ideal = compile_mbqc(bell(), p2_cached("ideal"), CompileOptions(cost_model_tier="analytic", **opts))
    assert ideal.cost.uncertainty["total_failure"] == pytest.approx(0.0, abs=1e-12)
    lit = p2_cached("literature_2026")
    an = compile_mbqc(bell(), lit, CompileOptions(cost_model_tier="analytic", **opts))
    t0 = compile_mbqc(bell(), lit, CompileOptions(**opts))
    assert an.cost.uncertainty["total_failure"] > 0.0
    assert an.cost.photon_loss > 0.0
    # 解析層與 T0 層的接受率在同一數量級內 / acceptance within an order of magnitude of T0
    assert abs(np.log10(an.cost.success_probability / t0.cost.success_probability)) < 1.0


def test_spec_env_011_t0_extracted_cost_has_uncertainty() -> None:
    """預設 T0 萃取層也帶模型不確定度：以解析敏感度線性傳遞到萃取值（§7.17 規則 3）；不再寫死 0。
    The default T0-extracted tier carries the model uncertainty too, propagated linearly through the
    analytic sensitivities (§7.17 rule 3), instead of a hardcoded zero."""
    opts = dict(multiplexing=4, min_success_probability=1e-30)
    lit = p2_cached("literature_2026")
    t0 = compile_mbqc(bell(), lit, CompileOptions(**opts))
    an = compile_mbqc(bell(), lit, CompileOptions(cost_model_tier="analytic", **opts))
    u0, ua = t0.cost.uncertainty, an.cost.uncertainty
    assert set(u0) == {"infidelity", "photon_loss", "failure_prob", "total_failure"}
    assert 0.0 < u0["total_failure"] <= 1.0
    # 同一組來源與敏感度：光子遺失的 σ 與解析層一致 / same sources and sensitivities → same loss σ
    assert u0["photon_loss"] == pytest.approx(ua["photon_loss"], rel=0.1)
    ideal = compile_mbqc(bell(), p2_cached("ideal"), CompileOptions(**opts))
    assert ideal.cost.uncertainty["total_failure"] == pytest.approx(0.0, abs=1e-12)
