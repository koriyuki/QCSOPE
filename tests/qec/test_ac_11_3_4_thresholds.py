"""AC-11.3 / AC-11.4：純 erasure 閾值（C15、C14）/ pure-erasure thresholds.

* C15：2D 平面表面碼的 erasure 閾值 = 正方晶格鍵滲流 0.5 ± 0.02（Stace, Barrett & Doherty,
  PRL 102, 200501 (2009)）。
* C14：6-ring fusion 網路的邊際 erasure 閾值 11.98 % ± 1.5 %（Bartolucci et al., Nat. Commun. 14,
  912 (2023)）；我們的 FCC syndrome 圖 + union-find（純 erasure 時為最大似然）/ our FCC graph with UF.

閾值 = 最小與最大尺寸 p_L 曲線的交點；被抹除的邊以 1/2 機率翻轉 / crossing of the smallest and
largest size; erased edges flip with probability 1/2.
"""

from __future__ import annotations

import numpy as np

from qcsope.calibration.literature import load_literature
from qcsope.qec import erasure_only_threshold, planar_code_graph, ring6_graph
from qcsope.qec.graph import cubic_graph

LIT = load_literature()


def _ref(paper: str, key: str) -> tuple[float, float]:
    d = LIT[paper].data[key]
    assert d.verified
    return d.value, float(d.tolerance)  # type: ignore[arg-type]


def test_ac_11_3_planar_erasure_threshold() -> None:
    value, tol = _ref("Stace2009", "C15")
    thr, curves = erasure_only_threshold(planar_code_graph, (6, 12), np.linspace(0.44, 0.56, 7), 1500, seed=3)
    assert thr is not None
    assert abs(thr.value - value) <= tol, thr
    # 遠低於閾值時較大的碼較好、遠高於時較差 / ordering on both sides
    assert curves[12][0].value < curves[6][0].value
    assert curves[12][-1].value > curves[6][-1].value


def test_ac_11_4_ring6_erasure_threshold() -> None:
    value, tol = _ref("Bartolucci2023", "C14")
    thr, curves = erasure_only_threshold(ring6_graph, (4, 8), np.linspace(0.095, 0.145, 6), 700, seed=4)
    assert thr is not None
    assert abs(thr.value - value) <= tol, thr
    assert curves[8][0].value < curves[4][0].value
    assert curves[8][-1].value > curves[4][-1].value


def test_ac_11_4_rhg_reference_threshold() -> None:
    """RHG（簡單立方）erasure 閾值 ≈ 0.249（簡單立方鍵滲流）——FCC 對照組 / simple-cubic sanity check."""
    thr, _ = erasure_only_threshold(cubic_graph, (4, 6), np.linspace(0.21, 0.29, 5), 500, seed=5)
    assert thr is not None
    assert abs(thr.value - 0.249) < 0.02, thr
