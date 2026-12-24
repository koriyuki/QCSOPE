"""ENG-01/03/06/07/12：分塊執行、續跑與檢查點 / chunked runs, resuming and checkpoints (bug.md)."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any

import pytest
from fbqc_helpers import P2, _doc, bell, device_from_mapping, p2_backend, ry_wires

from qcsope.backends import VirtualBackend, resume, run_resumable
from qcsope.backends.longrun import _safe_name, merge_t1_results, t1_from_json, t1_to_json
from qcsope.compiler import CompileOptions
from qcsope.engines.t1 import T1Result
from qcsope.errors import BackendError
from qcsope.frontend import QuantumCircuit
from qcsope.results import Result

OPTS = CompileOptions(multiplexing=64)


def _part(
    counts: dict[str, int], shots: int, log_pre: float, weights: dict[str, float] | None = None
) -> T1Result:
    sq = None if weights is None else {k: v * v for k, v in weights.items()}
    return T1Result(
        counts, shots, {}, 1, (), math.exp(log_pre), weights, sum((sq or {}).values()), sq, log_pre
    )


# ------------------------------------------------------------------------------------------ ENG-01
@pytest.mark.parametrize("weighted", [False, True])
def test_bug_eng_01_merging_rescales_to_the_common_survival(weighted: bool) -> None:
    """接受率 = Σ s_c·n_c / Σ shots，與區塊怎麼切無關 / the accepted fraction is Σ s_c·n_c / Σ shots."""
    a = _part({"0": 4}, 10, math.log(0.2), {"0": 4.0} if weighted else None)
    b = _part({"1": 5}, 10, math.log(0.1), {"1": 5.0} if weighted else None)
    dead = _part({}, 10, -math.inf, {} if weighted else None)
    m = merge_t1_results([a, b, dead])
    assert m.shots == 30
    assert m.counts == {"0": 4, "1": 5}
    assert m.accepted_fraction == pytest.approx((0.2 * 4 + 0.1 * 5) / 30)
    assert m.probabilities()["0"] == pytest.approx(0.8 / 1.3)
    assert merge_t1_results([dead, dead]).accepted_fraction == 0.0
    back = t1_from_json(json.loads(json.dumps(t1_to_json(dead), allow_nan=False)))
    assert back.log_presurvival == -math.inf


def test_bug_eng_01_equal_survival_stays_unweighted() -> None:
    a, b = _part({"0": 4}, 10, math.log(0.2)), _part({"1": 5}, 10, math.log(0.2))
    m = merge_t1_results([a, b])
    assert m.weights is None
    assert m.presurvival == a.presurvival


@pytest.mark.parametrize("kind", ["blinking", "pump_drift"])
def test_bug_eng_01_more_than_one_chunk_with_a_varying_source(kind: str) -> None:
    doc: dict[str, Any] = copy.deepcopy(_doc())
    if kind == "pump_drift":
        doc["environment"]["pump_drift"] = {"std": 0.1, "correlation_time": {"value": 1, "unit": "us"}}
    else:
        rates = {"on_rate": {"value": 1e6, "unit": "Hz"}, "off_rate": {"value": 1e5, "unit": "Hz"}}
        for c in doc["components"]:
            if c["type"] == "qd_single_photon_source":
                c["design"]["blinking"] = rates
    v = VirtualBackend(
        device_from_mapping(doc, preset="literature_2026", base_dir=P2.parent), tier="T1", seed=1
    )
    res = v.run(v.compile(bell(), OPTS), 130, seed=1).result()
    assert sum(res.counts.values()) > 0
    assert 0 < res.accepted_fraction < 1e-3


# ------------------------------------------------------------------------------------------ ENG-03
@pytest.mark.parametrize("kind", ["injected", "sampled"])
def test_bug_eng_03_resume_restores_the_instance(kind: str, tmp_path: Path) -> None:
    v = p2_backend("literature_2026", seed=1, sampling="fusions")
    ex = v.experiment()
    for cid, comp in v.device.components.items():
        if comp.type == "snspd" and cid.startswith("m"):
            ex.inject(cid, "dark_count", 3e8, mode="set")
    b = v.with_realized(ex.realized()) if kind == "injected" else v._instance(7)
    kw: dict[str, Any] = {"seed": 3, "options": OPTS, "chunk_shots": 5}
    full = run_resumable(b, ry_wires(1, 0.3), 15, tmp_path / "full", **kw)
    cut = run_resumable(b, ry_wires(1, 0.3), 15, tmp_path / "cut", stop_after_chunks=1, **kw)
    assert cut is None
    res = resume(tmp_path / "cut")
    assert full is not None
    assert res is not None
    assert res.counts == full.counts
    for name in ("realized_hash", "accepted_fraction"):
        assert res.manifest[name] == full.manifest[name]


# ------------------------------------------------------------------------------------------ ENG-06
@pytest.mark.parametrize("name", ["a/b", "../../esc", "t: x?", "", "..", "中文", "x" * 300, 'C:\\con|<>*"'])
def test_bug_eng_06_checkpoint_folder_names_are_safe(name: str) -> None:
    safe = _safe_name(name)
    assert 0 < len(safe) <= 40
    assert all(c.isascii() and (c.isalnum() or c in "._-") for c in safe)
    assert not safe.startswith(".")


def test_bug_eng_06_checkpoint_stays_inside_the_runs_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QCSOPE_RUNS_DIR", str(tmp_path / "runs"))
    v = p2_backend("ideal", seed=1)
    v.checkpoint_every_s = 0.0
    qc = QuantumCircuit(1, 1, name="../../esc").h(0).measure(0, 0)
    v.run(v.compile(qc, OPTS), 4, seed=1).result()
    assert [p.name for p in tmp_path.iterdir()] == ["runs"]
    assert len(list((tmp_path / "runs").iterdir())) == 1


# ------------------------------------------------------------------------------------- ENG-07 / 12
def test_bug_eng_07_an_existing_run_is_not_overwritten(tmp_path: Path) -> None:
    v = p2_backend("ideal", seed=1)
    kw: dict[str, Any] = {"seed": 2, "options": OPTS, "chunk_shots": 4}
    assert run_resumable(v, bell(), 12, tmp_path / "b", stop_after_chunks=1, **kw) is None
    before = (tmp_path / "b" / "progress.json").read_text("utf-8")
    with pytest.raises(BackendError, match="resume") as ei:
        run_resumable(v, bell(), 12, tmp_path / "b", **kw)
    assert ei.value.code == "BACK-E003"
    assert (tmp_path / "b" / "progress.json").read_text("utf-8") == before
    Result.from_probabilities({"0": 1.0}).save(tmp_path / "saved")
    with pytest.raises(BackendError) as ei:
        run_resumable(v, bell(), 12, tmp_path / "saved", **kw)
    assert ei.value.code == "BACK-E003"


def test_bug_eng_12_damaged_checkpoints_are_back_e003(tmp_path: Path) -> None:
    v = p2_backend("ideal", seed=1)
    d = tmp_path / "b"
    run_resumable(v, bell(), 12, d, seed=2, options=OPTS, chunk_shots=4, stop_after_chunks=1)
    good = {n: (d / n).read_text("utf-8") for n in ("job.json", "progress.json")}

    def check(name: str, text: str | None) -> None:
        if text is None:
            (d / name).unlink()
        else:
            (d / name).write_text(text, "utf-8")
        with pytest.raises(BackendError) as ei:
            resume(d)
        assert ei.value.code == "BACK-E003"
        (d / name).write_text(good[name], "utf-8")

    for name, text in good.items():
        check(name, text[: len(text) // 2])
        check(name, None)
        check(name, "[]")
    prog = json.loads(good["progress.json"])
    check("progress.json", json.dumps({k: v for k, v in prog.items() if k != "parts"}))
    check("progress.json", json.dumps({**prog, "parts": [{}]}))
    check("progress.json", json.dumps({**prog, "parts": [{**prog["parts"][0], "shots": 3}]}))
    job = json.loads(good["job.json"])
    check("job.json", json.dumps({k: v for k, v in job.items() if k != "seed"}))
    assert resume(d) is not None  # 還原後可續跑 / resumes once restored
