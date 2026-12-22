"""SPEC-ENG-016 (6C-3)：實驗室的 feed-forward、RealBackend 執行 MBQC／postselected CZ、解碼的 Pauli frame XOR。

SPEC-ENG-016 (6C-3): lab feed-forward, RealBackend running MBQC and post-selected CZ programs, and
the Pauli-frame XOR in decoding (spec §11, §12.3–12.4, §13.2).
"""

from __future__ import annotations

import copy
import dataclasses
import json
import math
from functools import cache
from pathlib import Path

import numpy as np
import pytest
from fbqc_helpers import P2, _doc, bell

import qcsope.engines.t1.engine as t1_engine
from qcsope.backends.drivers import FFRule
from qcsope.backends.lab import SimulatedLab
from qcsope.backends.real import RealBackend
from qcsope.compiler import CompileOptions, MBQCProgram, PostselectedProgram, QECOptions
from qcsope.errors import BackendError
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import Device, device_from_mapping, load_device
from qcsope.results.decode import FUSION_CHANNEL, SHOT_CLASSES, decode_events
from qcsope.results.events import EventBatch

ROOT = Path(__file__).resolve().parents[2]
THETA = 0.8
#: 理想 P2 上 ry 的 J-gadget 鏈需要高多工度才有可抽樣的成功率（預估 0.32）/ the ry J-gadget chain needs
#: high multiplexing for a samplable success on ideal P2 (predicted 0.32)
M = 1226


@cache
def _p2() -> Device:
    return device_from_mapping(copy.deepcopy(_doc()), preset="ideal", base_dir=P2.parent)


def _ry() -> QuantumCircuit:
    qc = QuantumCircuit(1, 1, name="ry")
    qc.ry(THETA, 0)
    qc.measure(0, 0)
    return qc


def _lab_backend(seed: int = 2) -> tuple[SimulatedLab, RealBackend]:
    lab = SimulatedLab(_p2().realize(1), seed=seed)
    return lab, RealBackend(_p2(), lab.drivers, preset=None, seed=3)


@cache
def _ry_prog() -> MBQCProgram:
    _, rb = _lab_backend()
    prog = rb.compile(_ry(), CompileOptions(multiplexing=M))
    assert isinstance(prog, MBQCProgram)
    return prog


def _p1(counts: dict[str, int]) -> tuple[float, int]:
    n = sum(counts.values())
    return counts.get("1", 0) / n, n


def test_spec_eng_016_lab_runs_mbqc_with_feedforward() -> None:
    prog = _ry_prog()
    assert prog.physical_ir.feedforward  # 這個程式需要 feed-forward / this program needs feed-forward
    _, rb = _lab_backend()
    res = rb.run(prog, 1500).result()
    assert res.manifest["route"] == "fbqc"
    assert res.manifest["tier"] == "lab"
    p, n = _p1(res.counts)
    want = math.sin(THETA / 2) ** 2
    assert n > 150
    assert abs(p - want) < 4 * math.sqrt(want * (1 - want) / n)


def test_spec_eng_016_lab_without_feedforward_rules_is_wrong() -> None:
    prog = _ry_prog()
    lab, rb = _lab_backend()
    pir = dataclasses.replace(prog.physical_ir, layout=prog)
    rb.load(pir)
    lab.drivers.timing.load_feedforward(())  # 規則被清掉：EO 停在基底角 / rules cleared
    rb.start()
    rb.trigger(1500)
    rb.stop()
    p, n = _p1(rb.decode(rb.get_timestamps(), n_clbits=1).counts())
    want = math.sin(THETA / 2) ** 2
    assert n > 150
    assert abs(p - want) > 6 * math.sqrt(want * (1 - want) / n)


def test_spec_eng_016_lab_decode_matches_t1_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    """實驗室只輸出點擊；由點擊與 PIR 解出的位元必須等於 T1 自己用 Pauli frame 算出的位元。
    The lab emits clicks only; bits decoded from the clicks and the PIR must equal the bits T1 itself
    computed with the Pauli frame."""
    seen: list[t1_engine.T1Result] = []
    real_run = t1_engine.T1Engine.run_pattern

    def spy(self: t1_engine.T1Engine, *a: object, **k: object) -> t1_engine.T1Result:
        out = real_run(self, *a, **k)  # type: ignore[arg-type]
        seen.append(out)
        return out

    monkeypatch.setattr(t1_engine.T1Engine, "run_pattern", spy)
    prog = _ry_prog()
    _, rb = _lab_backend(seed=5)
    res = rb.run(prog, 800).result()
    assert len(seen) == 1
    assert res.counts == dict(seen[0].counts)
    # frame 確實參與：輸出位元有 X frame / the frame does take part: the output bit has an X frame
    meas = json.loads(str(prog.physical_ir.metadata["measurements"]))
    out = [m for m in meas if m["clbit"] is not None]
    assert out
    assert any(m["x_signals"] or m["z_signals"] for m in out)
    classes = res.manifest.get("shot_classes")
    assert classes is None or set(classes) <= set(SHOT_CLASSES)


def test_spec_eng_016_lab_runs_postselected_cz() -> None:
    dev = load_device(ROOT / "devices/photonic/p1_postselected_cz.qhdl.yaml", preset="ideal")
    lab = SimulatedLab(dev.realize(1), seed=2)
    rb = RealBackend(dev, lab.drivers, preset=None, seed=3)
    prog = rb.compile(bell())
    assert isinstance(prog, PostselectedProgram)
    res = rb.run(prog, 3000).result()
    assert res.manifest["route"] == "postselected_cz"
    n = sum(res.counts.values())
    assert n > 200
    assert res.counts.get("00", 0) + res.counts.get("11", 0) >= 0.98 * n
    assert abs(res.counts.get("00", 0) / n - 0.5) < 4 * math.sqrt(0.25 / n)


def test_spec_eng_016_real_backend_refuses_logical_programs() -> None:
    _, rb = _lab_backend()
    prog = rb.compile(bell(), CompileOptions(qec=QECOptions(d=3)))
    with pytest.raises(BackendError) as ei:
        rb.run(prog, 10)
    assert ei.value.code == "BACK-E003"


def test_spec_eng_016_lab_feedforward_validation() -> None:
    lab, _ = _lab_backend()
    with pytest.raises(BackendError) as ei:
        lab.drivers.timing.load_feedforward((FFRule(json.dumps({"kind": "lookup"}), "ff.0"),))
    assert ei.value.code == "BACK-E004"
    # 沒有佈線的 FBQC 序列 / an FBQC sequence without its wiring
    prog = _ry_prog()
    lab.drivers.timing.configure_sequence(prog.physical_ir)
    with pytest.raises(BackendError) as ei:
        lab.drivers.timing.trigger(1)
    assert ei.value.code == "BACK-E004"


def _events(rows: list[tuple[int, str, float]], n: int, period: float = 1e-6) -> EventBatch:
    table = tuple(sorted({d for _s, d, _t in rows}))
    return EventBatch(
        np.array([s for s, _d, _t in rows], dtype=np.int64),
        np.array([table.index(d) for _s, d, _t in rows], dtype=np.int32),
        # 點擊在視窗中央 / clicks at the window centre
        np.array([s * period + t + 0.5e-9 for s, _d, t in rows], dtype=float),
        np.zeros(len(rows), dtype=np.int8),
        table,
        n,
        period,
    )


def test_spec_eng_016_decode_frame_xor() -> None:
    meas = [
        # 非輸出的 XY 量測 a：signal 值 = 原始 ⊕ z_const ⊕ fusion 位元 / non-output XY measurement
        {"signal": "a", "basis": "XY", "detectors": ["a0", "a1"], "t_s": 1e-7, "window_s": 1e-9,
         "x_signals": [], "z_signals": ["f0x"], "z_const": 1, "clbit": None},
        # Z 基底輸出：位元 = 原始 ⊕ value(a) / Z-basis output: bit = raw ⊕ value(a)
        {"signal": "b", "basis": "Z", "detectors": ["o0", "o1"], "t_s": 2e-7, "window_s": 1e-9,
         "x_signals": ["a"], "z_signals": [], "z_const": 0, "clbit": 0},
        # X 基底輸出：位元 = 原始 ⊕ z_const ⊕ value(a) / X-basis output
        {"signal": "c", "basis": "X", "detectors": ["c0", "c1"], "t_s": 3e-7, "window_s": 1e-9,
         "x_signals": [], "z_signals": ["a"], "z_const": 1, "clbit": 1},
    ]  # fmt: skip
    rows = [
        # shot 0：a 原始 0、f0x = 0 → value(a) = 1；b 原始 0 → 1；c 原始 0 → 0 ⊕ 1 ⊕ 1 = 0
        (0, "a0", 1e-7), (0, "o0", 2e-7), (0, "c0", 3e-7),
        # shot 1：fusion 位元 1 → value(a) = 0；b 原始 1 → 1；c 原始 1 → 1 ⊕ 1 ⊕ 0 = 0
        (1, FUSION_CHANNEL + "f0x", 0.0), (1, "a0", 1e-7), (1, "o1", 2e-7), (1, "c1", 3e-7),
        # shot 2：a 沒有點擊 → erased（frame 需要它）/ a missing → erased
        (2, "o0", 2e-7), (2, "c0", 3e-7),
        # shot 3：b 兩軌都點擊 → invalid / both rails → invalid
        (3, "a1", 1e-7), (3, "o0", 2e-7), (3, "o1", 2e-7), (3, "c0", 3e-7),
        # shot 4：c 的點擊在視窗外 → erased / c's click outside its window → erased
        (4, "a1", 1e-7), (4, "o0", 2e-7), (4, "c0", 3.5e-7),
    ]  # fmt: skip
    d = decode_events(_events(rows, 5), (), (), {}, 2, measurements=meas)
    assert d.shot_class.tolist() == [0, 0, 2, 3, 2]
    assert d.bits[0].tolist() == [1, 0]
    assert d.bits[1].tolist() == [1, 0]
    assert (d.bits[2:] == -1).all()


def test_spec_eng_019_lab_fbqc_uses_controller_model_not_mocklab_truth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SPEC-ENG-019：未校正的 RealBackend 在 MockLab 上跑 FBQC 時，控制量由編譯時的控制系統模型反解，
    MockLab 的隱藏校正（只在真值裡）不得洩漏 / an uncalibrated RealBackend running FBQC on a MockLab
    inverts controls with its own compile model; the hidden calibration must not leak (spec §12.4)."""
    import qcsope.compiler.modules as modules
    from qcsope.backends.mocklab import MockLab, reveal

    seen: list[tuple[object, object]] = []
    real_init = modules.ModuleInstruments.__init__

    def spy(self: modules.ModuleInstruments, rd: object, known: object = None, **k: object) -> None:
        real_init(self, rd, known=known, **k)  # type: ignore[arg-type]
        seen.append((rd, self.known))

    lab = MockLab(_p2(), seed=4)
    truth = reveal(lab).realized
    assert "<mocklab:hidden>" in truth.calibration_sources
    rb = RealBackend(_p2(), lab.drivers, preset=None, seed=3)
    prog = rb.compile(_ry(), CompileOptions(multiplexing=M))
    assert isinstance(prog, MBQCProgram)
    assert prog.model is not None
    assert "<mocklab:hidden>" not in prog.model.calibration_sources
    monkeypatch.setattr(modules.ModuleInstruments, "__init__", spy)
    rb.run(prog, 50).result()
    lab_side = [known for rd, known in seen if rd is truth]
    assert lab_side  # 實驗室確實以真值建了 instrument / the lab built instruments on the truth
    for _rd, known in seen:
        assert "<mocklab:hidden>" not in known.calibration_sources  # type: ignore[attr-defined]
    assert all(known is prog.model for known in lab_side)


def test_spec_eng_020_lab_fbqc_shot_classes_match_t1_aborts(monkeypatch: pytest.MonkeyPatch) -> None:
    """RealBackend 的 FBQC shot 分類要與 T1 的中止原因一致：多工／生成器失敗 → aborted_herald，
    光子遺失類 → erased（以前全部歸為 erased，因為 PIR 沒有宣告預告通道）。
    RealBackend's FBQC shot classes must match T1's abort reasons: multiplexing/generator failure →
    aborted_herald, photon-loss kinds → erased (previously everything was erased because the PIR
    declared no herald channel)."""
    from qcsope.backends.fbqc import ERASURE_ABORTS, t1_decoded
    from qcsope.compiler.pir import ASSEMBLY_HERALD

    seen: list[t1_engine.T1Result] = []
    real_run = t1_engine.T1Engine.run_pattern

    def spy(self: t1_engine.T1Engine, *a: object, **k: object) -> t1_engine.T1Result:
        out = real_run(self, *a, **k)  # type: ignore[arg-type]
        seen.append(out)
        return out

    lab = SimulatedLab(_p2().realize(1), seed=6)
    rb = RealBackend(_p2(), lab.drivers, preset=None, seed=3)
    # 低多工度：多數 shot 在組裝時被預告中止 / low multiplexing: most shots abort at assembly
    prog = rb.compile(_ry(), CompileOptions(multiplexing=200, min_success_probability=1e-6))
    assert isinstance(prog, MBQCProgram)
    assert prog.physical_ir.heralds == (ASSEMBLY_HERALD,)
    monkeypatch.setattr(t1_engine.T1Engine, "run_pattern", spy)
    res = rb.run(prog, 400).result()
    assert len(seen) == 1
    t1 = seen[0]
    heralded = sum(n for r, n in t1.aborts.items() if r not in ERASURE_ABORTS)
    erased = sum(n for r, n in t1.aborts.items() if r in ERASURE_ABORTS)
    assert heralded > 0
    expect = np.bincount(t1_decoded(t1, 1).shot_class, minlength=len(SHOT_CLASSES))
    got = res.shot_classes
    assert got["aborted_herald"] == heralded == int(expect[1])
    assert got["erased"] == erased == int(expect[2])
    assert got["accepted"] == sum(t1.counts.values())
