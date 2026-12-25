"""AC-16.3：Mojo／C++ 移植準備度稽核——以 AST 自動檢查 spec §23.5 規則 1–7。

AC-16.3: Mojo / C++ readiness audit — automatic AST checks of spec §23.5 rules 1–7.

範圍：Mojo 核心 = ``qcsope/`` 去掉 ``integration/``（§12.6 明定整合層不受 §23.5 約束）；沒有其他豁免。
Scope: the Mojo core is ``qcsope/`` minus ``integration/`` (§12.6 puts it outside §23.5); no other
exemptions.

| 規則 Rule | 檢查 Check |
|---|---|
| R1 | ``qcsope/kernels`` 只匯入 numpy、標準數值模組、自身與 C++ 後端 ``qcsope_cpp``；全核心不匯入 numba／cython／jax |
| R2 | 核心的 dataclass 都是 ``slots=True`` 且 ``frozen=True``；欄位型別明確：不得含 ``Any``、``object``、可變容器 ``list``／``dict``／``set``，或 ``Callable``（spec §23.5 規則 2，無豁免）|
| R3 | 繼承最多一層（例外類別除外）；無 metaclass、``eval``／``exec``／``compile``、``setattr``／``delattr``、``object.__setattr__``、``getattr``（常數名稱亦同）、``hasattr``、``vars``、``__dict__`` |
| R4 | 不匯入 pickle／marshal／shelve／dill；``np.load`` 必須 ``allow_pickle=False`` |
| R5 | kernel 內不產生亂數（不使用 ``np.random``、``random``、``default_rng``）；``default_rng`` 只在 ``qcsope/rng.py`` |
| R6 | ``kernels/registry.py`` 提供 ``get_kernel(name, backend)`` 與 numpy/cpp/mojo 後端；spec §8.6 表的每個 kernel 都已登錄，且有 conformance 向量，其標頭（``schema``／``version``／``kernel``（§27.D）、``n_cases``、每個案例的輸入個數與 dtype）符合 §8.6 簽章，案例涵蓋 ``EDGE_SIZES`` 的邊界尺寸（n = 0、n = 1、最大尺寸，§27.D）|
| R7 | 每個登錄的 kernel 都寫在 ``qcsope/kernels/SPEC.md``，§8.6 的 kernel 參數個數與 SPEC.md 一致 |

例外類別（``Exception`` 的子類別）不計入 R3：Mojo 以帶錯誤碼的 ``Error`` 值表示，不移植成 struct 階層。
Exception subclasses are exempt from R3: Mojo represents them as ``Error`` values carrying codes.

用法 / usage: ``python tools/mojo_audit.py``（有違規時結束碼 1 / exit code 1 on violations）。
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "qcsope"
BOUNDARY = frozenset({"integration"})  # spec §12.6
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
#: 動態語言功能（spec §23.5 規則 3）/ dynamic features
DYNAMIC_CALLS = frozenset(
    {"eval", "exec", "compile", "setattr", "delattr", "getattr", "hasattr", "vars", "__import__"}
)
#: 欄位型別中不明確或可變的型別（spec §23.5 規則 2）/ non-explicit or mutable field types
DYNAMIC_FIELD = re.compile(r"\b(Any|object|Callable|list|dict|set)\b")
#: §8.6 簽章 dtype → NumPy dtype / signature dtypes
SIG_DTYPES = {"c128": "complex128", "f64": "float64", "i64": "int64", "u64": "uint64", "bool": "bool"}
#: conformance 向量的 schema 名稱（與 tools/gen_conformance.SCHEMA 相同，spec §27.D）/ the vectors' schema
CONFORMANCE_SCHEMA = "qcsope.kernel_conformance"
#: §27.D「n = 0、n = 1、最大尺寸」：kernel → (決定尺寸的輸入與軸, 必要的最小尺寸, 最大尺寸至少為何)。狀態向量與
#: tableau 沒有 n = 0（至少一個 qubit）；最大尺寸取 §8.1、§4.3 的引擎上限。
#: §27.D "n=0, n=1, largest size": kernel → (input and axis giving the size, the small sizes required, the
#: lower bound of the largest). State vectors and tableaus have no n = 0 (they need a qubit); the largest
#: sizes follow the engine limits of §8.1 and §4.3.
EDGE_SIZES: dict[str, tuple[int, int, frozenset[int], int]] = {
    "permanent_glynn": (0, 0, frozenset({0, 1}), 8),
    "permanent_ryser": (0, 0, frozenset({0, 1}), 8),
    "permanent_glynn_batch": (0, 1, frozenset({0, 1}), 8),
    "sv_apply_1q": (0, 0, frozenset({2}), 2**16),
    "sv_apply_2q": (0, 0, frozenset({4}), 2**16),
    "sv_measure_project": (0, 0, frozenset({2}), 2**16),
    "frame_cz_layer": (0, 0, frozenset({0, 1}), 1000),
    "frame_inject": (0, 0, frozenset({0, 1}), 1000),
    "uf_decode": (3, 0, frozenset({0, 1}), 1000),
    "lindblad_rhs": (0, 0, frozenset({1}), 16),
    "sellmeier_n": (0, 0, frozenset({0, 1}), 1000),
    "dilate_lossy": (0, 0, frozenset({0, 1}), 64),
    "fock_amplitudes": (0, 0, frozenset({0, 1}), 64),
    "tableau_h": (0, 0, frozenset({2}), 2000),
    "tableau_s": (0, 0, frozenset({2}), 2000),
    "tableau_cz": (0, 0, frozenset({4}), 2000),
}
FORBIDDEN_ACCEL = frozenset({"numba", "cython", "Cython", "jax", "pythran"})
FORBIDDEN_SERIAL = frozenset({"pickle", "cPickle", "marshal", "shelve", "dill", "cloudpickle", "joblib"})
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
                    if "slots=True" not in text:
                        out.append(Violation("R2", rel, dec.lineno, f"dataclass {n.name} lacks slots=True"))
                    if "frozen=True" not in text:
                        out.append(
                            Violation(
                                "R2",
                                rel,
                                dec.lineno,
                                f"dataclass {n.name} is not frozen",
                            )
                        )
                    for field in n.body:
                        if not isinstance(field, ast.AnnAssign):
                            continue
                        ann = ast.unparse(field.annotation)
                        if "ClassVar" in ann:
                            continue
                        bad = sorted(set(DYNAMIC_FIELD.findall(ann)))
                        if bad:
                            out.append(
                                Violation(
                                    "R2",
                                    rel,
                                    field.lineno,
                                    f"field {n.name}.{ast.unparse(field.target)}: {ann} uses {', '.join(bad)} "
                                    "(explicit field types only)",
                                )
                            )
            elif isinstance(n, ast.Call):
                f = n.func
                name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")
                if isinstance(f, ast.Name) and name in DYNAMIC_CALLS:
                    out.append(Violation("R3", rel, n.lineno, f"dynamic '{name}()'"))
                if isinstance(f, ast.Attribute) and ast.unparse(f) in (
                    "object.__setattr__",
                    "object.__delattr__",
                ):
                    out.append(
                        Violation("R3", rel, n.lineno, f"'{ast.unparse(f)}' (monkeypatching a frozen value)")
                    )
                if isinstance(f, ast.Name) and name == "default_rng" and rel != "qcsope/rng.py":
                    out.append(Violation("R5", rel, n.lineno, "default_rng outside qcsope/rng.py"))
                if (
                    isinstance(f, ast.Attribute)
                    and ast.unparse(f) in ("np.random.default_rng", "numpy.random.default_rng")
                    and rel != "qcsope/rng.py"
                ):
                    out.append(Violation("R5", rel, n.lineno, "default_rng outside qcsope/rng.py"))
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
            elif isinstance(n, ast.Attribute):
                if in_kernels and ast.unparse(n) in ("np.random", "numpy.random"):
                    out.append(Violation("R5", rel, n.lineno, "kernel uses np.random"))
                if n.attr == "__dict__":
                    out.append(Violation("R3", rel, n.lineno, "'__dict__' access (dynamic attributes)"))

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
    out.extend(_audit_abi(root, set(names), spec))
    return out


def _split_args(sig: str) -> list[str]:
    """簽章括號內以頂層逗號分開的參數 / the top-level comma-separated arguments of a signature."""
    inner = sig[sig.index("(") + 1 : sig.index("->")].rsplit(")", 1)[0]
    args: list[str] = []
    depth = 0
    cur = ""
    for ch in inner:
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        if ch == "," and depth == 0:
            args.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        args.append(cur.strip())
    return args


def _arg_dtypes(sig: str) -> list[str | None] | None:
    """每個參數的 NumPy dtype（未標型別者沿用後面的型別，``X, Z, E: u64[n,w]``）；可變參數（``...``）回傳
    None / per-argument dtypes (untyped names share the next type); None for variadic signatures."""
    args = _split_args(sig)
    if any("..." in a for a in args):
        return None
    out: list[str | None] = [None] * len(args)
    pending: list[int] = []
    for i, a in enumerate(args):
        if ":" not in a:
            pending.append(i)
            continue
        tok = a.split(":", 1)[1].strip().split("[")[0]
        dt = SIG_DTYPES.get(tok)
        for j in (*pending, i):
            out[j] = dt
        pending = []
    return out


def spec_kernel_table(root: Path = ROOT) -> dict[str, str]:
    """spec §8.6 Kernel ABI 表：kernel 名稱 → 簽章 / the spec's §8.6 table: kernel → signature."""
    path = root / "spec.md"
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8")
    start = text.find("### 8.6 Kernel ABI")
    if start < 0:
        return {}
    sec = text[start:]
    end = sec.find("\n## ")
    sec = sec if end < 0 else sec[:end]
    table: dict[str, str] = {}
    for line in sec.splitlines():
        m = re.match(r"\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|", line)
        if m:
            for name in m.group(1).split("/"):
                table[name.strip()] = m.group(2)
    return table


def _audit_edge_sizes(name: str, rel: str, n_cases: int, z: Mapping[str, NDArray[Any]]) -> list[Violation]:
    """R6：conformance 案例涵蓋 §27.D 的邊界尺寸 / the cases cover the §27.D edge sizes."""
    if name not in EDGE_SIZES:
        return [Violation("R6", "tools/mojo_audit.py", 1, f"EDGE_SIZES lacks §8.6 kernel '{name}'")]
    arg, axis, small, largest = EDGE_SIZES[name]
    sizes: set[int] = set()
    for f in z:
        parts = f.split(".")
        if parts[0] in {f"c{c}" for c in range(n_cases)} and parts[1:3] == ["in", str(arg)]:
            shape = z[f].shape
            if len(shape) > axis:
                sizes.add(int(shape[axis]))
    out = [Violation("R6", rel, 1, f"no conformance case of size {n} (§27.D)") for n in sorted(small - sizes)]
    if max(sizes, default=0) < largest:
        out.append(Violation("R6", rel, 1, f"largest conformance case is below {largest} (§27.D)"))
    return out


def _audit_abi(root: Path, registered: set[str], kernel_spec: str) -> list[Violation]:
    """R6／R7：spec §8.6 的每列 kernel 都登錄、有符合簽章的 conformance 標頭，並寫在 SPEC.md /
    every §8.6 kernel is registered, has conformance headers matching its signature, and is in SPEC.md."""
    out: list[Violation] = []
    table = spec_kernel_table(root)
    if not table:
        return [Violation("R6", "spec.md", 1, "§8.6 Kernel ABI table not found")]
    for name, sig in sorted(table.items()):
        if name not in registered:
            out.append(
                Violation("R6", "qcsope/kernels/__init__.py", 1, f"§8.6 kernel '{name}' is not registered")
            )
            continue
        row_sig = sig
        row = re.search(rf"\|\s*`{re.escape(name)}`[^|]*\|\s*`([^`]+)`", kernel_spec) or re.search(
            rf"`{re.escape(name)}`[^|\n]*\|\s*`([^`]+)`", kernel_spec
        )
        if row is None:
            out.append(
                Violation("R7", "qcsope/kernels/SPEC.md", 1, f"no signature row for §8.6 kernel '{name}'")
            )
        elif "..." not in sig and len(_split_args(row.group(1))) != len(_split_args(sig)):
            out.append(
                Violation("R7", "qcsope/kernels/SPEC.md", 1, f"'{name}' arity differs from §8.6 ({sig})")
            )
        else:
            row_sig = row.group(1)  # SPEC.md 的簽章逐一標 dtype / SPEC.md types every argument
        path = root / "tests" / "conformance" / f"{name}.npz"
        if not path.is_file():
            continue
        rel = f"tests/conformance/{name}.npz"
        with np.load(path, allow_pickle=False) as z:
            files = set(z.files)
            if "n_cases" not in files:
                out.append(Violation("R6", rel, 1, "header lacks 'n_cases'"))
                continue
            # spec §27.D：交換格式有 schema 與版本 / exchange formats carry a schema and version
            for key, want in (("schema", CONFORMANCE_SCHEMA), ("version", None), ("kernel", name)):
                if key not in files:
                    out.append(Violation("R6", rel, 1, f"header lacks '{key}' (§27.D)"))
                elif want is not None and str(z[key]) != want:
                    out.append(
                        Violation("R6", rel, 1, f"header '{key}' is {str(z[key])!r}, expected {want!r}")
                    )
            n_cases = int(z["n_cases"])
            dts = _arg_dtypes(row_sig)
            out.extend(_audit_edge_sizes(name, rel, n_cases, z))
            for c in range(n_cases):
                ins = sorted((int(f.split(".")[2]), f) for f in files if f.startswith(f"c{c}.in."))
                if not ins or not any(f.startswith(f"c{c}.out.") for f in files):
                    out.append(Violation("R6", rel, 1, f"case {c} lacks inputs or outputs"))
                    continue
                if [k for k, _ in ins] != list(range(len(ins))):
                    out.append(Violation("R6", rel, 1, f"case {c} input positions are not 0..k-1"))
                if dts is None:
                    continue
                if len(ins) != len(dts):
                    out.append(
                        Violation("R6", rel, 1, f"case {c} has {len(ins)} inputs, §8.6 has {len(dts)}")
                    )
                    continue
                for (k, f), dt in zip(ins, dts, strict=True):
                    if dt is not None and str(z[f].dtype) != dt:
                        out.append(
                            Violation("R6", rel, 1, f"case {c} input {k} is {z[f].dtype}, §8.6 says {dt}")
                        )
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
