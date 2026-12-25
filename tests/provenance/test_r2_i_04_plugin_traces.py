"""R2-I-04：plugin 架構的每個邏輯操作都追溯到實作它的元件與效應（spec §9.5）。

R2-I-04: on plug-in architectures every logical op traces to the components and effects that implement
it (spec §9.5). Before the fix every op listed the same components, without the trap, the laser, the
detectors and the readout resonators, so their effects were in the manifest but in no trace.
"""

from __future__ import annotations

from dataclasses import replace
from functools import cache
from pathlib import Path

import pytest

from qcsope.backends import VirtualBackend
from qcsope.compiler.dialects import ArchitectureProgram, compile_architecture, path_generator
from qcsope.errors import BackendError
from qcsope.frontend import QuantumCircuit
from qcsope.provenance.trace import ProvenanceTrace
from qcsope.results import Result

ROOT = Path(__file__).resolve().parents[2]
DEVICES = {
    "superconducting": ROOT / "devices/superconducting/sc_minimal.qhdl.yaml",
    "trapped_ion": ROOT / "devices/trapped_ion/ion_minimal.qhdl.yaml",
}


def _circuit() -> QuantumCircuit:
    qc = QuantumCircuit(2, 2, name="bell_barrier")
    qc.h(0)
    qc.cx(0, 1)
    qc.barrier()
    qc.measure(0, 0)
    qc.measure(1, 1)
    return qc


@cache
def _run(arch: str) -> tuple[VirtualBackend, ArchitectureProgram, Result]:
    be = VirtualBackend(DEVICES[arch], preset="literature_2026", fabrication="known", seed=5)
    prog = be.compile(_circuit())
    assert isinstance(prog, ArchitectureProgram)
    return be, prog, be.run(prog, 100, seed=1).result()


def _named(res: Result) -> dict[str, ProvenanceTrace]:
    """操作名稱（量測加上 qubit）→ trace / op name (measurements with their qubit) → trace."""
    ops = res.op_traces
    assert [t.logical_op for t in ops] == ["h", "cx", "barrier", "measure", "measure"]
    return dict(zip(("h", "cx", "barrier", "m0", "m1"), ops, strict=True))


EXPECTED = {
    "superconducting": {
        "h": {"q0", "dl0"},
        # H(1)·CZ·H(1)：q1 的脈衝、兩個 qubit、耦合器與兩條磁通線 / pulses on q1, both qubits, the coupler
        # and the two flux lines
        "cx": {"q0", "q1", "dl1", "c01", "fl0", "flc"},
        "barrier": set(),
        "m0": {"q0", "r0"},
        "m1": {"q1", "r1"},
    },
    "trapped_ion": {
        # H(0) 與 MS 閘的基底變換合成純 Rz：只更新虛擬 Z 框架，沒有脈衝 / H(0) merges with the basis change of
        # the MS gate into a pure Rz: a virtual-Z frame update, no pulse
        "h": set(),
        "cx": {"ion0", "ion1", "laser", "trap"},
        "barrier": set(),
        "m0": {"ion0", "pmt0"},
        "m1": {"ion1", "pmt1"},
    },
}


@pytest.mark.parametrize("arch", sorted(DEVICES))
def test_r2_i_04_each_op_lists_the_components_that_implement_it(arch: str) -> None:
    _, prog, res = _run(arch)
    traces = _named(res)
    assert {k: set(t.components) for k, t in traces.items()} == EXPECTED[arch]
    # 編譯模型的 trace 說同一件事 / the traces of the compiled program agree
    for i, t in enumerate(res.op_traces):
        assert prog.trace(i).components == t.components
        assert prog.trace(i).compiled_path_id == t.compiled_path_id
    # 路徑 ID 是計畫中選中的候選路徑 / the path ids are the candidates chosen in the plan
    chosen = {p["path"] for p in prog.plan["paths"]}  # type: ignore[index, union-attr, call-overload]
    for name in ("h", "cx"):
        head, _, ids = traces[name].compiled_path_id.partition(":")
        assert head == "plugin"
        assert set(ids.partition(":")[2].split("+")) <= chosen


@pytest.mark.parametrize("arch", sorted(DEVICES))
def test_r2_i_04_the_effects_of_the_run_are_in_the_traces(arch: str) -> None:
    """manifest 的每個效應都出現在某個操作的 trace，且只在用到該元件的操作。
    Every effect of the manifest is in some op's trace, and only in ops that use its component."""
    _, _, res = _run(arch)
    traces = _named(res)
    union = {e for t in traces.values() for e in t.effects_included}
    assert union == set(res.manifest["effects"])
    where = {
        "superconducting": {"superconducting:readout_assignment_error": {"m0", "m1"}},
        "trapped_ion": {
            "trapped_ion:motional_heating": {"cx"},
            "trapped_ion:thermal_motion": {"cx"},
            "trapped_ion:spontaneous_raman_scattering": {"cx"},
            "trapped_ion:detection_error": {"m0", "m1"},
        },
    }
    for effect, ops in where[arch].items():
        assert {k for k, t in traces.items() if effect in t.effects_included} == ops, effect


@pytest.mark.parametrize("arch", sorted(DEVICES))
def test_r2_i_04_a_generator_without_attribution_lists_all_components_of_the_pir(arch: str) -> None:
    """不記錄 ``op_paths`` 的 plugin：每個操作列出 PIR 提到的所有元件，包含雷射、偵測器與共振腔。
    A plug-in without ``op_paths``: every op lists all components its PIR names, lasers, detectors and
    resonators included."""
    _, prog, _ = _run(arch)
    old = replace(prog, op_paths=())
    named = {
        "superconducting": {"q0", "q1", "c01", "r0", "r1"},
        "trapped_ion": {"ion0", "ion1", "laser", "pmt0", "pmt1"},
    }
    t = old.trace(0)
    assert set(t.components) == named[arch]
    assert t.compiled_path_id == f"plugin:{arch}:whole_program"


def test_r2_i_04_op_paths_must_cover_every_op(monkeypatch: pytest.MonkeyPatch) -> None:
    be, prog, _ = _run("superconducting")
    short = replace(prog, op_paths=prog.op_paths[:-1])
    monkeypatch.setattr(type(path_generator("superconducting")), "compile", lambda *_a, **_k: short)
    with pytest.raises(BackendError) as e:
        compile_architecture(_circuit(), be.realized.known())
    assert e.value.code == "BACK-E003"
