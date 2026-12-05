"""AC-16.3：Mojo 準備度稽核（spec §23.5 規則 1–7 的 AST lint）在核心上零違規，且能抓到每一類違規。

AC-16.3: the Mojo readiness audit reports zero violations on the core and catches each rule.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools/mojo_audit.py"


def _tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("mojo_audit", TOOL)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_ac_16_3_core_has_zero_violations() -> None:
    vs = _tool().audit()
    assert vs == [], "\n".join(str(v) for v in vs)


def test_ac_16_3_cli_exit_code() -> None:
    out = subprocess.run(
        [sys.executable, str(TOOL)], capture_output=True, text=True, encoding="utf-8", check=False
    )
    assert out.returncode == 0, out.stdout
    assert "total 0" in out.stdout


BAD = """
import pickle
import numba
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class NoSlots:
    x: int


@dataclass(slots=True)
class Mutable:
    x: int


@dataclass(slots=True)  # mojo: mutable-state — 舊豁免不再有效 / the old pragma no longer exempts
class FormerlyAllowed:
    x: int


class Meta(type):
    pass


class WithMeta(metaclass=Meta):
    pass


class A:
    pass


class B(A):
    pass


class C(B):
    pass


class MyError(Exception):
    pass


class DeepError(MyError):
    pass


def f(obj, name):
    eval("1")
    setattr(obj, "x", 1)
    np.load("x.npz")
    return getattr(obj, name)
"""

BAD_KERNEL = """
import numpy as np
import scipy


def k(x):
    return np.random.default_rng(0).random() + x
"""


def test_ac_16_3_rules_catch_violations(tmp_path: Path) -> None:
    pkg = tmp_path / "qcsope"
    shutil.copytree(ROOT / "qcsope/kernels", pkg / "kernels", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(
        ROOT / "tests/conformance",
        tmp_path / "tests/conformance",
        ignore=shutil.ignore_patterns("*.py", "__pycache__"),
    )
    (pkg / "bad.py").write_text(BAD, encoding="utf-8")
    (pkg / "kernels" / "bad_kernel.py").write_text(BAD_KERNEL, encoding="utf-8")
    (pkg / "dashboard").mkdir()
    (pkg / "dashboard" / "ui.py").write_text("import pickle\n", encoding="utf-8")  # 邊界層不檢查 / boundary
    (tmp_path / "tests/conformance/uf_decode.npz").unlink()
    spec = pkg / "kernels" / "SPEC.md"
    spec.write_text(spec.read_text(encoding="utf-8").replace("`lindblad_rhs`", "lindblad"), encoding="utf-8")
    vs = _tool().audit(pkg, tmp_path)
    text = "\n".join(str(v) for v in vs)
    found = {v.rule for v in vs}
    assert found == {"R1", "R2", "R3", "R4", "R5", "R6", "R7"}, text
    assert "numba" in text
    assert "scipy" in text  # kernel 匯入 scipy / kernel imports scipy
    assert "NoSlots lacks slots" in text
    assert "Mutable is not frozen" in text
    assert "FormerlyAllowed is not frozen" in text  # spec §23.5 規則 2 沒有豁免 / no exemption
    assert "metaclass" in text
    assert "class C has 2 levels" in text
    assert "DeepError" not in text  # 例外類別豁免 / exceptions exempt
    assert "dynamic 'eval()'" in text
    assert "dynamic 'setattr()'" in text
    assert "allow_pickle" in text
    assert "non-constant name" in text
    assert "np.random" in text
    assert "uf_decode" in text
    assert "kernel 'lindblad_rhs' is not specified" in text
    assert "dashboard" not in text
