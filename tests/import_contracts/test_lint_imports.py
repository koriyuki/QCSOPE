"""AC-00.5：故意違反 import 合約的模組會使 ``lint-imports`` 失敗（spec §23.4、§24.3）。

AC-00.5: a deliberately violating module makes ``lint-imports`` fail (spec §23.4, §24.3).

做法：把真正的 ``qcsope`` 套件與 ``pyproject.toml`` 複製到暫存目錄，植入一個違規模組，
再以 ``PYTHONPATH`` 指向暫存目錄執行 ``lint-imports``。
Method: copy the real ``qcsope`` package and ``pyproject.toml`` into a temp dir, plant one violating
module, and run ``lint-imports`` with ``PYTHONPATH`` pointing at the copy.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def _lint_imports_exe() -> str:
    scripts = Path(sys.executable).parent
    for name in ("lint-imports", "lint-imports.exe"):
        cand = scripts / name
        if cand.exists():
            return str(cand)
    found = shutil.which("lint-imports")
    if found is None:  # pragma: no cover
        pytest.fail("lint-imports not installed; run pip install -e .[dev]")
    return found


def _run_lint(
    root: Path, config: str = "pyproject.toml", path: tuple[Path, ...] = ()
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(str(p) for p in (root, *path))
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [_lint_imports_exe(), str(root / config), "--no-cache"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


@pytest.fixture
def package_copy(tmp_path: Path, repo_root: Path) -> Path:
    """真正套件的暫存複本 / temp copy of the real package."""
    shutil.copytree(
        repo_root / "qcsope",
        tmp_path / "qcsope",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copy(repo_root / "pyproject.toml", tmp_path / "pyproject.toml")
    return tmp_path


def test_ac_00_5_real_tree_keeps_all_contracts(package_copy: Path) -> None:
    out = _run_lint(package_copy)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "5 kept, 0 broken" in out.stdout


def test_spec_19_1_contracts_carry_no_ignore_imports(repo_root: Path) -> None:
    """spec §19.1：合約 MUST NOT 帶任何 ``ignore_imports`` 豁免 / no ``ignore_imports`` exemption."""
    import tomllib

    cfg = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    contracts = cfg["tool"]["importlinter"]["contracts"]
    assert len(contracts) == 5
    assert all("ignore_imports" not in c for c in contracts)


# (違規模組路徑, 程式碼, 被破壞的合約名稱) / (module path, source, contract expected to break)
VIOLATIONS = [
    (
        "qcsope/physics/_bad_ideal.py",
        "import qcsope.gatedefs\n",
        "Ideal gate matrices only in validation and abstract tiers",
    ),
    (
        "qcsope/engines/t1/_bad_validation.py",
        "from qcsope import validation\n",
        "Ideal gate matrices only in validation and abstract tiers",
    ),
    (
        "qcsope/compiler/_bad_ideal.py",
        "import qcsope.gatedefs\n",
        "Ideal gate matrices only in validation and abstract tiers",
    ),
    (
        # T3 引擎只能經由 entry 取得 / backends reach T3 only through its entry point
        "qcsope/backends/_bad_t3.py",
        "import qcsope.engines.t3.engine\n",
        "Ideal gate matrices only in validation and abstract tiers",
    ),
    (
        # 實驗核心在後端之下 / the experiment core sits below the backends
        "qcsope/experiment/core/_bad_layer.py",
        "import qcsope.backends\n",
        "Layered architecture",
    ),
    (
        "qcsope/hardware/_bad_layer.py",
        "import qcsope.physics\n",
        "Layered architecture",
    ),
    (
        "qcsope/kernels/_bad_layer.py",
        "import qcsope.engines\n",
        "Layered architecture",
    ),
    (
        # 求解套件只在配接模組 / solver packages only in their adapter modules (§23.4)
        "qcsope/physics/_bad_solver.py",
        "import stim\n",
        "External solver packages stay in their adapter layer",
    ),
    (
        "qcsope/calibration/_bad_hidden.py",
        "from qcsope.backends import mocklab\n",
        "RealBackend and calibration never import MockLab (hidden truth)",
    ),
    (
        "qcsope/units_bad.py",
        "import networkx\n",
        "Core never imports reference-only packages",
    ),
]


@pytest.mark.parametrize(("path", "source", "contract"), VIOLATIONS, ids=[v[0] for v in VIOLATIONS])
def test_ac_00_5_violation_fails_lint(package_copy: Path, path: str, source: str, contract: str) -> None:
    target = package_copy / path
    target.write_text(f'"""故意違規 / deliberate violation."""\n\n{source}', encoding="utf-8")
    out = _run_lint(package_copy)
    assert out.returncode != 0, out.stdout
    assert f"{contract} BROKEN" in out.stdout, out.stdout


def test_r2_i_06_plugins_may_not_import_ideal_gates(package_copy: Path, repo_root: Path) -> None:
    """架構 plugin 有自己的合約；直接或經由 validation 匯入理想閘都會失敗。
    The architecture plug-ins have a contract of their own: importing ideal gates fails, directly or
    through validation."""
    shutil.copytree(
        repo_root / "plugins",
        package_copy / "plugins",
        ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"),
    )
    src = tuple(sorted((package_copy / "plugins").glob("*/src")))
    assert len(src) == 2
    out = _run_lint(package_copy, "plugins/importlinter.toml", src)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "1 kept, 0 broken" in out.stdout
    for d in src:
        package = next(p for p in d.iterdir() if (p / "__init__.py").exists())
        bad = package / "_bad.py"
        bad.write_text("from qcsope.validation import circuit_unitary\n", encoding="utf-8")
        out = _run_lint(package_copy, "plugins/importlinter.toml", src)
        assert out.returncode != 0, out.stdout
        assert "never import ideal gate matrices BROKEN" in out.stdout, out.stdout
        bad.unlink()
