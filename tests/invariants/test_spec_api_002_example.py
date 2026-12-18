"""SPEC-API-002（spec §19.1）：規格書中的 Python API 範例原樣可執行，且註解中的數值是真實輸出。

SPEC-API-002 (spec §19.1): the Python API example in spec.md runs exactly as written, and the
numbers in its comments are its real output.
"""

from __future__ import annotations

import contextlib
import io
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _example() -> str:
    spec = (ROOT / "spec.md").read_text(encoding="utf-8")
    sec = spec[spec.index("### 19.1 Python API") :]
    m = re.search(r"```python\n(.*?)```", sec, re.S)
    assert m is not None
    return m.group(1)


def test_spec_api_002_example_uses_shipped_device() -> None:
    """範例載入的裝置檔存在於套件中 / the device the example loads ships with the repository."""
    paths = re.findall(r'load_device\("([^"]+)"', _example())
    assert paths
    for p in paths:
        assert (ROOT / p).is_file(), p


@pytest.mark.timeout(1800)
def test_spec_api_002_example_runs_as_written(tmp_path: Path) -> None:
    """逐字執行 §19.1 程式碼（工作目錄為暫存資料夾，裝置以連結提供），並比對註解中的輸出。
    Run the §19.1 code verbatim (cwd = a temp dir with the devices linked) and check the outputs
    quoted in its comments."""
    src = tmp_path / "devices"
    try:
        src.symlink_to(ROOT / "devices", target_is_directory=True)
    except OSError:  # Windows 無符號連結權限 / no symlink privilege on Windows
        import shutil

        shutil.copytree(ROOT / "devices", src)
    out = io.StringIO()
    cwd = Path.cwd()
    os.chdir(tmp_path)
    try:
        ns: dict[str, object] = {"__name__": "spec_19_1"}
        with contextlib.redirect_stdout(out):
            exec(compile(_example(), "spec.md#19.1", "exec"), ns)
    finally:
        os.chdir(cwd)
    lines = out.getvalue().splitlines()
    assert float(lines[0]) == pytest.approx(1.07e-5, rel=0.01)
    counts = ns["res"].counts  # type: ignore[attr-defined]
    assert sum(counts.values()) == 20_000
    assert (counts["00"] + counts["11"]) / 20_000 > 0.95
    fid = ns["res"].fidelity_to({"00": 0.5, "11": 0.5})  # type: ignore[attr-defined]
    assert fid.value == pytest.approx(0.977, abs=0.01)
    assert (tmp_path / "runs" / "bell_001").is_dir()
    assert (tmp_path / "bell.pir.json").is_file()
    shor = ns["shor"]
    assert tuple(sorted(shor.factors)) == (3, 5)  # type: ignore[attr-defined]
    assert shor.p_success_per_shot > 0.0  # type: ignore[attr-defined]
