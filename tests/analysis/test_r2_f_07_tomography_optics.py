"""R2-F-01、R2-F-07、R2-I-08：斷層掃描量的是指定的閘，並遵守執行設定。

R2-F-01, R2-F-07, R2-I-08: a tomography measures the named gate and respects the execution settings.

編譯器把直接路徑的整個電路合成為「一組」旋轉設定；閘與量測基底一起編譯時，H 接 X 基底的 H 會抵消成恆等，E2／E4
因此看不到閘的誤差。The compiler turns the whole circuit of the direct path into one rotator setting. With the
measurement basis compiled along, H followed by the H of the X basis cancels to the identity, and E2 / E4
could not see the errors of the gate.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from cp3_helpers import backend, circuit

from qcsope.analysis import process_fidelity, process_tomography, state_tomography
from qcsope.analysis.tomography import BASES, mle_state
from qcsope.backends import MockLab, RealBackend, VirtualBackend
from qcsope.backends.executor import ExecutionSettings, ReferenceOptics
from qcsope.compiler import compile_circuit
from qcsope.errors import BackendError
from qcsope.experiment import Experiment
from qcsope.experiment.presets import PresetResult, device_path, run_preset
from qcsope.hardware import load_device
from qcsope.validation import circuit_unitary

C = 299_792_458.0
H = circuit(("h", ()))


# ------------------------------------------------------------------------------------ F-01
@pytest.mark.parametrize("kind", ["state", "process"])
def test_r2_f_01_sampled_runs_use_the_settings(kind: str) -> None:
    """探測效率 1 % 的反事實：抽樣的接受率與精確值一致（舊程式忽略 settings，仍為名義效率）。
    A 1 % detection-efficiency counterfactual: the sampled acceptance matches the exact one (the settings
    used to be ignored, which left the nominal efficiency)."""
    b = backend("p1")
    dim = ExecutionSettings(overrides={d: {"system_efficiency": 0.01} for d in b.compile(H).layout.detectors})
    nominal = state_tomography(b, H).accepted_fraction
    want = state_tomography(b, H, settings=dim).accepted_fraction
    shots = 20_000
    if kind == "state":
        got = state_tomography(b, H, shots=shots, seed=4, settings=dim).accepted_fraction
        for basis, a in want.items():
            assert a < 0.02 * nominal[basis]
            assert abs(got[basis] - a) < 5 * math.sqrt(a / shots)
        return
    seen: list[float] = []
    run = b.run

    def record(*args: object, **kwargs: object) -> object:
        job = run(*args, **kwargs)  # type: ignore[arg-type]
        seen.append(job.result().accepted_fraction)
        return job

    b.run = record  # type: ignore[method-assign,assignment]
    process_tomography(b, H, shots=shots, seed=4, settings=dim)
    assert len(seen) == 12
    top = max(want.values())
    assert max(seen) < top + 5 * math.sqrt(top / shots)


# ------------------------------------------------------------------------------------ F-07 / I-08
@pytest.mark.platform_b1
@pytest.mark.parametrize("platform", ["p1", "b1"])
@pytest.mark.parametrize("gates", [(), (("x", ()),), (("h", ()),), (("s", ()), ("h", ())), (("t", ()),)])
def test_r2_f_07_ideal_optics_give_the_named_gate(
    platform: str, gates: tuple[tuple[str, tuple[float, ...]], ...]
) -> None:
    """恆等與 X 也包括在內：理想裝置此時有一個探測器收不到 |0⟩ 的光，它的視窗仍須對準光的到達時間。
    Includes the identity and X: one detector of an ideal device then gets no light from |0⟩, and its window
    must still be where light arrives."""
    qc = circuit(*gates)
    b = backend(platform, "ideal")
    res = process_tomography(b, qc)
    assert res.optics == ("analysis" if platform == "p1" else "preparation")
    u = circuit_unitary(qc.to_ir())
    assert process_fidelity(res.choi, u) > 1 - 1e-6
    st = state_tomography(b, qc)
    assert st.optics == "analysis"
    psi = u[:, 0]
    for name, _, (e0, _) in BASES:
        assert st.frequencies[name] == pytest.approx(abs(np.vdot(e0, psi)) ** 2, abs=1e-6)


@pytest.mark.platform_b1
@pytest.mark.parametrize("platform", ["p1", "b1"])
def test_r2_f_07_windows_follow_the_light_at_zero_amplitude(platform: str) -> None:
    """理想裝置準備 |0⟩ 時，兩個探測器的視窗仍同時開啟（兩臂等長）/ with |0⟩ prepared on an ideal device the
    windows of both detectors still open together (arms of equal length)."""
    opened = {
        i.target: i.slot * p.slot_s + i.offset_s
        for p in [compile_circuit(circuit(), backend(platform, "ideal").model).physical_ir]
        for i in p.instructions
        if "window" in i.op or "detect" in i.op
    }
    dets = compile_circuit(circuit(), backend(platform, "ideal").model).layout.detectors
    assert opened[dets[0]] == pytest.approx(opened[dets[1]], abs=20e-12)


@pytest.mark.platform_b1
def test_r2_f_07_plate_error_gives_the_analytic_infidelity() -> None:
    """只有半波片有誤差時，過程保真度為 cos²(2δ)：偏振多轉 2δ。
    With an error of the half-wave plate alone the process fidelity is cos²(2δ): the polarization turns by
    2δ more. (Merged with the measurement basis the drop was about a third of that.)"""
    # 只有 hwp0 有 L1 的模型（才有角度誤差），厚度使相位差恰為 π / only hwp0 has the L1 model (which has an
    # angle error), with the thickness for a retardance of exactly π
    um = 0.5 * 810e-3 / (_quartz(810e-9, "e") - _quartz(810e-9, "o"))
    assert um == pytest.approx(45.57, abs=0.05)
    plate = {"hwp0.fidelity": "L1", "hwp0.thickness": {"value": um, "unit": "um"}}
    dev = load_device(device_path("b1_polarization"), preset="ideal", overrides=plate)
    b = VirtualBackend(dev, fabrication="known")
    exp = Experiment(b)
    u = circuit_unitary(H.to_ir())
    fid = []
    for deg in (0.0, 0.5, 1.0, 2.0):
        exp.reset()
        exp.inject("hwp0", "angular_misalignment", deg, "deg", mode="set")
        fid.append(process_fidelity(process_tomography(exp.backend_for(), H).choi, u))
    drop = fid[0] - np.array(fid)
    want = np.sin(2 * np.radians([0.0, 0.5, 1.0, 2.0])) ** 2
    assert fid[0] > 1 - 1e-6
    np.testing.assert_allclose(drop[1:], want[1:], rtol=0.01)


def _quartz(lam: float, axis: str) -> float:
    """石英折射率（Ghosh 1999，獨立抄錄）/ quartz index (Ghosh 1999, transcribed independently)."""
    a, b, c, d = {
        "o": (1.28604141, 1.07044083, 1.00585997e-2, 1.10202242),
        "e": (1.28851804, 1.09509924, 1.02101864e-2, 1.15662475),
    }[axis]
    x = (lam * 1e6) ** 2
    return math.sqrt(a + b * x / (x - c) + d * x / (x - 100.0))


def _plate(angle: float, thickness: float, lam: float) -> np.ndarray:
    g = 2 * math.pi * (_quartz(lam, "e") - _quartz(lam, "o")) * thickness / lam
    fast, slow = np.array([math.cos(angle), math.sin(angle)]), np.array([-math.sin(angle), math.cos(angle)])
    return np.exp(-0.5j * g) * np.outer(fast, fast) + np.exp(0.5j * g) * np.outer(slow, slow)


def _coherence(hwp: float, qwp: float, fwhm_hz: float) -> float:
    """高斯頻譜上平均的 |ρ_HV|（獨立計算）/ |ρ_HV| averaged over a Gaussian spectrum (independent)."""
    sigma = fwhm_hz / (2 * math.sqrt(2 * math.log(2)))
    x = np.linspace(-5, 5, 401)
    w = np.exp(-0.5 * x**2)
    rho = np.zeros((2, 2), dtype=complex)
    for xi, wi in zip(x * sigma, w / w.sum(), strict=True):
        lam = C / (C / 810e-9 + xi)
        psi = (_plate(qwp, 22.78e-6, lam) @ _plate(hwp, 45.57e-6, lam))[:, 0]
        rho += wi * np.outer(psi, psi.conj())
    return float(abs(rho[0, 1]))


@pytest.mark.platform_b1
def test_r2_f_07_e4_coherence_is_the_dispersion_of_the_plates() -> None:
    """E4 的下降等於兩片石英波片對頻譜的平均（舊程式只有 2.5 × 10⁻⁷）/ the E4 drop equals the spectral average
    over the two quartz plates (it was 2.5 × 10⁻⁷)."""
    r = run_preset("E4", bandwidths_thz=(0.1, 3.0, 10.0))
    got = np.array(r.metrics["polarization_coherence"])
    b = backend("b1")
    ang = {c: v for c, _, v, _ in b.compile(H).synthesis.settings}
    want = np.array([_coherence(ang["hwp0"], ang["qwp0"], x * 1e12) for x in r.values])
    # 裝置的其他（與頻寬無關的）誤差只縮放相干 / the device's other errors only scale the coherence
    np.testing.assert_allclose((got[0] - got[1:]) / got[0], (want[0] - want[1:]) / want[0], rtol=0.03)
    assert (got[0] - got[-1]) / got[0] > 3e-4
    assert r.trend_ok("polarization_coherence")


def test_r2_f_07_a_trend_needs_a_minimum_effect() -> None:
    def result(values: tuple[float, ...], errors: tuple[float, ...]) -> PresetResult:
        return PresetResult(
            "E4", "", "", "x", "", (0.0, 1.0), {"m": values}, {"m": errors}, {"m": "decreasing"}, "d"
        )

    zero = (0.0, 0.0)
    assert not result((0.49013232, 0.49013207), zero).trend_ok("m")  # 舊的 E4 / the old E4
    assert result((0.49013232, 0.48995), zero).trend_ok("m")
    assert not result((0.9, 0.89), (0.01, 0.01)).trend_ok("m")
    assert not result((0.0, 0.0), zero).trend_ok("m")


# ------------------------------------------------------------------------------------ limits of the method
def test_r2_f_07_a_real_machine_compiles_everything_together() -> None:
    """真實機器沒有第二組光學：結果標示為 merged / a real machine has no second set: labelled merged."""
    device = backend("p1").device
    real = RealBackend(device, MockLab(device, seed=2).drivers, seed=0)
    res = state_tomography(real, H, shots=500, seed=1)  # type: ignore[arg-type]
    assert res.optics == "merged"
    assert np.trace(res.rho).real == pytest.approx(1.0)


def test_r2_f_07_reference_optics_are_recorded_and_refused_elsewhere() -> None:
    b = backend("p1")
    prog = b.compile(H)
    controls = {f"{c}.{f}": v for c, f, v, _ in prog.synthesis.settings}
    ports = (("mzi_q0.out0", ""), ("mzi_q0.out1", ""))
    ref = ReferenceOptics(b.model, controls, prog.layout.rail_ports, ports, False)
    s = ExecutionSettings(reference=ref)
    res = b.run(prog, shots=100, seed=1, settings=s).result()
    assert res.manifest["reference_optics"] == {"role": "analysis", "controls": controls}
    assert "reference_optics" not in b.run(prog, shots=100, seed=1).result().manifest
    t1 = VirtualBackend(load_device(device_path("p2_fbqc_small"), preset="ideal"), tier="T1")
    with pytest.raises(BackendError, match="reference"):
        t1.run(H, shots=10, seed=1, settings=s).result()


def test_r2_f_07_mle_reaches_the_maximum_next_to_a_pure_state() -> None:
    """頻率略微不物理（|r| = 1 + 3 × 10⁻⁹）時，MLE 仍是最近的純態；只由 I/2 迭代會差 10⁻⁴。
    With slightly unphysical frequencies (|r| = 1 + 3 × 10⁻⁹) the MLE is the nearest pure state; iterating
    from I/2 alone stops 10⁻⁴ away from it."""
    r = np.array([0.6, 0.48, 0.64])  # |r| = 1
    paulis = [np.array(p, dtype=complex) for p in ([[0, 1], [1, 0]], [[0, -1j], [1j, 0]], [[1, 0], [0, -1]])]
    pure = 0.5 * (np.eye(2) + sum(x * p for x, p in zip(r, paulis, strict=True)))
    proj, freq = [], []
    for x, p in zip(r * (1 + 3e-9), paulis, strict=True):
        proj += [0.5 * (np.eye(2) + p), 0.5 * (np.eye(2) - p)]
        freq += [0.5 * (1 + x), 0.5 * (1 - x)]
    rho = mle_state(proj, freq, guess=pure)
    assert np.trace(rho @ pure).real > 1 - 1e-7
