"""SPEC-API-012：跨架構 plugin 合規（spec §5.5、§6.5、§10.6、CP15 L1–L2、AC-15）。

SPEC-API-012 (spec §5.5, §6.5, §10.6, CP15 L1–L2, AC-15): both plug-ins

* register a ``qcsope.physics_models`` entry under their architecture name, and the compiler and
  the channel extractor build the system through it with the environment sample;
* ship path generators that subclass the shared ``PathGenerator`` ABC, enumerate real candidate
  paths for the entangling gate and honour ``CompileOptions``;
* lower circuits with the architecture-neutral gate model, not the photonic module;
* implement L2 models (ion: temperature-scaled heating, AC Stark shift, detection depumping;
  transmon: finite-temperature bath) whose effects reach the outcome;
* give Chinese validity assumptions, and failure modes equal to the §18 effects injectable into them.
"""

from __future__ import annotations

import ast
import math
from functools import cache
from pathlib import Path

import numpy as np
import pytest
from fbqc_helpers import bell

from qcsope.backends import ExecutionSettings, VirtualBackend
from qcsope.compiler import CompileOptions
from qcsope.compiler.dialects import ArchitecturePathGenerator, path_generator
from qcsope.compiler.gate_model import lower_rotation_cz
from qcsope.compiler.linear_optics import lower_gate_model
from qcsope.compiler.paths import PathGenerator
from qcsope.errors import CompileError
from qcsope.hardware.device import ResolvedParam
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.models import build_component, component_params, physics_model

pytest.importorskip("qcsope_trapped_ion")
pytest.importorskip("qcsope_superconducting")

from qcsope_superconducting.models import H_PLANCK, K_BOLTZMANN
from qcsope_trapped_ion.models import FluorescenceDetector

ROOT = Path(__file__).resolve().parents[2]
DEVICES = {
    "superconducting": ROOT / "devices/superconducting/sc_minimal.qhdl.yaml",
    "trapped_ion": ROOT / "devices/trapped_ion/ion_minimal.qhdl.yaml",
}
PLUGIN_SRC = {
    "superconducting": ROOT / "plugins/qcsope-superconducting/src/qcsope_superconducting",
    "trapped_ion": ROOT / "plugins/qcsope-trapped-ion/src/qcsope_trapped_ion",
}
CZ_PATHS = {
    "superconducting": {"cz_20:q0", "cz_02:q0"},
    "trapped_ion": {"ms_blue:ion0-ion1", "ms_red:ion0-ion1"},
}


@cache
def _backend(arch: str, preset: str) -> VirtualBackend:
    return VirtualBackend(DEVICES[arch], preset=preset, fabrication="known")


@cache
def _exact(arch: str, preset: str) -> dict[str, float]:
    be = _backend(arch, preset)
    return dict(be.exact(be.compile(bell())))


# ------------------------------------------------------------------------- path generators
@pytest.mark.parametrize("arch", sorted(DEVICES))
def test_spec_api_012_path_generator_subclasses_the_shared_abc(arch: str) -> None:
    gen = path_generator(arch)
    assert isinstance(gen, ArchitecturePathGenerator)
    assert isinstance(gen, PathGenerator)
    assert gen.architecture == arch


@pytest.mark.parametrize("arch", sorted(DEVICES))
def test_spec_api_012_cz_has_two_candidate_paths_and_the_plan_records_the_choice(arch: str) -> None:
    be = _backend(arch, "literature_2026")
    prog = be.compile(bell())
    cz = [p for p in prog.plan["paths"] if p["kind"] == "cz"]
    assert len(cz) == 1
    seen = {cz[0]["path"]} | {r[0] for r in cz[0]["rejected"]}
    assert seen == CZ_PATHS[arch]
    # 每個旋轉段也有記錄 / every rotation segment is recorded too
    assert any(p["kind"] == "rotation" for p in prog.plan["paths"])


@pytest.mark.parametrize("arch", sorted(DEVICES))
def test_spec_api_012_options_drive_the_choice(arch: str) -> None:
    """預設目標選殘餘不保真度最小的 CZ 路徑；反轉權重就選另一條；min_fidelity=1 無可行解。
    The default objective picks the lowest-infidelity CZ path, inverted weights pick the other one, and
    min_fidelity=1 leaves no feasible path."""
    be = _backend(arch, "literature_2026")
    default = next(p for p in be.compile(bell()).plan["paths"] if p["kind"] == "cz")
    worst = be.compile(
        bell(), CompileOptions(optimization_objective="weighted", weights={"infidelity": -1.0})
    )
    flipped = next(p for p in worst.plan["paths"] if p["kind"] == "cz")
    assert flipped["path"] != default["path"]
    assert {flipped["path"]} | {r[0] for r in flipped["rejected"]} == CZ_PATHS[arch]
    with pytest.raises(CompileError) as e:
        be.compile(bell(), CompileOptions(min_fidelity=1.0))
    assert e.value.code == "COMP-E060"


# ------------------------------------------------------------------- shared gate model
def test_spec_api_012_gate_model_lowering_is_architecture_neutral() -> None:
    g = lower_rotation_cz(bell())
    ir, segs, czs, measured = lower_gate_model(bell())
    assert (ir, tuple(segs), tuple(czs), measured) == (g.ir, g.segments, g.czs, g.measured)


@pytest.mark.parametrize("arch", sorted(DEVICES))
def test_spec_api_012_plugins_do_not_use_photonic_modules_or_discard_inputs(arch: str) -> None:
    for path in PLUGIN_SRC[arch].glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert node.module != "qcsope.compiler.linear_optics", path.name
            if isinstance(node, ast.Delete):
                names = {t.id for t in node.targets if isinstance(t, ast.Name)}
                assert "options" not in names, path.name
        if path.name in ("simulator.py", "compiler.py", "physics.py"):
            for node in ast.walk(tree):
                if isinstance(node, ast.Delete):
                    assert "env" not in {t.id for t in node.targets if isinstance(t, ast.Name)}, path.name


@pytest.mark.parametrize("arch", sorted(DEVICES))
def test_spec_api_012_physics_model_entry_point_is_the_architecture(arch: str) -> None:
    rd = _backend(arch, "literature_2026").realized
    system = physics_model(arch)(rd, EnvironmentModel.from_device(rd).nominal())
    assert type(system).__name__ in ("TransmonSystem", "IonSystem")


# --------------------------------------------------------------------- trapped-ion L2
def test_spec_api_012_ion_l2_heating_scales_with_the_environment_temperature() -> None:
    rd = _backend("trapped_ion", "l2").realized
    hot = physics_model("trapped_ion")(rd, EnvironmentSample.of({"chip_temperature": 600.0}))
    ref = physics_model("trapped_ion")(rd, EnvironmentSample.of({"chip_temperature": 300.0}))
    l1 = physics_model("trapped_ion")(_backend("trapped_ion", "literature_2026").realized)
    assert math.isclose(ref.heating, 100.0, rel_tol=1e-12)
    assert math.isclose(hot.heating / ref.heating, 2.0**1.5, rel_tol=1e-12)
    assert math.isclose(l1.heating, 100.0, rel_tol=1e-12)


def test_spec_api_012_ion_l2_light_shift_and_depumping_worsen_the_bell_state() -> None:
    l1, l2 = _exact("trapped_ion", "literature_2026"), _exact("trapped_ion", "l2")
    good = lambda p: p.get("00", 0.0) + p.get("11", 0.0)  # noqa: E731
    assert good(l2) < good(l1) - 3e-4  # 去泵浦 / depumping
    be = _backend("trapped_ion", "l2")
    # 編譯器補償已知的光頻移（PLUG-05）；實際值不同時才留下誤差 / the compiler cancels the known light
    # shift (PLUG-05); an error remains only where the actual shift differs
    off = ExecutionSettings(overrides={"laser": {"light_shift_per_rabi": 0.0}})
    assert good(be.exact(be.compile(bell()), settings=off)) < good(l2) - 5e-3
    rd = be.realized
    system = physics_model("trapped_ion")(rd)
    assert math.isclose(system.light_shift_per_rabi, 0.01)
    effects = set(be.run(be.compile(bell()), shots=10, seed=1).result().manifest["effects"])
    assert {
        "trapped_ion:ac_stark_shift",
        "trapped_ion:depumping",
        "trapped_ion:temperature_scaled_heating",
    } <= effects


def test_spec_api_012_depumping_matches_the_closed_form() -> None:
    """閾值 1：P(0 計數 | 明態) = e^{−μd}[e^{−(γ+R)t} + γ/(γ+R)(1 − e^{−(γ+R)t})] / threshold-1 closed form."""
    rd = _backend("trapped_ion", "l2").realized
    det = build_component(rd, "pmt0")
    assert isinstance(det, FluorescenceDetector)
    p = dict(component_params(rd, "pmt0"))
    p["threshold"] = ResolvedParam("pmt0.threshold", 1.0, 0.0, "design", "")
    rate, t = 2e7 * 0.02, 200e-6
    gamma, mu_d = 100.0, 50.0 * 200e-6
    g = gamma + rate
    expect = math.exp(-mu_d) * (math.exp(-g * t) + gamma / g * (1.0 - math.exp(-g * t)))
    _, e_bright = det.assignment(p, 2e7)
    assert math.isclose(e_bright, expect, rel_tol=1e-9)


# ------------------------------------------------------------------- transmon L2
def test_spec_api_012_transmon_l2_thermal_bath() -> None:
    be = _backend("superconducting", "l2")
    rd = be.realized
    system = physics_model("superconducting")(rd, EnvironmentModel.from_device(rd).nominal())
    q = system.qubits[0]
    n_th = 1.0 / math.expm1(H_PLANCK * q.idle_hz / (K_BOLTZMANN * 0.05))
    assert math.isclose(q.n_thermal, n_th, rel_tol=1e-12)
    assert q.populations[1] > 0.0
    assert math.isclose(sum(q.populations), 1.0)
    rho0 = system.initial_state()
    assert math.isclose(float(np.real(np.trace(rho0))), 1.0)
    l1 = physics_model("superconducting")(_backend("superconducting", "literature_2026").realized)
    assert l1.qubits[0].n_thermal == 0.0
    l1p, l2p = _exact("superconducting", "literature_2026"), _exact("superconducting", "l2")
    assert l2p.get("00", 0.0) + l2p.get("11", 0.0) < l1p.get("00", 0.0) + l1p.get("11", 0.0) - 1e-3


def test_spec_api_012_transmon_without_effective_temperature_uses_the_environment() -> None:
    rd = _backend("superconducting", "l2").realized
    comp = build_component(rd, "q1")
    p = {k: v for k, v in component_params(rd, "q1").items() if k != "effective_temperature"}
    cold = comp.thermal_occupation(p, EnvironmentSample.of({"chip_temperature": 0.02}))
    warm = comp.thermal_occupation(p, EnvironmentSample.of({"chip_temperature": 0.1}))
    assert 0.0 < cold < warm


# ------------------------------------------------------------- specs and failure modes
@pytest.mark.parametrize("arch", sorted(DEVICES))
def test_spec_api_012_suite_passes_with_the_new_checks(arch: str) -> None:
    from qcsope.testing import run_plugin_suite

    rep = run_plugin_suite(arch, DEVICES[arch])
    assert rep.ok
