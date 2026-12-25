"""R2-F-02、H-07、H-15：QEC 頁的資料以同一個晶格與解碼器算出，附警告與 p_L 對 p 曲線。

R2-F-02, H-07, H-15: the QEC page's data use one lattice and decoder throughout, and come with the warnings
and the p_L against p curve.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from fbqc_helpers import p2_device

from qcsope.dashboard.reports import qec_doc
from qcsope.provenance.manifest import ITEM_RECORDS, notable_warnings
from qcsope.qec import MWPMDecoder, memory_experiment

WEB = Path(__file__).resolve().parents[2] / "web"
NEAR = {"bf_d*.fidelity": "L1", "bf_d*.system_efficiency": 0.97}


@pytest.mark.parametrize("resource", ["ring6", "rhg"])
def test_r2_f_02_the_document_describes_one_lattice(resource: str) -> None:
    """以前圖與樣本用 ``resource``，p_L 與曲線卻一律用編碼的 6-ring / the graph and the sample used
    ``resource`` but p_L and the curve always used the encoded 6-ring."""
    rd = p2_device("ideal", overrides=NEAR)
    dec = MWPMDecoder()
    curve: dict[str, Any] = {"curve_distances": (2, 3), "curve_shots": 40}
    doc = qec_doc(rd, 2, 2, 40, 1, resource=resource, decoder=dec, curve_devices=[("a", rd)], **curve)
    want = memory_experiment(rd, 2, 2, 40, dec, seed=1, resource=resource)  # type: ignore[arg-type]
    assert doc["result"]["resource"] == resource
    assert doc["result"]["p_logical"] == want.p_logical.to_json()
    assert {p["d"] for p in doc["curve"]} == {2, 3}
    for p in doc["curve"]:
        c = memory_experiment(rd, p["d"], p["d"], 40, dec, seed=1, resource=resource)  # type: ignore[arg-type]
        assert p["p_logical"] == c.p_logical.to_json()
        assert p["p"] == c.p_unencoded_per_round


def test_r2_h_15_curve_fractions_move_the_device_towards_ideal() -> None:
    rd = p2_device("ideal", overrides=NEAR)
    doc = qec_doc(rd, 2, 2, 20, curve_fractions=(0.0, 1.0), curve_distances=(2, 3), curve_shots=20)
    assert [(p["label"], p["d"]) for p in doc["curve"]] == [
        ("x = 0", 2),
        ("x = 0", 3),
        ("x = 1", 2),
        ("x = 1", 3),
    ]
    p = [c["p"] for c in doc["curve"]]
    assert p[0] == pytest.approx(p[1])  # 未編碼的錯誤率與碼距無關 / the unencoded rate does not depend on d
    assert p[2] < p[0]


def test_r2_h_07_notable_warnings_skip_the_records() -> None:
    lines = ["QEC-W001: x", "[verify] y", "[calibration] z", "[override] o", "[CRITICAL] c", "QHDL-W004: w"]
    assert notable_warnings({"warnings": lines}) == ("QEC-W001: x", "[CRITICAL] c", "QHDL-W004: w")
    assert notable_warnings({}) == ()


def test_r2_h_07_the_pages_show_the_same_warnings() -> None:
    """網頁與 CLI 用相同的規則；[CRITICAL] 由橫幅顯示 / the pages use the CLI's rule; the banner shows
    [CRITICAL] ones."""
    core = (WEB / "core.js").read_text(encoding="utf-8")
    m = re.search(r"/\^\\\[\(([\w|]+)\)\\\]/\.test\(w\)", core)
    assert m
    assert {f"[{k}]" for k in m[1].split("|")} == {*ITEM_RECORDS, "[CRITICAL]"}
    html = (WEB / "index.html").read_text(encoding="utf-8")
    for page, src in (("results", "app.js"), ("qec", "pages2.js")):
        assert f'id="{page}-warnings"' in html
        assert f'showWarnings("#{page}-warnings"' in (WEB / src).read_text(encoding="utf-8")
