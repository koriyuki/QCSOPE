"""儀表板 v2 的文件產生器：QEC、校正、provenance 與實驗（spec §20.2）。

Document builders of dashboard v2: QEC, calibration, provenance and experiments (spec §20.2).

每個函式回傳可寫入 run bundle 的 JSON 物件（:func:`~qcsope.dashboard.bundle.write_run_bundle`
的 ``extra`` 參數），儀表板只讀取這些檔案，不在瀏覽器端計算物理。
Each function returns a JSON document for a run bundle; the dashboard only reads these files and
never computes physics in the browser.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import numpy as np

from qcsope.hardware import RealizedDevice
from qcsope.provenance.trace import ProvenanceTrace, summarize_traces
from qcsope.results import Estimate, Result
from qcsope.rng import make_generator

__all__ = [
    "calibration_report",
    "experiments_doc",
    "library_qec_doc",
    "provenance_doc",
    "qec_doc",
    "qec_provenance_doc",
    "traces_provenance_doc",
]


# ------------------------------------------------------------------------------------------- QEC
def _graph_json(graph: Any) -> dict[str, Any]:
    n = int(graph.n_nodes)
    coords: np.ndarray = (
        np.stack(np.unravel_index(np.arange(n), tuple(graph.shape)), axis=1) if n else np.zeros((0, 3))
    )
    if coords.shape[1] < 3:
        coords = np.concatenate([coords, np.zeros((n, 3 - coords.shape[1]))], axis=1)
    return {
        "n_nodes": n,
        "has_boundary": bool(graph.has_boundary),
        "nodes": coords[:, :3].astype(float).tolist(),
        "edges": np.asarray(graph.edges, dtype=int).tolist(),
        "shape": list(graph.shape),
    }


def qec_doc(
    device: RealizedDevice,
    d: int = 3,
    rounds: int = 3,
    shots: int = 400,
    seed: int = 0,
    *,
    curve_devices: Sequence[tuple[str, RealizedDevice]] = (),
    curve_fractions: Sequence[float] = (),
    curve_distances: tuple[int, ...] = (3, 5),
    curve_shots: int = 300,
    resource: str = "ring6_encoded22",
    decoder: Any = None,
    detail_shots: int | None = None,
) -> dict[str, Any]:
    """QEC 頁的資料：syndrome 圖（primal）、一個樣本的 erasure / 翻轉 / syndrome / 修正、解碼延遲分布、
    以及（可選）p_L vs p 曲線（每個 ``curve_devices`` 裝置、``curve_fractions`` 的每個比例在每個碼距各跑一次記憶
    實驗；p = 未編碼的每層錯誤率）。
    Data of the QEC page: the primal syndrome graph, one sample's erasures / flips / syndrome /
    correction, the decoder-latency distribution and, optionally, p_L vs p (one memory experiment per
    device of ``curve_devices`` or fraction of ``curve_fractions`` and distance; p = the unencoded
    per-round error).

    Args:
        curve_fractions: ``device`` 的所有誤差群組一起朝理想值改善的比例 x ∈ [0, 1]，與閾值報告的掃描變數相同
            （:mod:`qcsope.analysis.qec_report`）/ fractions x ∈ [0, 1] by which all error groups of ``device``
            move together towards their ideal values, the scan variable of the threshold report.
        decoder: 解碼器（預設 union-find）/ the decoder (default union-find).
        detail_shots: 逐 shot 解碼以取延遲分布與樣本的 shot 數（預設 = ``shots``；p_L 一律用全部
            ``shots``）/ shots decoded one by one for the latency histogram and the sample (default
            ``shots``; p_L always uses all ``shots``).

    ``latency_s`` 是 [shot][層] 的解碼延遲，計算方式與 ``result.decoder_latency`` 相同 / ``latency_s``
    holds the decode latency per [shot][layer], computed as ``result.decoder_latency``."""
    from qcsope.analysis.qec_report import improved_model
    from qcsope.qec import UnionFindDecoder
    from qcsope.qec.decoders import union_find_growth
    from qcsope.qec.experiment import decode_times, device_qec_model, lattice_model, memory_experiment
    from qcsope.qec.lattice import build_fbqc_lattice

    model = device_qec_model(device)
    lattice = build_fbqc_lattice(d, rounds, resource)  # type: ignore[arg-type]
    dec = decoder if decoder is not None else UnionFindDecoder()
    kind: Any = resource  # 已由 build_fbqc_lattice 檢查 / checked by build_fbqc_lattice
    res = memory_experiment(device, d, rounds, shots, dec, seed=seed, model=model, resource=kind)
    # 樣本與延遲分布都用記憶實驗收斂後的錯誤模型 / the sample and the latency distribution use the error
    # model the memory experiment converged to
    buffer = res.decoder_latency.buffer_time_per_layer_s
    lem = lattice_model(lattice, model, buffer)
    rng = make_generator(int(seed))
    n_detail = shots if detail_shots is None else min(max(int(detail_shots), 1), shots)
    ep, fp, _ed, _fd = lem.sample(n_detail, rng)
    graph = lattice.primal
    syn = graph.syndrome(fp)
    sample: dict[str, Any] | None = None
    shown = np.flatnonzero(syn.any(axis=1) & ep.any(axis=1))
    if shown.size:
        s = int(shown[0])
        corr = dec.decode(graph, syn[s], ep[s], lem.edge_models()[0].weights())
        sample = {
            "shot": s,
            "erased": np.flatnonzero(ep[s]).tolist(),
            "flipped": np.flatnonzero(fp[s] & ~ep[s]).tolist(),
            "syndrome": np.flatnonzero(syn[s]).tolist(),
            "correction": np.flatnonzero(corr).tolist(),
            "logical_flip": bool(graph.logical_flips(fp[s] ^ corr, list(lattice.spatial_cuts)).any()),
            # union-find 叢集成長的逐輪快照（成長動畫，SPEC-API-003）/ round-by-round union-find
            # cluster growth (the growth animation)
            "growth": union_find_growth(graph, syn[s], ep[s]),
        }
    t_dec = decode_times(lattice, model, dec, n_detail, rng, buffer).tolist()
    curve = []
    points = [(label, rd, device_qec_model(rd)) for label, rd in curve_devices]
    points += [(f"x = {x:g}", device, improved_model(device, model, float(x))) for x in curve_fractions]
    for label, rd, mdl in points:
        for dd in curve_distances:
            r = memory_experiment(rd, dd, dd, curve_shots, dec, seed=seed, model=mdl, resource=kind)
            curve.append(
                {"label": label, "d": dd, "p": r.p_unencoded_per_round, "p_logical": r.p_logical.to_json()}
            )
    return {
        "d": d,
        "rounds": rounds,
        "resource": resource,
        "detail_shots": n_detail,
        "graph": _graph_json(graph),
        "sample": sample,
        "latency_s": t_dec,
        "result": res.to_json(),
        "curve": curve,
    }


def library_qec_doc(manifest: Mapping[str, Any], payload: Mapping[str, Any]) -> dict[str, Any]:
    """QEC 頁的資料，來自程式庫寫出的 T2 bundle（``QECOptions(run_dir=…)`` 的 ``qec/memory.json`` 或
    ``qec/block.json``）；它沒有 syndrome 圖、樣本與逐層延遲，頁面顯示說明。
    Data of the QEC page from a T2 bundle written by the library (``qec/memory.json`` or
    ``qec/block.json``); it holds no syndrome graph, sample or per-layer latencies, and the page says so."""
    lattice = payload.get("lattice") or {}
    result = {k: v for k, v in payload.items() if k != "schema"}
    p = result["p_logical"]
    # 邏輯區塊只存標準誤，零失敗時為 0 / logical blocks store a standard error only: 0 without a failure
    if "low" not in p:
        result["p_logical"] = Estimate.proportion(round(p["value"] * p["shots"]), p["shots"]).to_json()
    return {
        "d": manifest.get("d", payload.get("distance", lattice.get("d"))),
        "rounds": manifest.get("rounds", lattice.get("rounds")),
        "resource": manifest.get("resource", lattice.get("resource")),
        "experiment": manifest.get("experiment"),
        "graph": None,
        "sample": None,
        "latency_s": [],
        "result": result,
        "curve": [],
    }


def qec_provenance_doc(qec: Mapping[str, Any]) -> dict[str, Any]:
    """T2 記憶實驗的 provenance：近似鏈與各層丟棄的資訊 / T2 provenance: chain and discarded info."""
    trace = list((qec.get("result") or {}).get("trace") or [])
    discarded: dict[str, set[str]] = {}
    for t in trace:
        discarded.setdefault(f"{t['from']}→{t['to']}", set()).update(t["discarded"])
    discarded.setdefault("T1→T2", set()).update({"syndrome_history"} if not trace else set())
    return {
        "tier": "T2",
        "traces": [],
        "approximations": trace,
        "summary": {
            "components": [],
            "effects_included": [],
            "discarded": {k: sorted(v) for k, v in discarded.items() if v},
        },
    }


# ------------------------------------------------------------------------------------- provenance
def provenance_doc(result: Result) -> dict[str, Any] | None:
    """帶 op trace 的結果的 Provenance 頁資料；沒有 trace 時回傳 None。
    Provenance-page data of a result with op traces; None when there are none."""
    return traces_provenance_doc(result.op_traces, result.manifest.get("tier"))


def traces_provenance_doc(traces: Sequence[ProvenanceTrace], tier: Any) -> dict[str, Any] | None:
    """由 ``provenance.jsonl`` 的 trace 組出 Provenance 頁資料 / Provenance-page data from the traces."""
    if not traces:
        return None
    return {
        "tier": tier,
        "traces": [t.to_json() for t in traces],
        "approximations": [],
        "summary": summarize_traces(traces).to_json(),
    }


# ------------------------------------------------------------------------------------ calibration
_CALIBRATION_NOTES = {
    "mocklab": (
        "V3-mock",
        "MockLab 是假裝的 V3（twin_level = V3-mock），不是真實機器的孿生。",
        "MockLab is a pretend V3 (twin_level = V3-mock), not a twin of a real machine.",
    ),
    "simulation": ("V2", "模擬儀器上的校正。", "Calibrated on simulated instruments."),
    "hardware": ("V3", "真實儀器上的校正。", "Calibrated on real instruments."),
}


#: 吸收了其他未知量的參數（流程, 欄位）：探測器效率含光源耦合與光路損耗，EO offset 含兩臂的傳播相位，路徑長度含
#: 另一條路徑的長度誤差（見各流程的說明）。它們與同名的隱藏真值不是同一個量，不能相減
#: Parameters that absorb other unknowns, as (routine, field): the detector efficiency holds the source coupling
#: and the losses on the way, the EO offset the propagation phases of both arms, and the path length the length
#: error of the other path (see the routines). They are not the same quantity as the hidden value of that name.
_EFFECTIVE = frozenset({("mzi_fringe", "system_efficiency"), ("eo_vpi", "offset"), ("hom_dip", "length")})


def calibration_report(
    calset: Any, before: RealizedDevice, truth: RealizedDevice | None = None, source: str = "mocklab"
) -> dict[str, Any]:
    """MockLab 校正前後比較（spec §20.2 Calibration 頁）/ MockLab before/after calibration.

    Args:
        calset: :class:`~qcsope.calibration.CalibrationSet`.
        before: 校正前的控制模型 / the control model before calibration.
        truth: MockLab 的隱藏真值（``reveal(lab).realized``；只供比較）/ MockLab's hidden truth.
        source: 量測來源（``mocklab``、``simulation``、``hardware``）/ where the data were measured.

    每列是一個參數，熱串擾寫成 ``thermal.<加熱器>-><對象>.r_th``；``effective`` 的列是有效參數，沒有可比較的真值，
    所以 ``truth`` 與 ``z_after`` 為 None。
    One row per parameter, thermal cross-talk as ``thermal.<heater>-><target>.r_th``. ``effective`` rows are
    effective parameters without a comparable truth: their ``truth`` and ``z_after`` are None.
    """
    level, note_zh, note_en = _CALIBRATION_NOTES[source]
    routine_of = {p: r.routine for r in calset.results for p in r.entries}
    rows: list[dict[str, Any]] = []

    def add(
        path: str, routine: str, par: tuple[float, float, str | None], known: dict[str, float | None]
    ) -> None:
        value, sigma, unit = par
        row: dict[str, Any] = {"path": path, "routine": routine, "after": value, "sigma": sigma, "unit": unit}
        row |= known
        row["effective"] = (routine, path.rsplit(".", 1)[-1]) in _EFFECTIVE
        if row["effective"]:
            row["truth"] = None
        if row["truth"] is not None:
            row["error_after"] = abs(row["after"] - row["truth"])
            row["error_before"] = None if row["before"] is None else abs(row["before"] - row["truth"])
            row["z_after"] = (row["after"] - row["truth"]) / row["sigma"] if row["sigma"] > 0 else None
        rows.append(row)

    def resolved(rd: RealizedDevice | None, path: str) -> float | None:
        try:
            return None if rd is None else float(rd.resolve(path).value_si)
        except Exception:
            return None

    for path, p in sorted(calset.entries().items()):
        known = {"before": resolved(before, path), "truth": resolved(truth, path)}
        add(path, routine_of.get(path, ""), (float(p.value), float(p.sigma), p.unit), known)
    links = {
        k: {} if rd is None else {(ln.heater, ln.target): ln.r_th for ln in rd.crosstalk_links()}
        for k, rd in (("before", before), ("truth", truth))
    }
    for ln in calset.thermal():
        r_th = {k: v.get((ln.heater, ln.target)) for k, v in links.items()}
        name = f"thermal.{ln.heater}->{ln.target}.r_th"
        add(name, "thermal_crosstalk", (float(ln.r_th), float(ln.uncertainty or 0.0), "K/W"), r_th)
    return {
        "routines": sorted({r.routine for r in calset.results}),
        "shots": int(calset.shots),
        "entries": rows,
        "twin_level": level,
        "note_zh": note_zh,
        "note_en": note_en,
    }


# ------------------------------------------------------------------------------------ experiments
def experiments_doc(presets: Iterable[Any]) -> dict[str, Any]:
    """預設實驗結果（:class:`~qcsope.experiment.presets.PresetResult`）/ preset experiment results."""
    return {"presets": [p.to_json() for p in presets]}
