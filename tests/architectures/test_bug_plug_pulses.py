"""PLUG-01、03、05：離子 MS 校正不受捨入影響、plug-in 模擬真實與編譯頻率的差、離子光頻移補償。

PLUG-01, 03, 05: the ion MS calibration does not depend on round-off, the plug-ins simulate the difference
between actual and compiled frequencies, and the ion light shift is compensated.
"""

from __future__ import annotations

import dataclasses
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fbqc_helpers import bell

from qcsope.backends import ExecutionSettings, VirtualBackend
from qcsope.errors import CompileError
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device

ROOT = Path(__file__).resolve().parents[2]
SC = ROOT / "devices/superconducting/sc_minimal.qhdl.yaml"
ION = ROOT / "devices/trapped_ion/ion_minimal.qhdl.yaml"


def _parity(p: dict[str, float]) -> float:
    return p.get("00", 0.0) + p.get("11", 0.0)


# -- PLUG-01 -------------------------------------------------------------------------------------------
def test_bug_plug_01_ms_calibration_is_independent_of_round_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """傳播子加上 1e-15 的雜訊（另一個 BLAS／libm 的捨入）不改變選中的一側與脈衝；以前這些 seed 會提早停下
    並選到藍側。1e-15 noise on the propagator (another BLAS / libm) changes neither the chosen side nor the
    pulses; these seeds used to stop early and pick the blue side."""
    pytest.importorskip("qcsope_trapped_ion")
    import qcsope_trapped_ion.compiler as ion

    real = ion.propagator
    rd = load_device(ION, preset="l2").realize(0).known()
    sides, gates = set(), []
    for seed in (None, 2, 10):
        rng = np.random.default_rng(seed)

        def noisy(*a: Any, _rng: Any = rng, _on: bool = seed is not None, **k: Any) -> Any:
            u = real(*a, **k)
            return u + 1e-15 * (_rng.standard_normal(u.shape) + 1j * _rng.standard_normal(u.shape)) * _on

        monkeypatch.setattr(ion, "propagator", noisy)
        monkeypatch.setattr(ion, "_CACHE", {})
        prog = ion.TrappedIonPathGenerator().compile(bell().to_ir(), rd)
        sides.add(next(p["path"] for p in prog.plan["paths"] if p["kind"] == "cz"))
        gates.append(next(i for i in prog.physical_ir.doc["instructions"] if i["op"] == "ms_gate"))
    assert len(sides) == 1
    # 最小值附近不保真度是二次的，所以 δ、τ 的位置受捨入影響約 1e-9（隨平台而異），1e-7 的偏移只改變不保真度約
    # 1e-14 / the infidelity is quadratic at its minimum, so round-off moves δ and τ by about 1e-9 (depending
    # on the platform); a shift of 1e-7 changes the infidelity by only about 1e-14
    for g in gates[1:]:
        assert math.isclose(g["detuning_hz"], gates[0]["detuning_hz"], rel_tol=1e-7)
        assert math.isclose(g["duration_s"], gates[0]["duration_s"], rel_tol=1e-7)


def test_bug_plug_01_the_two_ms_sides_are_mirror_images(monkeypatch: pytest.MonkeyPatch) -> None:
    """紅側是藍側的鏡像：以反號的 δ 演化得到同樣品質的反號 XX；沒收斂的擬合報 COMP-E050。
    The red side mirrors the blue one: evolving with −δ gives an equally good gate of opposite sign; a fit
    that does not converge is COMP-E050."""
    pytest.importorskip("qcsope_trapped_ion")
    import qcsope_trapped_ion.compiler as ion
    from qcsope_trapped_ion.physics import Pulse, build_system, propagator

    system = build_system(load_device(ION, preset="literature_2026").realize(0).known())
    pair = ("ion0", "ion1")
    settings = ion.CompileSettings()
    blue = ion.calibrate_ms(system, pair, settings, detuning_sign=1)
    red = ion.calibrate_ms(system, pair, settings, detuning_sign=-1)
    assert red == dataclasses.replace(blue, detuning_hz=-blue.detuning_hz, sign=-blue.sign)
    assert red.duration_s > 0
    n = system.cutoff
    for cal in (blue, red):
        op = {
            "op": "ms_gate",
            "targets": list(pair),
            "rabi_frequency_hz": cal.rabi_frequency_hz,
            "phases_rad": [0.0, 0.0],
            "detuning_hz": cal.detuning_hz,
        }
        u = propagator(system, [Pulse(0.0, cal.duration_s, op)], 0.0, cal.duration_s)
        amp = u[3 * n, 0] / u[0, 0]  # ⟨11|U|00⟩ / ⟨00|U|00⟩ = i·s
        assert abs(amp - 1j * cal.sign) < 1e-3
    real = ion.least_squares
    monkeypatch.setattr(ion, "least_squares", lambda *a, **k: real(*a, **{**k, "max_nfev": 1}))
    with pytest.raises(CompileError) as ei:
        ion.calibrate_ms(system, pair, settings)
    assert ei.value.code == "COMP-E050"


# -- PLUG-05 -------------------------------------------------------------------------------------------
def test_bug_plug_05_known_light_shift_is_compensated() -> None:
    """L2 的已知光頻移由雷射拍頻偏移與框架更新抵銷：MS 殘餘誤差回到 L1 的大小，沒有 COMP-W070。
    The known L2 light shift is cancelled by the beat-note offset and a frame update: the MS residual is
    back at the L1 size, with no COMP-W070."""
    pytest.importorskip("qcsope_trapped_ion")
    be = VirtualBackend(ION, preset="l2", fabrication="known")
    prog = be.compile(bell())
    doc = prog.physical_ir.to_json()
    assert not any("COMP-W070" in d for d in prog.diagnostics)
    assert doc["metadata"]["known_model_worst_ms_infidelity"] < 1e-5
    pulses = [i for i in doc["instructions"] if i["op"] != "detect"]
    assert all(
        math.isclose(i["frequency_offset_hz"], 0.01 * i["rabi_frequency_hz"], rel_tol=1e-12) for i in pulses
    )
    # 去泵浦是 L2 唯一剩下的額外誤差 / depumping is the only extra L2 error left
    no_pump = ExecutionSettings(overrides={d: {"depumping_rate": 0.0} for d in ("pmt0", "pmt1")})
    l1 = VirtualBackend(ION, preset="literature_2026", fabrication="known")
    assert math.isclose(
        _parity(be.exact(prog, settings=no_pump)), _parity(l1.exact(l1.compile(bell()))), abs_tol=1e-6
    )


def test_bug_plug_05_offset_frame_matches_direct_integration() -> None:
    """帶偏移 Δ 與光頻移 κΩ 的載波脈衝：與直接以小步長積分旋轉相位的 H 相同（Δ ≠ κΩ）。
    A carrier pulse with offset Δ and light shift κΩ equals direct small-step integration of the rotating
    phase (Δ ≠ κΩ)."""
    pytest.importorskip("qcsope_trapped_ion")
    from qcsope_trapped_ion.physics import Pulse, build_system, propagator

    system = dataclasses.replace(
        build_system(load_device(ION, preset="l2").realize(0).known()), light_shift_per_rabi=0.05
    )
    om, off, ph, dur, t0 = 500e3, 90e3, 0.4, 1.3e-6, 0.7e-6
    op = {
        "op": "raman_pulse",
        "target": "ion1",
        "rabi_frequency_hz": om,
        "phase_rad": ph,
        "frequency_offset_hz": off,
    }
    n = system.cutoff
    u = propagator(system, [Pulse(t0, dur, op)], 0.0, t0 + dur)[np.ix_([0, n], [0, n])]
    ref = np.eye(2, dtype=np.complex128)
    steps = 4000
    dt = dur / steps
    for k in range(steps):  # exp(−i dt v·σ) 的封閉式 / closed form
        a = ph + 2 * math.pi * off * (k + 0.5) * dt
        v = math.pi * np.array([om * math.cos(a), om * math.sin(a), 0.05 * om])
        w = float(np.linalg.norm(v))
        vs = np.array([[v[2], v[0] - 1j * v[1]], [v[0] + 1j * v[1], -v[2]]]) / w
        ref = (math.cos(w * dt) * np.eye(2) - 1j * math.sin(w * dt) * vs) @ ref
    assert np.max(np.abs(u - ref)) < 1e-6


# -- PLUG-03 -------------------------------------------------------------------------------------------
def test_bug_plug_03_transmon_off_the_compiled_frequency_sees_a_detuned_drive() -> None:
    """+20 MHz 的 X 脈衝：P(1) = 0.7314（獨立的 QuTiP 模型）；以前任何頻率都是 1。
    An X pulse on a transmon 20 MHz off gives P(1) = 0.7314 (independent QuTiP model); it used to be 1 at
    any frequency."""
    pytest.importorskip("qcsope_superconducting")
    be = VirtualBackend(SC, preset="ideal", fabrication="known")
    qc = QuantumCircuit(2, 2)
    qc.x(1)
    qc.measure(0, 0)
    qc.measure(1, 1)
    prog = be.compile(qc)
    assert prog.physical_ir.to_json()["frame_frequencies_hz"]["q1"] == pytest.approx(5.2e9)
    off = ExecutionSettings(overrides={"q1": {"max_frequency": 5.22e9}})
    assert be.exact(prog)["01"] == pytest.approx(1.0, abs=1e-6)
    assert be.exact(prog, settings=off)["01"] == pytest.approx(0.7314, abs=2e-4)


def test_bug_plug_03_transmon_frames_are_only_a_description() -> None:
    """閒置時同調項以頻率差旋轉；沒有微波時，換框架不改變布居（CZ 脈衝）。
    An idle coherence rotates at the frequency difference; without microwaves another frame leaves the
    populations of a CZ pulse unchanged."""
    pytest.importorskip("qcsope_superconducting")
    from qcsope_superconducting.physics import Pulse, build_system, evolve

    system = build_system(load_device(SC, preset="ideal").realize(0).known())
    moved = system.in_frames({"q0": system.qubits[0].idle_hz - 3e6, "q1": system.qubits[1].idle_hz + 7e6})
    d = system.dims[1]
    rho = np.zeros((system.dim, system.dim), dtype=np.complex128)
    rho[0, 0] = rho[d, d] = rho[0, d] = rho[d, 0] = 0.5  # (|0⟩+|1⟩)/√2 於 q0 / on q0
    t = 40e-9
    out = evolve(moved, rho, [], 0.0, t)
    assert abs(out[d, 0] - 0.5 * np.exp(-2j * math.pi * 3e6 * t)) < 1e-9
    pulses = [
        Pulse(0.0, 60e-9, {"op": "flux_pulse", "target": "q0", "flux": 0.12, "rise_s": 5e-9}),
        Pulse(5e-9, 50e-9, {"op": "coupler_pulse", "target": "c01", "amplitude": 0.5, "sigma_s": 9e-9}),
    ]
    start = np.zeros_like(rho)
    start[d + 1, d + 1] = 1.0  # |11⟩
    a, b = (np.real(np.diag(evolve(s, start, pulses, 0.0, 60e-9))) for s in (system, moved))
    assert a[d + 1] < 0.99  # 耦合真的作用 / the exchange does act
    assert np.max(np.abs(a - b)) < 1e-4


def test_bug_plug_03_ion_mode_frequency_error_shifts_the_ms_detuning() -> None:
    """模頻率偏 +10 kHz 等於把失諧加上 10 kHz；以前只剩 1e-4 的 η 變化。
    A mode 10 kHz off acts as a 10 kHz larger detuning; it used to leave only a 1e-4 change of η."""
    pytest.importorskip("qcsope_trapped_ion")
    from qcsope_trapped_ion.physics import Pulse, build_system, evolve

    be = VirtualBackend(ION, preset="ideal", fabrication="known")
    prog = be.compile(bell())
    over = {"trap": {"axial_frequency": 1.01e6}}
    assert _parity(be.exact(prog, settings=ExecutionSettings(overrides=over))) < 0.98
    ms = next(i for i in prog.physical_ir.to_json()["instructions"] if i["op"] == "ms_gate")
    assert ms["mode_frequency_hz"] == pytest.approx(1e6)
    system = build_system(be.realized, None, over)
    moved = {**ms, "detuning_hz": ms["detuning_hz"] + 1e4, "mode_frequency_hz": 1.01e6}
    dur = ms["duration_s"]
    a, b = (evolve(system, system.initial_state(), [Pulse(0.0, dur, op)], 0.0, dur) for op in (ms, moved))
    assert np.max(np.abs(a - b)) < 1e-9
