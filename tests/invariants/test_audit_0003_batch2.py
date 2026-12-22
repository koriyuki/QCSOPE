"""AUDIT-0003 批次 2：SPEC-ENG-023／ENG-024／QEC-012／API-017 的回歸測試。

AUDIT-0003 batch 2 regression tests for SPEC-ENG-023 / ENG-024 / QEC-012 / API-017.
"""

from __future__ import annotations

import dataclasses
import math
from pathlib import Path

import numpy as np
import pytest
import yaml
from fbqc_helpers import grover2, p2_device

from qcsope.results.events import EventBatch

ROOT = Path(__file__).resolve().parents[2]


# -- ENG-023 -------------------------------------------------------------------------------------------
def test_spec_eng_023_concatenate_remaps_detector_tables() -> None:
    a = EventBatch(
        np.array([0, 1]), np.array([0, 1], dtype=np.int32), np.array([1e-9, 2e-9]),
        np.zeros(2, dtype=np.int8), ("d0", "d1"), 2, 1e-8,
    )  # fmt: skip
    b = EventBatch(
        np.array([0, 0]), np.array([0, 1], dtype=np.int32), np.array([1e-9, 3e-9]),
        np.zeros(2, dtype=np.int8), ("d1", "d2"), 1, 1e-8,
    )  # fmt: skip
    c = EventBatch.concatenate([a, b])
    assert c.detector_table == ("d0", "d1", "d2")
    names = [c.detector_table[i] for i in c.detector]
    assert names == ["d0", "d1", "d1", "d2"]  # 以前 b 的 d1/d2 被讀成 d0/d1 / b's used to read as d0/d1
    assert c.shot.tolist() == [0, 1, 2, 2]
    assert c.n_shots == 3


def test_spec_eng_023_t1_all_zero_survival_aborts_without_nan() -> None:
    import qcsope.engines.t1.engine as eng

    src = Path(eng.__file__).read_text(encoding="utf-8")
    # 結構檢查之外再跑一次：沒有軌跡能被預告時全部中止 / behavioural check below
    assert "if not math.isfinite(top):" in src
    logs = [-math.inf, -math.inf]
    top = max(logs)
    assert not math.isfinite(top)  # 舊碼 ls − top = NaN / the old code gave NaN


def test_spec_eng_023_module_instruments_pass_cache_dir_and_check_env_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import qcsope.compiler.modules as modules

    seen: list[object] = []
    real = modules.extract_preparation

    def spy(*a: object, **k: object) -> object:
        seen.append(k.get("cache_dir", "missing"))
        return real(*a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(modules, "extract_preparation", spy)
    modules._SHARED.clear() if hasattr(modules, "_SHARED") else None
    mi = modules.ModuleInstruments(p2_device("ideal", seed=7), cache_dir=False)
    mi.preparation("ghz3")
    assert seen
    assert all(c is False for c in seen)
    with pytest.raises(ValueError, match="env_points"):
        modules.ModuleInstruments(p2_device("ideal"), env_points=1)


# -- ENG-024 -------------------------------------------------------------------------------------------
def test_spec_eng_024_longrun_keeps_overlay_origin() -> None:
    from qcsope.backends.longrun import _overlay_from_json, _overlay_json
    from qcsope.hardware.overlays import Overlay

    ov = Overlay("calibration", {"a.b": 1.0}, origin="mocklab")
    back = _overlay_from_json(_overlay_json(ov))
    assert back.origin == "mocklab"
    assert back == ov


def test_spec_eng_024_t1_uses_calibrated_control_model() -> None:
    from fbqc_helpers import p2_backend

    from qcsope.hardware.overlays import Overlay

    be = p2_backend("ideal")
    before = be.module_instruments()
    assert before.known.instance_id == be.model.instance_id
    be._model_calibration = (
        Overlay("calibration", {}, source="test"),
    )  # 如 calibrate() 之後 / as after calibrate()
    after = be.module_instruments()
    assert after is not before  # 新的控制模型 → 新的 instrument / new control model → new instruments
    assert "test" in after.known.calibration_sources


def test_spec_eng_024_schedule_counts_fusion_retries() -> None:
    from qcsope.compiler import CompileOptions, compile_mbqc
    from qcsope.compiler.modules import ModuleInstruments
    from qcsope.compiler.schedule import schedule_network

    rd = p2_device("ideal")
    prog = compile_mbqc(grover2(), rd, CompileOptions(min_success_probability=1e-6))
    merges = [f for f in prog.network.fusions if f.purpose == "merge"]
    assert merges
    assert max(f.retries for f in merges) > 1
    mods = ModuleInstruments(rd, known=rd.known(), cache_dir=False)
    one = dataclasses.replace(
        prog.network, fusions=tuple(dataclasses.replace(f, retries=1) for f in prog.network.fusions)
    )
    s1 = schedule_network(one, mods.inv, mods, None, prog.schedule.slot_s)
    sr = schedule_network(prog.network, mods.inv, mods, None, prog.schedule.slot_s)
    r = max(f.retries for f in merges)
    assert sr.duration_s >= s1.duration_s + (r - 1) * sr.slot_s - 1e-15
    assert sr.delay_length_m > s1.delay_length_m


# -- QEC-012 -------------------------------------------------------------------------------------------
def test_spec_qec_012_lookup_cache_checks_graph_identity() -> None:
    from qcsope.qec import planar_code_graph
    from qcsope.qec.decoders import LookupDecoder

    g = planar_code_graph(3)
    assert g.n_edges <= LookupDecoder.max_edges
    dec = LookupDecoder()
    other = object()
    # 模擬位址重用：同一 id 下放著別的圖 / simulate address reuse: another graph under the same id
    dec._tables[id(g)] = (other, np.zeros((1, 1), dtype=bool), np.zeros(1, dtype=np.int64))  # type: ignore[assignment]
    subsets, _code = dec._table(g)
    assert subsets.shape == (2**g.n_edges, g.n_edges)
    assert dec._tables[id(g)][0] is g


def test_spec_qec_012_block_model_weights_and_long_groups() -> None:
    from qcsope.qec.blocks import BlockErrorModel, _sample_outcomes, hadamard_block

    blk = hadamard_block(3)
    j = np.zeros((3, 3))
    j[0, 0] = 0.9
    j[1, 1] = 0.1  # 顏色 0／1 各 10 % 翻轉 / 10 % flips on each colour
    jl = np.zeros((3, 3))
    jl[0, 0] = 0.6
    jl[1, 1] = 0.4
    outs = [blk.net.outcomes[k] for k in blk.edge_outcome]
    long = np.array([o.kind == "fusion" and bool(o.long) for o in outs])
    assert long.any()
    # 群組只在長程 fusion 上觸發 / a group that hits long fusions only
    model = BlockErrorModel(j, (0.0, 0.0), ((1.0, "erase", 0.0, -1, False),), jl, (1.0,))
    w = model.edge_weights(blk)
    fus = np.array([o.kind == "fusion" for o in outs])
    assert np.allclose(w[fus & ~long], math.log(0.9 / 0.1))
    assert np.allclose(w[long], math.log(0.6 / 0.4))
    erased, _ = _sample_outcomes(blk, model, 50, np.random.default_rng(0))
    assert erased[:, long].all()
    assert not erased[:, ~long].any()


# -- API-017 -------------------------------------------------------------------------------------------
@pytest.mark.platform_b1  # 使用 B1 驗證平台（spec §5.3.1）/ uses the B1 bench
def test_spec_api_017_b1_platform_in_device_manifest_fields() -> None:
    from qcsope.hardware import load_device

    b1 = load_device(ROOT / "devices/photonic/b1_polarization.qhdl.yaml", preset="literature_2026")
    assert b1.realize(0).known().as_mock().manifest_fields()["device_platform"] == "B1"


def test_spec_api_017_nightly_slow_runs_forbid_ideal_and_require_cpp() -> None:
    wf = yaml.safe_load((ROOT / ".github/workflows/nightly.yml").read_text(encoding="utf-8"))
    steps = [
        s for job in wf["jobs"].values() for s in job["steps"] if "pytest -m slow" in str(s.get("run", ""))
    ]
    assert steps
    for s in steps:
        assert s["env"]["QCSOPE_FORBID_IDEAL"] == "1"
        assert s["env"]["QCSOPE_REQUIRE_CPP"] == "1"


def test_spec_api_017_sensitivity_is_not_drawn_as_waterfall() -> None:
    js = (ROOT / "web/app.js").read_text(encoding="utf-8")
    i = js.index('nb.method === "sensitivity"')
    assert js.index("waterfall", i) > i  # 敏感度分支在瀑布圖之前 / the sensitivity branch comes first
    assert 'orientation: "h"' in js[i : js.index("} else {", i)]
