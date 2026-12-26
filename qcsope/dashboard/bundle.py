"""Run bundle 的寫入與讀取（spec §21.1，儀表板 v1 使用的子集）。

Writing and reading run bundles (spec §21.1; the subset dashboard v1 uses).

``runs/<id>/`` 下的檔案 / files under ``runs/<id>/``:

* ``manifest.json``（``qcsope.run_manifest/0.1``）
* ``results.json``（``qcsope.results/0.1``）：計數、機率、shot 分類、信賴區間、理想分布、TVD
* ``noise_budget.json``（``qcsope.noise_budget/0.1``，選填 / optional）
* ``failure_rates.json``（``qcsope.failure_rates/0.1``，選填 / optional）
* CP13（選填 / optional）：``qec.json``、``calibration.json``、``experiments.json``
* ``Result`` 的 run 另有 spec §21.1 的完整配置（``Result.save``）：``device.qhdl.yaml``、
  ``realized_device.json``、``circuit.json``、``program.pir.json``、``channels/``、``events/``、
  ``provenance.jsonl``、``progress.json``、``log.jsonl`` / runs of a ``Result`` also carry the full
  §21.1 layout written by ``Result.save``.
* Provenance 頁由 ``provenance.jsonl``（每個邏輯操作一行）或 QEC 的 ``qec.json`` 近似鏈組成，不另存
  檔案 / the Provenance page is assembled from ``provenance.jsonl`` or the QEC approximation chain.

只用 JSON；NaN / inf 寫成 null / JSON only; NaN and inf are written as null.
"""

from __future__ import annotations

import datetime as _dt
import json
import math
import re
from collections.abc import Callable, Iterable, Mapping
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

import numpy as np

from qcsope.analysis.noise_budget import NoiseBudget
from qcsope.compiler.mbqc import MBQCProgram
from qcsope.provenance.manifest import run_manifest
from qcsope.results import Result
from qcsope.results.bundle import (
    check_replaceable,
    check_schema,
    record_files,
    write_run_files,
    write_text_atomic,
)

if TYPE_CHECKING:
    from qcsope.calibration import CalibrationSet
    from qcsope.hardware import RealizedDevice

__all__ = [
    "BUNDLE_FILES",
    "CALIBRATION_OVERLAY",
    "EVENTS_PAGE_MAX",
    "SCHEMAS",
    "BundleFileError",
    "ir_views_doc",
    "jsonable",
    "read_json",
    "read_object",
    "valid_run_id",
    "with_schema",
    "write_bundle_document",
    "write_calibration_overlay",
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
    # Run 頁（spec §20.2）：電路、PIR 與 MBQC 圖樣／fusion 網路 / the Run page
    "circuit": "qcsope.logical_ir/0.1",
    "program": "qcsope.pir/0.1",
    "ir": "qcsope.ir_views/0.1",
}
BUNDLE_FILES = {k: f"{k}.json" for k in SCHEMAS} | {
    "provenance": "provenance.jsonl",
    "program": "program.pir.json",
}
#: 校正 run 的 overlay，可直接用於 QHDL / the overlay of a calibration run, ready to use with the QHDL
CALIBRATION_OVERLAY = "calibration.qhdl-cal.yaml"
#: 由 ``Result.save`` 寫出或由其他文件組成、不能經 ``extra`` 寫入的種類 / kinds written by
#: ``Result.save`` or assembled from other files, never written through ``extra``
_DERIVED = frozenset({"manifest", "results", "provenance", "circuit", "program"})
#: 事件分頁的上限 / maximum events per page
EVENTS_PAGE_MAX = 10_000
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class BundleFileError(ValueError):
    """bundle 的檔案讀不到、損壞或格式不符 / a bundle file that is unreadable, damaged or malformed."""


def valid_run_id(run_id: str) -> bool:
    """run id 只能含英數、底線、點與連字號（防止路徑穿越）/ ids are alphanumerics, ``_ . -`` only."""
    return bool(_ID.match(run_id)) and ".." not in run_id


@runtime_checkable
class JSONSerializable(Protocol):
    """有 ``to_json()`` 的物件 / an object with a ``to_json()`` method."""

    def to_json(self) -> Any: ...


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
    if isinstance(x, JSONSerializable):
        return jsonable(x.to_json())
    return str(x)


def _write(path: Path, *, schema: str, doc: Mapping[str, Any]) -> None:
    body = {"schema": schema, **{k: v for k, v in doc.items() if k != "schema"}}
    write_text_atomic(path, json.dumps(jsonable(body), ensure_ascii=False, indent=1, allow_nan=False))


def _finite(text: str) -> float | None:
    v = float(text)
    return v if math.isfinite(v) else None


def read_object(path: Path) -> dict[str, Any]:
    """讀取一個 JSON 物件；接受 BOM，NaN／Infinity 讀成 null / read one JSON object; a BOM is accepted
    and NaN / Infinity become null.

    Raises:
        BundleFileError: 讀不到、不是 JSON 物件 / unreadable, or not a JSON object.
    """
    try:
        text = path.read_text("utf-8-sig")
        doc = json.loads(text, parse_constant=lambda _: None, parse_float=_finite)
    except (OSError, ValueError, RecursionError) as e:  # JSONDecodeError、UnicodeDecodeError 是 ValueError
        raise BundleFileError(f"無法讀取 {path} / cannot read it: {e}") from e
    if not isinstance(doc, dict):
        raise BundleFileError(f"{path} 不是 JSON 物件 / is not a JSON object")
    return doc


def with_schema(doc: dict[str, Any], path: Path, known: str | None = None) -> dict[str, Any]:
    """確認 schema 欄位並原樣傳回 / check the schema field and return the document.

    Args:
        known: 必須是這個 schema 與版本；None = 只要有欄位 / the schema and version it must have; None = any.
    Raises:
        BundleFileError: 缺少 schema 欄位，或不是 ``known`` / no schema field, or not ``known``.
    """
    if "schema" not in doc:
        raise BundleFileError(f"{path} 缺少 schema 欄位 / has no schema field")
    if known is not None:
        try:
            check_schema(doc, known, path)
        except ValueError as e:
            raise BundleFileError(str(e)) from e
    return doc


def read_json(path: Path, known: str | None = None) -> dict[str, Any]:
    """讀取 bundle 中的 JSON 檔（``known`` 見 :func:`with_schema`）/ read one bundle JSON file (``known``:
    see :func:`with_schema`).

    Raises:
        BundleFileError: 讀不到、損壞或 schema 不符 / unreadable, damaged, or the wrong schema.
    """
    return with_schema(read_object(path), path, known)


def _results_doc(
    result: Result,
    ideal: Mapping[str, float] | None,
    success_keys: Iterable[str] | None,
    model_uncertainty: Any,
) -> dict[str, Any]:
    probs = result.probabilities()
    keys = sorted(set(probs) | set(ideal or {}))
    est: dict[str, Any] = {k: result.success_probability(k.__eq__).to_json() for k in keys}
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
    noise_budget: NoiseBudget | Mapping[str, Any] | None = None,
    failure_rates: Mapping[str, Any] | None = None,
    model_uncertainty: Any = None,
    extra: Mapping[str, Mapping[str, Any]] | None = None,
    now: Callable[[], _dt.datetime] | None = None,
    circuit: Any = None,
    device: Any = None,
    program: Any = None,
) -> Path:
    """把結果寫成 ``root/<run_id>/`` / write a result as ``root/<run_id>/``.

    Args:
        ideal: 理想分布（由 ``qcsope.validation`` 計算）/ the ideal distribution.
        noise_budget: ``NoiseBudget``（或其 ``to_json()``）/ a noise budget.
        failure_rates: ``fbqc_failure_rates`` 的結果 / output of ``fbqc_failure_rates``.
        model_uncertainty: ``ModelUncertainty``（選填）/ optional model-uncertainty band.
        extra: 其他文件 ``{kind: doc}``（kind 為 :data:`SCHEMAS` 的鍵，provenance 除外：它來自
            ``provenance.jsonl``）/ more documents (provenance comes from ``provenance.jsonl``).
        circuit: ``QuantumCircuit`` 或 ``LogicalIR``，寫成 ``circuit.json`` / written as ``circuit.json``.
        device: 已套用 preset／overrides 的 ``Device``，原樣寫成 ``device.qhdl.yaml``（spec §21.1；
            ``load_device`` 讀回得到相同的 device_hash）/ the resolved ``Device`` written as
            ``device.qhdl.yaml`` (reloads to the same device hash).
        program: 已編譯的程式；MBQC 程式另寫 ``ir.json``（圖樣 SVG 與 fusion 網路，Run 頁使用）/
            the compiled program; MBQC programs also get ``ir.json`` (pattern SVG and fusion network).
    Returns:
        bundle 目錄 / the bundle directory.
    Raises:
        ValueError: run id 不合法 / invalid run id.
    """
    created = (now or (lambda: _dt.datetime.now(_dt.UTC)))()
    rid = run_id or f"{result.manifest.get('circuit', 'run')}-{created.strftime('%Y%m%dT%H%M%S')}"
    if not valid_run_id(rid):
        raise ValueError(f"run id 不合法 / invalid run id: {rid!r}")
    _check_kinds(extra or {})  # 先檢查，資料夾中另一次執行才不會白白移除 / before another run is cleared away
    out = Path(root) / rid
    result.save(
        out,
        circuit=circuit,
        device=device,
        manifest_extra={
            "run_id": rid,
            "name": result.manifest.get("circuit", rid),
            "created": created.isoformat(),
            "kind": "run",
            "status": "done",
            "source": result.manifest.get("source", "simulation"),
        },
        results_extra=jsonable(_results_doc(result, ideal, success_keys, model_uncertainty)),
    )
    docs: dict[str, Mapping[str, Any]] = {}
    if noise_budget is not None:
        docs["noise_budget"] = (
            noise_budget.to_json() if isinstance(noise_budget, NoiseBudget) else dict(noise_budget)
        )
    if failure_rates is not None:
        docs["failure_rates"] = {**failure_rates, "abort_budget": result.manifest.get("abort_budget", {})}
    docs.update(extra or {})
    ir = ir_views_doc(program) if program is not None else None
    if ir is not None and "ir" not in docs:
        docs["ir"] = ir
    _write_extra(out, docs)
    return out


def ir_views_doc(program: Any) -> dict[str, Any] | None:
    """Run 頁的 IR 檢視：MBQC 圖樣（SVG）與 fusion 網路；其他程式回傳 None（電路與 PIR 另有檔案）。
    IR views for the Run page: the MBQC pattern (SVG) and the fusion network; None for other programs
    (the circuit and PIR have their own files)."""
    if not isinstance(program, MBQCProgram):
        return None
    pattern, network = program.pattern, program.network
    return {
        "pattern_svg": pattern.draw(),
        "pattern": {"nodes": len(pattern.nodes), "edges": len(pattern.edges)},
        "fusion_network": {
            "resource_states": len(network.resource_states),
            "fusions": len(network.fusions),
            "measurements": len(network.measurements),
            "photonic_qubits": network.n_photonic_qubits,
            "stream_width": network.stream_width,
            "predicted_shot_success": network.predicted_shot_success,
            "steps": [[k, int(i)] for k, i in network.steps],
        },
    }


def _check_kinds(docs: Iterable[str]) -> None:
    for kind in docs:
        if kind not in SCHEMAS or kind in _DERIVED:
            raise ValueError(f"未知的文件種類 / unknown document kind: {kind!r}")


def _write_extra(out: Path, docs: Mapping[str, Mapping[str, Any]]) -> None:
    """在 bundle 加入或取代它自己的文件 / add documents to a bundle, or replace its own."""
    _check_kinds(docs)
    if not docs:
        return
    names = [BUNDLE_FILES[k] for k in docs]
    check_replaceable(out, names)
    for kind, doc in docs.items():
        _write(out / BUNDLE_FILES[kind], schema=SCHEMAS[kind], doc=doc)
    record_files(out, names)


def write_bundle_document(bundle: str | Path, kind: str, doc: Mapping[str, Any]) -> Path:
    """在既有 bundle 加入或取代一份文件（例如 ``qcsope budget`` 寫入的 ``noise_budget.json``）。
    Add or replace one document of an existing bundle (e.g. ``noise_budget.json`` from ``qcsope budget``).

    Raises:
        ValueError: 文件種類不合法，或不是 bundle 目錄 / invalid kind or not a bundle directory.
        BackendError: BACK-E003，同名的檔案不是 QCSOPE 寫的，或之後改過 / the file there was not written by
            QCSOPE, or was changed since.
    """
    out = Path(bundle)
    if not (out / BUNDLE_FILES["manifest"]).is_file():
        raise ValueError(f"{out} 不是 run bundle（缺 manifest.json）/ is not a run bundle (no manifest.json)")
    _write_extra(out, {kind: doc})
    return out / BUNDLE_FILES[kind]


def write_calibration_overlay(bundle: str | Path, cal: CalibrationSet, model: RealizedDevice) -> Path:
    """把校正結果寫成 bundle 的 :data:`CALIBRATION_OVERLAY` / write a calibration as the bundle's
    :data:`CALIBRATION_OVERLAY`.

    Raises:
        BackendError: BACK-E003，見 :func:`write_bundle_document` / see :func:`write_bundle_document`.
    """
    check_replaceable(bundle, [CALIBRATION_OVERLAY])
    path = cal.to_yaml(model, Path(bundle) / CALIBRATION_OVERLAY)
    record_files(bundle, [CALIBRATION_OVERLAY])
    return path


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
    _check_kinds(docs)
    created = (now or (lambda: _dt.datetime.now(_dt.UTC)))()
    out = Path(root) / run_id
    # 完整的 §21.1 RunManifest（git_commit、python、numpy、platform…；SPEC-API-009）/ the full manifest
    man = {
        **run_manifest(manifest, strict=False),
        "run_id": run_id,
        "name": name or run_id,
        "created": created.isoformat(),
        "kind": kind,
        "status": "done",
        "source": manifest.get("source", "simulation"),
    }
    write_run_files(
        out,
        jsonable(man),
        {BUNDLE_FILES[k]: partial(_write, schema=SCHEMAS[k], doc=doc) for k, doc in docs.items()},
    )
    return out
