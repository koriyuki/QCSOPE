"""AC-14.3（選配）：量子點自旋 cluster 源作為資源態產生器插件。

AC-14.3 (optional): the quantum-dot spin cluster source as a resource-state generator plugin.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from fbqc_helpers import p2_cached, p2_device

from qcsope.channels.generators import (
    GENERATOR_PLUGINS,
    linear_cluster_target,
    register_generator,
    resource_state,
)
from qcsope.compiler.modules import ModuleInstruments, inventory
from qcsope.physics.sources.spin_cluster import SpinClusterParams, spin_cluster_state


def _with_plugin(n: int) -> Any:
    def edit(doc: dict[str, Any]) -> None:
        doc["fbqc"]["generators"]["spin_cluster"] = {
            "plugin": "qd_spin_cluster",
            "count": 16,
            "config": {"n_photons": n},
        }

    return edit


@pytest.mark.parametrize("n", [2, 3, 4])
def test_ac_14_3_l0_is_ideal_linear_cluster(n: int) -> None:
    inst = resource_state(p2_cached("ideal"), "qd_spin_cluster", {"n_photons": n})
    assert inst.n_qubits == n
    assert inst.herald_prob == pytest.approx(1.0)
    assert inst.fidelity(linear_cluster_target(n)) == pytest.approx(1.0, abs=1e-9)
    assert inst.effects_included == ()


def test_ac_14_3_l1_imperfections() -> None:
    f = []
    for n in (2, 3):
        inst = resource_state(p2_cached("literature_2026"), "qd_spin_cluster", {"n_photons": n})
        rho = inst.state_given_herald
        assert np.allclose(rho, rho.conj().T)
        assert np.trace(rho).real == pytest.approx(1.0)
        assert np.linalg.eigvalsh(rho).min() > -1e-10
        f.append(inst.fidelity(linear_cluster_target(n)))
        assert 0.0 < inst.herald_prob < 1.0
        assert "spin_dephasing" in inst.effects_included
    assert 0.9 < f[1] < f[0] < 1.0


def test_ac_14_3_each_effect_lowers_fidelity() -> None:
    base = SpinClusterParams(3, fidelity="L1")
    t = linear_cluster_target(3)

    def fid(p: SpinClusterParams) -> float:
        # 與插件相同：以 L0 的局部 Pauli 框架對齊 / align with the L0 Pauli frame as the plugin does
        from qcsope.channels.generators import _pauli_frame

        (u0, d0), _, _ = spin_cluster_state(SpinClusterParams(3, fidelity="L0"))
        cu, _ = _pauli_frame(u0, t, 3)
        cd, _ = _pauli_frame(d0, t, 3)
        (u, d), (pu, pd), _ = spin_cluster_state(p)
        rho = pu * cu @ u @ cu.conj().T + pd * cd @ d @ cd.conj().T
        return float(np.real(t.conj() @ rho @ t))

    f0 = fid(base)
    assert f0 == pytest.approx(1.0, abs=1e-9)
    for kw in ({"branching_error": 0.02}, {"rotation_angle_std": 0.05}, {"t2_star_s": 5e-9}):
        p = SpinClusterParams(3, fidelity="L1", **kw)  # type: ignore[arg-type]
        assert fid(p) < f0 - 1e-4, kw
    assert spin_cluster_state(SpinClusterParams(3, efficiency=0.5))[2] == pytest.approx(0.125)
    with pytest.raises(ValueError, match="n_photons"):
        spin_cluster_state(SpinClusterParams(0))


def test_ac_14_3_registry() -> None:
    assert "qd_spin_cluster" in GENERATOR_PLUGINS
    with pytest.raises(KeyError):
        resource_state(p2_cached("ideal"), "nope")

    @register_generator("_test_alias")
    def alias(rd: Any, cfg: Any, env: Any) -> Any:
        return GENERATOR_PLUGINS["qd_spin_cluster"](rd, cfg, env)

    try:
        inst = resource_state(p2_cached("ideal"), "_test_alias", {"n_photons": 2})
        assert inst.fidelity(linear_cluster_target(2)) == pytest.approx(1.0)
    finally:
        GENERATOR_PLUGINS.pop("_test_alias")


@pytest.mark.parametrize("preset", ["ideal", "literature_2026"])
def test_ac_14_3_module_instruments_plugin(preset: str) -> None:
    rd = p2_device(preset, edit=_with_plugin(3))
    inv = inventory(rd)
    assert inv.generators["spin_cluster"] == ("plugin:qd_spin_cluster", 16)
    assert inv.generator_config["spin_cluster"] == {"n_photons": 3}
    inst = ModuleInstruments(rd).preparation("spin_cluster")
    f = inst.fidelity(linear_cluster_target(3))
    if preset == "ideal":
        assert f == pytest.approx(1.0, abs=1e-9)
    else:
        assert 0.9 < f < 1.0
    # 其他產生器不受影響 / the other generators are unaffected
    assert ModuleInstruments(rd).preparation("ghz3").n_qubits == 3


def test_spec_eng_025_analytic_cost_refuses_plugin_generator() -> None:
    """解析成本模型沒有 plug-in 產生器的模型：明確的 COMP-E020，不是 KeyError（SPEC-ENG-025）。
    The analytic cost model has no model of plug-in generators: an explicit COMP-E020, not KeyError."""
    from qcsope.compiler.analytic_cost import AnalyticCostModel
    from qcsope.errors import CompileError

    rd = p2_device("ideal", edit=_with_plugin(3))
    mods = ModuleInstruments(rd)
    model = AnalyticCostModel(rd, mods.inv, mods.wavelength_m, None, None)
    with pytest.raises(CompileError) as ei:
        model.preparation("spin_cluster")
    assert ei.value.code == "COMP-E020"
