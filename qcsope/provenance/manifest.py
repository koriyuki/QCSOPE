"""RunManifest（spec §21.1）：每個 run 的版本化 manifest 與執行環境欄位。

RunManifest (spec §21.1): the versioned manifest of every run, with its environment fields.

**[中]** 各後端只提供自己知道的欄位（裝置、tier、seed、shots…），:func:`run_manifest` 補上 schema、
版本、``git_commit``、Python／NumPy／Stim／平台與 §21.1 的預設欄位，並檢查 §21.1 的每個欄位都存在。
NumPy 與 Stim 各有自己的亂數產生器，同一個種子的結果取決於它們的版本與平台（spec P7）。
``platform`` 依 §21.1 是執行平台（例如 ``win_amd64``）；模擬的裝置平台（P1、B1…）記在
``device_platform``。

**[EN]** Backends supply what they know (device, tier, seed, shots…); :func:`run_manifest` adds the
schema, versions, ``git_commit``, Python / NumPy / Stim / platform and the §21.1 defaults, and checks
that every §21.1 field is present. NumPy and Stim each have a random number generator of their own, so
what a seed gives depends on their versions and on the platform (spec P7). Per §21.1 ``platform`` is the host platform (e.g. ``win_amd64``); the
simulated device platform (P1, B1…) is ``device_platform``.
"""

from __future__ import annotations

import functools
import os
import platform as _platform
import subprocess
import sysconfig
from collections.abc import Mapping
from importlib.metadata import version
from pathlib import Path
from typing import Any

import numpy as np

from qcsope.provenance.version import qcsope_version

__all__ = ["RUN_MANIFEST_FIELDS", "RUN_MANIFEST_SCHEMA", "git_commit", "host_platform", "run_manifest"]

RUN_MANIFEST_SCHEMA = "qcsope.run_manifest/0.1"

#: spec §21.1 的 RunManifest 欄位（順序同規格）/ the §21.1 RunManifest fields, in spec order
RUN_MANIFEST_FIELDS = (
    "schema", "qcsope_version", "git_commit", "python", "numpy", "stim", "platform",
    "seed", "seed_sequence_spawn_key", "device_hash", "preset",
    "tier", "abstraction_level", "fidelity_levels",
    "twin_level", "source", "independence_assumptions", "environment_assumptions",
    "model_validity_warnings",
    "compile_options", "shots_requested", "shots_completed",
    "wall_time_s", "simulated_machine_time_s",
    "warnings", "compiled_with_known_answer",
)  # fmt: skip

_DEFAULTS: dict[str, Any] = {
    "seed_sequence_spawn_key": [],
    "source": "simulation",
    "independence_assumptions": [],
    "environment_assumptions": [],
    "model_validity_warnings": [],
    "compile_options": {},
    "warnings": [],
    "compiled_with_known_answer": False,
}


@functools.cache
def git_commit() -> str:
    """產生結果的程式碼版本：``QCSOPE_GIT_COMMIT`` 環境變數，否則為追蹤本套件原始碼的 git 工作樹的 HEAD；
    已安裝的 wheel 回傳 ``"unknown"``，即使它位於使用者自己的 repo 內（例如專案中的 venv）。
    The code revision: ``QCSOPE_GIT_COMMIT`` if set, else HEAD of the git work tree that tracks this
    package's source; ``"unknown"`` for an installed wheel, even inside the user's own repository (a
    venv in a project folder)."""
    env = os.environ.get("QCSOPE_GIT_COMMIT", "").strip()
    if env:
        return env
    here = Path(__file__).resolve()

    def git(*args: str) -> str | None:
        out = subprocess.run(
            ["git", "-C", str(here.parent), *args], capture_output=True, text=True, timeout=5, check=False
        )
        return out.stdout.strip() if out.returncode == 0 else None

    try:
        if git("ls-files", "--error-unmatch", here.name) is None:
            return "unknown"
        sha = git("rev-parse", "HEAD")
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return sha if sha is not None and len(sha) == 40 else "unknown"


def host_platform() -> str:
    """wheel 標籤形式的執行平台（``win_amd64``、``linux_x86_64``…）/ host platform as a wheel tag."""
    return sysconfig.get_platform().replace("-", "_").replace(".", "_")


#: 逐項記錄的警告行的開頭 / how the warning lines that are per-item records begin
ITEM_RECORDS = ("[verify]", "[calibration]", "[override]")


def notable_warnings(manifest: Mapping[str, Any]) -> tuple[str, ...]:
    """manifest 中要顯示給使用者的警告，例如 QEC-W001 與模型沒有涵蓋的部分。文獻常數等逐項記錄
    （:data:`ITEM_RECORDS`）數量多，只留在 manifest。
    The warnings of a manifest to show the user, such as QEC-W001 and what a model leaves out. Per-item records
    (:data:`ITEM_RECORDS`), e.g. of literature constants, are many and stay in the manifest."""
    return tuple(w for w in map(str, manifest.get("warnings") or ()) if not w.startswith(ITEM_RECORDS))


def run_manifest(fields: Mapping[str, Any], *, strict: bool = True) -> dict[str, Any]:
    """組出完整的 RunManifest / build the full RunManifest.

    Args:
        fields: 後端提供的欄位；``shots`` 會成為 ``shots_requested``／``shots_completed`` 的預設
            / backend fields; ``shots`` defaults ``shots_requested`` / ``shots_completed``.
    Returns:
        含 §21.1 所有欄位的 manifest / a manifest holding every §21.1 field.
        strict: False 時（沒有 ``Result`` 的文件 bundle：QEC、校正）不適用的欄位填 None 並列在
            ``fields_not_applicable``，而不是報錯 / for document bundles without a ``Result``, fields
            that do not apply are None and listed in ``fields_not_applicable`` instead of raising.
    Raises:
        ValueError: 缺少後端必須提供的欄位 / a backend-supplied field is missing.
    """
    doc: dict[str, Any] = {
        "schema": RUN_MANIFEST_SCHEMA,
        "qcsope_version": qcsope_version(),
        "git_commit": git_commit(),
        "python": _platform.python_version(),
        "numpy": np.__version__,
        "stim": version("stim"),
        "platform": host_platform(),
        **_DEFAULTS,
    }
    doc.update({k: v for k, v in fields.items() if k not in ("schema", "platform")})
    if "shots" in fields:
        doc.setdefault("shots_requested", int(fields["shots"]))
        doc.setdefault("shots_completed", int(fields["shots"]))
    missing = [k for k in RUN_MANIFEST_FIELDS if k not in doc]
    if missing and not strict:
        for k in missing:
            doc[k] = None
        doc["fields_not_applicable"] = missing
        return doc
    if missing:
        raise ValueError(f"RunManifest 缺少欄位 / RunManifest is missing fields: {', '.join(missing)}")
    return doc
