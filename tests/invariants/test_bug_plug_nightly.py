"""PLUG-14：nightly 上傳的是測試真正寫入的資料夾（spec §24.4）。

PLUG-14: nightly uploads the folder its tests actually write to (spec §24.4).
"""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_bug_plug_14_nightly_uploads_the_folder_the_tests_write() -> None:
    wf = yaml.safe_load((ROOT / ".github/workflows/nightly.yml").read_text(encoding="utf-8"))
    steps = wf["jobs"]["slow"]["steps"]
    (test,) = [s for s in steps if "pytest -m slow" in str(s.get("run", ""))]
    (upload,) = [s for s in steps if "upload-artifact" in str(s.get("uses", ""))]
    # 測試把 run bundle 寫在 tmp_path（--basetemp）與檢查點資料夾 / tests write run bundles under
    # tmp_path (--basetemp) and the checkpoint folder
    runs = test["env"]["QCSOPE_RUNS_DIR"]
    base = runs.rsplit("/", 1)[0]
    assert '--basetemp="$(dirname "$QCSOPE_RUNS_DIR")/pytest"' in test["run"]
    assert f"{base}/**" in upload["with"]["path"].splitlines()
    assert upload["with"]["if-no-files-found"] == "error"  # 空的上傳要看得見 / an empty upload is visible
    assert steps.index(test) < steps.index(upload)
    assert upload["if"] == "always()"
