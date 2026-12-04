"""AUDIT-0001 SPEC-PROV-001／002：自旋源詞彙與 plugin 命名空間詞彙（spec v0.2.1 §5.5、§27.H）。

SPEC-PROV-001 / 002: QD spin-source terms and namespaced plug-in vocabulary (spec v0.2.1 §5.5, §27.H).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fbqc_helpers import p2_cached

from qcsope.channels.generators import resource_state
from qcsope.hardware.registry import load_plugins
from qcsope.physics.sources.spin_cluster import SpinClusterParams
from qcsope.provenance.vocabulary import (
    PHYSICAL_EFFECTS,
    check_effects,
    is_effect,
    register_effects,
    registered_namespaces,
)

ROOT = Path(__file__).resolve().parents[2]


def _spec_effects() -> set[str]:
    text = (ROOT / "spec.md").read_text(encoding="utf-8")
    sec = text[text.index("### H. Provenance") :]
    row = next(line for line in sec.splitlines() if line.startswith("| 物理效應"))
    return set(re.findall(r"`([a-z_]+)`", row))


def test_spec_prov_core_effects_equal_spec_table() -> None:
    """核心效應詞彙與 §27.H 表格完全一致 / the core terms equal the §27.H table exactly."""
    assert set(PHYSICAL_EFFECTS) == _spec_effects()
    assert {"spin_dephasing", "spin_rotation_jitter", "selection_rule_error"} <= PHYSICAL_EFFECTS
    with pytest.raises(ValueError, match=r"27\.H"):
        check_effects(("precession_jitter",))


def test_spec_prov_001_spin_cluster_trace_validates() -> None:
    """自旋 cluster 源的效應都在 §27.H，trace 帶 T0→T1 近似步驟 / the spin-cluster source's effects are
    §27.H terms and its trace carries a T0→T1 approximation step."""
    p = SpinClusterParams(3, 1e-9, 20e-9, 0.02, 0.01, 0.9, "L1")
    assert set(p.effects()) == {
        "selection_rule_error",
        "spin_rotation_jitter",
        "spin_dephasing",
        "source_inefficiency",
    }
    check_effects(p.effects())
    inst = resource_state(p2_cached("literature_2026"), "qd_spin_cluster", {"n_photons": 3})
    assert inst.approximations
    assert inst.approximations[0].from_tier == "T0"
    assert inst.approximations[0].to_tier == "T1"
    tr = inst.trace()
    assert set(tr.effects_included) == set(inst.effects_included)


def test_spec_prov_002_namespaced_registration_rules() -> None:
    with pytest.raises(ValueError, match=r"5\.5"):
        register_effects("edr_test_ns", ("leak",))  # 沒有 namespace / no namespace
    with pytest.raises(ValueError, match=r"5\.5"):
        register_effects("edr_test_ns", ("other_ns:leak",))  # 別人的 namespace / someone else's
    with pytest.raises(ValueError, match="snake_case"):
        register_effects("Bad-NS", ("Bad-NS:leak",))
    assert register_effects("edr_test_ns", ("edr_test_ns:leak",)) == ("edr_test_ns:leak",)
    register_effects("edr_test_ns", ("edr_test_ns:leak",))  # 重新探索相同集合 / same set again
    with pytest.raises(ValueError, match=r"5\.5"):
        register_effects("edr_test_ns", ("edr_test_ns:other",))  # namespace 不得被改寫 / not rewritable
    assert is_effect("edr_test_ns:leak")
    assert not is_effect("edr_test_ns:other")
    assert "leak" not in PHYSICAL_EFFECTS  # 核心詞彙不變 / the core set is untouched
    with pytest.raises(ValueError, match=r"5\.5"):
        check_effects(("edr_test_ns:other",))  # 未登錄一律報錯 / unregistered raises


def test_spec_prov_002_plugins_use_their_architecture_namespace() -> None:
    load_plugins()
    ns = registered_namespaces()
    for arch in ("superconducting", "trapped_ion"):
        assert arch in ns, ns
        assert all(t.startswith(f"{arch}:") for t in ns[arch])
    assert is_effect("superconducting:leakage")
    assert not is_effect("leakage")
    with pytest.raises(ValueError, match=r"5\.5"):
        check_effects(("leakage",))
