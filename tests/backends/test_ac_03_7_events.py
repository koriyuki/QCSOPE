"""AC-03.7 與 §13：事件串流含時間標記；暗計數頻率 = R_dc × 視窗（5σ）；解碼不讀 true_cause。

AC-03.7 and §13: the event stream carries timestamps; the dark-count frequency equals R_dc × window
(5σ); decoding never reads ``true_cause``.
"""

from __future__ import annotations

import ast
import math
from pathlib import Path

import numpy as np
import pytest
from cp3_helpers import ROOT, backend, five_sigma, h_circuit

from qcsope.backends import ExecutionSettings
from qcsope.results import CAUSE_DARK, CAUSE_MULTI, CAUSE_PHOTON, EventBatch, Result, decode_events

pytestmark = pytest.mark.platform_p1

DARK_RATE = 2.0e6  # Hz：放大以便統計 / enlarged for statistics


def _dark_backend() -> object:
    ov = {
        "det_r0.design.dark_count_rate": {"value": DARK_RATE, "unit": "Hz"},
        "det_r1.design.dark_count_rate": {"value": DARK_RATE, "unit": "Hz"},
    }
    return backend("p1", seed=3, overrides=ov)


def test_ac_03_7_dark_count_frequency_equals_rate_times_window() -> None:
    """光源關閉（β = 0）時，每個 shot 每個探測器的暗計數機率 = 1 − exp(−R w) ≈ R w（5σ），
    且時間均勻分布於視窗內 / with the source off, dark counts per shot = 1 − exp(−R w) within 5σ."""
    b = _dark_backend()
    prog = b.compile(h_circuit())  # type: ignore[attr-defined]
    shots = 100_000
    off = ExecutionSettings(overrides={"qd0": {"beta_factor": 0.0}})
    res = b.run(prog, shots=shots, seed=8, settings=off).result()  # type: ignore[attr-defined]
    ev = res.events
    assert ev is not None
    windows = prog.physical_ir.windows()
    for j, det in enumerate(ev.detector_table):
        start, width = windows[det]
        p = 1.0 - math.exp(-DARK_RATE * width)
        assert p == pytest.approx(DARK_RATE * width, rel=2e-3)
        sel = ev.detector == j
        assert np.all(ev.true_cause[sel] == CAUSE_DARK)
        assert abs(int(sel.sum()) / shots - p) <= five_sigma(p, shots)
        t_rel = ev.t_click_s[sel] - ev.shot[sel] * ev.slot_s
        assert np.all((t_rel >= start) & (t_rel <= start + width))
        # 均勻分布：平均在視窗中心（5σ，σ = w/√12/√n）/ uniform in the window
        assert abs(float(t_rel.mean()) - (start + width / 2)) <= 5 * width / math.sqrt(12 * sel.sum())


def test_ac_03_7_photon_timestamps_follow_arrival_and_jitter() -> None:
    b = backend("p1", seed=3)
    prog = b.compile(h_circuit())
    res = b.run(prog, shots=20_000, seed=4).result()
    ev = res.events
    assert ev is not None
    phys = b.physics(prog)
    for j, det in enumerate(ev.detector_table):
        sel = (ev.detector == j) & (ev.true_cause == CAUSE_PHOTON)
        t_rel = ev.t_click_s[sel] - ev.shot[sel] * ev.slot_s
        sigma = phys.responses[det].jitter_sigma_s
        n = int(sel.sum())
        assert n > 1000
        assert abs(float(t_rel.mean()) - phys.arrival_s[det]) <= 5 * sigma / math.sqrt(n)
        assert float(t_rel.std()) == pytest.approx(sigma, rel=5 * math.sqrt(2 / n) + 1e-3)
        assert np.all(np.diff(ev.shot) >= 0)  # 依 shot 排序 / sorted by shot
    assert res.manifest["shot_period_s"] >= prog.physical_ir.slot_s


def test_ac_03_7_multiphoton_events_are_labelled() -> None:
    """強烈再激發使多光子事件出現且被標為 CAUSE_MULTI（真實機器看不到這個標籤）。"""
    b = backend("p1", seed=3)
    s = ExecutionSettings(overrides={"qd0": {"reexcitation_coefficient": 10.0}})
    res = b.run(h_circuit(), shots=20_000, seed=1, settings=s).result()
    assert res.events is not None
    assert int(np.sum(res.events.true_cause == CAUSE_MULTI)) > 0
    assert res.shot_classes["invalid"] > 0


def test_ac_03_7_decode_never_reads_true_cause() -> None:
    """AST：``qcsope.results.decode`` 不引用 true_cause（名稱、屬性或字串）/ decode never touches it."""
    tree = ast.parse((ROOT / "qcsope/results/decode.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            assert node.attr != "true_cause"
        if isinstance(node, ast.Name):
            assert node.id != "true_cause"
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert "true_cause" not in node.value


def test_ac_03_7_decode_ignores_clicks_outside_windows() -> None:
    windows = {"a": (1e-9, 1e-9), "b": (1e-9, 1e-9)}
    ev = EventBatch(
        np.array([0, 1, 2, 2], dtype=np.int64),
        np.array([0, 1, 0, 1], dtype=np.int32),
        np.array([1.5e-9, 10e-9 + 0.2e-9, 20e-9 + 1.2e-9, 20e-9 + 1.8e-9]),
        np.zeros(4, dtype=np.int8),
        ("a", "b"),
        4,
        10e-9,
    )
    dec = decode_events(ev, [(0, ("a", "b"))], (), windows, 1)
    # shot 0：a → 0；shot 1：b 在視窗外 → erased；shot 2：兩者 → invalid；shot 3：無 → erased
    assert dec.shot_class.tolist() == [0, 2, 3, 2]
    assert dec.bits[:, 0].tolist() == [0, -1, -1, -1]
    # 打亂 true_cause 不影響解碼 / scrambling true_cause does not change decoding
    ev2 = EventBatch(
        ev.shot, ev.detector, ev.t_click_s, np.full(4, 3, dtype=np.int8), ev.detector_table, 4, 10e-9
    )
    assert decode_events(ev2, [(0, ("a", "b"))], (), windows, 1).shot_class.tolist() == [0, 2, 3, 2]


def test_ac_03_7_events_and_result_round_trip(tmp_path: Path) -> None:
    b = backend("p1", seed=3)
    res = b.run(h_circuit(), shots=2000, seed=6).result()
    assert res.events is not None
    p = res.events.save(tmp_path / "ev.npz")
    again = EventBatch.load(p)
    for name in ("shot", "detector", "t_click_s", "true_cause"):
        assert np.array_equal(getattr(again, name), getattr(res.events, name))
    assert again.detector_table == res.events.detector_table
    bundle = res.save(tmp_path / "run")
    loaded = Result.load(bundle)
    assert loaded.counts == res.counts
    assert loaded.shot_classes == res.shot_classes
    assert loaded.manifest["tier"] == "T0"
    assert loaded.manifest["twin_level"] == res.manifest["twin_level"]
    assert loaded.physical_ir_json == res.physical_ir_json


def test_ac_03_7_same_seed_is_bit_identical() -> None:
    b = backend("p1", seed=3)
    r1 = b.run(h_circuit(), shots=3000, seed=12).result()
    r2 = backend("p1", seed=3).run(h_circuit(), shots=3000, seed=12).result()
    assert r1.events is not None
    assert r2.events is not None
    assert np.array_equal(r1.events.t_click_s, r2.events.t_click_s)
    assert r1.counts == r2.counts
    r3 = b.run(h_circuit(), shots=3000, seed=13).result()
    assert r3.counts != r1.counts
