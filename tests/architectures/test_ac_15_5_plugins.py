"""AC-15.5：架構以 plugin 套件實作（entry points），不修改核心，並通過 ``qcsope.testing.plugin_suite``。

AC-15.5: architectures are plug-in packages (entry points), with no core changes, and pass
``qcsope.testing.plugin_suite``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from qcsope.channels.extractors import channel_extractor
from qcsope.compiler.dialects import path_generator, pir_dialect
from qcsope.errors import QCSOPEError
from qcsope.hardware.registry import get_spec
from qcsope.hardware.registry.plugins import ENTRY_POINT_GROUPS, plugin_objects
from qcsope.physics.models import physics_model
from qcsope.provenance.vocabulary import PHYSICAL_EFFECTS, is_effect, registered_namespaces
from qcsope.testing import check_plugin, run_plugin_suite

ROOT = Path(__file__).resolve().parents[2]
PLUGINS = {
    "superconducting": (
        "qcsope_superconducting",
        ROOT / "devices/superconducting/sc_minimal.qhdl.yaml",
        "superconducting",
    ),
    "trapped_ion": ("qcsope_trapped_ion", ROOT / "devices/trapped_ion/ion_minimal.qhdl.yaml", "trapped_ion"),
}


@pytest.mark.parametrize("arch", sorted(PLUGINS))
def test_ac_15_5_plugin_suite(arch: str) -> None:
    pkg, device, _ = PLUGINS[arch]
    pytest.importorskip(pkg)
    rep = run_plugin_suite(arch, device)
    assert set(rep.passed) == {
        "registered",
        "specs",
        "dynamics",
        "pir",
        "probabilities",
        "ideal",
        "imperfect",
        "overrides",  # plugin override 通道（spec §5.5）/ plug-in override channel
    }


@pytest.mark.parametrize("arch", sorted(PLUGINS))
def test_ac_15_5_registered_through_entry_points(arch: str) -> None:
    pkg, _, model = PLUGINS[arch]
    pytest.importorskip(pkg)
    for group in ENTRY_POINT_GROUPS:
        assert plugin_objects(group), group
    assert pir_dialect(arch).architecture == arch
    assert callable(path_generator(arch))
    assert callable(channel_extractor(arch))
    assert callable(physics_model(model))
    spec = get_spec("transmon" if arch == "superconducting" else "trapped_ion")
    assert spec is not None
    assert spec.architecture == arch
    # plugin 詞彙帶命名空間（spec §5.5），不進入核心詞彙 / namespaced, never added to the core set
    term = "superconducting:leakage" if arch == "superconducting" else "trapped_ion:debye_waller"
    assert is_effect(term)
    assert term.split(":")[1] not in PHYSICAL_EFFECTS
    assert arch in registered_namespaces()


def test_ac_15_5_core_never_imports_a_plugin() -> None:
    pat = re.compile(r"^\s*(from|import)\s+qcsope_(superconducting|trapped_ion)\b", re.M)
    hits = [p for p in (ROOT / "qcsope").rglob("*.py") if pat.search(p.read_text(encoding="utf-8"))]
    assert hits == []


def test_ac_15_5_unknown_architecture_errors() -> None:
    with pytest.raises(QCSOPEError) as e1:
        path_generator("neutral_atom")
    assert e1.value.code == "COMP-E071"
    with pytest.raises(QCSOPEError) as e2:
        channel_extractor("neutral_atom")
    assert e2.value.code == "SIM-E010"


def test_ac_15_5_suite_reports_failures() -> None:
    """套件對錯誤的架構名稱回報失敗而不拋出 / the suite reports a mismatched architecture."""
    pytest.importorskip("qcsope_trapped_ion")
    rep = check_plugin("superconducting", PLUGINS["trapped_ion"][1])
    assert not rep.ok
    assert "pir" in rep.failures
    with pytest.raises(AssertionError, match="FAIL"):
        run_plugin_suite("superconducting", PLUGINS["trapped_ion"][1])
