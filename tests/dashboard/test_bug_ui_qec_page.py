"""UI-05、UI-13：QEC 頁的資料——解碼延遲與模擬所用的相同；程式庫寫出的 T2 bundle 也有 QEC 頁。

UI-05, UI-13: data of the QEC page: the decode latency is the one the simulation used, and T2 bundles
written by the library have a QEC page too.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from fbqc_helpers import bell, p2_backend

from qcsope.backends import VirtualBackend
from qcsope.compiler import QECOptions
from qcsope.dashboard import RunStore
from qcsope.dashboard.reports import qec_doc
from qcsope.qec import MWPMDecoder, UnionFindDecoder
from qcsope.qec.decoders import Decoder


@pytest.mark.parametrize("decoder", [UnionFindDecoder(), MWPMDecoder()], ids=["uf", "mwpm"])
def test_bug_ui_05_page_latency_is_the_engine_latency(decoder: Decoder) -> None:
    """以前一律用 union-find 的時序，且把整個區塊的工作量當成一層的 / the page used to apply the
    union-find timing to every decoder and to take the work of the whole block for one layer."""
    doc = qec_doc(p2_backend("ideal").realized, 3, 3, 300, 1, decoder=decoder)
    lat = np.array(doc["latency_s"])
    assert lat.shape == (300, 3)  # [shot][層 layer]
    engine = doc["result"]["decoder_latency"]
    # shot 之間獨立；同一 shot 的各層經佇列相關 / shots are independent, layers of one shot are not
    se = lat.mean(axis=1).std(ddof=1) / np.sqrt(len(lat))
    assert abs(lat.mean() - engine["t_decode_mean_s"]) < 5 * np.sqrt(2) * se
    assert lat.mean() == pytest.approx(engine["t_decode_mean_s"], rel=0.25)


def test_bug_ui_05_detail_shots_only_limit_the_histogram() -> None:
    rd = p2_backend("ideal").realized
    few, full = (qec_doc(rd, 3, 3, 100, 1, detail_shots=n) for n in (20, None))
    assert np.array(few["latency_s"]).shape == (20, 3)
    assert np.array(full["latency_s"]).shape == (100, 3)
    assert few["result"]["p_logical"] == full["result"]["p_logical"]


def test_bug_ui_13_library_t2_bundles_have_a_qec_document(tmp_path: Path) -> None:
    dev = p2_backend("ideal").device
    qec = QECOptions(d=3, shots=60, run_dir=str(tmp_path))
    VirtualBackend(dev, tier="T3", seed=1, qec=qec).run(bell(), 50).result()
    store = RunStore(tmp_path)
    runs = store.list_runs()
    assert runs
    seen = set()
    for r in runs:
        assert "qec" in r["has"], r
        doc = store.document(r["id"], "qec")
        assert doc["d"] == store.document(r["id"], "manifest")["d"]
        p = doc["result"]["p_logical"]
        assert 0.0 <= p["low"] <= p["value"] <= p["high"] <= 1.0
        assert p["high"] > 0.0  # 零失敗也有上限 / an upper limit even without a failure
        assert doc["graph"] is None
        assert doc["latency_s"] == []
        seen.add(str(doc["experiment"]).split(":")[0])
        assert doc["experiment"] in r["name"]  # 清單上看得出是什麼 / the list says what it is
    assert "fbqc_memory" in seen
    assert len(seen) == 2  # 記憶實驗與邏輯區塊 / memory experiments and logical blocks
