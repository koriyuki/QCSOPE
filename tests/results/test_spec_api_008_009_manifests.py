"""SPEC-API-008、SPEC-API-009、SPEC-API-010（spec §18、§20.2、§21.1、§3 P8）。

* ``Result.save()`` 寫出的 ``results.json`` 含儀表板需要的 ``probabilities`` 與 ``estimates``。
* 沒有 ``Result`` 的文件 bundle 也帶完整的 §21.1 RunManifest 環境欄位。
* 注入記錄在 ``manifest["device"]["injections"]``（見 tests/experiment），``param_changes`` 帶 ``unit``。
* README 不再宣稱 ``KernelRegistry`` 自動優先使用 C++。

``results.json`` from ``Result.save()`` carries ``probabilities`` and ``estimates``; document bundles
carry the §21.1 environment fields; the README no longer claims automatic C++ preference.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from cp3_helpers import cached_backend, circuit

from qcsope.dashboard import write_document_bundle
from qcsope.provenance.manifest import RUN_MANIFEST_FIELDS, run_manifest
from qcsope.units import si_unit

ROOT = Path(__file__).resolve().parents[2]


def test_spec_api_008_saved_results_have_estimates(tmp_path: Path) -> None:
    res = cached_backend("p1").run(circuit(("ry", (0.9,))), 400, seed=2).result()
    out = res.save(tmp_path / "r")
    doc = json.loads((out / "results.json").read_text(encoding="utf-8"))
    assert set(doc["estimates"]) == set(res.probabilities())
    for k, e in doc["estimates"].items():
        assert e["low"] <= e["value"] <= e["high"]
        assert e["value"] == pytest.approx(res.probabilities()[k])
    assert doc["probabilities"] == pytest.approx(res.probabilities())


def test_spec_api_009_document_bundles_have_full_manifest(tmp_path: Path) -> None:
    out = write_document_bundle(tmp_path, "qec-x", "qec", {"tier": "T2", "seed": 3}, {})
    man = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    for k in RUN_MANIFEST_FIELDS:
        assert k in man, k
    for k in ("git_commit", "python", "numpy", "stim", "platform"):
        assert man[k], k
    assert man["tier"] == "T2"
    assert man["seed"] == 3
    assert "device_hash" in man["fields_not_applicable"]
    with pytest.raises(ValueError, match="missing"):
        run_manifest({"tier": "T2"})  # 後端的 manifest 仍然嚴格 / backend manifests stay strict


def test_spec_api_009_si_units() -> None:
    assert si_unit("length") == "m"
    assert si_unit("angle") == "rad"
    assert si_unit("dimensionless") == "1"
    assert si_unit("K") == "K"


def test_spec_api_010_readme_does_not_claim_cpp_preference() -> None:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "prefers them" not in text
    assert "自動優先使用" not in text
