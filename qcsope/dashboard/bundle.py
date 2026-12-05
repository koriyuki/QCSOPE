"""Run bundle 的寫入與讀取（spec §21.1，儀表板 v1 使用的子集）。

Writing and reading run bundles (spec §21.1; the subset dashboard v1 uses).

``runs/<id>/`` 下的檔案 / files under ``runs/<id>/``:

* ``manifest.json``（``qcsope.run_manifest/0.1``）
* ``results.json``（``qcsope.results/0.1``）：計數、機率、shot 分類、信賴區間、理想分布、TVD
* ``noise_budget.json``（``qcsope.noise_budget/0.1``，選填 / optional）
* ``failure_rates.json``（``qcsope.failure_rates/0.1``，選填 / optional）
* CP13（選填 / optional）：``qec.json``、``calibration.json``、``experiments.json``、
  ``provenance.json``（T2/T3 的近似鏈與丟棄的資訊 / approximation chain and discarded information）

只用 JSON；NaN / inf 寫成 null / JSON only; NaN and inf are written as null.
"""

from __future__ import annotations

import datetime as _dt
import json
import math
import re
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from qcsope.results import Result

__all__ = [
    "BUNDLE_FILES",
    "SCHEMAS",
    "jsonable",
    "read_json",
    "valid_run_id",
    "write_bundle_document",
    "write_document_bundle",
    "write_run_bundle",
]

SCHEMAS = {
    "manifest": "qcsope.run_manifest/0.1",
    "results": "qcsope.results/0.1",
    "noise_budget": "qcsope.noise_budget/0.1",
    "failure_rates": "qcsope.failure_rates/0.1",
    "qec": "qcsope.qec_page/0.1",
    "calibration": "qcsope.calibration_report/0.1",
    "experiments": "qcsope.experiments/0.1",
    "provenance": "qcsope.provenance/0.1",
}
BUNDLE_FILES = {k: f"{k}.json" for k in SCHEMAS}
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


def valid_run_id(run_id: str) -> bool:
    """run id 只能含英數、底線、點與連字號（防止路徑穿越）/ ids are alphanumerics, ``_ . -`` only."""
    return bool(_ID.match(run_id)) and ".." not in run_id


def jsonable(x: Any) -> Any:
    """轉成可寫入 JSON 的物件 / convert to a JSON-serializable object."""
    if isinstance(x, Mapping):
        return {str(k): jsonable(v) for k, v in x.items()}
    if isinstance(x, list | tuple | set | frozenset):
        return [jsonable(v) for v in x]
    if isinstance(x, np.ndarray):
        return [jsonable(v) for v in x.tolist()]
    if isinstance(x, np.integer):
        return int(x)
    if isinstance(x, np.floating | float):
        v = float(x)
        return v if math.isfinite(v) else None
    if isinstance(x, np.bool_):
        return bool(x)
    if x is None or isinstance(x, str | int | bool):
        return x
    to_json = getattr(x, "to_json", None)
    if callable(to_json):
        return jsonable(to_json())
    return str(x)


def _write(path: Path, schema: str, doc: Mapping[str, Any]) -> None:
    body = {"schema": schema, **{k: v for k, v in doc.items() if k != "schema"}}
    path.write_text(json.dumps(jsonable(body), ensure_ascii=False, indent=1, allow_nan=False), "utf-8")


def read_json(path: Path) -> dict[str, Any]:
    """讀取 bundle 中的 JSON 檔 / read one bundle JSON file."""
    doc = json.loads(path.read_text("utf-8"))
    if not isinstance(doc, dict) or "schema" not in doc:
        raise ValueError(f"{path} 缺少 schema 欄位 / has no schema field")
    return doc


def _results_doc(
    result: Result,
    ideal: Mapping[str, float] | None,
    success_keys: Iterable[str] | None,
    model_uncertainty: Any,
) -> dict[str, Any]:
    probs = result.probabilities()
    keys = sorted(set(probs) | set(ideal or {}))
    est: dict[str, Any] = {}
    for k in keys:
        est[k] = result.success_probability(k.__eq__).to_json()
    doc: dict[str, Any] = {
        "circuit": result.manifest.get("circuit"),
        "counts": result.counts,
        "probabilities": probs,
        "estimates": est,
        "shot_classes": result.shot_classes,
        "n_shots": result.n_shots,
        "accepted_fraction": result.accepted_fraction,
        "weighted": result.weights is not None,
        "ideal": dict(ideal) if ideal is not None else None,
        "model_term": "effective model",
    }
    if ideal is not None:
        doc["tvd"] = result.tvd_to(ideal).to_json()
        doc["fidelity"] = result.fidelity_to(ideal).to_json()
    if success_keys is not None:
        sel = set(success_keys)
        doc["success_keys"] = sorted(sel)
        doc["success"] = result.success_probability(lambda b: b in sel).to_json()
    if model_uncertainty is not None:
        doc["model_uncertainty"] = jsonable(model_uncertainty)
    return doc


def write_run_bundle(
    root: str | Path,
    result: Result,
    *,
    run_id: str | None = None,
    ideal: Mapping[str, float] | None = None,
    success_keys: Iterable[str] | None = None,
    noise_budget: Any = None,
    failure_rates: Mapping[str, Any] | None = None,
    model_uncertainty: Any = None,
    extra: Mapping[str, Mapping[str, Any]] | None = None,
    now: Callable[[], _dt.datetime] | None = None,
    circuit: Any = None,
    device: Any = None,
) -> Path:
    """把結果寫成 ``root/<run_id>/`` / write a result as ``root/<run_id>/``.

    Args:
        ideal: 理想分布（由 ``qcsope.validation`` 計算）/ the ideal distribution.
        noise_budget: ``NoiseBudget``（或其 ``to_json()``）/ a noise budget.
        failure_rates: ``fbqc_failure_rates`` 的結果 / output of ``fbqc_failure_rates``.
        model_uncertainty: ``ModelUncertainty``（選填）/ optional model-uncertainty band.
        extra: 其他文件 ``{kind: doc}``（kind 為 :data:`SCHEMAS` 的鍵）；帶 op trace 的結果（T3）自動
            寫入 ``provenance`` / more documents; results with op traces (T3) get ``provenance``
            automatically.
        circuit: ``QuantumCircuit`` 或 ``LogicalIR``，寫成 ``circuit.json`` / written as ``circuit.json``.
        device: 已套用 preset／overrides 的 ``Device``，原樣寫成 ``device.qhdl.yaml``（spec §21.1；
            ``load_device`` 讀回得到相同的 device_hash）/ the resolved ``Device`` written as
            ``device.qhdl.yaml`` (reloads to the same device hash).
    Returns:
        bundle 目錄 / the bundle directory.
    Raises:
        ValueError: run id 不合法 / invalid run id.
    """
    created = (now or (lambda: _dt.datetime.now(_dt.UTC)))()
    rid = run_id or f"{result.manifest.get('circuit', 'run')}-{created.strftime('%Y%m%dT%H%M%S')}"
    if not valid_run_id(rid):
        raise ValueError(f"run id 不合法 / invalid run id: {rid!r}")
    out = Path(root) / rid
    out.mkdir(parents=True, exist_ok=True)
    manifest = {
        **result.manifest,
        "run_id": rid,
        "name": result.manifest.get("circuit", rid),
        "created": created.isoformat(),
        "kind": "run",
        "status": "done",
        "source": result.manifest.get("source", "simulation"),
    }
    _write(out / BUNDLE_FILES["manifest"], SCHEMAS["manifest"], manifest)
    _write(
        out / BUNDLE_FILES["results"],
        SCHEMAS["results"],
        _results_doc(result, ideal, success_keys, model_uncertainty),
    )
    if noise_budget is not None:
        nb = noise_budget.to_json() if hasattr(noise_budget, "to_json") else dict(noise_budget)
        _write(out / BUNDLE_FILES["noise_budget"], SCHEMAS["noise_budget"], nb)
    if failure_rates is not None:
        fr = {**failure_rates, "abort_budget": result.manifest.get("abort_budget", {})}
        _write(out / BUNDLE_FILES["failure_rates"], SCHEMAS["failure_rates"], fr)
    docs = dict(extra or {})
    if "provenance" not in docs and result.op_traces:
        from qcsope.dashboard.reports import provenance_doc

        prov = provenance_doc(result)
        if prov is not None:
            docs["provenance"] = prov
    _write_extra(out, docs)
    if circuit is not None:
        ir = circuit.to_ir() if hasattr(circuit, "to_ir") else circuit
        (out / "circuit.json").write_text(json.dumps(ir.to_json(), ensure_ascii=False, indent=1), "utf-8")
    if device is not None:
        (out / "device.qhdl.yaml").write_text(
            yaml.safe_dump(dict(device.raw), sort_keys=False, allow_unicode=True), "utf-8"
        )
    return out


def _write_extra(out: Path, docs: Mapping[str, Mapping[str, Any]]) -> None:
    for kind, doc in docs.items():
        if kind not in SCHEMAS or kind in ("manifest", "results"):
            raise ValueError(f"未知的文件種類 / unknown document kind: {kind!r}")
        _write(out / BUNDLE_FILES[kind], SCHEMAS[kind], doc)


def write_bundle_document(bundle: str | Path, kind: str, doc: Mapping[str, Any]) -> Path:
    """在既有 bundle 加入或取代一份文件（例如 ``qcsope budget`` 寫入的 ``noise_budget.json``）。
    Add or replace one document of an existing bundle (e.g. ``noise_budget.json`` from ``qcsope budget``).

    Raises:
        ValueError: 文件種類不合法，或不是 bundle 目錄 / invalid kind or not a bundle directory.
    """
    out = Path(bundle)
    if not (out / BUNDLE_FILES["manifest"]).is_file():
        raise ValueError(f"{out} 不是 run bundle（缺 manifest.json）/ is not a run bundle (no manifest.json)")
    _write_extra(out, {kind: doc})
    return out / BUNDLE_FILES[kind]


def write_document_bundle(
    root: str | Path,
    run_id: str,
    kind: str,
    manifest: Mapping[str, Any],
    docs: Mapping[str, Mapping[str, Any]],
    *,
    name: str | None = None,
    now: Callable[[], _dt.datetime] | None = None,
) -> Path:
    """沒有 ``Result`` 的 bundle（QEC 記憶實驗、校正、預設實驗）/ a bundle without a ``Result``.

    Args:
        kind: ``qec``、``calibration``、``experiment``… 顯示在 run 清單 / shown in the run list.
        manifest: manifest 欄位（裝置欄位、tier 等）/ manifest fields.
        docs: ``{kind: doc}``，kind 為 :data:`SCHEMAS` 的鍵 / documents by kind.
    Raises:
        ValueError: run id 或文件種類不合法 / invalid run id or document kind.
    """
    if not valid_run_id(run_id):
        raise ValueError(f"run id 不合法 / invalid run id: {run_id!r}")
    created = (now or (lambda: _dt.datetime.now(_dt.UTC)))()
    out = Path(root) / run_id
    out.mkdir(parents=True, exist_ok=True)
    man = {
        **manifest,
        "run_id": run_id,
        "name": name or run_id,
        "created": created.isoformat(),
        "kind": kind,
        "status": "done",
        "source": manifest.get("source", "simulation"),
    }
    _write(out / BUNDLE_FILES["manifest"], SCHEMAS["manifest"], man)
    _write_extra(out, docs)
    return out
