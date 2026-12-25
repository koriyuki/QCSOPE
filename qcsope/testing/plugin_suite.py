"""跨架構 plugin 的共用 conformance 測試套件（spec §5.5、AC-15.5）。

Shared conformance suite for cross-architecture plug-ins (spec §5.5, AC-15.5).

plugin 作者在自己的測試中呼叫 / a plug-in calls this from its own tests::

    from qcsope.testing import run_plugin_suite
    run_plugin_suite("trapped_ion", "devices/trapped_ion/ion_minimal.qhdl.yaml")

檢查項目 / checks:

1. ``registered``：五個 entry-point 群組都以架構名稱為此架構提供物件（元件、物理模型、路徑產生器、
   結果萃取器、PIR 方言）；路徑產生器是 :class:`~qcsope.compiler.dialects.ArchitecturePathGenerator`
   / every entry-point group provides an object named after the architecture; the path generator
   subclasses the shared ABC.
2. ``specs``：每個元件型別有中英原理、文獻、限制、物理模型；精度層級與模型一致；效應詞彙已登錄；
   每個適用假設都有中文；``failure_modes()`` 正好是 §18 可注入此型別的效應；至少一個型別有 L2
   （CP15 L1–L2）/ bilingual assumptions, §18 failure modes, at least one L2 model.
3. ``dynamics``：裝置每個元件、每個精度層級的 ``derive_dynamics`` 可執行；``Hamiltonian`` 為 Hermitian；
   架構的物理模型（``qcsope.physics_models``）在名義環境下可建立 / the architecture's physics model builds.
4. ``pir``：Bell 電路的 PIR 通過方言 schema，方言名稱即架構，編譯是確定性的（相同 sha256），且
   ``plan["paths"]`` 記錄每個原生操作選中的候選路徑（§10.6）/ the chosen candidate paths are recorded.
5. ``probabilities``：結果機率非負、總和為 1。
6. ``ideal``：``ideal`` preset（全部 L0）下 Bell 結果為理想 Bell 態，且 X、Y 基底與干涉電路（對相位敏感）的
   分布正確（容差 ``ideal_tol``）/ under ``ideal`` the Bell result is the ideal Bell state, and the
   phase-sensitive circuits (Bell in the X and Y bases, two CZs, two S gates) give the exact distributions.
7. ``imperfect``：實際 preset 下保真度 < 1（物理效應確實作用）/ the realistic preset is imperfect.

因前面的失敗而沒有執行的檢查列為 ``skipped``，不算通過 / a check that an earlier failure kept from running is
``skipped``, not passed.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from qcsope.frontend import QuantumCircuit
from qcsope.hardware.registry import REGISTRY, load_plugins
from qcsope.hardware.registry.plugins import ENTRY_POINT_GROUPS, plugin_objects
from qcsope.jsontypes import JSONObject, JSONValue, as_list
from qcsope.physics.base import Hamiltonian
from qcsope.physics.environment import NOMINAL_ENVIRONMENT
from qcsope.physics.models import (
    MODEL_REGISTRY,
    build_component,
    component_params,
    load_model_plugins,
    physics_model,
)
from qcsope.provenance.vocabulary import is_effect

__all__ = ["PluginReport", "bell_circuit", "check_plugin", "run_plugin_suite"]


@dataclass(frozen=True, slots=True)
class PluginReport:
    """套件結果：每項檢查的失敗訊息；``skipped`` 為沒有執行的檢查 / suite results: failure messages per
    check; ``skipped`` lists the checks that did not run."""

    architecture: str
    failures: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    passed: tuple[str, ...] = ()
    data: JSONObject = field(default_factory=dict)
    skipped: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not any(self.failures.values()) and not self.skipped

    def summary(self) -> str:
        lines = [f"plugin suite for {self.architecture}: {'PASS' if self.ok else 'FAIL'}"]
        lines += [f"  ✓ {c}" for c in self.passed]
        for c, errs in self.failures.items():
            lines += [f"  ✗ {c}: {e}" for e in errs]
        lines += [f"  – {c}: 沒有執行 / not run" for c in self.skipped]
        return "\n".join(lines)


def bell_circuit() -> QuantumCircuit:
    """共用的 Bell 電路 / the shared Bell circuit."""
    qc = QuantumCircuit(2, 2, name="bell")
    qc.h(0)
    qc.cx(0, 1)
    qc.measure(0, 0)
    qc.measure(1, 1)
    return qc


def _phase_circuits() -> tuple[tuple[QuantumCircuit, dict[str, float]], ...]:
    """對相位敏感的電路與理想分布（Z 基底的 Bell 同位看不到相位錯誤與古典混合）/ phase-sensitive circuits
    and their ideal distributions; the Z-basis Bell parity sees neither phase errors nor a mixture."""

    def circuit(name: str, *ops: tuple[str, int]) -> QuantumCircuit:
        qc = QuantumCircuit(2, 2, name=name)
        for op, q in ops:
            if op == "cz":
                qc.cz(0, 1)
            elif op == "bell":
                qc.h(0).cx(0, 1)
            else:
                qc.append(op, (q,))
        qc.measure(0, 0)
        qc.measure(1, 1)
        return qc

    x_basis = (("h", 0), ("h", 1))
    return (
        (circuit("bell_x", ("bell", 0), *x_basis), {"00": 0.5, "11": 0.5}),
        (circuit("bell_y", ("bell", 0), ("sdg", 0), ("sdg", 1), *x_basis), {"01": 0.5, "10": 0.5}),
        (circuit("cz_cz", *x_basis, ("cz", 0), ("cz", 0), *x_basis), {"00": 1.0}),
        (circuit("s_s", *x_basis, ("s", 0), ("s", 0), ("s", 1), ("s", 1), *x_basis), {"11": 1.0}),
    )


def _check_phases(vb: Any, tol: float) -> list[str]:
    """L0 下的干涉電路 / the interference circuits at L0."""
    errs = []
    for qc, expected in _phase_circuits():
        try:
            probs = dict(vb.exact(vb.compile(qc)))
        except Exception as exc:
            errs.append(f"{qc.name}: {type(exc).__name__}: {exc}")
            continue
        worst = max(abs(probs.get(k, 0.0) - expected.get(k, 0.0)) for k in ("00", "01", "10", "11"))
        if worst > tol:
            shown = {k: round(v, 6) for k, v in sorted(probs.items())}
            errs.append(f"L0 {qc.name}: {shown}, expected {expected} (phase error?)")
    return errs


def _check_registered(arch: str) -> list[str]:
    from qcsope.compiler.dialects import ArchitecturePathGenerator, path_generator

    errs = []
    for group in ENTRY_POINT_GROUPS:
        if arch not in plugin_objects(group):
            errs.append(f"no '{arch}' entry point in {group}")
    if not errs and not isinstance(path_generator(arch), ArchitecturePathGenerator):
        errs.append(f"the '{arch}' path generator is not an ArchitecturePathGenerator")
    return errs


def _has_cjk(text: str) -> bool:
    return any("\u3400" <= ch <= "\u9fff" for ch in text)


def _check_specs(arch: str) -> list[str]:
    errs: list[str] = []
    specs = [s for s in REGISTRY.values() if s.architecture == arch]
    if not specs:
        return [f"no component specs for architecture '{arch}'"]
    from qcsope.experiment.core.effects import EFFECTS

    if not any("L2" in s.fidelity_levels for s in specs):
        errs.append("no component type implements L2 (CP15 requires L1–L2)")
    for s in specs:
        name = s.type_name
        if not (s.principle_zh.strip() and s.principle_en.strip()):
            errs.append(f"{name}: missing bilingual principle")
        if not s.references:
            errs.append(f"{name}: no references")
        if not s.limitations:
            errs.append(f"{name}: no limitations")
        cls = MODEL_REGISTRY.get(name)
        if cls is None:
            errs.append(f"{name}: no physics model")
            continue
        if tuple(cls.fidelity_levels) != tuple(s.fidelity_levels):
            errs.append(f"{name}: spec levels {s.fidelity_levels} != model levels {cls.fidelity_levels}")
        for lvl in cls.fidelity_levels:
            if lvl not in cls.validity_domains:
                errs.append(f"{name}: no validity domain for {lvl}")
            unknown = {e for e in cls.effects_by_level.get(lvl, ()) if not is_effect(e)}
            if unknown:
                errs.append(f"{name} {lvl}: unregistered effects {sorted(unknown)}")
            dom = cls.validity_domains.get(lvl)
            if dom is not None:
                if len(dom.assumptions_zh) != len(dom.assumptions_en):
                    errs.append(f"{name} {lvl}: assumptions_zh and assumptions_en differ in length")
                untranslated = [z for z in dom.assumptions_zh if not _has_cjk(z)]
                if untranslated:
                    errs.append(f"{name} {lvl}: assumptions_zh not in Chinese: {untranslated}")
        modes = set(cls.failure_modes_)
        injectable = {e for e, eff in EFFECTS.items() if eff.target_for(name) is not None}
        if modes != injectable:
            errs.append(
                f"{name}: failure_modes {sorted(modes)} != §18 effects injectable into it {sorted(injectable)}"
            )
    return errs


def _check_dynamics(device: str | Path, arch: str) -> list[str]:
    from qcsope.hardware import load_device
    from qcsope.physics.env_model import EnvironmentModel

    errs: list[str] = []
    for preset in ("ideal", "literature_2026"):
        rd = load_device(device, preset=preset).realize(seed=0)
        try:
            physics_model(arch)(rd, EnvironmentModel.from_device(rd).nominal())
        except Exception as exc:
            errs.append(f"{preset}: the '{arch}' physics model failed: {exc}")
        for cid in rd.device.components:
            try:
                comp = build_component(rd, cid)
                act = comp.derive_dynamics(component_params(rd, cid), NOMINAL_ENVIRONMENT, 1.55e-6)
            except Exception as exc:
                errs.append(f"{preset} {cid}: derive_dynamics failed: {exc}")
                continue
            if isinstance(act, Hamiltonian):
                if act.hermiticity_error() > 1e-9:
                    errs.append(f"{preset} {cid}: Hamiltonian not Hermitian ({act.hermiticity_error():.2e})")
                for c in act.collapse:
                    if c.shape != (act.dim, act.dim):
                        errs.append(f"{preset} {cid}: collapse operator shape {c.shape} != {act.dim}")
    return errs


def _check_overrides(vb: Any, prog: Any, probs: Mapping[str, float], tol: float) -> list[str]:
    """plugin override 通道（spec §5.5）：noise budget 群組的覆寫要真的到達物理模型，且不寫回裝置；全部群組理想
    時要得到理想的 Bell 同位（spec §17），除非 plugin 宣告了裝置上有無法理想化的誤差來源。
    The plug-in override channel: the noise-budget group overrides reach the physics model and are
    never written back to the device; with all groups ideal the Bell parity is ideal (spec §17), unless the
    plug-in declares an error source of this device that cannot be idealized."""
    from qcsope.analysis.noise_budget import device_groups, excluded_groups, ideal_settings
    from qcsope.backends.executor import ExecutionSettings
    from qcsope.hardware.registry.plugins import plugin_noise_exclusions, plugin_noise_groups

    errs: list[str] = []
    rd = vb.realized
    try:
        mine = [
            g for g in plugin_noise_groups(vb.architecture) if g not in excluded_groups(rd, device_groups(rd))
        ]
    except ValueError as exc:
        return [str(exc)]
    if not mine:
        return []
    try:
        ideal = dict(vb.exact(prog, settings=ideal_settings(rd, mine)))
        after = dict(vb.exact(prog, settings=ExecutionSettings()))
    except Exception as exc:
        return [f"overrides: {type(exc).__name__}: {exc}"]
    if ideal == dict(probs):
        errs.append(f"idealizing {mine} did not change the outcome: the overrides do not reach the model")
    if after != dict(probs):
        errs.append("an overridden run changed later runs: overrides were written back")
    declared = plugin_noise_exclusions(vb.architecture)
    why = excluded_groups(rd, declared)
    active = [g for g, (_type, _param, reason) in declared.items() if why.get(g) == reason]
    both, _ = _bell_quality(ideal)
    if 1.0 - both > tol and not active:
        errs.append(
            f"all noise groups ideal gives P00+P11={both:.6f}, not 1 (spec §17): register a noise group for the "
            "missing effect, or a noise_exclusion with the reason"
        )
    return errs


def _bell_quality(probs: dict[str, float]) -> tuple[float, float]:
    """(P(00)+P(11), |P(00) − P(11)|)."""
    p00, p11 = probs.get("00", 0.0), probs.get("11", 0.0)
    return p00 + p11, abs(p00 - p11)


def check_plugin(
    architecture: str,
    device: str | Path,
    *,
    ideal_tol: float = 1e-4,
    circuit: QuantumCircuit | None = None,
) -> PluginReport:
    """對一個架構 plugin 執行全部檢查 / run every check on one architecture plug-in."""
    from qcsope.backends.virtual import VirtualBackend

    load_plugins()
    load_model_plugins()
    failures: dict[str, tuple[str, ...]] = {}
    passed: list[str] = []
    skipped: list[str] = []
    ran: set[str] = set()
    data: dict[str, JSONValue] = {}

    def record(check: str, errors: list[str], done: bool = True) -> None:
        if errors:
            failures[check] = tuple(errors)
        else:
            (passed if done else skipped).append(check)

    record("registered", _check_registered(architecture))
    record("specs", _check_specs(architecture))
    record("dynamics", _check_dynamics(device, architecture))
    qc = circuit if circuit is not None else bell_circuit()
    pir_errs: list[str] = []
    prob_errs: list[str] = []
    ideal_errs: list[str] = []
    imperfect_errs: list[str] = []
    override_errs: list[str] = []
    for preset in ("ideal", "literature_2026"):
        try:
            vb = VirtualBackend(device, preset=preset, fabrication="known")
            if vb.architecture != architecture:
                pir_errs.append(f"device architecture '{vb.architecture}' != '{architecture}'")
                continue
            prog = vb.compile(qc)
            again = vb.compile(qc)
            from qcsope.compiler.dialects import pir_dialect

            dialect = pir_dialect(prog.physical_ir.dialect)
            if dialect.architecture != architecture:
                pir_errs.append(f"{preset}: PIR dialect '{dialect.name}' is for '{dialect.architecture}'")
            dialect.validate(prog.physical_ir.doc)
            if prog.physical_ir.sha256() != again.physical_ir.sha256():
                pir_errs.append(f"{preset}: compilation is not deterministic")
            from qcsope.compiler.dialects import ArchitectureProgram

            paths = prog.plan.get("paths") if isinstance(prog, ArchitectureProgram) else None
            if not paths or not all(isinstance(p, Mapping) and p.get("path") for p in as_list(paths)):
                pir_errs.append(f"{preset}: plan['paths'] does not record the chosen candidate paths (§10.6)")
            probs = dict(vb.exact(prog))
        except Exception as exc:
            pir_errs.append(f"{preset}: {type(exc).__name__}: {exc}")
            continue
        ran.add(preset)
        data[f"{preset}.probabilities"] = probs
        data[f"{preset}.pir_sha256"] = prog.physical_ir.sha256()
        total = sum(probs.values())
        if any(v < -1e-12 for v in probs.values()) or not math.isclose(total, 1.0, abs_tol=1e-9):
            prob_errs.append(f"{preset}: probabilities sum to {total!r} or are negative")
        both, diff = _bell_quality(probs)
        if preset == "ideal" and (1.0 - both > ideal_tol or diff > ideal_tol):
            ideal_errs.append(f"L0 Bell not ideal: P00+P11={both:.6f}, |P00−P11|={diff:.2e}")
        if preset == "ideal":
            ideal_errs.extend(_check_phases(vb, ideal_tol))
        if preset == "literature_2026" and both >= 1.0 - 1e-12:
            imperfect_errs.append("the realistic preset gives a perfect Bell state")
        if preset == "literature_2026":
            override_errs.extend(_check_overrides(vb, prog, probs, ideal_tol))
    record("pir", pir_errs)
    record("probabilities", prob_errs, len(ran) == 2)
    record("ideal", ideal_errs, "ideal" in ran)
    record("imperfect", imperfect_errs, "literature_2026" in ran)
    record("overrides", override_errs, "literature_2026" in ran)
    return PluginReport(architecture, failures, tuple(passed), data, tuple(skipped))


def run_plugin_suite(architecture: str, device: str | Path, **kwargs: Any) -> PluginReport:
    """執行並在失敗時拋出 AssertionError / run and raise AssertionError on failure."""
    rep = check_plugin(architecture, device, **kwargs)
    if not rep.ok:
        raise AssertionError(rep.summary())
    return rep
