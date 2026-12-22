"""SPEC-API-003（spec §20.2）：儀表板 QEC 頁的 union-find 叢集成長動畫資料。

The data of the QEC page's union-find cluster-growth animation: one frame per growth round, frame 0
the erasures, the frame count matching the decoder's ``growth_steps``, clusters only ever growing.
"""

from __future__ import annotations

import itertools

import numpy as np

from qcsope.qec import UnionFindDecoder
from qcsope.qec.decoders import union_find_growth
from qcsope.qec.lattice import build_fbqc_lattice
from qcsope.rng import make_generator


def test_spec_api_003_uf_growth_frames_follow_the_decoder() -> None:
    lat = build_fbqc_lattice(3, 3, "ring6")
    g = lat.primal
    rng = make_generator(7)
    dec = UnionFindDecoder()
    checked = 0
    for _ in range(40):
        er = rng.random(g.n_edges) < 0.05
        fl = (rng.random(g.n_edges) < 0.05) & ~er
        syn = g.syndrome(fl[None, :])[0]
        if not syn.any():
            continue
        frames = union_find_growth(g, syn, er)
        dec.decode(g, syn, er)
        assert len(frames) - 1 == dec.last_stats.growth_steps
        assert frames[0]["full"] == np.flatnonzero(er).tolist()
        assert frames[0]["half"] == []
        for a, b in itertools.pairwise(frames):
            # 叢集只會長大：長滿的邊保留，半邊要嘛保留要嘛長滿 / clusters only grow
            assert set(a["full"]) <= set(b["full"])
            assert set(a["half"]) <= set(b["half"]) | set(b["full"])
            assert b != a  # 每輪都有邊在長 / every round grows some edge
        checked += 1
    assert checked >= 10


def test_spec_api_003_qec_doc_sample_has_growth() -> None:
    from fbqc_helpers import p2_device

    from qcsope.dashboard.reports import qec_doc

    doc = qec_doc(p2_device("literature_2026"), shots=60, seed=1)
    s = doc["sample"]
    assert s is not None
    assert len(s["growth"]) >= 1
    assert s["growth"][0]["full"] == s["erased"]
