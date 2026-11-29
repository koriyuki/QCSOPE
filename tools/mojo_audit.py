"""AC-16.3：Mojo／C++ 移植準備度稽核——以 AST 自動檢查 spec §23.5 規則 1–7。

AC-16.3: Mojo / C++ readiness audit — automatic AST checks of spec §23.5 rules 1–7.

範圍：Mojo 核心 = ``qcsope/`` 去掉邊界層（``cli.py``、``dashboard/``、``integration/``、``testing/``；§12.6 明定
integration 不受此規則約束）。Scope: the Mojo core is ``qcsope/`` minus the boundary layers.

| 規則 Rule | 檢查 Check |
|---|---|
| R1 | ``qcsope/kernels`` 只匯入 numpy、標準數值模組、自身與 C++ 後端 ``qcsope_cpp``；全核心不匯入 numba／cython／jax |
| R2 | 核心的 dataclass 都是 ``slots=True``；且 ``frozen=True``，除非該行標記 ``# mojo: mutable-state`` |
| R3 | 繼承最多一層（例外類別除外）；無 metaclass、``eval``／``exec``／``compile``、``setattr``、非常數的 ``getattr`` |
| R4 | 不匯入 pickle／marshal／shelve／dill；``np.load`` 必須 ``allow_pickle=False`` |
| R5 | kernel 內不產生亂數（不使用 ``np.random``、``random``、``default_rng``）|
| R6 | ``kernels/registry.py`` 提供 ``get_kernel(name, backend)`` 與 numpy/cpp/mojo 後端；每個 numpy kernel 有 conformance 向量 |
| R7 | 每個登錄的 kernel 都寫在 ``qcsope/kernels/SPEC.md`` |

例外類別（``Exception`` 的子類別）不計入 R3：Mojo 以帶錯誤碼的 ``Error`` 值表示，不移植成 struct 階層。
Exception subclasses are exempt from R3: Mojo represents them as ``Error`` values carrying codes.

用法 / usage: ``python tools/mojo_audit.py``（有違規時結束碼 1 / exit code 1 on violations）。
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "qcsope"
BOUNDARY = frozenset({"cli.py", "dashboard", "integration", "testing", "__main__.py"})
KERNEL_IMPORTS = frozenset(
    {
        "__future__",
        "numpy",
        "numpy.typing",
        "math",
        "cmath",
        "collections",
        "collections.abc",
        "functools",
        "itertools",
        "typing",
        "os",
        "qcsope.errors",
        "qcsope_cpp",
    }
)
FORBIDDEN_ACCEL = frozenset({"numba", "cython", "Cython", "jax", "pythran"})
FORBIDDEN_SERIAL = frozenset({"pickle", "cPickle", "marshal", "shelve", "dill", "cloudpickle", "joblib"})
MUTABLE_PRAGMA = "# mojo: mutable-state"
ROOT_BASES = frozenset(
    {"ABC", "Protocol", "Generic", "object", "NamedTuple", "TypedDict", "Enum", "IntEnum", "StrEnum"}
)
EXCEPTION_ROOTS = frozenset(
    {
        "Exception",
        "BaseException",
        "ValueError",
        "RuntimeError",
        "KeyError",
        "TypeError",
        "Warning",
        "UserWarning",
    }
)


@dataclass(frozen=True, slots=True)
class Violation:
    rule: str
    path: str
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: [{self.rule}] {self.message}"


def core_files(pkg: Path = PKG) -> Iterator[Path]:
    """Mojo 核心的原始檔 / source files of the Mojo core."""
    for p in sorted(pkg.rglob("*.py")):
        rel = p.relative_to(pkg)
        if rel.parts[0] in BOUNDARY or "__pycache__" in rel.parts:
            continue
        yield p


def _imports(tree: ast.AST) -> Iterator[tuple[int, str]]:
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                yield n.lineno, a.name
        elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
            yield n.lineno, n.module


def _base_name(b: ast.expr) -> str:
    if isinstance(b, ast.Subscript):
        b = b.value
    if isinstance(b, ast.Attribute):
        return b.attr
    if isinstance(b, ast.Name):
        return b.id
    return ast.unparse(b)


def audit(pkg: Path = PKG, root: Path = ROOT) -> list[Violation]:
    """執行全部規則 / run every rule."""
    out: list[Violation] = []
    classes: dict[str, tuple[list[str], str, int]] = {}
    files = list(core_files(pkg))
    for p in files:
        rel = str(p.relative_to(root)).replace("\\", "/")
        src = p.read_text(encoding="utf-8")
        lines = src.splitlines()
        tree = ast.parse(src, filename=rel)
        in_kernels = p.parent.name == "kernels"
        for line, mod in _imports(tree):
            top = mod.split(".")[0]
            if top in FORBIDDEN_ACCEL:
                out.append(Violation("R1", rel, line, f"accelerator import '{mod}' (no numba/cython, §23.2)"))
            if top in FORBIDDEN_SERIAL:
                out.append(Violation("R4", rel, line, f"Python-specific serialization '{mod}'"))
            if in_kernels and mod not in KERNEL_IMPORTS and not mod.startswith("qcsope.kernels"):
                out.append(Violation("R1", rel, line, f"kernel module imports '{mod}' (kernels stay pure)"))
            if in_kernels and top == "random":
                out.append(Violation("R5", rel, line, "kernel imports 'random'"))
        for n in ast.walk(tree):
            if isinstance(n, ast.ClassDef):
                classes[n.name] = ([_base_name(b) for b in n.bases], rel, n.lineno)
                for kwd in n.keywords:
                    if kwd.arg == "metaclass":
                        out.append(Violation("R3", rel, n.lineno, f"class {n.name} uses a metaclass"))
                for dec in n.decorator_list:
                    text = ast.unparse(dec)
                    if not re.match(r"(dataclasses\.)?dataclass\b", text):
                        continue
                    pragma = MUTABLE_PRAGMA in lines[dec.lineno - 1]
                    if "slots=True" not in text:
                        out.append(Violation("R2", rel, dec.lineno, f"dataclass {n.name} lacks slots=True"))
                    if "frozen=True" not in text and not pragma:
                        out.append(
                            Violation(
                                "R2",
                                rel,
                                dec.lineno,
                                f"dataclass {n.name} is not frozen (mark '{MUTABLE_PRAGMA}')",
                            )
                        )
            elif isinstance(n, ast.Call):
                f = n.func
                name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")
                if isinstance(f, ast.Name) and name in ("eval", "exec", "compile", "setattr", "__import__"):
                    out.append(Violation("R3", rel, n.lineno, f"dynamic '{name}()'"))
                if (
                    isinstance(f, ast.Name)
                    and name == "getattr"
                    and not (
                        len(n.args) >= 2
                        and isinstance(n.args[1], ast.Constant)
                        and isinstance(n.args[1].value, str)
                    )
                ):
                    out.append(
                        Violation("R3", rel, n.lineno, "getattr with a non-constant name (dynamic dispatch)")
                    )
                if (
                    name == "load"
                    and isinstance(f, ast.Attribute)
                    and ast.unparse(f.value) in ("np", "numpy")
                ):
                    kw = {k.arg: k.value for k in n.keywords}
                    ap = kw.get("allow_pickle")
                    if not (isinstance(ap, ast.Constant) and ap.value is False):
                        out.append(Violation("R4", rel, n.lineno, "np.load without allow_pickle=False"))
                if in_kernels and name in ("default_rng", "RandomState", "seed"):
                    out.append(Violation("R5", rel, n.lineno, f"kernel draws randomness ('{name}')"))
            elif (
                isinstance(n, ast.Attribute)
                and in_kernels
                and ast.unparse(n) in ("np.random", "numpy.random")
            ):
                out.append(Violation("R5", rel, n.lineno, "kernel uses np.random"))

    def is_exception(name: str, seen: frozenset[str] = frozenset()) -> bool:
        if name in EXCEPTION_ROOTS or (
            name.endswith(("Error", "Exception", "Warning")) and name not in classes
        ):
            return True
        if name not in classes or name in seen:
            return False
        return any(is_exception(b, seen | {name}) for b in classes[name][0])

    def depth(name: str, seen: frozenset[str] = frozenset()) -> int:
        if name not in classes or name in seen:
            return 0
        bases = [b for b in classes[name][0] if b not in ROOT_BASES]
        return max((1 + depth(b, seen | {name}) for b in bases), default=0)

    for name, (_, rel, line) in sorted(classes.items()):
        if is_exception(name):
            continue
        lvl = depth(name)
        if lvl > 1:
            out.append(Violation("R3", rel, line, f"class {name} has {lvl} levels of inheritance (max 1)"))

    # R6、R7：kernel 註冊表、conformance 向量與 SPEC.md / registry, vectors and SPEC.md
    reg = (pkg / "kernels" / "registry.py").read_text(encoding="utf-8")
    if not re.search(r"def get_kernel\(name: str, backend: Backend = \"numpy\"\)", reg):
        out.append(
            Violation("R6", "qcsope/kernels/registry.py", 1, "get_kernel(name, backend='numpy') missing")
        )
    if not re.search(r'BACKENDS: tuple\[Backend, \.\.\.\] = \("numpy", "cpp", "mojo"\)', reg):
        out.append(
            Violation("R6", "qcsope/kernels/registry.py", 1, "BACKENDS must be ('numpy', 'cpp', 'mojo')")
        )
    init = ast.parse((pkg / "kernels" / "__init__.py").read_text(encoding="utf-8"))
    names: list[str] = []
    for n in ast.walk(init):
        if isinstance(n, ast.AnnAssign | ast.Assign) and isinstance(n.value, ast.Dict):
            target = n.target if isinstance(n, ast.AnnAssign) else n.targets[0]
            if isinstance(target, ast.Name) and target.id == "NUMPY_KERNELS":
                names = [
                    k.value for k in n.value.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)
                ]
    if not names:
        out.append(Violation("R6", "qcsope/kernels/__init__.py", 1, "NUMPY_KERNELS table not found"))
    spec = (pkg / "kernels" / "SPEC.md").read_text(encoding="utf-8")
    for k in names:
        if not (root / "tests" / "conformance" / f"{k}.npz").is_file():
            out.append(Violation("R6", "tests/conformance", 1, f"no conformance vectors for kernel '{k}'"))
        if f"`{k}`" not in spec:
            out.append(Violation("R7", "qcsope/kernels/SPEC.md", 1, f"kernel '{k}' is not specified"))
    return out


def main() -> int:
    vs = audit()
    for v in vs:
        print(v)
    by_rule = {r: sum(1 for v in vs if v.rule == r) for r in ("R1", "R2", "R3", "R4", "R5", "R6", "R7")}
    print(
        "AC-16.3 Mojo readiness audit:",
        ", ".join(f"{r}={c}" for r, c in by_rule.items()),
        f"(total {len(vs)})",
    )
    return 1 if vs else 0


if __name__ == "__main__":
    sys.exit(main())
