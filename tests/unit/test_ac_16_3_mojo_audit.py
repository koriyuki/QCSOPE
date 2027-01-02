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
    (pkg / "integration").mkdir()
    (pkg / "integration" / "glue.py").write_text("import pickle\n", encoding="utf-8")  # §12.6 邊界 / boundary
    (tmp_path / "tests/conformance/frame_cz_layer.npz").unlink()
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
    assert "dynamic 'getattr()'" in text
    assert "np.random" in text
    assert "frame_cz_layer" in text
    assert "kernel 'lindblad_rhs' is not specified" in text
    assert "integration" not in text  # 只有 integration 層豁免（§12.6）/ only the integration layer is exempt


HARDENED = """
from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass(frozen=True, slots=True)
class Loose:
    meta: dict[str, Any]
    hook: Callable[[int], int]


@dataclass(frozen=True, slots=True)
class Fine:
    n: int
    LIMIT: ClassVar[int] = 3


def g(obj):
    object.__setattr__(obj, "x", 1)
    _ = obj.__dict__
    _ = hasattr(obj, "y")
    _ = np.random.default_rng(1)
    return getattr(obj, "fixed")
"""


def test_api_006_audit_catches_hardened_rules(tmp_path: Path) -> None:
    """SPEC-API-006：dashboard／CLI 不再豁免；常數名的 getattr、hasattr、object.__setattr__、``__dict__``、
    rng.py 以外的 default_rng 與 Any／dict／Callable 欄位型別都算違規。
    SPEC-API-006: dashboard and CLI are no longer exempt; constant-name getattr, hasattr, object.__setattr__,
    ``__dict__``, default_rng outside rng.py and Any/dict/Callable field types are all violations."""
    pkg = tmp_path / "qcsope"
    shutil.copytree(ROOT / "qcsope/kernels", pkg / "kernels", ignore=shutil.ignore_patterns("__pycache__"))
    (pkg / "hard.py").write_text(HARDENED, encoding="utf-8")
    for layer in ("dashboard", "cli"):
        (pkg / layer).mkdir()
        (pkg / layer / "x.py").write_text("import pickle\n", encoding="utf-8")
    text = "\n".join(str(v) for v in _tool().audit(pkg, tmp_path))
    assert "field Loose.meta" in text
    assert "field Loose.hook" in text
    assert "Fine" not in text
    assert "'object.__setattr__'" in text
    assert "'__dict__' access" in text
    assert "dynamic 'hasattr()'" in text
    assert "dynamic 'getattr()'" in text
    assert "default_rng outside qcsope/rng.py" in text
    assert "qcsope/dashboard/x.py" in text
    assert "qcsope/cli/x.py" in text


def test_api_006_audit_checks_kernel_abi(tmp_path: Path) -> None:
    """SPEC-API-006：§8.6 的每個 kernel 都要登錄，SPEC.md 簽章的參數個數相同，conformance 向量的輸入個數與
    dtype 也要相符。
    SPEC-API-006: every §8.6 kernel is registered, SPEC.md has the same arity, and the conformance vectors
    match the input count and dtypes."""
    import numpy as np

    pkg = tmp_path / "qcsope"
    shutil.copytree(ROOT / "qcsope/kernels", pkg / "kernels", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(
        ROOT / "tests/conformance",
        tmp_path / "tests/conformance",
        ignore=shutil.ignore_patterns("*.py", "__pycache__"),
    )
    shutil.copy(ROOT / "spec.md", tmp_path / "spec.md")
    tool = _tool()
    assert tool.audit(pkg, tmp_path) == []  # 原樣乾淨 / clean as shipped
    table = tool.spec_kernel_table(tmp_path)
    assert {"frame_cz_layer", "frame_inject", "sv_apply_1q"} <= set(table)
    # 把一個輸入改成錯的 dtype / give one input the wrong dtype
    path = tmp_path / "tests/conformance/frame_inject.npz"
    with np.load(path, allow_pickle=False) as z:
        arrays = {k: z[k] for k in z.files}
    arrays["c0.in.0.x"] = arrays["c0.in.0.x"].astype(np.int16)
    np.savez(path, **arrays)
    text = "\n".join(str(v) for v in tool.audit(pkg, tmp_path))
    assert "frame_inject.npz" in text
    assert "case 0 input 0 is int16" in text


def test_spec_eng_002_conformance_vectors_carry_schema_and_version(tmp_path: Path) -> None:
    """spec §27.D：每個 conformance 向量有 schema／version／kernel 標頭；缺少時稽核報錯。
    Every conformance vector carries the §27.D header; the audit flags a missing one."""
    import numpy as np

    for f in sorted((ROOT / "tests/conformance").glob("*.npz")):
        with np.load(f, allow_pickle=False) as z:
            assert str(z["schema"]) == "qcsope.kernel_conformance", f.name
            assert str(z["version"]) == "1", f.name
            assert str(z["kernel"]) == f.stem
    pkg = tmp_path / "qcsope"
    shutil.copytree(ROOT / "qcsope/kernels", pkg / "kernels", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(
        ROOT / "tests/conformance",
        tmp_path / "tests/conformance",
        ignore=shutil.ignore_patterns("*.py", "__pycache__"),
    )
    shutil.copy(ROOT / "spec.md", tmp_path / "spec.md")
    tool = _tool()
    path = tmp_path / "tests/conformance/sellmeier_n.npz"
    with np.load(path, allow_pickle=False) as z:
        arrays = {k: z[k] for k in z.files if k != "schema"}
    np.savez(path, **arrays)
    text = "\n".join(str(v) for v in tool.audit(pkg, tmp_path))
    assert "sellmeier_n.npz" in text
    assert "lacks 'schema'" in text
