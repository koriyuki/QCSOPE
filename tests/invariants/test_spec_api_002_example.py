"""SPEC-API-002（spec §19.1）：規格書中的 Python API 範例原樣可執行，且註解中的數值是真實輸出。

SPEC-API-002 (spec §19.1): the Python API example in spec.md runs exactly as written, and the
numbers in its comments are its real output.

逐字執行需數分鐘，因此標為 ``slow``（§24.2，由 nightly 執行）。每次 push 跑三個各 < 30 s 的 smoke：
範例主體（小 shots）、只消融一組的 ``res.noise_budget().show()``（經儀表板開啟頁面），以及低 shot、粗合成
誤差的 Shor QEC 路徑（SPEC-API-002）。The verbatim run takes minutes, so it is ``slow`` (§24.2, run
nightly). Every push runs three smokes under 30 s each: the example body with small shots,
``res.noise_budget().show()`` with one ablated group (opening the dashboard page), and Shor's QEC route
with few memory shots and a coarse synthesis error (SPEC-API-002).
"""

from __future__ import annotations

import ast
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


def _quoted(line_start: str, pattern: str) -> str:
    """範例中以 ``line_start`` 開頭的行，其註解中符合 ``pattern`` 的數值 / the value matching ``pattern`` in
    the comment of the example line that starts with ``line_start``."""
    line = next(ln for ln in _example().splitlines() if ln.startswith(line_start))
    m = re.search(pattern, line.split("#", 1)[1])
    assert m is not None, line
    return m.group(1)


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


def _part(code: str, upto: str) -> str:
    """範例到（含）第一個含 ``upto`` 的行為止 / the example up to the first line containing ``upto``."""
    lines = code.splitlines()
    end = next(i for i, ln in enumerate(lines) if upto in ln)
    return "\n".join(lines[: end + 1]) + "\n"


def test_spec_api_002_noise_budget_show_smoke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """每次 push：範例的 ``res.noise_budget().show()`` 真的計算並開啟儀表板頁（只消融一組以控制時間）/
    per push: the example's ``res.noise_budget().show()`` computes and opens the dashboard page (one
    ablated group to bound the time)."""
    import webbrowser

    opened: list[str] = []
    monkeypatch.setenv("QCSOPE_DASHBOARD", "on")
    monkeypatch.setenv("QCSOPE_RUNS_DIR", str(tmp_path / "dash"))
    monkeypatch.setattr(webbrowser, "open", lambda url, *a, **k: bool(opened.append(url)) or True)
    code = _part(_example(), "noise_budget").replace("shots=20_000", "shots=100")
    line = "res.noise_budget().show()"
    assert line in code
    code = code.replace(line, 'nb = res.noise_budget(groups=("source_efficiency",)); shown = nb.show()')
    ns = _run(code, tmp_path, monkeypatch)
    nb = ns["nb"]
    assert list(nb.contributions) == ["source_efficiency"]  # type: ignore[attr-defined]
    assert len(opened) == 1
    assert "#noise" in opened[0]
    assert opened[0] in str(ns["shown"])


def test_spec_api_002_shor_smoke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """每次 push：範例的 Shor 呼叫走 QEC 路徑（T3）找到 15 = 3 × 5；記憶實驗 shot 與合成誤差縮小以控制
    時間 / per push: the example's Shor call runs the QEC route (T3) and factors 15; fewer memory shots
    and a coarser synthesis error bound the time."""
    code = _example()
    head = _part(code, "VirtualBackend(")
    shor = next(ln for ln in code.splitlines() if ln.startswith("shor = "))
    small = "QECOptions(d=3, shots=200, synthesis_epsilon=1e-2)"
    assert "QECOptions(d=3)" in shor
    ns = _run(head + shor.replace("QECOptions(d=3)", small) + "\n", tmp_path, monkeypatch)
    rep = ns["shor"]
    assert tuple(sorted(rep.factors)) == (3, 5)  # type: ignore[attr-defined]
    assert rep.tier == "T3"  # type: ignore[attr-defined]
    assert rep.p_success_per_shot > 0.0  # type: ignore[attr-defined]


def test_spec_api_002_example_smoke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """每次 push：小 shots 的範例全程可跑（API 沒壞）/ per push: the example runs end to end."""
    ns = _run(_smoke(_example()), tmp_path, monkeypatch)
    _check_outputs(ns, tmp_path, 200)


@pytest.mark.slow
# 逐組重新萃取環境相依通道後，noise budget 在共用的 CI 機器上會超過 30 分鐘 / re-extracting the
# environment-dependent channels per group takes the noise budget past 30 min on shared CI runners
@pytest.mark.timeout(5400)
def test_spec_api_002_example_runs_as_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """逐字執行 §19.1 程式碼，比對註解中的輸出 / run §19.1 verbatim and check its quoted outputs."""
    ns = _run(_example(), tmp_path, monkeypatch)
    res = ns["res"]
    assert isinstance(res, Result)
    accepted = float(_quoted("print(res.accepted_fraction)", r"([\d.]+e-\d+)"))
    assert res.accepted_fraction == pytest.approx(accepted, rel=0.01)
    counts = res.counts
    # 同一個 seed；容差只留給不同平台的捨入 / same seed; the tolerance is for the rounding of other platforms
    quoted = ast.literal_eval(_quoted("print(res.counts)", r"(\{.*\})"))
    assert counts == pytest.approx(quoted, abs=20)
    assert (counts["00"] + counts["11"]) / 20_000 > 0.95
    fidelity = float(_quoted("print(res.fidelity_to", r"value=([\d.]+)"))
    assert res.fidelity_to({"00": 0.5, "11": 0.5}).value == pytest.approx(fidelity, abs=0.001)
    _check_outputs(ns, tmp_path, 20_000)
    shor = ns["shor"]
    assert tuple(sorted(shor.factors)) == (3, 5)  # type: ignore[attr-defined]
    p = float(_quoted("print(shor.factors", r"\(3, 5\) ([\d.]+)"))
    assert shor.p_success_per_shot == p  # type: ignore[attr-defined]
