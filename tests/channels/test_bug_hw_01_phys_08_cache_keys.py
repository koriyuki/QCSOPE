"""HW-01、PHYS-08：萃取快取的鍵包含全部輸入 / extraction cache keys hold every input (bug.md)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from qcsope.backends import VirtualBackend
from qcsope.channels.extraction import extract_measurement, extract_rotation
from qcsope.channels.primitives import P1_PRIMITIVES, extract_instrument, extract_preparation
from qcsope.compiler.modules import ModuleInstruments
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import RealizedDevice, load_device

PRIM = "devices/photonic/p1_primitives.qhdl.yaml"
P1 = "devices/photonic/p1_single_qubit.qhdl.yaml"
P2 = "devices/photonic/p2_fbqc_small.qhdl.yaml"
HALF_PI = {"value": 1.5708, "unit": "rad"}


def _rd(path: str, preset: str, **runtime: object) -> RealizedDevice:
    ov = {k.replace("__", "."): v for k, v in runtime.items()}
    return load_device(path, preset=preset, overrides=ov).realize(0)


def test_bug_hw_01_runtime_settings_enter_the_disk_key(tmp_path: Path) -> None:
    a = _rd(PRIM, "literature_2026")
    b = _rd(PRIM, "literature_2026", qd_gen__runtime__excitation__pulse_area=HALF_PI)
    c = _rd(PRIM, "literature_2026", qd_gen__runtime__excitation__scheme="phonon_assisted")
    assert a.hash() == b.hash() == c.hash()  # spec §6.6：hash 不含 runtime / runtime is not in hash()
    assert len({a.simulation_hash(), b.simulation_hash(), c.simulation_hash()}) == 3
    fresh = extract_preparation(b, "ghz3_heralded", cache_dir=False).herald_prob
    first = extract_preparation(a, "ghz3_heralded", cache_dir=tmp_path).herald_prob
    assert extract_preparation(b, "ghz3_heralded", cache_dir=tmp_path).herald_prob == fresh
    assert extract_preparation(a, "ghz3_heralded", cache_dir=tmp_path).herald_prob == first
    # sin²(Θ/2) 使每個光源減半；預告至少要 3 個光子 / every source halves; a herald needs three photons
    assert 0.5**6 < fresh / first < 0.3


def test_bug_hw_01_single_photon_extractions(tmp_path: Path) -> None:
    a = _rd(P1, "literature_2026", mzi_q0__runtime__internal_phase__power={"value": 0, "unit": "mW"})
    b = _rd(P1, "literature_2026", mzi_q0__runtime__internal_phase__power={"value": 10, "unit": "mW"})
    rails = (("mzi_q0.in0", ""), ("mzi_q0.in1", ""))

    def meas(rd: RealizedDevice, cache: Path | bool) -> np.ndarray:
        return extract_measurement(rd, rails, ("det_r0", "det_r1"), cache_dir=cache or False).effect("0")

    def rot(rd: RealizedDevice, cache: Path | bool) -> np.ndarray:
        return extract_rotation(rd, rails, ("mzi_q0.out0", "mzi_q0.out1"), cache_dir=cache or False).choi(
            "ok"
        )

    for fn in (meas, rot):
        fresh = fn(b, False)
        assert not np.allclose(fn(a, tmp_path), fresh, atol=1e-3)
        np.testing.assert_allclose(fn(b, tmp_path), fresh, atol=1e-12)


def test_bug_hw_01_in_memory_module_cache() -> None:
    a = _rd(P2, "literature_2026")
    qd = next(c for c, x in a.device.components.items() if x.type == "qd_single_photon_source")
    b = load_device(
        P2, preset="literature_2026", overrides={f"{qd}.runtime.excitation.pulse_area": HALF_PI}
    ).realize(0)
    pa, pb = (ModuleInstruments(rd, cache_dir=False)._nominal_preparation("ghz3") for rd in (a, b))
    assert pb.herald_prob < 0.3 * pa.herald_prob


def test_bug_hw_01_manifest_records_the_runtime() -> None:
    path = "mzi_q0.internal_phase.power"
    man = []
    for mw in (0, 10):
        ov = {"mzi_q0.runtime.internal_phase.power": {"value": mw, "unit": "mW"}}
        b = VirtualBackend(load_device(P1, preset="ideal", overrides=ov), seed=1)
        man.append(b.run(QuantumCircuit(1).h(0).measure(0), 10).result().manifest)
    assert man[0]["realized_hash"] == man[1]["realized_hash"]
    assert man[0]["simulation_hash"] != man[1]["simulation_hash"]
    assert [m["runtime_settings"][path] for m in man] == pytest.approx([0.0, 0.01])


def test_bug_phys_08_custom_primitive_with_a_built_in_name(tmp_path: Path) -> None:
    rd = _rd(PRIM, "ideal")
    b = P1_PRIMITIVES["fusion_II"]
    custom = replace(b, qubits_in=(b.qubits_in[0], b.qubits_in[1][::-1]))
    v = np.array([1, 0, 0, 1]) / 2**0.5
    phi = np.outer(v, v)
    extract_instrument(rd, b, cache_dir=tmp_path)
    cached = extract_instrument(rd, custom, cache_dir=tmp_path)
    fresh = extract_instrument(rd, custom, cache_dir=False)
    for m in fresh.outcomes:
        assert cached.probability(m, phi) == pytest.approx(fresh.probability(m, phi), abs=1e-12)
