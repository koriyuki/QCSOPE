"""``qcsope run`` 與 ``qcsope resume`` 的 bundle 含儀表板各頁需要的資料（bug.md UI-08）。

The bundles of ``qcsope run`` and ``qcsope resume`` hold what the dashboard pages need (bug.md UI-08).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fbqc_helpers import bell, p2_backend

from qcsope.backends.longrun import run_resumable
from qcsope.cli import main
from qcsope.compiler.compile import CompileOptions
from qcsope.dashboard import RunStore
from qcsope.experiment.presets import device_path

BELL = """from qcsope import QuantumCircuit
circuit = QuantumCircuit(2, 2, name="bell")
circuit.h(0)
circuit.cx(0, 1)
circuit.measure(0, 0)
circuit.measure(1, 1)
"""


def _check_pages(store: RunStore, run: str) -> None:
    ir = store.document(run, "ir")
    assert ir["pattern"]["nodes"] == 2
    assert "<svg" in ir["pattern_svg"]
    assert store.document(run, "results")["ideal"] == pytest.approx({"00": 0.5, "11": 0.5})
    assert store.document(run, "results")["tvd"]["value"] < 0.3
    rates = store.document(run, "failure_rates")
    assert rates["multiplexing"] == 64
    assert rates["fusion"]


def test_bug_ui_08_run_bundles_fill_every_page(tmp_path: Path) -> None:
    circuit = tmp_path / "bell.py"
    circuit.write_text(BELL, encoding="utf-8")
    p2 = ["--device", str(device_path("p2_fbqc_small")), "--preset", "ideal"]
    runs = tmp_path / "runs"
    args = ["run", str(circuit), *p2, "--shots", "200", "--multiplexing", "64", "--out", str(runs / "fbqc")]
    assert main(args) == 0
    _check_pages(RunStore(runs), "fbqc")
    # T0：沒有圖樣與失敗率，但有理想分布 / T0 has no pattern and no failure rates, but an ideal distribution
    p1 = ["--device", str(device_path("p1_postselected_cz")), "--preset", "ideal"]
    assert main(["run", str(circuit), *p1, "--shots", "50", "--out", str(runs / "t0")]) == 0
    assert RunStore(runs).document("t0", "results")["ideal"] == pytest.approx({"00": 0.5, "11": 0.5})


def test_bug_ui_08_resumed_bundles_fill_every_page(tmp_path: Path) -> None:
    bundle = tmp_path / "resumed"
    opts = CompileOptions(multiplexing=64)
    part = run_resumable(
        p2_backend("ideal"), bell(), 200, bundle, options=opts, chunk_shots=50, stop_after_chunks=2
    )
    assert part is None
    assert main(["resume", str(bundle)]) == 0
    _check_pages(RunStore(tmp_path), "resumed")
