"""SPEC-API-002（spec §19.1）：規格書中的 Python API 範例原樣可執行，且註解中的數值是真實輸出。

SPEC-API-002 (spec §19.1): the Python API example in spec.md runs exactly as written, and the
numbers in its comments are its real output.

逐字執行約需 6.5 分鐘，因此標為 ``slow``（§24.2，由 nightly 執行）；每次 push 另跑一個把 shots
縮小、略過 noise budget 與 Shor 的 smoke 版本（< 30 s）。The verbatim run takes about 6.5 min, so it is
``slow`` (§24.2, run nightly); every push runs a smoke version with small shot counts and without the
noise budget and Shor (< 30 s).
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from qcsope.dashboard.api import RunStore
from qcsope.results.result import Result

ROOT = Path(__file__).resolve().parents[2]


def _example() -> str:
    spec = (ROOT / "spec.md").read_text(encoding="utf-8")
    sec = spec[spec.index("### 19.1 Python API") :]
    m = re.search(r"```python\n(.*?)```", sec, re.S)
    assert m is not None
    return m.group(1)


def _smoke(code: str) -> str:
    """縮小 shots、略過 noise budget 的版本（其餘逐字相同）/ small shots, no noise budget, else verbatim."""
    out = code.replace("shots=20_000", "shots=200").replace("shots=10_000", "shots=50")
    out = out.replace("res.noise_budget().show()", "pass")
    # Shor 的 QEC 路徑要建邏輯錯誤模型（冷快取約 11 s），只在 slow 版本跑 / Shor's QEC route builds a
    # logical error model (about 11 s cold), so only the slow version runs it
    lines = out.splitlines()
    shor = [i for i, ln in enumerate(lines) if "shor" in ln]
    assert len(shor) == 2
    out = "\n".join(ln for i, ln in enumerate(lines) if i not in shor) + "\n"
    assert out.count("shots=200") == 1
    assert out.count("shots=50") == 1
    assert "noise_budget" not in out
    assert "shor" not in out
    return out


def _run(code: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """在暫存工作目錄（連結 ``devices/``）執行 / run in a temp cwd with ``devices/`` linked."""
    try:
        (tmp_path / "devices").symlink_to(ROOT / "devices", target_is_directory=True)
    except OSError:  # Windows 無符號連結權限 / no symlink privilege on Windows
        shutil.copytree(ROOT / "devices", tmp_path / "devices")
    monkeypatch.chdir(tmp_path)
    ns: dict[str, object] = {"__name__": "spec_19_1"}
    exec(compile(code, "spec.md#19.1", "exec"), ns)
    return ns


def _check_outputs(ns: dict[str, object], tmp_path: Path, shots: int) -> None:
    res = ns["res"]
    assert isinstance(res, Result)
    assert sum(res.counts.values()) == shots
    # 存檔可讀回，儀表板可列出並讀取（鎖住 Result.save 造成儀表板 HTTP 500 的回歸）
    # the saved bundle loads back and the dashboard lists and reads it (guards the HTTP 500 regression)
    loaded = Result.load(tmp_path / "runs" / "bell_001")
    assert loaded.counts == res.counts
    store = RunStore(tmp_path / "runs")
    assert "bell_001" in [r["id"] for r in store.list_runs()]
    assert store.document("bell_001", "manifest")
    assert (tmp_path / "bell.pir.json").is_file()


def test_spec_api_002_example_uses_shipped_device() -> None:
    """範例載入的裝置檔存在於套件中 / the device the example loads ships with the repository."""
    paths = re.findall(r'load_device\("([^"]+)"', _example())
    assert paths
    for p in paths:
        assert (ROOT / p).is_file(), p


def test_spec_api_002_example_smoke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """每次 push：小 shots 的範例全程可跑（API 沒壞）/ per push: the example runs end to end."""
    ns = _run(_smoke(_example()), tmp_path, monkeypatch)
    _check_outputs(ns, tmp_path, 200)


@pytest.mark.slow
@pytest.mark.timeout(1800)
def test_spec_api_002_example_runs_as_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """逐字執行 §19.1 程式碼，比對註解中的輸出 / run §19.1 verbatim and check its quoted outputs."""
    ns = _run(_example(), tmp_path, monkeypatch)
    res = ns["res"]
    assert isinstance(res, Result)
    assert res.accepted_fraction == pytest.approx(1.07e-5, rel=0.01)
    counts = res.counts
    assert (counts["00"] + counts["11"]) / 20_000 > 0.95
    assert res.fidelity_to({"00": 0.5, "11": 0.5}).value == pytest.approx(0.977, abs=0.01)
    _check_outputs(ns, tmp_path, 20_000)
    shor = ns["shor"]
    assert tuple(sorted(shor.factors)) == (3, 5)  # type: ignore[attr-defined]
    assert shor.p_success_per_shot > 0.0  # type: ignore[attr-defined]
