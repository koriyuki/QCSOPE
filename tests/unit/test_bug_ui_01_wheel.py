"""UI-01：安裝 wheel 後（沒有 repo）也能執行；``devices/`` 與 ``data/literature/`` 隨套件附上。

UI-01: an installed wheel works without the repository; it carries ``devices/`` and ``data/literature/``.

這裡依 pyproject.toml 排出 wheel 的檔案配置，不需要建置工具；CI 的 wheel 工作會實際建置並安裝。
The wheel's file layout is laid out from pyproject.toml here, without build tools; the CI job ``wheel``
builds and installs a real one.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from qcsope.resources import data_dir

ROOT = Path(__file__).resolve().parents[2]
HATCH = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["hatch"]["build"][
    "targets"
]
QASM = "OPENQASM 3.0;\nqubit[1] q;\nbit[1] c;\nh q[0];\nc[0] = measure q[0];\n"


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """wheel 解開後的 site-packages / the site-packages of an unpacked wheel."""
    out = tmp_path_factory.mktemp("site")
    skip = shutil.ignore_patterns("__pycache__")
    shutil.copytree(ROOT / "qcsope", out / "qcsope", ignore=skip)
    for src, dst in HATCH["wheel"]["force-include"].items():
        shutil.copytree(ROOT / src, out / dst, ignore=skip)
    return out


def _python(site: Path, cwd: Path, code: str, *argv: str) -> subprocess.CompletedProcess[str]:
    """在另一個資料夾以 wheel 的套件執行 / run with the wheel's package from another folder."""
    head = f"import sys; sys.path.insert(0, {str(site)!r}); import qcsope; "
    head += f"assert qcsope.__file__.startswith({str(site)!r}), qcsope.__file__; "
    env = {**os.environ, "QCSOPE_HOME": str(cwd / "home")}
    return subprocess.run(  # -X utf8：-I 不讀 PYTHONUTF8 / -I ignores PYTHONUTF8
        [sys.executable, "-I", "-X", "utf8", "-c", head + code, *argv],
        cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", timeout=300, check=False,
    )  # fmt: skip


def test_bug_ui_01_run_with_an_explicit_device(site: Path, tmp_path: Path) -> None:
    shutil.copy(ROOT / "devices/photonic/p1_single_qubit.qhdl.yaml", tmp_path / "mine.qhdl.yaml")
    (tmp_path / "h.qasm").write_text(QASM, encoding="utf-8")
    argv = ["run", "h.qasm", "--device", "mine.qhdl.yaml", "--shots", "50", "--out", "runs/h"]
    r = _python(site, tmp_path, "from qcsope.cli import main; raise SystemExit(main(sys.argv[1:]))", *argv)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "runs/h/results.json").is_file()


def test_bug_ui_01_devices_presets_and_literature_are_found(site: Path, tmp_path: Path) -> None:
    code = (
        "from qcsope.calibration.literature import load_literature; "
        "from qcsope.dashboard.server import DEFAULT_DEVICES, resolve_devices, static_dir; "
        "from qcsope.experiment.presets import run_preset; from qcsope.bench import DEVICES; "
        "assert len(load_literature()) > 10; assert resolve_devices(None) == DEFAULT_DEVICES; "
        "assert len(list(DEFAULT_DEVICES.rglob('*.qhdl.yaml'))) > 10; assert DEVICES.is_dir(); "
        "assert (static_dir() / 'index.html').is_file(); "
        "run_preset('E5')"
    )
    r = _python(site, tmp_path, code)
    assert r.returncode == 0, r.stderr


def test_bug_ui_01_sdist_can_build_the_wheel() -> None:
    """wheel 的 force-include 來源都要在 sdist 中 / the sdist holds every source the wheel includes."""
    have = {str(p).lstrip("/") for p in HATCH["sdist"]["include"]}
    assert set(HATCH["wheel"]["force-include"]) <= have


def test_bug_ui_01_the_repository_uses_its_own_files() -> None:
    assert data_dir("devices") == ROOT / "devices"
    assert data_dir("data") == ROOT / "data"
