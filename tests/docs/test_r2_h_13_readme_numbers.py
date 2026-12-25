"""R2-H-13：README 的 fusion erasure 數字就是程式印出的數字。

R2-H-13: the fusion erasure numbers in the README are the ones the program prints.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from qcsope.hardware import load_device
from qcsope.qec import memory_experiment

ROOT = Path(__file__).resolve().parents[2]


def _percent(text: str, pattern: str) -> float:
    found = re.findall(pattern, text)
    assert len(found) == 1, pattern
    return float(found[0]) / 100


def test_r2_h_13_fusion_erasure_in_the_readme() -> None:
    """README 曾寫 89 %，程式的報告卻是 99.95 %（編碼）與 90 %（單一物理 fusion）。

    The README said 89 % while the report says 99.95 % (encoded) and 90 % (one physical fusion).
    """
    path = ROOT / "devices/photonic/p2_fbqc_small.qhdl.yaml"
    rd = load_device(path, preset="literature_2026").realize(seed=1)
    out = memory_experiment(rd, d=3, rounds=3, shots=5, resource="ring6_encoded22").physical_summary
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    for one, encoded in (
        (r"約有 ([\d.]+) % 被 erase", r"約 ([\d.]+) %（上面印出的 `mean_p_erase`）"),
        (r"is erased about ([\d.]+) % of the time", r"about ([\d.]+) % \(the `mean_p_erase` printed above\)"),
    ):
        # README 寫到 1 % 與 0.01 % / the README gives them to 1 % and to 0.01 %
        assert _percent(text, one) == pytest.approx(out["fusion_p_erase_xx"], abs=5e-3)
        assert _percent(text, encoded) == pytest.approx(out["mean_p_erase"], abs=5.1e-5)
